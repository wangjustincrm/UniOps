"""P1.3 slice 1: sign-in through an OpenID provider, completed by the server (docs/design/p1-3-oidc.md §1–§4), ported
from platform-core (`identity/sessions.py`, `identity/csrf.py`, `http/auth.py`) onto the base's identity tables.

The browser never holds a token: the backend does the code exchange and keeps a server-side session; the browser
holds an HttpOnly `__Host-session` cookie (only its SHA-256 is stored) and a readable `__Host-csrf` cookie.

    sign_in = OidcSignIn(OidcClient(settings), base_url="https://host:5198")
    app = BaseApp(..., actor=sign_in.current_actor, ...)
    sign_in.bind(app)
    api = app.create(); sign_in.mount(api)        # /auth/login, /auth/callback, /auth/logout, /auth/failed

- `current_actor` (BaseApp's `actor`): the cookie, then the live session joined to `identity_users`. A cookie with an
  `Authorization` header: 401 `auth.ambiguous` (no Bearer in P1.3). No, an expired or a revoked session: 401
  `auth.unauthenticated`. A deactivated person: their sessions revoked, 401 `auth.user_inactive`. Every unsafe method
  needs the deployment's `Origin` (or `Referer`) and `X-CSRF-Token` equal to the csrf cookie and to the session's
  hash: else 403 `auth.csrf`. An interactive request moves the idle expiry (never past the absolute one); one marked
  `X-Request-Kind: background` does not, so an idle tab expires.
- Login-as rides on the session row (`identity_sessions.impersonation_id`, every tab): the impersonation resolver
  reads it there and ignores `X-Impersonation`; signing out ends it (`signed_out`).
- Security events (`login_succeeded`, `login_failed` with its reason, `logout`, `sessions_revoked`) go to the
  `uniops_base.identity.security` log, as Login-as's do; never a token, a code, a cookie value or the client secret.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import secrets
import unicodedata
import uuid
import weakref
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import text

from uniops_base import correlation
from uniops_base.actors import Actor
from uniops_base.clock import clock
from uniops_base.errors import BusinessError
from uniops_base.identity.access import principal_by_id
from uniops_base.identity.oidc import OidcClient, OidcError, Pkce
from uniops_base.network import network_of
from uniops_base import security

if TYPE_CHECKING:
    from uniops_base.app import BaseApp

SESSION_COOKIE = "__Host-session"
CSRF_COOKIE = "__Host-csrf"
LOGIN_COOKIE = "__Host-login"
CSRF_HEADER = "x-csrf-token"
KIND_HEADER = "x-request-kind"
MAX_RETURN_TO = 2000
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


# ── small pieces ──────────────────────────────────────────────────────────────────────────────────────────────────

def digest(value: str) -> str:
    """Hex SHA-256 of a cookie value: the only form stored."""
    return hashlib.sha256(value.encode()).hexdigest()


def new_token() -> str:
    """256 random bits, URL-safe."""
    return secrets.token_urlsafe(32)


def client_ip(value: str | None) -> str | None:
    """A valid address or None (a test client's host name is not an address)."""
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def safe_return_to(value: str | None) -> str:
    """A relative path, or `/`: one leading `/`, not `//` or `/\\`, no scheme or host, no control character, at most
    2 000 characters after NFC normalisation."""
    if not value:
        return "/"
    v = unicodedata.normalize("NFC", value)
    if len(v) > MAX_RETURN_TO or not v.startswith("/") or v[1:2] in ("/", "\\"):
        return "/"
    if any(ord(c) < 0x20 or 0x7F <= ord(c) < 0xA0 for c in v):
        return "/"
    parts = urlsplit(v)
    if parts.scheme or parts.netloc:
        return "/"
    return v


def origin_of(url: str | None) -> str | None:
    """`scheme://host[:port]` in lower case, the default port dropped; None when `url` has no origin."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != _DEFAULT_PORTS[parts.scheme] else "")


def unauthenticated() -> BusinessError:
    return BusinessError("auth.unauthenticated", "sign in", status_code=401)


def inactive() -> BusinessError:
    return BusinessError("auth.user_inactive", "this user is deactivated", status_code=401)


def csrf_refused() -> BusinessError:
    return BusinessError("auth.csrf", "the request is not from this application's page", status_code=403)


# Kept for one release (D1, 2026-12-24): the port is security.emit, the same function, not a copy.
_event = security.emit


@dataclass(frozen=True)
class SessionConfig:
    idle: timedelta = timedelta(minutes=30)
    absolute: timedelta = timedelta(hours=12)
    login_ttl: timedelta = timedelta(minutes=10)

    def __post_init__(self) -> None:
        if self.idle <= timedelta(0) or self.absolute < self.idle:
            raise ValueError("session expiry: idle must be > 0 and absolute >= idle")


@dataclass(frozen=True)
class LiveSession:
    id_hash: str
    user_id: uuid.UUID
    csrf_hash: str
    idle_expires_at: datetime
    absolute_expires_at: datetime
    impersonation_id: uuid.UUID | None
    active: bool


_LIVE = """FROM identity_sessions s JOIN identity_users u ON u.user_id = s.user_id
WHERE s.id_hash = :h AND s.revoked_at IS NULL AND s.idle_expires_at > :now AND s.absolute_expires_at > :now"""
_COLUMNS = "s.id_hash, s.user_id, s.csrf_hash, s.idle_expires_at, s.absolute_expires_at, s.impersonation_id, u.active"
PEEK = text(f"SELECT {_COLUMNS} {_LIVE}")
# a session ended by its person's deactivation says so while they stay inactive (the page shows the inactive page,
# not "signed out"); once active again, the old cookie is only signed out
ENDED_INACTIVE = text("""SELECT 1 FROM identity_sessions s JOIN identity_users u ON u.user_id = s.user_id
WHERE s.id_hash = :h AND s.revoked_reason = 'user_deactivated' AND NOT u.active""")
TOUCH = text(f"""UPDATE identity_sessions s SET last_seen_at = :now,
    idle_expires_at = LEAST(:idle_until, s.absolute_expires_at)
FROM identity_users u WHERE u.user_id = s.user_id AND u.active AND s.id_hash = :h AND s.revoked_at IS NULL
    AND s.idle_expires_at > :now AND s.absolute_expires_at > :now
RETURNING {_COLUMNS}""")
REVOKE = text("""UPDATE identity_sessions SET revoked_at = :now, revoked_reason = :reason
WHERE id_hash = :h AND revoked_at IS NULL RETURNING impersonation_id""")
REVOKE_ALL = text("""UPDATE identity_sessions SET revoked_at = :now, revoked_reason = :reason
WHERE user_id = :uid AND revoked_at IS NULL""")
REVOKE_ALL_BUT = text("""UPDATE identity_sessions SET revoked_at = :now, revoked_reason = :reason
WHERE user_id = :uid AND revoked_at IS NULL AND idp_sid IS DISTINCT FROM CAST(:keep AS text)""")
INSERT_SESSION = text("""INSERT INTO identity_sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,
    idle_expires_at, absolute_expires_at, ip, user_agent, idp_sid, id_token_sealed) VALUES (:h, :uid, :csrf, :now, :now,
    :idle, :absolute, :ip, :ua, :sid, :sealed)""")
# the ID token is kept for one thing: the hint of the provider's sign-out (never read by an API, never logged), sealed
HINT = text("SELECT id_token_sealed FROM identity_sessions WHERE id_hash = :h")
_HINT_LABEL = b"uniops sign-in: the provider's sign-out hint, v1"


def _hint_key(cookie: str) -> bytes:
    """From the session cookie, which the browser holds and the server keeps only as its SHA-256: a copy of the
    table cannot open a hint (#15). The cookie is a random token, so one labelled hash is the key."""
    return hashlib.sha256(_HINT_LABEL + cookie.encode()).digest()


def seal_hint(cookie: str, id_hash: str, id_token: str) -> bytes:
    """AES-GCM, a random 96-bit nonce each time, the session's row (its cookie's digest) as associated data: a blob
    copied to another row does not open there."""
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(_hint_key(cookie)).encrypt(nonce, id_token.encode(), id_hash.encode())


def open_hint(cookie: str, id_hash: str, sealed: bytes | None) -> str | None:
    """The hint, or None: none kept, another cookie, another row, or a changed blob (the sign-out goes on without
    it; the provider then asks before it signs the browser out)."""
    if not sealed or len(sealed) < 13:
        return None
    try:
        return AESGCM(_hint_key(cookie)).decrypt(bytes(sealed[:12]), bytes(sealed[12:]), id_hash.encode()).decode()
    except Exception:  # noqa: BLE001 — InvalidTag, or bytes that are not text: never the blob in a message
        return None
SEEN = text("""INSERT INTO identity_logout_tokens_seen (jti_hash, until) VALUES (:h, :until)
ON CONFLICT (jti_hash) DO NOTHING RETURNING jti_hash""")
PURGE_SEEN = text("DELETE FROM identity_logout_tokens_seen WHERE until < :now")
BY_SID = text("""SELECT s.id_hash, s.user_id, u.display_name FROM identity_sessions s
JOIN identity_users u ON u.user_id = s.user_id WHERE s.idp_sid = :sid AND s.revoked_at IS NULL""")
FIND_USER = text("""SELECT u.user_id, u.display_name, u.active FROM identity_external_identities e
JOIN identity_users u ON u.user_id = e.user_id
WHERE e.issuer = :issuer AND e.subject = :subject AND e.revoked_at IS NULL""")  # an unlinked account: nobody
INSERT_LOGIN = text("""INSERT INTO identity_login_states (id_hash, state, nonce, code_verifier, return_to, created_at,
    expires_at) VALUES (:h, :state, :nonce, :verifier, :return_to, :now, :expires)""")
TAKE_LOGIN = text("""UPDATE identity_login_states SET used_at = :now
WHERE id_hash = :h AND used_at IS NULL AND expires_at > :now RETURNING state, nonce, code_verifier, return_to""")
PURGE_LOGIN = text("DELETE FROM identity_login_states WHERE expires_at < :before")
END_LOGIN_AS = text("""UPDATE identity_impersonations SET ended_at = :now, end_cause = :cause
WHERE id = :id AND ended_at IS NULL""")


# What else ends with all of a person's sessions, by database (the identity provider's sessions, note
# identity-provider §7): each hook runs in the caller's transaction. Keyed by the engine: two apps in one process
# (the tests) never share them.
RevokeHook = Callable[[Any, uuid.UUID, str, datetime], Awaitable[None]]
_REVOKE_HOOKS: weakref.WeakKeyDictionary[Any, list[RevokeHook]] = weakref.WeakKeyDictionary()


def on_revoke_all(engine: Any, hook: RevokeHook) -> None:
    """`hook(session, user_id, reason, now)` runs whenever `revoke_sessions` runs on `engine`'s database."""
    _REVOKE_HOOKS.setdefault(engine.sync_engine, []).append(hook)


RecoveryHook = Callable[[Any, uuid.UUID, datetime], Awaitable[None]]
_RECOVERY_HOOKS: weakref.WeakKeyDictionary[Any, list[RecoveryHook]] = weakref.WeakKeyDictionary()


def on_recovery_changed(engine: Any, hook: RecoveryHook) -> None:
    """`hook(session, user_id, now)` runs whenever a person's e-mail address or sign-in name changes on `engine`'s
    database: where a reset link and the e-mailed code go, and what "Forgot password?" matches (the provider ends
    what was pending: links, codes, "choose a new password" steps)."""
    _RECOVERY_HOOKS.setdefault(engine.sync_engine, []).append(hook)


async def recovery_changed(session: Any, user_id: uuid.UUID) -> None:
    now = clock().now()
    for hook in list(_RECOVERY_HOOKS.get(_engine_of(session), ())):
        await hook(session, user_id, now)


# What a changed e-mail address sets off besides (the provider tells the OLD address, links.py): each hook runs in the
# caller's transaction, before the change is written, so it reads the person as they were.
EmailHook = Callable[[Any, uuid.UUID, str | None, str | None, datetime, bool], Awaitable[None]]
_EMAIL_HOOKS: weakref.WeakKeyDictionary[Any, list[EmailHook]] = weakref.WeakKeyDictionary()


def on_email_changed(engine: Any, hook: EmailHook) -> None:
    """`hook(session, user_id, old_address, by_name, now, removed)` runs whenever a person's e-mail address changes on `engine`'s
    database. `by_name`: who changed it (None: the person themselves). `removed`: they have no address now."""
    _EMAIL_HOOKS.setdefault(engine.sync_engine, []).append(hook)


async def email_changed(session: Any, user_id: uuid.UUID, old: str | None, by_name: str | None,
                        *, removed: bool = False) -> None:
    now = clock().now()
    for hook in list(_EMAIL_HOOKS.get(_engine_of(session), ())):
        await hook(session, user_id, old, by_name, now, removed)


def _engine_of(session: Any) -> Any:
    if hasattr(session, "sync_engine"):  # an AsyncConnection
        return session.sync_engine
    bind = session.get_bind() if hasattr(session, "get_bind") else None  # an AsyncSession: its sync Engine
    return getattr(bind, "engine", bind)


async def revoke_sessions(session: Any, user_id: uuid.UUID, reason: str, *, by: Any = None,
                          target_name: str | None = None, keep_idp_sid: str | None = None,
                          after: list[Any] | None = None) -> int:
    """Every live session of a person, revoked in the caller's transaction (deactivation, "Sign out everywhere").
    `by`: the administrator who did it — the security log's person then, with `target_name` in the sentence. The
    hooks of `on_revoke_all` run too (the provider's sessions end with them). `keep_idp_sid`: the provider session
    that stays, with the module sessions it signed in (a person changing their own password: every other one ends).
    Its `sessions_revoked` event is sent once the caller's transaction is committed: a unit of work's session, after
    its commit (uow.after_committed); a connection (`engine.begin()`), by the caller, who passes `after` and sends
    what it collected once the block has ended without an error."""
    now = clock().now()
    if keep_idp_sid is None:
        n = (await session.execute(REVOKE_ALL, {"uid": user_id, "now": now, "reason": reason})).rowcount
    else:
        n = (await session.execute(REVOKE_ALL_BUT, {"uid": user_id, "now": now, "reason": reason,
                                                    "keep": keep_idp_sid})).rowcount
    for hook in list(_REVOKE_HOOKS.get(_engine_of(session), ())):
        await (hook(session, user_id, reason, now) if keep_idp_sid is None
               else hook(session, user_id, reason, now, keep_idp_sid=keep_idp_sid))
    e = None
    if n and by is not None and by.user_id is not None:
        e = security.event_of("sessions_revoked", user_id=by.user_id, user_name=by.name, reason=reason, sessions=n,
                              target_name=target_name, target_user_id=str(user_id))
    elif n:
        e = security.event_of("sessions_revoked", user_id=user_id, user_name=target_name, reason=reason, sessions=n)
    if e is not None:
        if after is not None:
            after.append(e)
        elif hasattr(session, "sync_session"):  # an AsyncSession of a unit of work
            from uniops_base.uow import after_committed
            after_committed(session, lambda: security.send(e))
        else:
            raise TypeError("revoke_sessions on a connection: pass `after` and send it once the block has ended")
    return n


# ── the sign-in ───────────────────────────────────────────────────────────────────────────────────────────────────

class OidcSignIn:
    """The base's sign-in through an OpenID provider: BaseApp's `actor` (`current_actor`) and the `/auth/*` routes
    (`mount`). `base_url` is the deployment's origin (the page, the API and the cookies share it)."""

    def __init__(self, oidc: OidcClient, *, base_url: str, allowed_origins: Iterable[str] = (),
                 config: SessionConfig | None = None, failed_path: str = "/auth/failed") -> None:
        origins = {origin_of(base_url), *(origin_of(o) for o in allowed_origins)}
        if None in origins:
            raise ValueError("OidcSignIn: base_url and allowed_origins must be http(s) origins")
        self.origins = frozenset(o for o in origins if o)
        self.base_url = origin_of(base_url)
        self.oidc = oidc
        self.config = config or SessionConfig()
        self.failed_path = failed_path
        self._app: BaseApp | None = None

    def bind(self, app: BaseApp) -> None:
        self._app = app

    @property
    def app(self) -> BaseApp:
        if self._app is None:
            raise RuntimeError("OidcSignIn used before bind()")
        return self._app

    # the session ───────────────────────────────────────────────────────────────────────────────────────────────────

    async def _peek(self, cookie: str, now: datetime) -> LiveSession | None:
        async with self.app.engine.connect() as c:
            row = (await c.execute(PEEK, {"h": digest(cookie), "now": now})).one_or_none()
        return LiveSession(*row) if row is not None else None

    async def _extend(self, live: LiveSession, now: datetime) -> LiveSession | None:
        async with self.app.engine.begin() as c:
            row = (await c.execute(TOUCH, {"h": live.id_hash, "now": now,
                                           "idle_until": now + self.config.idle})).one_or_none()
        return LiveSession(*row) if row is not None else None

    def _verify_csrf(self, request: Request, live: LiveSession) -> None:
        if request.method.upper() not in UNSAFE_METHODS:
            return
        h = request.headers
        source = origin_of(h.get("origin")) if h.get("origin") is not None else origin_of(h.get("referer"))
        if source is None or source not in self.origins:
            raise csrf_refused()
        token, cookie = h.get(CSRF_HEADER), request.cookies.get(CSRF_COOKIE)
        if not token or not cookie or not hmac.compare_digest(token.encode(), cookie.encode()):
            raise csrf_refused()  # the header must echo this browser's cookie
        if not hmac.compare_digest(digest(token), live.csrf_hash):
            raise csrf_refused()  # and the cookie must belong to this session

    async def current_actor(self, request: Request) -> Actor:
        """BaseApp's `actor`: the person of the request's live session (see the module's docstring)."""
        cookie = request.cookies.get(SESSION_COOKIE)
        if cookie and "authorization" in request.headers:
            raise BusinessError("auth.ambiguous", "a session cookie and an Authorization header", status_code=401)
        if not cookie:
            raise unauthenticated()
        now = clock().now()
        live = await self._peek(cookie, now)  # read first: a refused request never extends the session
        if live is None:
            async with self.app.engine.connect() as c:
                if (await c.execute(ENDED_INACTIVE, {"h": digest(cookie)})).first() is not None:
                    raise inactive()
            raise unauthenticated()
        if not live.active:
            sent: list[Any] = []
            async with self.app.engine.begin() as c:
                await revoke_sessions(c, live.user_id, "user_deactivated", after=sent)
            for e in sent:  # committed: said
                await security.send(e)
            raise inactive()
        self._verify_csrf(request, live)
        if request.headers.get(KIND_HEADER, "").lower() != "background":
            live = await self._extend(live, now)
            if live is None:
                raise unauthenticated()
        request.state.sign_in_session = live  # the impersonation resolver reads Login-as from here
        async with self.app.session_factory() as s:
            return await principal_by_id(s, live.user_id)

    # the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

    def mount(self, api: FastAPI) -> None:
        api.include_router(self.router())

    def router(self) -> APIRouter:
        r = APIRouter(tags=["auth"])
        me = self

        def meta(request: Request) -> tuple[str | None, str | None]:
            # the address as the network resolver sees it (X-Forwarded-For only from a trusted proxy, P1.1b §10),
            # never the socket's address behind a proxy (every sign-in would come from the proxy)
            net = network_of(request.scope, me.app.network).ip
            return client_ip(str(net) if net is not None else None), request.headers.get("user-agent")

        async def failed(request: Request, reason: str) -> Response:
            await security.emit("login_failed", ip=meta(request)[0], reason=reason)
            res = RedirectResponse(f"{me.failed_path}?{urlencode({'cid': correlation.current() or ''})}",
                                   status_code=303)
            _clear(res, LOGIN_COOKIE, httponly=True, samesite="lax")
            res.headers["Cache-Control"] = "no-store"
            return res

        @r.get("/auth/login", include_in_schema=False)
        async def login(request: Request, return_to: str | None = None, prompt: str | None = None) -> Response:
            """`prompt=login` (the page's "Sign in again" after signing out): the provider asks for the password even
            while its own session lives, so someone else can sign in; `prompt=none`; anything else is refused."""
            now = clock().now()
            if prompt not in (None, "login", "none"):
                return await failed(request, "prompt_refused")
            cookie, state, nonce, pkce = new_token(), secrets.token_urlsafe(32), secrets.token_urlsafe(32), Pkce.new()
            try:
                url = await me.oidc.authorization_url(state=state, nonce=nonce, pkce=pkce, prompt=prompt)
            except OidcError as e:
                return await failed(request, e.reason)
            async with me.app.engine.begin() as c:
                await c.execute(PURGE_LOGIN, {"before": now - timedelta(days=1)})
                await c.execute(INSERT_LOGIN, {"h": digest(cookie), "state": state, "nonce": nonce,
                                               "verifier": pkce.verifier, "return_to": safe_return_to(return_to),
                                               "now": now, "expires": now + me.config.login_ttl})
            res = RedirectResponse(url, status_code=302)
            _set(res, LOGIN_COOKIE, cookie, int(me.config.login_ttl.total_seconds()), httponly=True, samesite="lax")
            res.headers["Cache-Control"] = "no-store"
            return res

        @r.get("/auth/password", include_in_schema=False)
        async def change_password(return_to: str | None = None) -> Response:
            """"Change password": the provider's page (OidcSettings.password_change_url; 404 where there is none),
            told this module, where to come back to and where to sign in again (this route, after the sign-in)."""
            page = me.oidc.settings.password_change_url
            if not page:
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            back = safe_return_to(return_to)
            again = "/auth/password?" + urlencode({"return_to": back})
            q = {"client_id": me.oidc.settings.client_id, "return_to": f"{me.base_url}{back}",
                 "sign_in": f"{me.base_url}/auth/login?{urlencode({'return_to': again})}"}
            res = RedirectResponse(f"{page}{'&' if '?' in page else '?'}{urlencode(q)}", status_code=302)
            res.headers["Cache-Control"] = "no-store"
            return res

        @r.get("/auth/callback", include_in_schema=False)
        async def callback(request: Request) -> Response:
            """Never a JSON body: success → 302 to the stored `return_to`; failure → 303 to the failed page."""
            now = clock().now()
            cookie = request.cookies.get(LOGIN_COOKIE)
            if not cookie:
                return await failed(request, "login_state_missing")
            async with me.app.engine.begin() as c:
                row = (await c.execute(TAKE_LOGIN, {"h": digest(cookie), "now": now})).one_or_none()
            if row is None:
                return await failed(request, "login_state_unknown")  # unknown, expired or already used
            state, nonce, verifier, return_to = row
            q = request.query_params
            if not hmac.compare_digest((q.get("state") or "").encode(), state.encode()):
                return await failed(request, "state_mismatch")
            if q.get("error") or not q.get("code"):
                return await failed(request, "idp_error" if q.get("error") else "code_missing")
            try:
                id_token = await me.oidc.exchange(q["code"], verifier)
                claims = await me.oidc.verify(id_token, nonce=nonce, now=now)
            except OidcError as e:
                return await failed(request, e.reason)
            async with me.app.engine.connect() as c:
                user = (await c.execute(FIND_USER, {"issuer": claims.issuer, "subject": claims.subject})).one_or_none()
            if user is None:
                return await failed(request, "identity_unknown")
            if not user.active:
                return await failed(request, "user_inactive")
            ip, ua = meta(request)
            session, csrf = new_token(), new_token()
            async with me.app.engine.begin() as c:
                old = request.cookies.get(SESSION_COOKIE)
                if old:  # rotation: a session cookie this browser already held ends here
                    await me._end(c, digest(old), now, "rotated")
                await c.execute(INSERT_SESSION, {
                    "h": digest(session), "uid": user.user_id, "csrf": digest(csrf), "now": now,
                    "idle": min(now + me.config.idle, now + me.config.absolute),
                    "absolute": now + me.config.absolute, "ip": ip, "ua": (ua or None) and ua[:512],
                    "sid": claims.sid,
                    "sealed": seal_hint(session, digest(session), id_token) if claims.sid else None})
            await security.emit("login_succeeded", user_id=user.user_id, user_name=user.display_name, ip=ip)
            res = RedirectResponse(return_to, status_code=302)
            age = int(me.config.absolute.total_seconds())  # the cookies never outlive the absolute expiry
            _set(res, SESSION_COOKIE, session, age, httponly=True, samesite="lax")
            _set(res, CSRF_COOKIE, csrf, age, httponly=False, samesite="strict")
            _clear(res, LOGIN_COOKIE, httponly=True, samesite="lax")
            res.headers["Cache-Control"] = "no-store"
            return res

        @r.post("/auth/logout", include_in_schema=False)
        async def logout(request: Request) -> Response:
            """With a live session: CSRF required, the session revoked and its Login-as ended. Always: the cookies
            cleared. 204; or 200 `{"end_session_url"}` when the provider signs out too (note identity-provider §7):
            the page sends the browser there, and the provider ends its own session and tells the other modules."""
            cookie = request.cookies.get(SESSION_COOKIE)
            now = clock().now()
            live = await me._peek(cookie, now) if cookie else None
            hint: str | None = None
            if live is not None:
                me._verify_csrf(request, live)
                async with me.app.engine.begin() as c:
                    hint = open_hint(cookie, live.id_hash, (await c.execute(HINT, {"h": live.id_hash})).scalar())
                    await me._end(c, live.id_hash, now, "logout")
                await security.emit("logout", user_id=live.user_id, ip=meta(request)[0])
            try:
                end = await me.oidc.end_session_url(hint) if live is not None else None
            except OidcError:  # the provider cannot be reached: this module's session has ended all the same
                end = None
            headers = {"Clear-Site-Data": '"cache"', "Cache-Control": "no-store"}
            res = JSONResponse({"end_session_url": end}, headers=headers) if end \
                else Response(status_code=204, headers=headers)
            _clear(res, SESSION_COOKIE, httponly=True, samesite="lax")
            _clear(res, CSRF_COOKIE, httponly=False, samesite="strict")
            return res

        @r.post("/auth/backchannel-logout", include_in_schema=False)
        async def backchannel_logout(request: Request) -> Response:
            """The provider, server to server (Back-Channel Logout 1.0): the sessions of the provider session it
            names end (or, with `sub` alone, every session of that person). No cookie and no CSRF: the signed logout
            token is the proof. 200, or 400 with nothing ended."""
            now = clock().now()
            form = await request.form() if request.headers.get("content-type", "").split(";")[0].strip().lower() \
                == "application/x-www-form-urlencoded" else {}
            token = form.get("logout_token") if hasattr(form, "get") else None
            no_store = {"Cache-Control": "no-store"}
            try:
                if not isinstance(token, str) or not token:
                    raise OidcError("logout_token_missing")
                lt = await me.oidc.verify_logout(token, now=now)
                async with me.app.engine.begin() as c:  # once: the same token again is a replay
                    await c.execute(PURGE_SEEN, {"now": now})
                    first = (await c.execute(SEEN, {"h": digest(f"{me.oidc.settings.issuer}\n{lt.jti}"),
                                                    "until": lt.until})).first()
                if first is None:
                    raise OidcError("logout_token_replayed")
            except OidcError as e:
                await security.emit("backchannel_logout_refused", ip=meta(request)[0], reason=e.reason)
                return JSONResponse({"error": "invalid_request"}, status_code=400, headers=no_store)
            sid, sub = lt.sid, lt.sub
            ended: list[Any] = []
            async with me.app.engine.begin() as c:
                if sid is not None:
                    rows = (await c.execute(BY_SID, {"sid": sid})).all()
                    for row in rows:
                        await me._end(c, row.id_hash, now, "provider_signed_out")
                    for uid in {(row.user_id, row.display_name) for row in rows}:
                        ended.append(security.event_of(
                            "sessions_revoked", user_id=uid[0], user_name=uid[1], reason="provider_signed_out",
                            sessions=sum(1 for row in rows if row.user_id == uid[0])))
                else:
                    user = (await c.execute(FIND_USER, {"issuer": me.oidc.settings.issuer,
                                                        "subject": sub})).one_or_none()
                    if user is not None:
                        await revoke_sessions(c, user.user_id, "provider_signed_out", target_name=user.display_name,
                                              after=ended)
            for e in ended:  # committed: said
                await security.send(e)
            return Response(status_code=200, headers=no_store)

        @r.get("/auth/failed", include_in_schema=False)
        async def failed_page(cid: str = "") -> HTMLResponse:
            """For an API without a web app (the page has its own): says so, the reference to quote, Try again. It
            never redirects by itself."""
            ref = html.escape(cid[:64])
            body = ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
                    "content='width=device-width, initial-scale=1'><title>Sign-in failed</title></head><body>"
                    "<main><h1>Sign-in failed</h1><p>We could not sign you in.</p>"
                    + (f"<p>If you ask for help, quote this reference: <code>{ref}</code></p>" if ref else "")
                    + "<p><a href='/auth/login'>Try again</a></p></main></body></html>")
            return HTMLResponse(body, headers={"Cache-Control": "no-store"})

        return r

    async def _end(self, c: Any, id_hash: str, now: datetime, reason: str) -> None:
        """Revoke one session and end the Login-as it carried (`signed_out`)."""
        row = (await c.execute(REVOKE, {"h": id_hash, "now": now, "reason": reason})).one_or_none()
        if row is not None and row.impersonation_id is not None:
            ended = (await c.execute(END_LOGIN_AS, {"id": row.impersonation_id, "now": now,
                                                    "cause": "signed_out"})).rowcount
            if ended:
                await security.emit("impersonation_ended", session_id=str(row.impersonation_id), cause="signed_out")


def _set(res: Response, name: str, value: str, max_age: int, *, httponly: bool, samesite: str) -> None:
    res.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=httponly, samesite=samesite)


def _clear(res: Response, name: str, *, httponly: bool, samesite: str) -> None:
    res.delete_cookie(name, path="/", secure=True, httponly=httponly, samesite=samesite)
