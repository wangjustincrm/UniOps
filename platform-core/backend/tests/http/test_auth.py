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

from devstack.app import create_dev_app
from modules.catalog.contracts import MANAGE
from platform_core.http import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, safe_return_to
from platform_core.identity import OidcSettings, SessionConfig, digest
from platform_core.kernel import FixedClock
from platform_core.wiring import AppSettings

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
    settings = AppSettings(database_url=db_url(), base_url=BASE, sessions=SessionConfig(IDLE, ABSOLUTE),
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
    me = await client.get("/api/v1/app-config")
    assert me.status_code == 200 and me.json()["actor"]["displayName"] == f"N {ADMIN_SUB}"
    assert MANAGE in me.json()["permissions"]
    raw = client.cookies.get(SESSION_COOKIE)
    assert await scalar(engine, "SELECT count(*) FROM platform.user_session WHERE id_hash = :h", h=digest(raw)) == 1
    assert await scalar(engine, "SELECT count(*) FROM platform.user_session WHERE id_hash = :h", h=raw) == 0
    uid = me.json()["actor"]["id"]
    assert await scalar(engine, "SELECT count(*) FROM platform.security_event WHERE kind = 'login_succeeded' "
                                "AND actor_id = :u", u=uid) >= 1

    await sign_in(client, idp, ADMIN_SUB)  # the browser still holds the first cookie: rotation revokes it
    assert client.cookies.get(SESSION_COOKIE) != raw
    assert await scalar(engine, "SELECT revoked_reason FROM platform.user_session WHERE id_hash = :h",
                        h=digest(raw)) == "rotated"
    replay = await client.get("/api/v1/app-config", headers={"Cookie": f"{SESSION_COOKIE}={raw}"})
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
    assert (await client.get("/api/v1/app-config")).status_code == 200  # safe method: no token needed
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
    assert (await client.get("/api/v1/app-config", headers={"X-Request-Kind": "background"})).status_code == 200
    clock.set(start + IDLE + timedelta(seconds=1))  # the background request did not move the idle expiry
    r = await client.get("/api/v1/app-config")
    assert (r.status_code, r.json()["code"]) == (401, "auth.required")

    start = clock.now()
    await sign_in(client, idp, ADMIN_SUB)
    t = start
    while t + IDLE - timedelta(minutes=1) < start + ABSOLUTE:  # interactive requests keep it alive ...
        t += IDLE - timedelta(minutes=1)
        clock.set(t)
        assert (await client.get("/api/v1/app-config")).status_code == 200
    clock.set(start + ABSOLUTE)  # ... but never past the absolute expiry
    assert (await client.get("/api/v1/app-config")).status_code == 401


async def test_logout_needs_csrf_revokes_and_clears_cookies(client, idp, engine):
    await sign_in(client, idp, ADMIN_SUB)
    raw = client.cookies.get(SESSION_COOKIE)
    assert (await client.get("/auth/logout")).status_code == 405
    refused = await client.post("/auth/logout", headers={"Origin": BASE})
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.csrf")
    assert (await client.get("/api/v1/app-config")).status_code == 200  # still signed in
    r = await client.post("/auth/logout", headers=unsafe_headers(client))
    assert r.status_code == 204 and r.headers["clear-site-data"] == '"cache"'
    assert "max-age=0" in cookie_attrs(r, SESSION_COOKIE) and "max-age=0" in cookie_attrs(r, CSRF_COOKIE)
    assert client.cookies.get(SESSION_COOKIE) is None
    assert (await client.get("/api/v1/app-config", headers={"Cookie": f"{SESSION_COOKIE}={raw}"})).status_code == 401  # replay: revoked
    assert await scalar(engine, "SELECT revoked_reason FROM platform.user_session WHERE id_hash = :h",
                        h=digest(raw)) == "logout"
    again = await client.post("/auth/logout")  # no valid session: only clears cookies
    assert again.status_code == 204


async def test_cookie_with_authorization_is_ambiguous_and_no_cookie_is_required(client, idp):
    r = await client.get("/api/v1/app-config")
    assert (r.status_code, r.json()["code"]) == (401, "auth.required")
    await sign_in(client, idp, ADMIN_SUB)
    for value in ("Bearer x", "ApiKey p.s"):
        r = await client.get("/api/v1/app-config", headers={"Authorization": value})
        assert (r.status_code, r.json()["code"]) == (401, "auth.ambiguous")


async def test_a_deactivated_user_loses_the_open_session(client, idp, engine):
    sub = f"tmp-{uuid.uuid4().hex[:8]}"
    create_user(sub, "catalog.viewer")
    await sign_in(client, idp, sub)
    uid = (await client.get("/api/v1/app-config")).json()["actor"]["id"]
    async with engine.begin() as conn:
        await conn.execute(text('UPDATE platform."user" SET active = false, deactivated_at = now() '
                                "WHERE id = CAST(:u AS uuid)"), {"u": uid})
    assert (await client.get("/api/v1/app-config")).status_code == 401


async def session_row(engine, raw: str):
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT last_seen_at, idle_expires_at FROM platform.user_session "
                                        "WHERE id_hash = :h"), {"h": digest(raw)})).one()


