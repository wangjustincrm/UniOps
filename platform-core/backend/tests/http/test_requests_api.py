"""Stage 3, first slice: module `requests` over HTTP. Draft → submitted → approved or rejected; the rules live in the
root (``modules.requests.domain``), the category is confirmed by `catalog`, and every refused step changes nothing."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..services.test_integration import category
from .test_auth import ADMIN_SUB, BASE, VIEWER_SUB, client, clock, create_user, idp, sign_in, users  # noqa: F401
from .test_catalog_api import assert_problem, cid, rows, write_headers

pytestmark = pytest.mark.db
RT = "/api/v1/requests.request"
ANA, BEN, BOSS = (f"{n}-{uuid.uuid4().hex[:8]}" for n in ("ana", "ben", "boss"))


@pytest.fixture(scope="module", autouse=True)
def request_users(users):  # noqa: F811
    create_user(ANA, "requests.requester")
    create_user(BEN, "requests.requester")
    create_user(BOSS, "requests.approver")
    create_user(BOSS, "requests.requester")  # both roles: the rule, not the missing key, must stop self-approval


LINE = {"_key": "n1", "description": "Pallet", "quantity": "2", "unit": "EA"}


async def new(c, category_id, title: str = "Two pallets", **more):
    more = {"lines": {"add": [LINE]}, **more}
    return await c.post(RT, json={"title": title, "categoryId": str(category_id), **more}, headers=write_headers(c))


async def act(c, request: dict, action: str, reason: str | None = None, *, version: int | None = None,
              correlation: str | None = None):
    body = {"version": version or request["version"], **({"_reason": reason} if reason is not None else {})}
    return await c.post(f"{RT}/{request['id']}/actions/{action}", json=body, headers=write_headers(c, correlation))


async def submitted(c, idp, engine, subject: str = ANA) -> dict:  # noqa: F811
    await sign_in(c, idp, subject)
    made = (await new(c, await category(engine))).json()
    r = await act(c, made, "submit")
    assert r.status_code == 200, r.text
    return r.json()["record"]


async def state(engine, request: dict) -> tuple:
    return (await rows(engine, "SELECT status, version, decided_by IS NULL FROM requests.requests_request "
                               "WHERE id = :i", i=request["id"]))[0]


async def test_the_whole_life_of_a_request(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen = await category(engine)
    r = await new(client, chosen, details="For the trial")
    assert r.status_code == 201, r.text
    draft = r.json()
    assert (draft["status"], draft["version"], draft["submittedAt"]) == ("draft", 1, None)
    # ANA may not read categories, and still sees the name: `catalog` allows the MODULE to show it
    assert (await client.get("/api/v1/catalog.category")).status_code == 403
    assert draft["_refs"] == {"categoryId": {"id": str(chosen), "label": "Lookup", "masked": False}}
    assert draft["_allowed"] == {"update": True, "submit": True, "approve": False, "reject": False, "return_for_edit": False}
    assert draft["_refusals"] == {"approve": "permission.denied", "reject": "permission.denied",
                                  "return_for_edit": "permission.denied"}

    corr = cid()
    body = (await act(client, draft, "submit", correlation=corr)).json()
    assert body["outcomes"] == [{"id": draft["id"], "ok": True, "code": None, "findings": []}] and body["job"] is None
    sent = body["record"]
    assert (sent["status"], sent["version"], sent["submittedAt"] is not None) == ("submitted", 2, True)
    assert sent["_allowed"]["update"] is False and sent["_refusals"]["update"] == "record.locked"
    assert await rows(engine, "SELECT action, result, ref_id FROM platform.audit_log WHERE correlation_id = :c",
                      c=corr) == [("requests.request.submit", "success", draft["id"])]

    await sign_in(client, idp, BOSS)
    boss = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    seen = (await client.get(f"{RT}/{draft['id']}")).json()
    assert seen["_allowed"] == {"update": False, "submit": False, "approve": True, "reject": True, "return_for_edit": True}
    done = (await act(client, seen, "approve", "Fine")).json()["record"]
    assert {k: done[k] for k in ("status", "version", "decidedBy", "decidedByName", "decisionNote")} == {
        "status": "approved", "version": 3, "decidedBy": boss, "decidedByName": f"N {BOSS}", "decisionNote": "Fine"}
    assert not any(done["_allowed"].values())


async def test_only_the_requester_changes_and_submits_a_draft(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    draft = (await new(client, await category(engine))).json()
    await sign_in(client, idp, BEN)
    path, h = f"{RT}/{draft['id']}", write_headers(client)
    seen = (await client.get(path)).json()
    assert seen["_allowed"]["update"] is False and "update" not in seen["_refusals"]  # not one of the contract's codes
    assert_problem(await client.patch(path, json={"version": 1, "title": "mine"}, headers=h), 403,
                   "requests.request.not_requester")
    assert_problem(await act(client, draft, "submit"), 403, "requests.request.not_requester")
    assert await state(engine, draft) == ("draft", 1, True)
    await sign_in(client, idp, ANA)
    r = await client.patch(path, json={"version": 1, "title": "Three pallets"}, headers=write_headers(client))
    assert (r.status_code, r.json()["title"]) == (200, "Three pallets")


async def test_a_submitted_request_is_frozen(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    path, h = f"{RT}/{sent['id']}", write_headers(client)
    assert_problem(await client.patch(path, json={"version": 2, "title": "late"}, headers=h), 409, "record.locked")
    assert_problem(await act(client, sent, "submit"), 409, "workflow.edge_not_allowed")
    r = await client.patch(path, json={"version": 2, "status": "approved"}, headers=h)
    assert_problem(r, 422, "field.unknown")  # the status is never a field a client writes
    assert await state(engine, sent) == ("submitted", 2, True)


async def test_nobody_decides_their_own_request(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine, BOSS)  # BOSS holds the approve key
    assert sent["_allowed"]["approve"] is False and sent["_refusals"]["approve"] == "sod.same_actor"
    for action, reason in (("approve", None), ("reject", "no"), ("return_for_edit", "fix it")):
        assert_problem(await act(client, sent, action, reason), 422, "sod.same_actor")
    assert await state(engine, sent) == ("submitted", 2, True)
    with pytest.raises(IntegrityError, match="ck_requests_request_decided_by_other"):  # the table holds it too
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE requests.requests_request SET status = 'approved', decided_at = now(), "
                                    "decided_by = created_by, decided_by_kind = 'user' WHERE id = :i"),
                               {"i": sent["id"]})


async def test_without_the_key_there_is_no_decision(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    await sign_in(client, idp, BEN)
    corr = cid()
    assert_problem(await act(client, sent, "approve", correlation=corr), 403, "permission.denied")
    assert await rows(engine, "SELECT action, result, ref_id FROM platform.audit_log WHERE correlation_id = :c",
                      c=corr) == [("requests.request.approve", "denied", sent["id"])]


async def test_a_permission_taken_away_counts_on_the_next_request(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    subject = f"tmp-{uuid.uuid4().hex[:8]}"
    create_user(subject, "requests.approver")
    await sign_in(client, idp, subject)
    assert (await client.get(f"{RT}/{sent['id']}")).json()["_allowed"]["approve"] is True  # positive control
    me = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    async with engine.begin() as conn:
        n = await conn.execute(text("UPDATE platform.user_role SET revoked_at = now() WHERE user_id = :u"), {"u": me})
        assert n.rowcount == 1
    assert_problem(await act(client, sent, "approve"), 403, "permission.denied")  # the same open session
    assert await state(engine, sent) == ("submitted", 2, True)


async def test_a_rejection_needs_a_reason(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    await sign_in(client, idp, BOSS)
    for reason in (None, "   "):
        assert_problem(await act(client, sent, "reject", reason), 422, "field.required",
                       [(["_reason"], "field.required")])
    done = (await act(client, sent, "reject", " Too much ")).json()["record"]
    assert (done["status"], done["decisionNote"]) == ("rejected", "Too much")
    assert_problem(await act(client, done, "approve"), 409, "workflow.edge_not_allowed")  # a decision is final


async def test_returned_for_edit_the_writer_corrects_and_submits_again(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    await sign_in(client, idp, BOSS)
    boss = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    for reason in (None, "  "):
        assert_problem(await act(client, sent, "return_for_edit", reason), 422, "field.required",
                       [(["_reason"], "field.required")])
    back = (await act(client, sent, "return_for_edit", " Quantity is wrong ")).json()["record"]
    assert {k: back[k] for k in ("status", "version", "submittedAt", "returnedBy", "returnedByName", "returnNote")} == {
        "status": "draft", "version": 3, "submittedAt": None, "returnedBy": boss, "returnedByName": f"N {BOSS}",
        "returnNote": "Quantity is wrong"}
    assert back["returnedAt"] is not None and back["decidedAt"] is None
    assert not any(back["_allowed"].values())  # the approver does not edit it: it is the writer's draft again
    assert_problem(await act(client, back, "approve"), 409, "workflow.edge_not_allowed")

    await sign_in(client, idp, ANA)
    mine = (await client.get(f"{RT}/{sent['id']}")).json()
    assert mine["_allowed"]["update"] is True and mine["_allowed"]["submit"] is True
    path = f"{RT}/{sent['id']}"
    line_id = mine["lines"][0]["id"]
    fixed = await client.patch(path, json={"version": 3, "lines": {"update": [{"id": line_id, "quantity": "3"}]}},
                               headers=write_headers(client))
    assert fixed.status_code == 200, fixed.text
    again = (await act(client, fixed.json(), "submit")).json()["record"]
    assert (again["status"], again["version"], again["returnNote"]) == ("submitted", 5, "Quantity is wrong")
    await sign_in(client, idp, BOSS)
    assert (await act(client, again, "approve")).json()["record"]["status"] == "approved"


async def test_a_return_and_a_decision_at_once_have_one_effect(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    await sign_in(client, idp, BOSS)
    answers = await asyncio.gather(*(act(client, sent, a, "r") for a in ("return_for_edit", "approve")))
    assert sorted(r.status_code for r in answers) == [200, 409]
    assert (await state(engine, sent))[1] == 3


async def test_the_table_refuses_a_return_by_the_writer(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    writer = (await rows(engine, "SELECT created_by FROM requests.requests_request WHERE id = :i", i=sent["id"]))[0][0]
    with pytest.raises(IntegrityError, match="returned_by_other"):
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE requests.requests_request SET returned_by = :w, returned_by_kind = 'user', "
                                    "returned_at = now(), return_note = 'x' WHERE id = :i"), {"w": writer, "i": sent["id"]})


async def test_two_decisions_at_once_have_one_effect(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    await sign_in(client, idp, BOSS)
    corr = cid()
    answers = await asyncio.gather(*(act(client, sent, a, "r", correlation=corr) for a in ("approve", "reject", "approve")))
    assert sorted(r.status_code for r in answers) == [200, 409, 409]
    assert {r.json()["code"] for r in answers if r.status_code == 409} == {"record.stale_version"}
    assert (await state(engine, sent))[1] == 3
    assert await rows(engine, "SELECT count(*) FROM platform.audit_log WHERE correlation_id = :c "
                              "AND result = 'success'", c=corr) == [(1,)]


async def test_the_category_must_be_active_at_every_step(client, idp, engine):  # noqa: F811
    async def switch_off(category_id) -> None:
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE catalog.catalog_category SET active = false, deactivated_at = now(), "
                                    "deactivated_by_kind = 'system' WHERE id = :i"), {"i": category_id})
    inactive = (422, "catalog.category.inactive", [(["categoryId"], "catalog.category.inactive")])
    await sign_in(client, idp, ANA)
    off, on = await category(engine, active=False), await category(engine)
    for bad in (off, uuid.uuid4()):
        assert_problem(await new(client, bad), *inactive)
    draft = (await new(client, on)).json()
    r = await client.patch(f"{RT}/{draft['id']}", json={"version": 1, "categoryId": str(off)},
                           headers=write_headers(client))
    assert_problem(r, *inactive)
    sent = (await act(client, draft, "submit")).json()["record"]
    await switch_off(on)
    await sign_in(client, idp, BOSS)
    assert_problem(await act(client, sent, "approve"), *inactive)
    assert (await act(client, sent, "reject", "category closed")).status_code == 200  # refusing is always possible
    await sign_in(client, idp, ANA)
    closed = await category(engine)
    draft = (await new(client, closed)).json()
    await switch_off(closed)
    assert_problem(await act(client, draft, "submit"), *inactive)
    shown = (await client.get(f"{RT}/{draft['id']}")).json()
    assert shown["_refs"]["categoryId"]["label"] == "Lookup"  # an inactive category keeps its name


async def test_the_list_filters_by_status_and_names_its_categories(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    r = await client.get(RT, params={"filter": 'status:=:"submitted"', "size": 200})
    assert r.status_code == 200, r.text
    found = {i["id"]: i for i in r.json()["items"]}
    assert found[sent["id"]]["_refs"]["categoryId"]["label"] == "Lookup"
    assert {i["status"] for i in found.values()} == {"submitted"}
    assert_problem(await client.get(RT, params={"filter": 'status:=:"open"'}), 422, "query.value_invalid")


async def test_the_action_body_is_strict(client, idp, engine):  # noqa: F811
    sent = await submitted(client, idp, engine)
    path, h = f"{RT}/{sent['id']}/actions", write_headers(client)
    assert_problem(await client.post(f"{path}/approve", json={}, headers=h), 422, "record.version_required")
    assert_problem(await client.post(f"{path}/submit", json={"version": 2, "target": "x"}, headers=h), 422,
                   "field.unknown")
    assert_problem(await client.post(f"{path}/delete", json={"version": 2}, headers=h), 404, "route.not_found")
    assert_problem(await client.post(f"{path}/submit", json={"version": 2}), 403, "auth.csrf")
