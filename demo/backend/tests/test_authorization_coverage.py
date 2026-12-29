"""Every route is covered (review #2, as Sales' tests/platform/test_authorization_coverage.py): the whole app — the
demo and every base module it mounts — called route by route.

- A signed-in person holding no key gets 403 naming a defined permission key from every /api/v1 route, unless the
  route is on SIGNED_IN below (what any signed-in person may do, with why).
- Nobody signed in gets 401 from every route, unless it is on PUBLIC below (the sign-in and the provider's own
  endpoints, with why), in the sign-in build (DEMO_SIGN_IN=oidc: the one with those endpoints).

A new route that answers without a key, or without a sign-in, fails here until it checks one or is put on a list.
Each call is valid enough to pass the request's own validation (a 422 would say nothing of the permission): query,
path and body are made from the route's OpenAPI schema; a record action route is called once per action."""
from __future__ import annotations

import inspect
import os
import re
from typing import Any

import pytest_asyncio
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.seed import ensure_user

from demo_app.main import build
from demo_app.seed import seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)
P = "/api/v1"
NOBODY = {"X-Demo-User": "nora", "X-Demo-Client-IP": "10.10.1.5"}  # signed in (dev header), holding nothing

# What any signed-in person may do: their own things, or nothing that needs a key.
SIGNED_IN = {
    f"GET {P}/me": "who I am and what I hold",
    f"GET {P}/identity/impersonation/mine": "my own Login-as sessions",
    f"POST {P}/identity/impersonation/end": "end my own Login-as",
    f"GET {P}/identity/me/sign-in-code": "whether I am asked for a sign-in code",
    f"PUT {P}/identity/me/sign-in-code": "ask me for a sign-in code (on only; refused without an address and in Login-as)",
    f"GET {P}/my-tasks": "my own tasks",
    f"GET {P}/my-tasks/count": "my own tasks",
    f"POST {P}/my-tasks/{{id}}/done": "my own task (another's: 404)",
    f"PUT {P}/views/{{id}}": "my own saved view (another's: 404; listing and saving one need the list's read key)",
    f"DELETE {P}/views/{{id}}": "my own saved view",
    f"POST {P}/views/{{id}}/default": "my own saved view",
    f"GET {P}/samples/document.pdf": "the gallery's sample document, from made-up data (demo_app/samples.py)",
    f"GET {P}/dev/people": "dev header build only: whom the page may pick (not mounted with the sign-in)",
}

# What answers nobody signed in: the way in, and the provider's own endpoints (each checks its own request).
PUBLIC = {
    "GET /auth/login": "starts the sign-in",
    "GET /auth/callback": "the provider's answer (state and code checked)",
    "GET /auth/failed": "the sign-in failed page",
    "GET /auth/password": "to the provider's change-password page",
    "POST /auth/logout": "ends this browser's session, if any",
    "POST /auth/backchannel-logout": "the provider's signed logout token",
    "GET /idp/.well-known/openid-configuration": "OIDC discovery",
    "GET /idp/jwks": "the provider's public keys",
    "GET /idp/authorize": "OIDC authorize (its client and request checked)",
    "POST /idp/authorize": "OIDC authorize",
    "GET /idp/login": "the provider's sign-in page",
    "POST /idp/login": "the password (its CSRF token checked)",
    "POST /idp/code": "the second step's code",
    "POST /idp/code/resend": "the second step's code again",
    "POST /idp/token": "the client's code for tokens (client secret checked)",
    "POST /idp/password": "a password set from a link",
    "GET /idp/password/change": "the change-password page (its own session checked)",
    "POST /idp/password/change": "change password",
    "GET /idp/password/set": "set a password from a one-time link",
    "POST /idp/password/set": "set a password from a one-time link",
    "GET /idp/forgot": "forgot password",
    "POST /idp/forgot": "forgot password",
    "GET /idp/end_session": "OIDC logout",
    "POST /idp/end_session": "OIDC logout",
    "POST /idp/end_session/confirm": "OIDC logout, confirmed",
}

# Values the schema alone does not make valid (a pattern, a list's name).
NAMED = {"login": "nobody1", "key": "nobody_key", "email": "x@example.com", "resource": "contacts"}
UUID = "00000000-0000-4000-8000-000000000000"


