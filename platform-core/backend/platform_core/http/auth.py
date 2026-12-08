"""Sign-in routes, the cookie Principal and the request context (CORE §4.8 *Sign-in routes*, *Session and actor*,
*Cookies*; contract §8.3–§8.4, §9).

Stage 1 scope: the cookie strategy only (no Bearer, no API key: those answer ``auth.ambiguous`` when they come
with a cookie, and ``auth.required`` otherwise). Refusals are PlatformErrors rendered by the one Problem Details
handler (``problems.py``), so they carry the same shape and correlation id as every other route.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.auditing import AuditSink
from platform_core.identity import (Csrf, LiveSession, LoginState, OidcClient, OidcError, Pkce, Sessions, client_ip,
                                    digest, new_token)
from platform_core.kernel import Actor, ActorKind, Clock, ExecutionContext, Locale, Origin, PlatformError

from .problems import correlation_id_of

SESSION_COOKIE = "__Host-session"
CSRF_COOKIE = "__Host-csrf"
LOGIN_COOKIE = "__Host-login"
CSRF_HEADER = "X-CSRF-Token"
KIND_HEADER = "X-Request-Kind"
MAX_RETURN_TO = 2000


@dataclass(frozen=True)
class AuthSettings:
    base_url: str
    allowed_origins: tuple[str, ...] = ()
    login_ttl: timedelta = timedelta(minutes=10)
    failed_path: str = "/auth/failed"


def safe_return_to(value: str | None) -> str:
    """A relative path, or ``/`` (CORE §4.8): one leading ``/``, not ``//`` or ``/\\``, no scheme or host, no
    control character, at most 2 000 characters after NFC normalisation."""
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


class RequestContexts:
    """One ExecutionContext per request: the actor, an accepted or new correlation id, the platform clock."""

    def __init__(self, clock: Clock, locale: Locale):
        self.clock = clock
        self.locale = locale

    def __call__(self, request: Request, actor: Actor) -> ExecutionContext:
        return ExecutionContext(actor=actor, correlation_id=correlation_id_of(request), causation_id=None,
                                clock=self.clock, locale=self.locale, origin=Origin.REQUEST)


def auth_required() -> PlatformError:
    return PlatformError("auth.required", status=401)


def user_actor(session: LiveSession) -> Actor:
    return Actor(id=str(session.user_id), name=session.display_name, kind=ActorKind.USER)


class ActorTags:
    """``X-Actor`` (contract §8.2): the first 16 lowercase hex characters of HMAC-SHA256(key, kind ":" id). No
    session id, issuer or subject enters it, so one actor has one tag across sessions and re-sign-ins. The key is
    one deployment-wide secret shared by every service behind the origin."""

    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("actor_tag_key needs at least 32 bytes")
        self._key = key

    def __call__(self, actor: Actor) -> str:
        msg = f"{actor.kind.value}:{actor.id}".encode()
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()[:16]


class Principal:
    """Resolves the actor of an authenticated route (CORE §4.8 step 4)."""

    def __init__(self, sessions: Sessions, csrf: Csrf, contexts: RequestContexts, tags: ActorTags):
        self.sessions = sessions
        self.csrf = csrf
        self.contexts = contexts
        self.tags = tags

    async def resolve(self, request: Request) -> tuple[Actor, LiveSession]:
        cookie = request.cookies.get(SESSION_COOKIE)
        if cookie and "authorization" in request.headers:
            raise PlatformError("auth.ambiguous", status=401)  # no precedence rule (X-12)
        if not cookie:
            raise auth_required()
        now = self.contexts.clock.now()
        session = await self.sessions.peek(cookie, now)  # read first: a refused request never extends the session
        if session is None:
            raise auth_required()
        actor = user_actor(session)
        request.state.actor_tag = self.tags(actor)  # resolved: every answer from here on carries X-Actor
        self.verify_csrf(request, session)
        if request.headers.get(KIND_HEADER, "").lower() != "background":
            session = await self.sessions.extend(session, now)
            if session is None:
                request.state.actor_tag = None
                raise auth_required()
        return user_actor(session), session

    def verify_csrf(self, request: Request, session: LiveSession) -> None:
        self.csrf.verify(method=request.method, csrf_hash=session.csrf_hash, token=request.headers.get(CSRF_HEADER),
                         cookie=request.cookies.get(CSRF_COOKIE), origin=request.headers.get("origin"),
                         referer=request.headers.get("referer"))

    def dependency(self) -> Callable[[Request], Awaitable[ExecutionContext]]:
        """A FastAPI dependency giving the request's ExecutionContext for the signed-in user."""
        async def current(request: Request) -> ExecutionContext:
            actor, _ = await self.resolve(request)
            return self.contexts(request, actor)
        return current


def _set_cookie(res: Response, name: str, value: str, max_age: int, *, httponly: bool, samesite: str) -> None:
    res.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=httponly, samesite=samesite)


def _clear_cookie(res: Response, name: str, *, httponly: bool, samesite: str) -> None:
    res.delete_cookie(name, path="/", secure=True, httponly=httponly, samesite=samesite)


FIND_USER = """SELECT u.id, u.display_name FROM platform.external_identity e
JOIN platform."user" u ON u.id = e.user_id AND u.active AND u.deleted_at IS NULL
WHERE e.issuer = :issuer AND e.subject = :subject"""
TAKE_LOGIN = """UPDATE platform.login_state SET used_at = :now
WHERE id_hash = :h AND used_at IS NULL AND expires_at > :now
RETURNING state, nonce, code_verifier, return_to"""
PURGE_LOGIN = "DELETE FROM platform.login_state WHERE expires_at < :before"


