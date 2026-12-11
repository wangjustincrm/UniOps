"""Change history over HTTP (contract §11 ``history``; DSC §1.19): one row per record per unit of work, written with
the change, read like the record, newest first; a document's history includes its lines."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from ..services.test_integration import category
from .test_auth import BASE, client, clock, create_user, idp, sign_in, users  # noqa: F401
from .test_catalog_api import assert_problem, rows, write_headers

pytestmark = pytest.mark.db
RT = "/api/v1/requests.request"
ANA, BEN, BOSS = (f"{n}-{uuid.uuid4().hex[:8]}" for n in ("ana", "ben", "boss"))


@pytest.fixture(scope="module", autouse=True)
def history_users(users):  # noqa: F811
    create_user(ANA, "requests.requester")
    create_user(BEN, "requests.requester")
    create_user(BOSS, "requests.approver")


def line(key: str, description: str = "Pallet", quantity: str = "2") -> dict:
    return {"_key": key, "description": description, "quantity": quantity, "unit": "EA"}


async def history(c, request_id: str, **params) -> dict:
    r = await c.get(f"{RT}/{request_id}/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def by_field(change_set: dict) -> dict:
    return {c["field"]: (c["old"], c["new"]) for c in change_set["changes"]}


async def test_the_life_of_a_request_reads_as_its_history(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await client.post(RT, json={"title": "Pallets", "categoryId": str(await category(engine)),
                                        "lines": {"add": [line("a"), line("b", "Strap", "10")]}},
                              headers=write_headers(client))).json()
    path, h = f"{RT}/{made['id']}", write_headers(client)
    a, b = made["lines"]
    r = await client.patch(path, json={"version": 1, "title": "Oak pallets", "details": "Trial",
                                       "lines": {"update": [{"id": a["id"], "quantity": "3"}], "remove": [b["id"]]}},
                           headers=h)
    assert r.status_code == 200, r.text
    await client.post(f"{path}/actions/submit", json={"version": 2}, headers=h)
    await sign_in(client, idp, BOSS)
    await client.post(f"{path}/actions/return_for_edit", json={"version": 3, "_reason": "Which oak?"},
                      headers=write_headers(client))

    items = (await history(client, made["id"]))["items"]
    # newest first: return, submit, the edit (request + two lines), the create (request + two lines)
    head = [(i["op"], i["action"], i["part"]["lineNo"] if i["part"] else None) for i in items]
    assert head[:2] == [("update", "requests.request.return_for_edit", None), ("update", "requests.request.submit", None)]
    returned = items[0]
    assert returned["reason"] == "Which oak?" and returned["actorName"] == f"N {BOSS}"
    assert by_field(returned)["status"] == ("submitted", "draft") and by_field(returned)["returnNote"] == (None, "Which oak?")
    assert not {"version", "updatedAt", "returnedBy", "returnedByKind"} & set(by_field(returned))  # the row names the actor
    edit = [i for i in items if i["action"] == "requests.request.update"]
    assert sorted((i["op"], i["part"]["lineNo"] if i["part"] else 0) for i in edit) == [
        ("delete", 2), ("update", 0), ("update", 1)]
    request_change = next(i for i in edit if i["part"] is None)
    assert by_field(request_change) == {"details": (None, "Trial"), "title": ("Pallets", "Oak pallets")}
    line_change = next(i for i in edit if i["op"] == "update" and i["part"])
    assert by_field(line_change) == {"quantity": ("2", "3")} and line_change["part"]["id"] == a["id"]
    removed = next(i for i in edit if i["op"] == "delete")
    assert by_field(removed) == {"description": ("Strap", None), "quantity": ("10", None), "unit": ("EA", None)}
    created = [i for i in items if i["op"] == "create"]
    assert {i["part"]["lineNo"] if i["part"] else None for i in created} == {None, 1, 2}
    root = next(i for i in created if i["part"] is None)
    assert by_field(root)["title"] == (None, "Pallets") and by_field(root)["status"] == (None, "draft")
    assert all(i["actorName"] == f"N {ANA}" for i in items[2:])


async def test_one_row_per_record_per_unit_and_nothing_for_a_refused_write(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await client.post(RT, json={"title": "Once", "categoryId": str(await category(engine)),
                                        "lines": {"add": [line("a")]}}, headers=write_headers(client))).json()
    path = f"{RT}/{made['id']}"
    before = len((await history(client, made["id"]))["items"])
    assert_problem(await client.patch(path, json={"version": 9, "title": "late"}, headers=write_headers(client)),
                   409, "record.stale_version")
    assert_problem(await client.patch(path, json={"version": 1, "title": "x" * 201}, headers=write_headers(client)),
                   422, "field.too_long")
    # a field set to what it already was is not a change
    same = await client.patch(path, json={"version": 1, "title": "Once"}, headers=write_headers(client))
    assert same.status_code == 200
    assert len((await history(client, made["id"]))["items"]) == before
    assert (await rows(engine, "SELECT count(*) FROM platform.change_set WHERE root_id = :i AND record_type = "
                               "'requests.request'", i=made["id"]))[0][0] == 1


async def test_history_is_read_like_the_record(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await client.post(RT, json={"title": "Mine", "categoryId": str(await category(engine))},
                              headers=write_headers(client))).json()
    await sign_in(client, idp, BEN)  # a requester reads every request (read key), so BEN reads its history too
    assert len((await history(client, made["id"]))["items"]) == 1
    assert_problem(await client.get(f"{RT}/{uuid.uuid4()}/history"), 404, "record.not_found")
    lone = f"lone-{uuid.uuid4().hex[:8]}"
    create_user(lone, "catalog.viewer")  # no requests key
    await sign_in(client, idp, lone)
    assert_problem(await client.get(f"{RT}/{made['id']}/history"), 403, "permission.denied")


async def test_history_pages_newest_first(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await client.post(RT, json={"title": "T0", "categoryId": str(await category(engine))},
                              headers=write_headers(client))).json()
    for v in range(1, 5):
        assert (await client.patch(f"{RT}/{made['id']}", json={"version": v, "title": f"T{v}"},
                                   headers=write_headers(client))).status_code == 200
    first = await history(client, made["id"], size=2)
    assert [by_field(i)["title"][1] for i in first["items"]] == ["T4", "T3"] and first["nextAfter"]
    second = await history(client, made["id"], size=2, after=first["nextAfter"])
    third = await history(client, made["id"], size=2, after=second["nextAfter"])
    assert [by_field(i)["title"][1] for i in second["items"] + third["items"]] == ["T2", "T1", "T0"]
    assert third["nextAfter"] is None
    for bad in ({"size": 0}, {"size": 101}, {"after": "x"}, {"sort": "id"}):
        r = await client.get(f"{RT}/{made['id']}/history", params=bad)
        assert r.status_code == 422, (bad, r.text)


async def test_the_history_table_refuses_change(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    made = (await client.post(RT, json={"title": "Kept", "categoryId": str(await category(engine))},
                              headers=write_headers(client))).json()
    for sql in ("UPDATE platform.change_set SET op = 'delete' WHERE root_id = :i",
                "DELETE FROM platform.change_set WHERE root_id = :i"):
        with pytest.raises(DBAPIError):
            async with engine.begin() as conn:
                await conn.execute(text(sql), {"i": made["id"]})
    assert len((await history(client, made["id"]))["items"]) == 1
