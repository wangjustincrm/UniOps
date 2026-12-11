"""Lines of a document, on module `requests`: written with the root, in one transaction, under its version and its
rules; errors name the line they are about."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..services.test_integration import category
from .test_auth import client, clock, idp, sign_in, users  # noqa: F401
from .test_catalog_api import assert_problem, cid, rows, write_headers
from .test_requests_api import ANA, BEN, BOSS, LINE, RT, act, new, request_users  # noqa: F401

pytestmark = pytest.mark.db


def line(key: str, description: str = "Item", quantity: str = "1", unit: str = "EA") -> dict:
    return {"_key": key, "description": description, "quantity": quantity, "unit": unit}


async def draft(c, idp, engine, *lines: dict) -> dict:  # noqa: F811
    await sign_in(c, idp, ANA)
    r = await new(c, await category(engine), lines={"add": list(lines)})
    assert r.status_code == 201, r.text
    return r.json()


async def patch(c, request: dict, lines: object, correlation: str | None = None, **more):
    return await c.patch(f"{RT}/{request['id']}", json={"version": request["version"], "lines": lines, **more},
                         headers=write_headers(c, correlation))


def shown(request: dict) -> list[tuple]:
    return [(i["lineNo"], i["description"], i["quantity"], i["unit"]) for i in request["lines"]]


async def stored(engine, request: dict) -> list[tuple]:
    return await rows(engine, "SELECT l.line_no, l.description, l.quantity::text, r.version FROM "
                              "requests.requests_request_line l JOIN requests.requests_request r ON r.id = l.request_id "
                              "WHERE r.id = :i ORDER BY l.line_no", i=request["id"])


async def test_a_request_and_its_lines_are_created_together(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("n1", "Pallet", "2.50"), line("n2", "Film", "0.125", "KG"))
    assert shown(made) == [(1, "Pallet", "2.5", "EA"), (2, "Film", "0.125", "KG")] and made["version"] == 1
    assert {i["requestId"] for i in made["lines"]} == {made["id"]}
    assert shown((await client.get(f"{RT}/{made['id']}")).json()) == shown(made)
    assert await stored(engine, made) == [(1, "Pallet", "2.5", 1), (2, "Film", "0.125", 1)]
    listed = {i["id"]: i for i in (await client.get(RT, params={"size": 200})).json()["items"]}
    assert listed[made["id"]]["lines"] is None  # not read in a list, which is not "no lines"


async def test_a_refused_line_leaves_no_request(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, ANA)
    chosen, title = await category(engine), f"T{uuid.uuid4().hex[:8]}"
    bad = {"add": [line("n1"), line("n2", "x" * 201, "0", "EA"), {"_key": "n3", "quantity": 2, "unit": None}]}
    r = await new(client, chosen, title, lines=bad)
    assert_problem(r, 422, "request.invalid", [(["lines", "n3", "description"], "field.required"),
                                               (["lines", "n3", "quantity"], "field.invalid"),
                                               (["lines", "n3", "unit"], "field.invalid")])
    r = await new(client, chosen, title, lines={"add": bad["add"][:2]})
    assert_problem(r, 422, "request.invalid", [(["lines", "n2", "description"], "field.too_long"),
                                               (["lines", "n2", "quantity"], "field.out_of_range")])
    assert await rows(engine, "SELECT count(*) FROM requests.requests_request WHERE title = :t", t=title) == [(0,)]
    assert (await new(client, chosen, title, lines={"add": bad["add"][:1]})).status_code == 201  # positive control


@pytest.mark.parametrize(("lines", "problem"), [
    ({"add": [], "remove": []}, ("lines.create_add_only", [(["lines", "remove"], "lines.create_add_only")])),
    ({"add": [LINE, LINE]}, ("field.invalid", [(["lines", "n1"], "field.invalid")])),
    ({"add": [{**LINE, "_key": "not a key"}]}, ("field.invalid", [(["lines", "add", 0, "_key"], "field.invalid")])),
    ({"add": [{**LINE, "lineNo": 7}]}, ("field.unknown", [(["lines", "n1", "lineNo"], "field.unknown")])),
    ({"add": [{**LINE, "quantity": "1.2345"}]}, ("field.invalid", [(["lines", "n1", "quantity"], "field.invalid")])),
    ({"add": [{**LINE, "quantity": "1e3"}]}, ("field.invalid", [(["lines", "n1", "quantity"], "field.invalid")])),
    ({"add": [{**LINE, "quantity": "10000000000"}]},
     ("field.out_of_range", [(["lines", "n1", "quantity"], "field.out_of_range")])),
    ({"add": [line(f"n{i}") for i in range(501)]}, ("lines.too_many", [(["lines"], "lines.too_many")])),
    (None, ("field.required", [(["lines"], "field.required")])),
])
async def test_what_a_new_request_refuses_in_its_lines(client, idp, engine, lines, problem):  # noqa: F811
    await sign_in(client, idp, ANA)
    assert_problem(await new(client, await category(engine), lines=lines), 422, *problem)


async def test_one_patch_changes_the_lines_and_the_version_once(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("a", "One"), line("b", "Two"), line("c", "Three"))
    one, two, three = (i["id"] for i in made["lines"])
    corr = cid()
    r = await patch(client, made, {"add": [line("n1", "Four")], "update": [{"id": one, "quantity": "5"}],
                                   "remove": [three]}, corr, title="Changed")
    assert r.status_code == 200, r.text
    now = r.json()
    # line 3 is gone and its number is not given to the new line in the same change
    assert shown(now) == [(1, "One", "5", "EA"), (2, "Two", "1", "EA"), (4, "Four", "1", "EA")]
    assert (now["version"], now["title"], now["lines"][1]["id"]) == (2, "Changed", two)
    assert await stored(engine, made) == [(1, "One", "5", 2), (2, "Two", "1", 2), (4, "Four", "1", 2)]
    assert await rows(engine, "SELECT safe_meta->>'fields' FROM platform.audit_log WHERE correlation_id = :c",
                      c=corr) == [("lines,title",)]


async def test_a_changed_line_is_a_change_of_the_request(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("a"))
    only = made["lines"][0]["id"]
    assert made["updatedAt"] is None
    same = (await patch(client, made, {"update": [{"id": only, "quantity": "1.0"}]})).json()
    assert (same["version"], same["updatedAt"]) == (1, None)  # 1.0 is 1: nothing changed
    for lines in ({"update": [{"id": only, "quantity": "3"}]}, {"add": [line("n")]}, {"remove": [only]}):
        before = made["version"]
        made = (await patch(client, made, lines)).json()
        assert made["version"] == before + 1 and made["updatedByName"] == f"N {ANA}", lines


async def test_a_line_of_another_request_is_out_of_reach(client, idp, engine):  # noqa: F811
    other = await draft(client, idp, engine, line("a", "Theirs"))
    made = await draft(client, idp, engine, line("a", "Mine"))
    foreign, unknown = other["lines"][0]["id"], str(uuid.uuid4())
    for id in (foreign, unknown):  # the same answer for both
        for lines in ({"update": [{"id": id, "quantity": "9"}]}, {"remove": [id]}):
            assert_problem(await patch(client, made, lines), 422, "field.ref_invalid",
                           [(["lines", id], "field.ref_invalid")])
    assert_problem(await patch(client, made, {"remove": ["nonsense"]}), 422, "field.ref_invalid",
                   [(["lines", "nonsense"], "field.ref_invalid")])
    mine = made["lines"][0]["id"]
    assert_problem(await patch(client, made, {"update": [{"id": mine}], "remove": [mine]}), 422, "field.invalid",
                   [(["lines", mine], "field.invalid")])
    assert_problem(await patch(client, made, {"update": [{"id": mine, "unit": None}]}), 422, "field.required",
                   [(["lines", mine, "unit"], "field.required")])
    assert await stored(engine, other) == [(1, "Theirs", "1", 1)]
    assert await stored(engine, made) == [(1, "Mine", "1", 1)]


async def test_lines_follow_the_rules_of_their_request(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("a"))
    only = made["lines"][0]["id"]
    changes = ({"update": [{"id": only, "quantity": "9"}]}, {"add": [line("n")]}, {"remove": [only]})
    await sign_in(client, idp, BEN)
    for lines in changes:
        assert_problem(await patch(client, made, lines), 403, "requests.request.not_requester")
    await sign_in(client, idp, ANA)
    sent = (await act(client, made, "submit")).json()["record"]
    assert shown(sent) == [(1, "Item", "1", "EA")]  # an action answers with the whole record
    for lines in changes:
        assert_problem(await patch(client, sent, lines), 409, "record.locked")
    assert await stored(engine, made) == [(1, "Item", "1", 2)]
    await sign_in(client, idp, BOSS)
    assert shown((await act(client, sent, "approve")).json()["record"]) == [(1, "Item", "1", "EA")]


async def test_a_request_without_lines_is_not_submitted(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine)
    assert made["lines"] == []
    assert_problem(await act(client, made, "submit"), 422, "requests.request.no_lines",
                   [(["lines"], "requests.request.no_lines")])
    filled = (await patch(client, made, {"add": [line("a")]})).json()
    assert (await act(client, filled, "submit")).status_code == 200
    emptied = await draft(client, idp, engine, line("a"))
    emptied = (await patch(client, emptied, {"remove": [emptied["lines"][0]["id"]]})).json()
    assert_problem(await act(client, emptied, "submit"), 422, "requests.request.no_lines")


async def test_two_changes_of_lines_at_once_have_one_effect(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("a"))
    answers = await asyncio.gather(*(patch(client, made, {"add": [line("n", f"By {i}")]}) for i in range(3)))
    assert sorted(r.status_code for r in answers) == [200, 409, 409]
    assert {r.json()["code"] for r in answers if r.status_code == 409} == {"record.stale_version"}
    assert len(await stored(engine, made)) == 2
    # a line edit and a submit: whichever is second is refused, so nobody approves lines that changed after submitting
    made = (await client.get(f"{RT}/{made['id']}")).json()
    edit, submit = await asyncio.gather(patch(client, made, {"add": [line("n", "Late")]}), act(client, made, "submit"))
    assert sorted((edit.status_code, submit.status_code)) == [200, 409]


async def test_the_table_holds_the_limits_too(client, idp, engine):  # noqa: F811
    made = await draft(client, idp, engine, line("a"))
    for value, check in (("0", "positive"), ("1.0001", "scale"), ("10000000000", "range"), ("1.50", "canonical"),
                         ("'NaN'", "range")):
        with pytest.raises(IntegrityError, match=f"ck_requests_request_line_quantity_{check}"):
            async with engine.begin() as conn:
                await conn.execute(text(f"UPDATE requests.requests_request_line SET quantity = {value} "
                                        "WHERE request_id = :i"), {"i": made["id"]})
