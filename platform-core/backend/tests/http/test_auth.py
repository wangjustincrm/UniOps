"""PR 3a over HTTP: sign-in, cookies, CSRF, expiry, logout and the refused write, on the dev app itself.

The app is ``devstack.app.create_dev_app`` (the one the browser test drives), with the test database, a fixed
clock and the fake provider injected. Cookies travel through httpx's cookie jar over ``https://testserver``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from devstack.app import DevSettings, create_dev_app
from modules.catalog.contracts import MANAGE
from platform_core.http import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, safe_return_to
from platform_core.identity import OidcSettings, SessionConfig, digest
from platform_core.kernel import FixedClock

from ..conftest import db_url, run_manage
from ..identity.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp

pytestmark = pytest.mark.db
BASE = "https://testserver"
IDLE, ABSOLUTE = timedelta(minutes=30), timedelta(hours=12)
ADMIN_SUB, VIEWER_SUB = f"adm-{uuid.uuid4().hex[:8]}", f"vw-{uuid.uuid4().hex[:8]}"


def create_user(subject: str, role: str) -> None:
    proc = run_manage("create-admin", "--issuer", ISSUER, "--subject", subject, "--display-name", f"N {subject}",
                      "--role", role)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.fixture(scope="module", autouse=True)
def users():
    proc = run_manage("seed")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    create_user(ADMIN_SUB, "catalog.admin")
    create_user(VIEWER_SUB, "catalog.viewer")


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(datetime.now(UTC).replace(microsecond=0), "America/Toronto")


@pytest.fixture
def idp(clock) -> FakeIdp:
    return FakeIdp(clock, redirect_uri=f"{BASE}/auth/callback")


@pytest.fixture
async def client(engine, clock, idp):
    settings = DevSettings(database_url=db_url(), base_url=BASE, sessions=SessionConfig(IDLE, ABSOLUTE),
                           oidc=OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                             redirect_uri=f"{BASE}/auth/callback"))
    app = create_dev_app(settings, engine=engine, clock=clock, idp_transport=idp.transport())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        yield c


async def sign_in(c: httpx.AsyncClient, idp: FakeIdp, subject: str, return_to: str = "/after") -> httpx.Response:
    r = await c.get("/auth/login", params={"return_to": return_to})
    assert r.status_code == 302, r.text
    code, state = idp.authorize(r.headers["location"], subject)
    return await c.get("/auth/callback", params={"code": code, "state": state})


def unsafe_headers(c: httpx.AsyncClient, **extra: str) -> dict[str, str]:
    return {"Origin": BASE, CSRF_HEADER: c.cookies.get(CSRF_COOKIE) or "", **extra}


async def scalar(engine, sql: str, **params):
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar()


def cookie_attrs(res: httpx.Response, name: str) -> set[str]:
    for header in res.headers.get_list("set-cookie"):
        if header.startswith(name + "="):
            return {part.strip().lower() for part in header.split(";")[1:]}
    raise AssertionError(f"no Set-Cookie for {name}")


async def test_sign_in_sets_host_cookies_and_opens_a_new_session(client, idp, engine):
    r = await client.get("/auth/login", params={"return_to": "/catalog?x=1"})
    assert r.status_code == 302 and r.headers["location"].startswith(ISSUER + "/auth?")
    assert {"secure", "httponly", "path=/", "samesite=lax", "max-age=600"} <= cookie_attrs(r, "__Host-login")
    code, state = idp.authorize(r.headers["location"], ADMIN_SUB)
    r = await client.get("/auth/callback", params={"code": code, "state": state})
    assert (r.status_code, r.headers["location"]) == (302, "/catalog?x=1")
    session_attrs, csrf_attrs = cookie_attrs(r, SESSION_COOKIE), cookie_attrs(r, CSRF_COOKIE)
    assert {"secure", "httponly", "path=/", "samesite=lax", f"max-age={int(ABSOLUTE.total_seconds())}"} <= session_attrs
    assert {"secure", "path=/", "samesite=strict"} <= csrf_attrs and "httponly" not in csrf_attrs
    assert not any(a.startswith("domain") for a in session_attrs | csrf_attrs)
    me = await client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["display_name"] == f"N {ADMIN_SUB}" and MANAGE in me.json()["permissions"]
    raw = client.cookies.get(SESSION_COOKIE)
    assert await scalar(engine, "SELECT count(*) FROM platform.user_session WHERE id_hash = :h", h=digest(raw)) == 1
    assert await scalar(engine, "SELECT count(*) FROM platform.user_session WHERE id_hash = :h", h=raw) == 0
    uid = me.json()["id"]
    assert await scalar(engine, "SELECT count(*) FROM platform.security_event WHERE kind = 'login_succeeded' "
                                "AND actor_id = :u", u=uid) >= 1

    await sign_in(client, idp, ADMIN_SUB)  # the browser still holds the first cookie: rotation revokes it
    assert client.cookies.get(SESSION_COOKIE) != raw
    assert await scalar(engine, "SELECT revoked_reason FROM platform.user_session WHERE id_hash = :h",
                        h=digest(raw)) == "rotated"
    replay = await client.get("/api/v1/me", headers={"Cookie": f"{SESSION_COOKIE}={raw}"})
    assert replay.status_code == 401


@pytest.mark.parametrize("subject_kind", ["unknown_subject", "replayed_state", "wrong_state", "no_login_cookie",
                                          "idp_error"])
async def test_a_failed_callback_is_a_303_and_one_login_failed_event(client, idp, engine, subject_kind):
    cid = f"t-{uuid.uuid4().hex[:12]}"
    r = await client.get("/auth/login")
    code, state = idp.authorize(r.headers["location"], "nobody" if subject_kind == "unknown_subject" else ADMIN_SUB)
    params, extra = {"code": code, "state": state}, {}
    if subject_kind == "replayed_state":
        assert (await client.get("/auth/callback", params=params)).status_code == 302
        extra = {"Cookie": f"__Host-login={r.cookies['__Host-login']}"}  # the used login cookie, sent again
    elif subject_kind == "wrong_state":
        params["state"] = "x" + state
    elif subject_kind == "no_login_cookie":
        client.cookies.delete("__Host-login")
    elif subject_kind == "idp_error":
        params = {"error": "access_denied", "state": state}
    agent = f"agent-{cid}"  # SecurityEvent has no correlation id; a unique user agent finds the row
    r = await client.get("/auth/callback", params=params, headers={"X-Correlation-Id": cid, "User-Agent": agent, **extra})
    assert (r.status_code, r.headers["location"]) == (303, f"/auth/failed?cid={cid}")
    assert "application/json" not in r.headers.get("content-type", "")
    reasons = {"unknown_subject": "identity_unknown", "replayed_state": "login_state_unknown",
               "wrong_state": "state_mismatch", "no_login_cookie": "login_state_missing", "idp_error": "idp_error"}
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT kind, actor_kind, safe_meta->>'reason' FROM platform.security_event "
                                        "WHERE user_agent = :a"), {"a": agent})).all()
    assert rows == [("login_failed", "anonymous", reasons[subject_kind])]


@pytest.mark.parametrize(("given", "kept"), [
    ("/catalog/1?tab=a#x", "/catalog/1?tab=a#x"), (None, "/"), ("", "/"), ("catalog", "/"),
    ("//evil.example", "/"), ("/\\evil.example", "/"), ("https://evil.example/", "/"), ("/a\r\nSet-Cookie: x", "/"),
    ("/a\x00", "/"), ("/" + "a" * 2000, "/"), ("/" + "a" * 1999, "/" + "a" * 1999),
])
def test_return_to_is_a_relative_path_or_root(given, kept):
    assert safe_return_to(given) == kept


async def test_unsafe_method_needs_the_csrf_token_and_a_known_origin(client, idp):
    await sign_in(client, idp, ADMIN_SUB)
    assert (await client.get("/api/v1/me")).status_code == 200  # safe method: no token needed
    cases = {
        "no token": {"Origin": BASE},
        "foreign token": {"Origin": BASE, CSRF_HEADER: "forged"},
        "foreign origin": unsafe_headers(client, Origin="https://evil.example"),
        "no origin, no referer": {CSRF_HEADER: client.cookies.get(CSRF_COOKIE)},
        "foreign referer": {CSRF_HEADER: client.cookies.get(CSRF_COOKIE), "Referer": "https://evil.example/p"},
    }
    for name, headers in cases.items():
        r = await client.post("/api/v1/dev/echo", headers=headers)
        assert (r.status_code, r.json()["code"]) == (403, "auth.csrf"), name
    ok = await client.post("/api/v1/dev/echo", headers=unsafe_headers(client))
    assert ok.status_code == 200 and ok.json()["ok"] is True
    referer_only = {CSRF_HEADER: client.cookies.get(CSRF_COOKIE), "Referer": BASE + "/catalog"}
    assert (await client.post("/api/v1/dev/echo", headers=referer_only)).status_code == 200


async def test_idle_and_absolute_expiry_and_background_requests(client, idp, clock):
    start = clock.now()
    await sign_in(client, idp, ADMIN_SUB)
    clock.set(start + IDLE - timedelta(minutes=1))
    assert (await client.get("/api/v1/me", headers={"X-Request-Kind": "background"})).status_code == 200
    clock.set(start + IDLE + timedelta(seconds=1))  # the background request did not move the idle expiry
    r = await client.get("/api/v1/me")
    assert (r.status_code, r.json()["code"]) == (401, "auth.required")

    start = clock.now()
    await sign_in(client, idp, ADMIN_SUB)
    t = start
    while t + IDLE - timedelta(minutes=1) < start + ABSOLUTE:  # interactive requests keep it alive ...
        t += IDLE - timedelta(minutes=1)
        clock.set(t)
        assert (await client.get("/api/v1/me")).status_code == 200
    clock.set(start + ABSOLUTE)  # ... but never past the absolute expiry
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_logout_needs_csrf_revokes_and_clears_cookies(client, idp, engine):
    await sign_in(client, idp, ADMIN_SUB)
    raw = client.cookies.get(SESSION_COOKIE)
    assert (await client.get("/auth/logout")).status_code == 405
    refused = await client.post("/auth/logout", headers={"Origin": BASE})
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.csrf")
    assert (await client.get("/api/v1/me")).status_code == 200  # still signed in
    r = await client.post("/auth/logout", headers=unsafe_headers(client))
    assert r.status_code == 204 and r.headers["clear-site-data"] == '"cache"'
    assert "max-age=0" in cookie_attrs(r, SESSION_COOKIE) and "max-age=0" in cookie_attrs(r, CSRF_COOKIE)
    assert client.cookies.get(SESSION_COOKIE) is None
    assert (await client.get("/api/v1/me", headers={"Cookie": f"{SESSION_COOKIE}={raw}"})).status_code == 401  # replay: revoked
    assert await scalar(engine, "SELECT revoked_reason FROM platform.user_session WHERE id_hash = :h",
                        h=digest(raw)) == "logout"
    again = await client.post("/auth/logout")  # no valid session: only clears cookies
    assert again.status_code == 204


async def test_cookie_with_authorization_is_ambiguous_and_no_cookie_is_required(client, idp):
    r = await client.get("/api/v1/me")
    assert (r.status_code, r.json()["code"]) == (401, "auth.required")
    await sign_in(client, idp, ADMIN_SUB)
    for value in ("Bearer x", "ApiKey p.s"):
        r = await client.get("/api/v1/me", headers={"Authorization": value})
        assert (r.status_code, r.json()["code"]) == (401, "auth.ambiguous")


async def test_a_deactivated_user_loses_the_open_session(client, idp, engine):
    sub = f"tmp-{uuid.uuid4().hex[:8]}"
    create_user(sub, "catalog.viewer")
    await sign_in(client, idp, sub)
    uid = (await client.get("/api/v1/me")).json()["id"]
    async with engine.begin() as conn:
        await conn.execute(text('UPDATE platform."user" SET active = false, deactivated_at = now() '
                                "WHERE id = CAST(:u AS uuid)"), {"u": uid})
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_refused_write_is_rolled_back_and_leaves_exactly_one_denied_row(client, idp, engine):
    """Owner's PR 3a check over HTTP: the probe writes first, then authorizes. The viewer's 403 must leave no
    category and exactly one ``denied`` row; the admin's request stores the category and no denied row."""
    await sign_in(client, idp, VIEWER_SUB)
    viewer = (await client.get("/api/v1/me")).json()["id"]
    code, cid = f"V{uuid.uuid4().hex[:8]}", f"t-{uuid.uuid4().hex[:12]}"
    r = await client.post("/api/v1/dev/probe-write", json={"code": code, "name": "refused"},
                          headers=unsafe_headers(client, **{"X-Correlation-Id": cid}))
    assert (r.status_code, r.json()["code"], r.json()["correlation_id"]) == (403, "permission.denied", cid)
    assert await scalar(engine, "SELECT count(*) FROM catalog.catalog_category WHERE code = :c", c=code) == 0
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT action, result, actor_id, ref_type FROM platform.audit_log "
                                        "WHERE correlation_id = :c"), {"c": cid})).all()
    assert rows == [(MANAGE, "denied", viewer, "catalog.category")]

    await sign_in(client, idp, ADMIN_SUB)
    code, cid = f"A{uuid.uuid4().hex[:8]}", f"t-{uuid.uuid4().hex[:12]}"
    r = await client.post("/api/v1/dev/probe-write", json={"code": code, "name": "stored"},
                          headers=unsafe_headers(client, **{"X-Correlation-Id": cid}))
    assert r.status_code == 201, r.text
    assert await scalar(engine, "SELECT count(*) FROM catalog.catalog_category WHERE code = :c", c=code) == 1
    assert await scalar(engine, "SELECT count(*) FROM platform.audit_log WHERE correlation_id = :c "
                                "AND result = 'denied'", c=cid) == 0