# ── a valid request from the OpenAPI schema ────────────────────────────────────
def _sample(schema: dict, spec: dict, name: str | None = None) -> Any:
    if name in NAMED:
        return NAMED[name]
    if "$ref" in schema:
        return _sample(spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]], spec)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for k in ("anyOf", "oneOf"):
        if k in schema:
            opts = [o for o in schema[k] if o.get("type") != "null"]
            return _sample(opts[0], spec) if opts else None
    if "allOf" in schema:
        out: dict = {}
        for o in schema["allOf"]:
            v = _sample(o, spec)
            out.update(v if isinstance(v, dict) else {})
        return out
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        need = schema.get("required", [])
        return {k: _sample(v, spec, k) for k, v in schema.get("properties", {}).items() if k in need}
    if t == "array":
        return [_sample(schema.get("items", {}), spec) for _ in range(schema.get("minItems", 0))]
    if t in ("integer", "number"):
        return max(schema.get("minimum", 1), 1)
    if t == "boolean":
        return False
    if t == "string":
        return {"uuid": UUID, "date-time": "2026-01-01T00:00:00Z", "date": "2026-01-01",
                "email": "x@example.com"}.get(schema.get("format", ""), "x" * max(schema.get("minLength", 1), 1))
    return "x"


def _op(spec: dict, path: str, method: str) -> dict:
    return spec["paths"].get(path, {}).get(method.lower(), {})


def _url(spec: dict, path: str, method: str, values: dict[str, str]) -> str:
    kinds = {p["name"]: p.get("schema", {}) for p in _op(spec, path, method).get("parameters", []) if p["in"] == "path"}

    def one(m: re.Match) -> str:
        if m.group(1) in values:
            return values[m.group(1)]
        s = kinds.get(m.group(1), {})
        return UUID if s.get("format") == "uuid" else "999999" if s.get("type") == "integer" else "nope"
    return re.sub(r"\{([^}]+)\}", one, path)


def _request(spec: dict, path: str, method: str) -> dict[str, Any]:
    op, kw = _op(spec, path, method), {}
    if q := {p["name"]: _sample(p.get("schema", {}), spec, p["name"]) for p in op.get("parameters", [])
             if p["in"] == "query" and p.get("required")}:
        kw["params"] = q
    content = (op.get("requestBody") or {}).get("content", {})
    if "application/json" in content:
        kw["json"] = _sample(content["application/json"].get("schema", {}), spec)
    elif "multipart/form-data" in content:
        kw["files"] = {"file": ("x.csv", b"a\n", "text/csv")}
    elif method in ("POST", "PUT", "PATCH"):
        kw["json"] = {}
    return kw


def _calls(api: FastAPI):
    """(name, method, url, request) for every route; a record action route once per action of its registry."""
    spec = api.openapi()
    for r in api.routes:
        assert isinstance(r, APIRoute), f"{r!r}: not an API route, so not checked here"
        for m in sorted(r.methods - {"HEAD"}):
            name, kw = f"{m} {r.path}", _request(spec, r.path, m)
            if "{action_id}" in r.path:
                registry = inspect.getclosurevars(r.endpoint).nonlocals["registry"]
                assert registry.actions, name
                for a in registry.actions:
                    yield f"{name} [{a}]", m, _url(spec, r.path, m, {"action_id": a}), kw
            else:
                yield name, m, _url(spec, r.path, m, {}), kw


def _error(r) -> dict:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body["error"] if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}


async def no_key_needed(api: FastAPI, permissions: Any) -> dict[str, str]:
    """The /api/v1 routes that do not refuse a signed-in person holding nothing with 403 naming a defined key."""
    out = {}
    async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url="http://t") as http:
        for name, method, url, kw in _calls(api):
            if not url.startswith(P):
                continue
            r = await http.request(method, url, headers=NOBODY, **kw)
            key = (_error(r).get("details") or {}).get("permission")
            if not (r.status_code == 403 and key in permissions):
                out[name.split(" [")[0]] = f"{r.status_code} {_error(r).get('code', '')} {key or ''}".strip()
    return out


async def no_sign_in_needed(api: FastAPI) -> dict[str, int]:
    """The routes that do not refuse nobody signed in with 401."""
    out = {}
    async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False, client=("10.10.1.5", 50000)),
                           base_url="https://demo.test") as http:
        for name, method, url, kw in _calls(api):
            r = await http.request(method, url, **kw)
            if r.status_code != 401:
                out[name] = r.status_code
    return out


