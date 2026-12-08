"""PR 3b: the real `catalog.category` API over HTTP (contract §3–§7, §11), on the app the dev stack serves.

Owner's checks (2026-12-08): the service authorizes BEFORE writing, so a viewer's create leaves no row and exactly
one ``denied`` row; for an allowed user the change and its success audit row are one transaction; every refusal
has the one Problem shape whose ``correlationId`` equals the ``X-Correlation-ID`` header.
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from modules.catalog.contracts import MANAGE
from platform_core.http import CSRF_COOKIE, CSRF_HEADER

from ..conftest import db_url
from .test_auth import ADMIN_SUB, BASE, VIEWER_SUB, client, clock, idp, sign_in, users  # noqa: F401 (fixtures)

pytestmark = pytest.mark.db
RT = "/api/v1/catalog.category"


def cid() -> str:
    return f"t-{uuid.uuid4().hex[:16]}"


def code() -> str:
    return f"C{uuid.uuid4().hex[:8].upper()}"


def write_headers(c: httpx.AsyncClient, correlation: str | None = None) -> dict[str, str]:
    h = {"Origin": BASE, CSRF_HEADER: c.cookies.get(CSRF_COOKIE) or ""}
    if correlation:
        h["X-Correlation-ID"] = correlation
    return h


async def rows(engine, sql: str, **params) -> list:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).all()


def assert_problem(r: httpx.Response, status: int, code_: str, errors: list | None = None) -> dict:
    body = r.json()
    assert (r.status_code, body["code"]) == (status, code_), r.text
    assert r.headers["content-type"] == "application/problem+json"
    assert body["type"] == f"urn:problem-type:{code_}" and body["status"] == status and body["detail"] is None
    assert body["correlationId"] == r.headers["x-correlation-id"]
    assert body["instance"] == r.url.path and body["findings"] == []
    if errors is not None:
        assert [(e["loc"], e["code"]) for e in body["errors"]] == errors
    return body


async def create(c: httpx.AsyncClient, code_: str, name: str = "Name", correlation: str | None = None):
    return await c.post(RT, json={"code": code_, "name": name}, headers=write_headers(c, correlation))


async def test_viewer_create_is_refused_before_any_write(client, idp, engine):
    await sign_in(client, idp, VIEWER_SUB)
    viewer = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    c, corr = code(), cid()
    r = await create(client, c, correlation=corr)
    body = assert_problem(r, 403, "permission.denied")
    assert body["correlationId"] == corr
    assert await rows(engine, "SELECT id FROM catalog.catalog_category WHERE code = :c", c=c) == []
    assert await rows(engine, "SELECT action, result, actor_id, ref_type FROM platform.audit_log "
                              "WHERE correlation_id = :c", c=corr) == [(MANAGE, "denied", viewer, "catalog.category")]
    listed = await client.get(RT)  # the viewer reads
    assert listed.status_code == 200


async def test_admin_create_stores_the_row_and_its_audit_row(client, idp, engine):
    await sign_in(client, idp, ADMIN_SUB)
    admin = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    c, corr = code(), cid()
    r = await create(client, c, "First", correlation=corr)
    assert r.status_code == 201, r.text
    body = r.json()
    assert r.headers["location"] == f"{RT}/{body['id']}" and r.headers["cache-control"] == "no-store"
    assert r.headers["x-correlation-id"] == corr
    assert {k: body[k] for k in ("code", "name", "active", "version", "successorId", "createdBy", "createdByName")} \
        == {"code": c, "name": "First", "active": True, "version": 1, "successorId": None, "createdBy": admin,
            "createdByName": f"N {ADMIN_SUB}"}
    assert body["_allowed"] == {"update": True, "deactivate": True, "reactivate": False}
    assert body["_refusals"] == {} and body["_masked"] == [] and body["_refs"] == {} and body["warnings"] == []
    assert body["createdAt"].endswith("Z") and "created_at" not in body
    stored = await rows(engine, "SELECT id::text FROM catalog.catalog_category WHERE code = :c", c=c)
    assert stored == [(body["id"],)]
    audit = await rows(engine, "SELECT action, result, actor_id, ref_type, ref_id, safe_meta->>'version' "
                               "FROM platform.audit_log WHERE correlation_id = :c", c=corr)
    assert audit == [("catalog.category.create", "success", admin, "catalog.category", body["id"], "1")]


async def test_a_failed_write_leaves_neither_the_change_nor_an_audit_row(client, idp, engine):
    await sign_in(client, idp, ADMIN_SUB)
    c = code()
    assert (await create(client, c)).status_code == 201
    corr = cid()
    r = await create(client, c, "Again", correlation=corr)
    assert_problem(r, 409, "catalog.category.code_taken", [(["code"], "catalog.category.code_taken")])
    assert await rows(engine, "SELECT count(*) FROM catalog.catalog_category WHERE code = :c", c=c) == [(1,)]
    assert await rows(engine, "SELECT result FROM platform.audit_log WHERE correlation_id = :c", c=corr) == []


async def test_get_update_deactivate_reactivate_and_their_refusals(client, idp, engine):
    await sign_in(client, idp, ADMIN_SUB)
    created = (await create(client, code(), "Before")).json()
    path = f"{RT}/{created['id']}"
    got = await client.get(path)
    assert got.status_code == 200 and got.json()["name"] == "Before"
    assert_problem(await client.get(f"{RT}/{uuid.uuid4()}"), 404, "record.not_found")
    assert_problem(await client.get(f"{RT}/not-a-key"), 404, "record.not_found")

    h = write_headers(client)
    assert_problem(await client.patch(path, json={"name": "x"}, headers=h), 422, "record.version_required",
                   [(["version"], "record.version_required")])
    assert_problem(await client.patch(path, json={"version": 9, "name": "x"}, headers=h), 409, "record.stale_version")
    assert_problem(await client.patch(path, json={"version": 1, "colour": "red"}, headers=h), 422, "field.unknown",
                   [(["colour"], "field.unknown")])
    assert_problem(await client.patch(path, json={"version": 1, "successor_id": None}, headers=h), 422,
                   "field.unknown", [(["successor_id"], "field.unknown")])
    assert_problem(await client.patch(path, json={"version": 1, "name": None}, headers=h), 422, "field.required",
                   [(["name"], "field.required")])
    assert_problem(await client.patch(path, json={"version": 1, "_masked": ["name"]}, headers=h), 422,
                   "field.mask_token")
    assert_problem(await client.patch(path, json={"version": 1, "code": "bad code!"}, headers=h), 422,
                   "field.invalid", [(["code"], "field.invalid")])
    r = await client.patch(path, json={"version": 1, "name": "After"}, headers=h)
    assert r.status_code == 200 and (r.json()["name"], r.json()["version"]) == ("After", 2)
    assert r.json()["updatedByName"] == f"N {ADMIN_SUB}"

    assert_problem(await client.post(f"{path}/deactivate", json={"version": 2}, headers=h), 422, "field.required",
                   [(["_reason"], "field.required")])
    r = await client.post(f"{path}/deactivate", json={"version": 2, "_reason": "retired"}, headers=h)
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["version"] == 3
    assert r.json()["_allowed"] == {"update": True, "deactivate": False, "reactivate": True}
    assert_problem(await client.post(f"{path}/deactivate", json={"version": 3, "_reason": "again"}, headers=h),
                   409, "record.not_active")
    r = await client.post(f"{path}/reactivate", json={"version": 3, "_reason": "back"}, headers=h)
    assert r.status_code == 200 and r.json()["active"] is True
    audit = await rows(engine, "SELECT action, safe_meta->>'reason' FROM platform.audit_log "
                               "WHERE ref_id = :i AND result = 'success' ORDER BY id", i=created["id"])
    assert audit == [("catalog.category.create", None), ("catalog.category.update", None),
                     ("catalog.category.deactivate", "retired"), ("catalog.category.reactivate", "back")]


async def test_body_transport_rules(client, idp):
    await sign_in(client, idp, ADMIN_SUB)
    h = write_headers(client)
    assert_problem(await client.post(RT, content=b'{"code": "A"}', headers={**h, "Content-Type": "text/plain"}),
                   415, "request.media_type")
    dup = b'{"code": "A1", "code": "A2", "name": "n"}'
    assert_problem(await client.post(RT, content=dup, headers={**h, "Content-Type": "application/json"}), 422,
                   "request.malformed")
    assert_problem(await client.post(RT, content=b"[1]", headers={**h, "Content-Type": "application/json"}), 422,
                   "request.malformed")
    assert_problem(await client.post(RT, json={"code": "A"}, headers=h), 422, "field.required",
                   [(["name"], "field.required")])
    big = json.dumps({"code": "A", "name": "x" * (1 << 20)})
    assert_problem(await client.post(RT, content=big, headers={**h, "Content-Type": "application/json"}), 413,
                   "request.too_large")


async def test_list_query_string(client, idp):
    await sign_in(client, idp, ADMIN_SUB)
    tag = uuid.uuid4().hex[:6].upper()
    for i, name in enumerate(("Gamma", "Alpha", "Beta")):
        assert (await create(client, f"Q{tag}{i}", f"{name} {tag}")).status_code == 201
    r = await client.get(RT, params={"q": tag, "sort": "-name", "size": 2})
    body = r.json()
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert [i["name"].split()[0] for i in body["items"]] == ["Gamma", "Beta"]
    assert (body["totalCount"], body["totalCapped"], body["nextAfter"], body["groups"], body["totals"]) == \
        (3, False, None, None, {})
    r = await client.get(RT, params=[("q", tag), ("filter", f'code:in:["Q{tag}0","Q{tag}2"]')])
    assert sorted(i["code"] for i in r.json()["items"]) == [f"Q{tag}0", f"Q{tag}2"]
    assert_problem(await client.get(RT, params={"colour": "red"}), 422, "request.invalid",
                   [(["$query", "colour"], "request.invalid")])
    assert_problem(await client.get(RT, params={"filter": 'name:=:"x"'}), 422, "query.field_not_queryable",
                   [(["$query", "filter", 0], "query.field_not_queryable")])
    assert_problem(await client.get(RT, params={"filter": "active:in:[true]"}), 422, "query.op_not_allowed")
    assert_problem(await client.get(RT, params={"page": 300, "size": 50}), 422, "query.limit")
    assert_problem(await client.get(RT, params={"groupBy": "active"}), 422, "query.unsupported")


async def test_unknown_route_and_method_use_the_problem_shape(client, idp):
    assert_problem(await client.get("/api/v1/nothing.here"), 404, "route.not_found")
    await sign_in(client, idp, ADMIN_SUB)
    r = await client.put(f"{RT}/{uuid.uuid4()}", json={}, headers=write_headers(client))
    assert_problem(r, 405, "route.method_not_allowed")


async def test_the_published_body_schemas_are_what_the_server_accepts(client, idp):
    """The OpenAPI request schemas carry the column limits and the reserved members; the server enforces exactly
    those (contract §7, §12.4): a body using every published member is accepted, each limit is refused by name."""
    from apps import modules
    from platform_core.wiring import AppSettings, create_app
    doc = create_app(AppSettings(database_url=db_url(), base_url=BASE), modules()).openapi()
    schemas = doc["components"]["schemas"]
    create_s, update_s = schemas["CreateCategoryIn"], schemas["UpdateCategoryIn"]
    assert create_s["properties"]["name"]["maxLength"] == 200 and update_s["required"] == ["version"]

    await sign_in(client, idp, ADMIN_SUB)
    h = write_headers(client)
    full_create = {"code": code(), "name": "n" * 200, "_acks": [], "_reason": "imported"}
    assert set(full_create) == set(create_s["properties"])
    r = await client.post(RT, json=full_create, headers=h)
    assert r.status_code == 201, r.text
    path = f"{RT}/{r.json()['id']}"
    full_update = {"version": 1, "code": code(), "name": "m", "_acks": [], "_reason": "renamed"}
    assert set(full_update) == set(update_s["properties"])
    assert (await client.patch(path, json=full_update, headers=h)).status_code == 200
    assert_problem(await client.post(RT, json={"code": code(), "name": "n" * 201}, headers=h), 422,
                   "field.too_long", [(["name"], "field.too_long")])
    assert_problem(await client.post(RT, json={"code": "C" * 65, "name": "n"}, headers=h), 422,
                   "field.too_long", [(["code"], "field.too_long")])
    assert_problem(await client.post(RT, json={"code": "ok\n", "name": "n"}, headers=h), 422,
                   "field.invalid", [(["code"], "field.invalid")])
    assert_problem(await client.post(RT, json={"code": code(), "name": "n", "_reason": ""}, headers=h), 422,
                   "field.required", [(["_reason"], "field.required")])
