"""Stage 2, second step: module `notes` over HTTP on the same app. It proves what the category list's added column
needs: one note per category, read for many categories in one request, its own permissions, no FK to `catalog`."""

from __future__ import annotations

import json
import uuid

import pytest

from .test_auth import ADMIN_SUB, BASE, VIEWER_SUB, client, clock, create_user, idp, sign_in, users  # noqa: F401
from ..services.test_integration import category
from .test_catalog_api import assert_problem, cid, rows, write_headers

pytestmark = pytest.mark.db
RT = "/api/v1/notes.category_note"
EDITOR_SUB, READER_SUB = f"ne-{uuid.uuid4().hex[:8]}", f"nr-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="module", autouse=True)
def note_users(users):  # noqa: F811
    create_user(EDITOR_SUB, "notes.editor")
    create_user(READER_SUB, "notes.viewer")


async def add(c, category: str, text: str | None, correlation: str | None = None):
    return await c.post(RT, json={"categoryId": category, "text": text}, headers=write_headers(c, correlation))


async def test_one_note_per_category_and_its_update(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, EDITOR_SUB)
    known = str(await category(engine))
    r = await add(client, known, "Order before Friday")
    assert r.status_code == 201, r.text
    note = r.json()
    assert (note["categoryId"], note["text"], note["version"]) == (known, "Order before Friday", 1)
    assert note["_allowed"] == {"update": True}
    assert_problem(await add(client, known, "Second"), 409, "notes.category_note.exists",
                   [(["categoryId"], "notes.category_note.exists")])
    path, h = f"{RT}/{note['id']}", write_headers(client)
    assert_problem(await client.patch(path, json={"version": 1, "categoryId": str(uuid.uuid4())}, headers=h), 422,
                   "field.unknown")  # a note never moves to another category
    assert_problem(await client.patch(path, json={"version": 1, "text": "x" * 501}, headers=h), 422,
                   "field.too_long", [(["text"], "field.too_long")])
    r = await client.patch(path, json={"version": 1, "text": ""}, headers=h)
    assert r.status_code == 200 and (r.json()["text"], r.json()["version"]) == ("", 2)
    assert await rows(engine, "SELECT count(*) FROM information_schema.table_constraints WHERE "
                              "table_schema = 'notes' AND constraint_type = 'FOREIGN KEY'") == [(0,)]


async def test_a_note_needs_a_category_that_exists(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, EDITOR_SUB)  # holds no catalog permission: catalog allows the MODULE to ask
    assert (await client.get("/api/v1/catalog.category")).status_code == 403
    missing = str(uuid.uuid4())
    assert_problem(await add(client, missing, "x"), 422, "notes.category_note.category_unknown",
                   [(["categoryId"], "notes.category_note.category_unknown")])
    assert await rows(engine, "SELECT count(*) FROM notes.notes_category_note WHERE category_id = :c", c=missing) \
        == [(0,)]
    assert (await add(client, str(await category(engine, active=False)), "kept")).status_code == 201


async def test_the_notes_of_many_categories_are_one_request(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, EDITOR_SUB)
    ids = [str(uuid.uuid4()) for _ in range(50)]
    ids[3], ids[7] = str(await category(engine)), str(await category(engine))
    for i in (3, 7):
        assert (await add(client, ids[i], f"note {i}")).status_code == 201
    r = await client.get(RT, params={"filter": f"categoryId:in:{json.dumps(ids)}", "size": 50})
    assert r.status_code == 200, r.text
    assert {n["categoryId"]: n["text"] for n in r.json()["items"]} == {ids[3]: "note 3", ids[7]: "note 7"}
    assert_problem(await client.get(RT, params={"filter": 'categoryId:in:["nope"]'}), 422, "query.value_invalid")


async def test_permissions_are_the_modules_own(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, VIEWER_SUB)  # catalog.viewer: reads categories, not notes
    assert (await client.get("/api/v1/catalog.category")).status_code == 200
    assert_problem(await client.get(RT), 403, "permission.denied")


async def test_a_reader_cannot_write(client, idp, engine):  # noqa: F811
    await sign_in(client, idp, READER_SUB)
    assert (await client.get(RT)).status_code == 200
    target, corr = str(uuid.uuid4()), cid()
    assert_problem(await add(client, target, "no", corr), 403, "permission.denied")
    assert await rows(engine, "SELECT count(*) FROM notes.notes_category_note WHERE category_id = :c", c=target) \
        == [(0,)]
    assert await rows(engine, "SELECT result FROM platform.audit_log WHERE correlation_id = :c", c=corr) == \
        [("denied",)]
