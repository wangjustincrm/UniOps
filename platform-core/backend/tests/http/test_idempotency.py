"""Idempotency over HTTP (contract §7.9, §8.1): a write sent twice under one ``Idempotency-Key`` has one effect, the
repeat gets the first answer read again now, a failure leaves nothing behind, and a key is never shared."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from ..services.test_integration import category
from .test_auth import BASE, client, clock, create_user, idp, sign_in, users  # noqa: F401
from .test_catalog_api import assert_problem, rows, write_headers

pytestmark = pytest.mark.db
RT = "/api/v1/requests.request"
ANA, BEN, BOSS = (f"{n}-{uuid.uuid4().hex[:8]}" for n in ("ana", "ben", "boss"))
LINE = {"_key": "n1", "description": "Pallet", "quantity": "2", "unit": "EA"}


@pytest.fixture(scope="module", autouse=True)
def idem_users(users):  # noqa: F811
    create_user(ANA, "requests.requester")
    create_user(BEN, "requests.requester")
    create_user(BOSS, "requests.approver")


def keyed(c, key: str | None) -> dict[str, str]:
    return {**write_headers(c), **({"Idempotency-Key": key} if key is not None else {})}


async def create(c, category_id, title: str, key: str | None, **more):
    body = {"title": title, "categoryId": str(category_id), "lines": {"add": [LINE]}, **more}
    return await c.post(RT, json=body, headers=keyed(c, key))


async def count(engine, title: str) -> int:
    return (await rows(engine, "SELECT count(*) FROM requests.requests_request WHERE title = :t", t=title))[0][0]


async def test_a_create_sent_twice_makes_one_request_and_both_answers_name_it(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen, title, key = await category(engine), f"Twice {uuid.uuid4().hex[:6]}", uuid.uuid4().hex
    first = await create(client, chosen, title, key)
    again = await create(client, chosen, title, key)
    assert (first.status_code, again.status_code) == (201, 201), again.text
    assert again.json()["id"] == first.json()["id"] and again.headers["Location"] == first.headers["Location"]
    assert again.json()["version"] == 1 and again.json()["lines"][0]["description"] == "Pallet"
    assert await count(engine, title) == 1
    # positive control: without a key the same body is two requests
    assert (await create(client, chosen, title, None)).status_code == 201
    assert await count(engine, title) == 2


async def test_the_same_key_for_another_body_is_refused(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen, key = await category(engine), uuid.uuid4().hex
    title = f"Reused {uuid.uuid4().hex[:6]}"
    assert (await create(client, chosen, title, key)).status_code == 201
    assert_problem(await create(client, chosen, title + " other", key), 409, "idempotency.key_reused")
    assert await count(engine, title + " other") == 0
    # the reason and acks are not part of the request: a resend that only adds a reason is the same request
    assert (await create(client, chosen, title, key, _reason="because")).status_code == 201
    assert await count(engine, title) == 1


async def test_a_refused_request_leaves_no_key_behind(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    off, on, key = await category(engine, active=False), await category(engine), uuid.uuid4().hex
    title = f"Fixed {uuid.uuid4().hex[:6]}"
    assert_problem(await create(client, off, title, key), 422, "catalog.category.inactive",
                   [(["categoryId"], "catalog.category.inactive")])
    corrected = await create(client, on, title, key)  # the user corrects the form and sends it again, same intent
    assert corrected.status_code == 201, corrected.text
    assert await count(engine, title) == 1


async def test_two_sends_at_once_have_one_effect(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen, title, key = await category(engine), f"Race {uuid.uuid4().hex[:6]}", uuid.uuid4().hex
    answers = await asyncio.gather(*(create(client, chosen, title, key) for _ in range(3)))
    ok = [a for a in answers if a.status_code == 201]
    waiting = [a for a in answers if a.status_code == 409]
    assert len(ok) + len(waiting) == 3 and ok, [a.text for a in answers]
    assert {a.json()["id"] for a in ok} == {ok[0].json()["id"]}
    for a in waiting:
        assert a.json()["code"] == "idempotency.in_progress" and a.headers["Retry-After"] == "1"
    assert await count(engine, title) == 1


async def test_an_action_sent_twice_is_done_once(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await create(client, await category(engine), f"Act {uuid.uuid4().hex[:6]}", None)).json()
    path, key = f"{RT}/{made['id']}/actions/submit", uuid.uuid4().hex
    first = await client.post(path, json={"version": 1}, headers=keyed(client, key))
    again = await client.post(path, json={"version": 1}, headers=keyed(client, key))
    assert (first.status_code, again.status_code) == (200, 200), again.text
    assert again.json()["record"]["version"] == 2 and again.json()["record"]["status"] == "submitted"
    assert again.json()["outcomes"] == first.json()["outcomes"]
    assert (await rows(engine, "SELECT count(*) FROM platform.audit_log WHERE action = 'requests.request.submit' "
                               "AND ref_id = :i", i=made["id"]))[0][0] == 1
    # positive control: without a key the repeat is refused by the version, as before
    assert_problem(await client.post(path, json={"version": 1}, headers=write_headers(client)), 409,
                   "record.stale_version")


async def test_an_update_replay_answers_the_record_as_it_is_now(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await create(client, await category(engine), f"Upd {uuid.uuid4().hex[:6]}", None)).json()
    path, key = f"{RT}/{made['id']}", uuid.uuid4().hex
    assert (await client.patch(path, json={"version": 1, "details": "one"}, headers=keyed(client, key))).status_code == 200
    assert (await client.patch(path, json={"version": 2, "details": "two"}, headers=write_headers(client))).status_code == 200
    again = await client.patch(path, json={"version": 1, "details": "one"}, headers=keyed(client, key))
    assert again.status_code == 200 and (again.json()["version"], again.json()["details"]) == (3, "two")


async def test_a_key_belongs_to_one_person(client, idp, engine):  # noqa: F811
    chosen, key = await category(engine), uuid.uuid4().hex
    title = f"Mine {uuid.uuid4().hex[:6]}"
    await sign_in(client, idp, ANA)
    ana = (await create(client, chosen, title, key)).json()
    await sign_in(client, idp, BEN)
    ben = await create(client, chosen, title, key)
    assert ben.status_code == 201 and ben.json()["id"] != ana["id"]
    assert await count(engine, title) == 2


async def test_a_replay_asks_for_permission_again(client, idp, engine):  # noqa: F811
    who = f"gone-{uuid.uuid4().hex[:8]}"
    create_user(who, "requests.requester")
    await sign_in(client, idp, who)
    chosen, key, title = await category(engine), uuid.uuid4().hex, f"Gone {uuid.uuid4().hex[:6]}"
    assert (await create(client, chosen, title, key)).status_code == 201
    me = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE platform.user_role SET revoked_at = now() WHERE user_id = :u"), {"u": me})
    assert_problem(await create(client, chosen, title, key), 403, "permission.denied")


async def test_a_key_is_new_again_after_a_day(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen, key, title = await category(engine), uuid.uuid4().hex, f"Day {uuid.uuid4().hex[:6]}"
    assert (await create(client, chosen, title, key)).status_code == 201
    async with engine.begin() as conn:
        n = await conn.execute(text("UPDATE platform.idempotency_record SET created_at = created_at - interval '25 hours' "
                                    "WHERE operation_id = 'requests__request__create' AND created_at > now() - interval '1 hour' "
                                    "AND result_ref = (SELECT id::text FROM requests.requests_request WHERE title = :t)"),
                               {"t": title})
        assert n.rowcount == 1
    assert (await create(client, chosen, title, key)).status_code == 201
    assert await count(engine, title) == 2


async def test_the_header_is_checked(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen = await category(engine)
    for bad in ("", "has space", "x" * 129, "a.b"):
        assert_problem(await create(client, chosen, "Bad key", bad), 422, "idempotency.key_invalid")
    for path in (RT, f"{RT}/{uuid.uuid4()}"):
        assert_problem(await client.get(path, headers={"Idempotency-Key": "abc"}), 422, "idempotency.unsupported")
    assert (await create(client, chosen, f"Good {uuid.uuid4().hex[:6]}", "A-z_0-9" + "x" * 121)).status_code == 201