# ── the two builds ─────────────────────────────────────────────────────────────
@pytest_asyncio.fixture
async def header_build():
    """The dev header build, Nora signed in with no role and no unit."""
    assert await seed(URL) == 120
    app = build(URL)
    async with app.uow_factory(SYSTEM_ACTOR, reason="test: a person holding nothing") as uow:
        await ensure_user(uow.session, "nora", "Nora Nothing", email="nora@example.com")
        await uow.commit()
    api = app.create()
    try:
        async with api.router.lifespan_context(api):
            yield app, api
    finally:
        await app.engine.dispose()


@pytest_asyncio.fixture
async def sign_in_build():
    """The sign-in build (its own provider at /idp): the one with the sign-in's endpoints."""
    from joserfc.jwk import RSAKey
    from uniops_base.identity.provider import SigningKey
    base = "https://demo.test"
    assert await seed(URL, f"{base}/idp", {"ray": "ray-pass-1"}) == 120
    env = {k: v for k, v in os.environ.items() if k != "DEMO_DEV_IDENTITY"}
    env.update(DEMO_SIGN_IN="oidc", DEMO_OIDC_CLIENT_SECRET="a-demo-client-secret-for-tests", DEMO_BASE_URL=base)
    app = build(URL, env, idp_key=SigningKey.from_pem(RSAKey.generate_key(2048).as_pem(private=True)))
    try:
        yield app, app.create()
    finally:
        await app.engine.dispose()


def _planted(api: FastAPI, app: Any) -> None:
    """A route that forgot its check: signed in, any key — and one that forgot the sign-in too."""
    async def signed_in(_who: Any = Depends(app.actor_here)) -> dict:  # noqa: B008
        return {}

    async def anyone() -> dict:
        return {}
    api.router.add_api_route(f"{P}/planted", signed_in, methods=["GET"])
    api.router.add_api_route(f"{P}/planted-open", anyone, methods=["GET"])
    api.openapi_schema = None  # made again, with the planted routes


# ── the tests ──────────────────────────────────────────────────────────────────
async def test_every_route_needs_a_key_unless_any_signed_in_person_may(header_build):
    app, api = header_build
    open_ = await no_key_needed(api, app.permissions)
    assert open_.keys() == SIGNED_IN.keys(), {k: open_.get(k, "403 (listed, but it checks a key)")
                                              for k in open_.keys() ^ SIGNED_IN.keys()}
    assert not any(v.startswith("403") for v in open_.values()), open_  # a 403 naming no defined key is no check
    assert not any(v.startswith(("401", "422", "5")) for v in open_.values()), open_


async def test_the_contacts_delete_action_is_called_and_refused_naming_its_own_key(header_build):
    """Security review #7: the record action "delete" is one of the calls above, and Nora (no key) is refused naming
    contacts.delete — its own key, not the write key it is a child of."""
    _, api = header_build
    calls = {name: (m, url, kw) for name, m, url, kw in _calls(api)}
    m, url, kw = calls[f"POST {P}/contacts/actions/{{action_id}} [delete]"]
    async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url="http://t") as http:
        r = await http.request(m, url, headers=NOBODY, **kw)
    assert r.status_code == 403 and (_error(r).get("details") or {}).get("permission") == "contacts.delete", r.text


async def test_every_route_needs_a_sign_in_unless_it_is_the_way_in(sign_in_build):
    app, api = sign_in_build
    open_ = await no_sign_in_needed(api)
    assert open_.keys() == PUBLIC.keys(), {k: open_.get(k, "401 (listed, but it needs a sign-in)")
                                           for k in open_.keys() ^ PUBLIC.keys()}
    assert not any(code >= 500 for code in open_.values()), open_


async def test_a_new_route_without_its_check_is_caught(header_build):
    app, api = header_build
    assert f"GET {P}/planted" not in await no_key_needed(api, app.permissions)  # admit: not there yet
    _planted(api, app)
    open_ = await no_key_needed(api, app.permissions)
    assert {k: v for k, v in open_.items() if k not in SIGNED_IN} == {f"GET {P}/planted": "200",
                                                                       f"GET {P}/planted-open": "200"}
    open_ = await no_sign_in_needed(api)                                      # the header build: no /auth, no /idp
    assert {k: v for k, v in open_.items() if k not in SIGNED_IN} == {f"GET {P}/planted-open": 200}