async def test_csrf_header_must_equal_the_csrf_cookie(client, idp):
    """Contract §8.3: the header must echo this browser's ``__Host-csrf`` cookie, not only hash to the session."""
    await sign_in(client, idp, ADMIN_SUB)
    token = client.cookies.get(CSRF_COOKIE)
    session = client.cookies.get(SESSION_COOKIE)
    cookie_absent = {"Cookie": f"{SESSION_COOKIE}={session}"}  # the right header, no CSRF cookie
    r = await client.post("/api/v1/dev/echo", headers={"Origin": BASE, CSRF_HEADER: token, **cookie_absent})
    assert (r.status_code, r.json()["code"]) == (403, "auth.csrf")
    other = {"Cookie": f"{SESSION_COOKIE}={session}; {CSRF_COOKIE}=another-value"}  # cookie differs from header
    r = await client.post("/api/v1/dev/echo", headers={"Origin": BASE, CSRF_HEADER: token, **other})
    assert (r.status_code, r.json()["code"]) == (403, "auth.csrf")
    both_foreign = {"Cookie": f"{SESSION_COOKIE}={session}; {CSRF_COOKIE}=forged"}  # equal, but not the session's
    r = await client.post("/api/v1/dev/echo", headers={"Origin": BASE, CSRF_HEADER: "forged", **both_foreign})
    assert (r.status_code, r.json()["code"]) == (403, "auth.csrf")
    assert (await client.post("/api/v1/dev/echo", headers=unsafe_headers(client))).status_code == 200


async def test_a_refused_request_does_not_move_the_idle_expiry(client, idp, engine, clock):
    start = clock.now()
    await sign_in(client, idp, ADMIN_SUB)
    raw = client.cookies.get(SESSION_COOKIE)
    before = await session_row(engine, raw)
    clock.set(start + timedelta(minutes=10))
    for headers in ({"Origin": BASE}, {"Origin": "https://evil.example", CSRF_HEADER: client.cookies.get(CSRF_COOKIE)}):
        r = await client.post("/api/v1/dev/echo", headers=headers)
        assert r.status_code == 403
    assert await session_row(engine, raw) == before  # neither last_seen_at nor idle_expires_at moved
    assert (await client.post("/api/v1/dev/echo", headers=unsafe_headers(client))).status_code == 200
    after = await session_row(engine, raw)
    assert after.idle_expires_at == start + timedelta(minutes=10) + IDLE  # the accepted one did


async def test_auth_refusals_use_the_problem_shape_with_one_correlation_id(client, idp):
    cid = f"t-{uuid.uuid4().hex[:12]}"
    for r in [await client.get("/api/v1/app-config", headers={"X-Correlation-ID": cid})]:
        body = r.json()
        assert r.headers["content-type"] == "application/problem+json"
        assert body == {"type": "urn:problem-type:auth.required", "title": "Sign-in required", "status": 401,
                        "detail": None, "instance": "/api/v1/app-config", "code": "auth.required", "correlationId": cid,
                        "errors": [], "findings": []}
        assert r.headers["x-correlation-id"] == cid
    await sign_in(client, idp, ADMIN_SUB)
    r = await client.post("/api/v1/dev/echo", headers={"Origin": BASE, "X-Correlation-ID": "bad id!"})
    assert r.json()["code"] == "auth.csrf"
    assert r.json()["correlationId"] == r.headers["x-correlation-id"] != "bad id!"