def auth_router(*, oidc: OidcClient, principal: Principal, sink: AuditSink, engine: AsyncEngine,
                settings: AuthSettings) -> APIRouter:
    """``/auth/login``, ``/auth/callback``, ``POST /auth/logout`` (``GET`` → 405). ``principal`` is the one the
    app's authenticated routes use, so both read the same sessions, CSRF origins and clock."""
    router = APIRouter()
    sessions, csrf, contexts = principal.sessions, principal.csrf, principal.contexts

    def meta(request: Request) -> tuple[str | None, str | None]:
        return client_ip(request.client.host if request.client else None), request.headers.get("user-agent")

    async def failed(request: Request, reason: str) -> Response:
        ctx = contexts(request, Actor.anonymous())
        ip, ua = meta(request)
        await sink.security(ctx, "login_failed", ip=ip, user_agent=ua, safe_meta={"reason": reason})
        res = RedirectResponse(f"{settings.failed_path}?{urlencode({'cid': ctx.correlation_id})}", status_code=303)
        _clear_cookie(res, LOGIN_COOKIE, httponly=True, samesite="lax")
        res.headers["Cache-Control"] = "no-store"
        return res

    @router.get("/auth/login", include_in_schema=False)
    async def login(request: Request, return_to: str | None = None) -> Response:
        now = contexts.clock.now()
        cookie, state, nonce, pkce = new_token(), secrets.token_urlsafe(32), secrets.token_urlsafe(32), Pkce.new()
        try:
            url = await oidc.authorization_url(state=state, nonce=nonce, pkce=pkce)
        except OidcError as exc:
            return await failed(request, exc.reason)
        async with engine.begin() as conn:
            await conn.execute(text(PURGE_LOGIN), {"before": now - timedelta(days=1)})
            await conn.execute(insert(LoginState.__table__).values(
                id_hash=digest(cookie), state=state, nonce=nonce, code_verifier=pkce.verifier,
                return_to=safe_return_to(return_to), created_at=now, expires_at=now + settings.login_ttl))
        res = RedirectResponse(url, status_code=302)
        _set_cookie(res, LOGIN_COOKIE, cookie, int(settings.login_ttl.total_seconds()), httponly=True,
                    samesite="lax")
        res.headers["Cache-Control"] = "no-store"
        return res

    @router.get("/auth/callback", include_in_schema=False)
    async def callback(request: Request) -> Response:
        """Never a JSON body: success → 302 to the stored ``return_to``; failure → 303 ``/auth/failed?cid=``."""
        now = contexts.clock.now()
        cookie = request.cookies.get(LOGIN_COOKIE)
        if not cookie:
            return await failed(request, "login_state_missing")
        async with engine.begin() as conn:
            row = (await conn.execute(text(TAKE_LOGIN), {"h": digest(cookie), "now": now})).one_or_none()
        if row is None:
            return await failed(request, "login_state_unknown")
        state, nonce, verifier, return_to = row
        q = request.query_params
        if not hmac.compare_digest((q.get("state") or "").encode(), state.encode()):
            return await failed(request, "state_mismatch")
        if q.get("error") or not q.get("code"):
            return await failed(request, "idp_error" if q.get("error") else "code_missing")
        try:
            claims = await oidc.verify(await oidc.exchange(q["code"], verifier), nonce=nonce, now=now)
        except OidcError as exc:
            return await failed(request, exc.reason)
        async with engine.connect() as conn:
            user = (await conn.execute(text(FIND_USER), {"issuer": claims.issuer,
                                                         "subject": claims.subject})).one_or_none()
        if user is None:
            return await failed(request, "identity_unknown")
        user_id, display_name = user
        ctx = contexts(request, Actor(id=str(user_id), name=display_name, kind=ActorKind.USER))
        ip, ua = meta(request)
        new = await sessions.open(ctx, user_id, ip=ip, user_agent=ua, replaces=request.cookies.get(SESSION_COOKIE))
        res = RedirectResponse(return_to, status_code=302)
        _set_cookie(res, SESSION_COOKIE, new.session, new.max_age, httponly=True, samesite="lax")
        _set_cookie(res, CSRF_COOKIE, new.csrf, new.max_age, httponly=False, samesite="strict")
        _clear_cookie(res, LOGIN_COOKIE, httponly=True, samesite="lax")
        res.headers["Cache-Control"] = "no-store"
        return res

    @router.post("/auth/logout", include_in_schema=False)
    async def logout(request: Request) -> Response:
        """With a valid session: CSRF required, the session is revoked. Always: cookies cleared, 204."""
        cookie = request.cookies.get(SESSION_COOKIE)
        session = await sessions.peek(cookie, contexts.clock.now()) if cookie else None
        if session is not None:
            principal.verify_csrf(request, session)
            ip, ua = meta(request)
            await sessions.logout(contexts(request, user_actor(session)), session, ip=ip, user_agent=ua)
        res = Response(status_code=204, headers={"Clear-Site-Data": '"cache"', "Cache-Control": "no-store"})
        _clear_cookie(res, SESSION_COOKIE, httponly=True, samesite="lax")
        _clear_cookie(res, CSRF_COOKIE, httponly=False, samesite="strict")
        return res

    return router
