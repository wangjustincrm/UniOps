"""The provider's endpoints (docs/design/identity-provider.md §3, §5.1, §6; slice 1: password only, one key).

    provider = IdentityProvider(ProviderSettings(issuer="https://host/idp", clients=[...], key=SigningKey.from_file(p)))
    provider.bind(app); provider.mount(api)

Under the issuer's path (here `/idp`): `/.well-known/openid-configuration`, `/jwks`, `/authorize`, `/login` (the
sign-in page), `/token`, `/userinfo`; `/code` (second_step.py) and `/end_session` (logout.py).

- **Database work never runs inside Authlib** (oauth.py): each endpoint loads what the hooks read first and writes what
  they queued after. `/authorize` stores the new code BEFORE the redirect leaves; if it cannot, the person gets an
  error page, never a redirect carrying a code that was not stored.
- **/authorize** (GET, or POST with a form): `response_type=code` only; S256 PKCE, `state` and `nonce` required; the `openid` scope required;
  `request`, `request_uri` and any `response_mode` but `query` refused. An error before the redirect URI is known to be
  the client's is the provider's own page (400), never a redirect. `prompt=none` without a usable provider session
  answers `login_required` to the redirect URI and never shows a page; `prompt=login` and `max_age` ask for the
  password again.
- **/token**: `client_secret_basic` only. A code is claimed (used) atomically, and only once its client has proven its
  secret; a second use revokes the access tokens the first gave.
- **The provider session** (`__Host-idp`, separate from every module's session) is a server-side row keyed by the
  cookie's SHA-256; 2 h idle / 12 h absolute; a deactivated person's session ends at its next use. The `__Host-`
  prefix requires `Path=/`: the cookie is the provider host's, sent only to that host.
- **The sign-in page** is server-rendered, without a script. CSRF: the deployment's `Origin` (or `Referer`) and a
  double-submit token (`__Host-idp-csrf` cookie = form field). Every failure says the same thing. The password check
  runs in a worker thread, never on the event loop.
- **Security events** (§9): `idp_sign_in_succeeded`, `idp_sign_in_failed` (with its reason), `idp_client_refused`
  (with its reason): never a password, a secret, a code or a token.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import html
import logging
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

from authlib.oauth2 import OAuth2Error
from authlib.oidc.core.errors import LoginRequiredError
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.jobs import Background
from uniops_base.identity.provider import models as _models  # noqa: F401  (registers the provider's tables)
from uniops_base.identity.provider.crypto import SigningKey, hash_password, needs_rehash, verify_password
from uniops_base.identity.provider.oauth import (SCOPES, HookContext, IssuedCode, Person, ProviderClient,
                                                 ProviderRequest, build_server, run_with, user_info)
from uniops_base.identity.provider.limits import ProviderLimits
from uniops_base.identity.provider.logout import Logout
from uniops_base.identity.provider.mail import Mailer
from uniops_base.identity.provider.keys import KeyRing
from uniops_base.identity.provider.change import ChangePassword
from uniops_base.identity.provider.links import PasswordLinks, recovery_changed
from uniops_base.identity.provider.password import PasswordStep
from uniops_base.identity.provider.second_step import SecondStep
from uniops_base.security import emit
from uniops_base.identity.sign_in import (client_ip, digest, new_token, on_email_changed, on_recovery_changed, on_revoke_all,
                                         origin_of)
from uniops_base.network import network_of

if TYPE_CHECKING:
    from uniops_base.app import BaseApp

LOCKED = "Too many attempts. Try again later or ask an administrator."
IDP_COOKIE = "__Host-idp"
IDP_CSRF_COOKIE = "__Host-idp-csrf"
WRONG = "Email or password is wrong."
_FORM = "application/x-www-form-urlencoded"
_log = logging.getLogger(__name__)
_HOSTED: weakref.WeakKeyDictionary[Any, IdentityProvider] = weakref.WeakKeyDictionary()


def hosted_provider(app: Any) -> IdentityProvider | None:
    """The provider bound to this app, where one is hosted."""
    return _HOSTED.get(app)
# Referrer-Policy same-origin, NOT no-referrer: with no-referrer a browser sends `Origin: null` on the page's own form
# POST (Fetch: the request's referrer policy decides the serialised origin), and the sign-in's origin check refuses
# every browser (12-17, found in Chromium; a client like curl sends what it is told). same-origin: the full referrer to
# the provider itself, nothing to any other site.
_PAGE_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"}


@dataclass(frozen=True)
class ProviderSettings:
    """`issuer`: the provider's https URL (its path is where the endpoints are mounted). `clients`: the first-party
    modules (§4), from the hosting application's configuration."""
    issuer: str
    clients: tuple[ProviderClient, ...]
    # the signing key: the only one (no key_encryption_key), or the ring's first (keys.py), so its tokens stay good
    key: SigningKey | None = None
    limits: ProviderLimits = field(default_factory=ProviderLimits)  # every number of the sign-in (limits.py)
    mailer: Mailer | None = None  # the e-mailed code (second_step.py); needed where IDENTITY_EMAIL_CODE is on
    # DEV ONLY: where the hosting application shows the mails it did not send (the code page links it, with a banner)
    outbox_url: str | None = None
    # how the back-channel logouts reach the modules (None: the network; the tests give their own)
    backchannel_transport: Any = None
    code_ttl: timedelta = timedelta(seconds=60)
    id_token_ttl: timedelta = timedelta(minutes=5)
    access_token_ttl: timedelta = timedelta(minutes=5)
    # set: the keys live in the database, encrypted with it, and rotate (keys.py); never logged
    key_encryption_key: bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.key is None and self.key_encryption_key is None:
            raise ValueError("the provider needs a signing key, or a key-encryption key for its key ring")
        p = urlsplit(self.issuer)
        if p.scheme != "https" or not p.hostname or p.query or p.fragment or self.issuer.endswith("/"):
            raise ValueError("the provider's issuer must be an https URL without a query, a fragment or a final /")
        ids = [c.client_id for c in self.clients]
        if len(set(ids)) != len(ids):
            raise ValueError("two provider clients share an id")

    @property
    def prefix(self) -> str:
        return urlsplit(self.issuer).path

    @property
    def origin(self) -> str:
        o = origin_of(self.issuer)
        assert o is not None
        return o


@dataclass(frozen=True)
class _Live:
    id_hash: str
    sid: str
    person: Person
    auth_time: datetime
    amr: tuple[str, ...]


_PEEK = text("""SELECT s.id_hash, s.sid, s.user_id, s.auth_time, s.amr, u.display_name, u.email, u.active
FROM identity_provider_sessions s JOIN identity_users u ON u.user_id = s.user_id
WHERE s.id_hash = :h AND s.ended_at IS NULL AND s.idle_expires_at > :now AND s.absolute_expires_at > :now""")
_TOUCH = text("""UPDATE identity_provider_sessions SET last_seen_at = :now,
    idle_expires_at = LEAST(:idle_until, absolute_expires_at) WHERE id_hash = :h AND ended_at IS NULL""")
_END = text("""UPDATE identity_provider_sessions SET ended_at = :now, end_cause = :cause
WHERE id_hash = :h AND ended_at IS NULL""")
_INSERT_SESSION = text("""INSERT INTO identity_provider_sessions (id_hash, sid, user_id, auth_time, amr, created_at,
    last_seen_at, idle_expires_at, absolute_expires_at, ip, user_agent)
VALUES (:h, :sid, :uid, :now, :amr, :now, :now, :idle, :absolute, :ip, :ua)""")
# by login first (unique), else by an e-mail that only one person has
_FIND_PERSON = text("""SELECT u.user_id, u.display_name, u.email, u.active, c.password_hash,
    lower(u.login) = lower(:name) AS by_login
FROM identity_users u LEFT JOIN identity_credentials c ON c.user_id = u.user_id
WHERE lower(u.login) = lower(:name) OR lower(u.email) = lower(:name) ORDER BY by_login DESC LIMIT 2""")
_LOCKED = text("""SELECT key FROM identity_provider_locks
WHERE key = ANY(:keys) AND until > :now AND unlocked_at IS NULL""")
_KEY_LOCK = text("SELECT pg_advisory_xact_lock(4243, hashtext(:key))")  # 4243: the lockout's own space
_RESERVE = text("INSERT INTO identity_provider_failures (key, at) VALUES (:key, :now) RETURNING id")
_DROP_RESERVED = text("DELETE FROM identity_provider_failures WHERE id = ANY(:ids)")
_COUNT_FAILURES = text("SELECT count(*) FROM identity_provider_failures WHERE key = :key AND at > :since")
_CLEAR_FAILURES = text("DELETE FROM identity_provider_failures WHERE key = :key")
_PURGE_FAILURES = text("DELETE FROM identity_provider_failures WHERE at < :before")
_LOCK = text("""INSERT INTO identity_provider_locks (key, user_id, locked_at, until)
VALUES (:key, :uid, :now, :until)""")
_INSERT_CODE = text("""INSERT INTO identity_provider_codes (code_hash, client_id, user_id, sid, redirect_uri, scope,
    nonce, code_challenge, code_challenge_method, auth_time, amr, created_at, expires_at)
VALUES (:h, :client_id, :uid, :sid, :redirect_uri, :scope, :nonce, :challenge, :method, :auth_time, :amr, :now,
    :expires)""")
_PURGE_CODES = text("DELETE FROM identity_provider_codes WHERE expires_at < :before")
_CLAIM_CODE = text("""UPDATE identity_provider_codes c SET used_at = :now FROM identity_users u
WHERE c.code_hash = :h AND c.client_id = :client_id AND c.used_at IS NULL AND c.expires_at > :now
    AND u.user_id = c.user_id
RETURNING c.user_id, c.sid, c.redirect_uri, c.scope, c.nonce, c.code_challenge, c.code_challenge_method,
    c.auth_time, c.amr, u.display_name, u.email, u.active""")
_USED_CODE = text("""SELECT 1 FROM identity_provider_codes
WHERE code_hash = :h AND client_id = :client_id AND used_at IS NOT NULL""")
_REVOKE_FROM_CODE = text("""UPDATE identity_provider_tokens SET revoked_at = :now
WHERE code_hash = :h AND revoked_at IS NULL""")
_MARK_REUSED = text("""UPDATE identity_provider_codes SET reused_at = :now
WHERE code_hash = :h AND client_id = :client_id AND reused_at IS NULL""")
_CODE_REUSED = text("SELECT reused_at IS NOT NULL FROM identity_provider_codes WHERE code_hash = :h FOR UPDATE")
_REHASH = text("UPDATE identity_credentials SET password_hash = :h WHERE user_id = :uid")
_INSERT_TOKEN = text("""INSERT INTO identity_provider_tokens (token_hash, code_hash, client_id, user_id, scope,
    created_at, expires_at) VALUES (:h, :code_hash, :client_id, :uid, :scope, :now, :expires)""")
_SESSION_CLIENT = text("""INSERT INTO identity_provider_session_clients (sid, client_id, user_id, first_at, last_at)
VALUES (:sid, :client_id, :uid, :now, :now) ON CONFLICT (sid, client_id) DO UPDATE SET last_at = :now""")
_PURGE_TOKENS = text("DELETE FROM identity_provider_tokens WHERE expires_at < :before")
_FIND_TOKEN = text("""SELECT u.user_id, u.display_name, u.email, t.scope
FROM identity_provider_tokens t JOIN identity_users u ON u.user_id = t.user_id
WHERE t.token_hash = :h AND t.revoked_at IS NULL AND t.expires_at > :now AND u.active""")


class _CodeReused(Exception):
    pass


class IdentityProvider:
    def __init__(self, settings: ProviderSettings) -> None:
        self.settings = settings
        self.clients = {c.client_id: c for c in settings.clients}
        self.server = build_server()
        self._app: BaseApp | None = None
        self.background: Background | None = None  # the running process's tasks (from start() to end())
        # where the sign-in form may post: the provider itself, and the clients' callbacks (a browser applies
        # form-action to the redirect that follows the POST too: with 'self' alone, a module on another host would
        # never receive its code); an injected form cannot send the password anywhere else
        origins = sorted({o for c in settings.clients for u in c.redirect_uris if (o := origin_of(u))})
        self.form_action = " ".join(["'self'", *origins])
        self.second_step = SecondStep(self)
        self.password = PasswordStep(self)
        self.change = ChangePassword(self)
        self.links = PasswordLinks(self)
        self.logout = Logout(self)
        self.keys = KeyRing(self)

    def bind(self, app: BaseApp) -> None:
        self._app = app
        _HOSTED[app] = self  # the identity module's admin routes find it here (admin.py: the password links)
        self.second_step.check()
        held: list[Background] = []

        async def start() -> None:  # the back-channel retries (logout.py), one loop per process
            await self.keys.fresh(clock().now())  # the ring in order (its first key) before the first request
            bg = Background()
            bg.spawn(self.logout.loop(bg.stop), name="idp-backchannel")
            held.append(bg)
            self.background = bg

        async def end() -> None:
            self.background = None
            while held:
                await held.pop().drain()
            await self.logout.close()
        app.startup.append(start)
        app.shutdown.append(end)
        on_revoke_all(app.engine, self.logout.everywhere)  # "Sign out everywhere" and deactivation (§7)
        on_recovery_changed(app.engine, recovery_changed)  # a new e-mail address or sign-in name (links.py)
        on_email_changed(app.engine, self.links.tell_old_address)  # the old address is told (links.py)

    @property
    def app(self) -> BaseApp:
        if self._app is None:
            raise RuntimeError("IdentityProvider used before bind()")
        return self._app

    def mount(self, api: FastAPI) -> None:
        api.include_router(self.router(), prefix=self.settings.prefix)

    # pieces ────────────────────────────────────────────────────────────────────────────────────────────────────────

    def _ctx(self, now: datetime, **kw: Any) -> HookContext:
        s = self.settings
        return HookContext(issuer=s.issuer, key=self.keys.current(now), now=int(now.timestamp()),
                           id_token_ttl=int(s.id_token_ttl.total_seconds()),
                           access_token_ttl=int(s.access_token_ttl.total_seconds()), **kw)

    def _ip(self, request: Request) -> str | None:
        net = network_of(request.scope, self.app.network).ip
        return client_ip(str(net) if net is not None else None)

    async def _live(self, request: Request, now: datetime) -> _Live | None:
        """The provider session of this browser, moved forward; None when there is none (a deactivated person's ends
        here)."""
        cookie = request.cookies.get(IDP_COOKIE)
        if not cookie:
            return None
        h = digest(cookie)
        async with self.app.engine.begin() as c:
            row = (await c.execute(_PEEK, {"h": h, "now": now})).one_or_none()
            if row is None:
                return None
            if not row.active:
                await c.execute(_END, {"h": h, "now": now, "cause": "inactive"})
                return None
            await c.execute(_TOUCH, {"h": h, "now": now, "idle_until": now + self.settings.limits.session_idle})
        return _Live(h, row.sid, Person(str(row.user_id), row.display_name, row.email), row.auth_time, tuple(row.amr))

    def _oauth_request(self, request: Request, path: str, query: dict[str, str], form: dict[str, str],
                       method: str) -> ProviderRequest:
        # Authlib refuses a non-https URI; behind the proxy the socket's is http: the issuer's is the one to use
        uri = f"{self.settings.issuer}{path}" + (f"?{urlencode(query)}" if query else "")
        return ProviderRequest(method, uri, request.headers, query, form)

    async def _refused(self, request: Request, reason: str, client_id: str | None) -> None:
        await emit("idp_client_refused", ip=self._ip(request), reason=reason,
                     client_id=(client_id or "")[:100] or None)

    def _error_redirect(self, e: OAuth2Error, params: dict[str, str]) -> Response:
        q = {"error": e.error}
        if e.description:
            q["error_description"] = e.description
        if params.get("state"):
            q["state"] = params["state"]
        q["iss"] = self.settings.issuer  # RFC 9207: errors too
        sep = "&" if "?" in (e.redirect_uri or "") else "?"
        return RedirectResponse(f"{e.redirect_uri}{sep}{urlencode(q)}", status_code=302,
                                headers={"Cache-Control": "no-store"})

    # /authorize, and the end of a sign-in ──────────────────────────────────────────────────────────────────────────

    async def _authorize(self, request: Request, params: dict[str, str], live: _Live | None, *,
                         fresh: bool = False) -> Response:
        """Validate the request (Authlib), then: an error → to the client when its redirect URI is known, else our
        page; no usable session → the sign-in page (or `login_required` with `prompt=none`); else a code, stored
        before the redirect leaves. `fresh`: the person has just signed in (prompt=login and max_age are met)."""
        now = clock().now()
        await self.keys.fresh(now)
        client = self.clients.get(params.get("client_id") or "")
        ctx = self._ctx(now, client=client, person=live.person if live else None, sid=live.sid if live else None)
        req = self._oauth_request(request, "/authorize", params, {}, "GET")
        try:
            grant = run_with(ctx, lambda: self.server.get_consent_grant(req, end_user=ctx.person))
        except OAuth2Error as e:
            if not e.redirect_uri:
                await self._refused(request, "unknown_client" if client is None else e.error, params.get("client_id"))
                return _page("Sign-in request refused", "<p>This sign-in request is not valid, and the application "
                             "that sent it could not be told.</p>" f"<p><code>{html.escape(e.error)}</code></p>",
                             status=400)
            return self._error_redirect(e, params)

        if not fresh:
            stale = live is not None and _too_old(params.get("max_age"), live.auth_time, now)
            if live is None or stale or "login" in (params.get("prompt") or "").split():
                if "none" in (params.get("prompt") or "").split():
                    return self._error_redirect(LoginRequiredError(redirect_uri=req.payload.redirect_uri), params)
                return RedirectResponse(f"{self.settings.prefix}/login?{urlencode(params)}", status_code=302,
                                        headers={"Cache-Control": "no-store"})

        assert live is not None
        response = run_with(ctx, lambda: self.server.create_authorization_response(req, grant_user=live.person,
                                                                                    grant=grant))
        try:
            async with self.app.engine.begin() as c:
                await c.execute(_PURGE_CODES, {"before": now - timedelta(days=1)})
                for n in ctx.new_codes:
                    await c.execute(_INSERT_CODE, {
                        "h": digest(n.code), "client_id": n.client_id, "uid": n.user_id, "sid": n.sid,
                        "redirect_uri": n.redirect_uri, "scope": n.scope, "nonce": n.nonce,
                        "challenge": n.code_challenge, "method": n.code_challenge_method, "auth_time": live.auth_time,
                        "amr": list(live.amr), "now": now, "expires": now + self.settings.code_ttl})
        except Exception:  # noqa: BLE001 — the code was not stored: it must not leave
            _log.exception("could not store an authorization code")
            return _page("Sign-in could not finish", "<p>Something went wrong on our side. Try again from the "
                         "application.</p>", status=500)
        response.headers["Cache-Control"] = "no-store"
        return response

    # the lockout (§5.3): an attempt is counted BEFORE its password is checked, one key at a time (an advisory lock
    # per key), so parallel requests cannot all read "not locked" and then each run its bcrypt check: at most the
    # limit's attempts per window are ever checked
    async def _reserve(self, keys: list[str], now: datetime) -> tuple[set[str], list[int]]:
        """(the keys that refuse this attempt, the rows reserving it). A key refuses when it is locked, or when this
        attempt would be over its limit (the attempts before it are still being checked)."""
        cfg = self.settings.limits
        async with self.app.engine.begin() as c:
            for key in sorted(keys):  # one order for every request: no deadlock
                await c.execute(_KEY_LOCK, {"key": key})
            await c.execute(_PURGE_FAILURES, {"before": now - timedelta(days=1)})
            locked = set((await c.execute(_LOCKED, {"keys": keys, "now": now})).scalars())
            if locked:
                return locked, []
            ids = [(await c.execute(_RESERVE, {"key": key, "now": now})).scalar_one() for key in keys]
            over = {key for key in keys
                    if (await c.execute(_COUNT_FAILURES, {"key": key, "since": now - cfg.window})).scalar_one()
                    > (cfg.address_limit if key.startswith("ip:") else cfg.account_limit)}
            if over:
                await c.execute(_DROP_RESERVED, {"ids": ids})
                return over, []
            return set(), ids

    async def _release(self, keys: list[str], ids: list[int], now: datetime) -> set[str]:
        """The attempt was not a guess that failed (the right password): its reservation goes. The keys locked
        meanwhile (by attempts that failed in parallel): they refuse it all the same."""
        async with self.app.engine.begin() as c:
            for key in sorted(keys):
                await c.execute(_KEY_LOCK, {"key": key})
            await c.execute(_DROP_RESERVED, {"ids": ids})
            return set((await c.execute(_LOCKED, {"keys": keys, "now": now})).scalars())

    async def _failed(self, keys: list[str], user_id: Any, user_name: str | None, now: datetime,
                      ip: str | None) -> bool:
        """The attempt failed: its reservation is the failure. A key at its limit within the window (and not locked
        yet) is locked for `lock_for`, and its failures go: after the lock the count starts again. True when this
        failure locked the account or the address."""
        cfg = self.settings.limits
        locked_now: list[str] = []
        async with self.app.engine.begin() as c:
            for key in sorted(keys):
                await c.execute(_KEY_LOCK, {"key": key})
            already = set((await c.execute(_LOCKED, {"keys": keys, "now": now})).scalars())
            for key in keys:
                limit = cfg.address_limit if key.startswith("ip:") else cfg.account_limit
                if key not in already and (await c.execute(
                        _COUNT_FAILURES, {"key": key, "since": now - cfg.window})).scalar_one() >= limit:
                    await c.execute(_LOCK, {"key": key, "uid": user_id if key.startswith("user:") else None,
                                            "now": now, "until": now + cfg.lock_for})
                    await c.execute(_CLEAR_FAILURES, {"key": key})
                    locked_now.append(key)
        for key in locked_now:
            await emit("idp_account_locked" if not key.startswith("ip:") else "idp_address_locked",
                         user_id=user_id if key.startswith("user:") else None,
                         user_name=user_name if key.startswith("user:") else None, ip=ip, by="limit",
                         until=(now + cfg.lock_for).isoformat())
        return bool(locked_now)

    # the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

    async def _open(self, request: Request, params: dict[str, str], user_id: Any, person: Person, client_id: str,
                    now: datetime, ip: str | None, amr: tuple[str, ...], *, rehashed: str | None = None,
                    checked: bool = False) -> Response:
        """The sign-in worked (the password, and the code where the second step is on): the provider session, then the
        client's request answered. First, unless `checked`, a password that must change asks for a new one (§5.1)."""
        if not checked:
            if rehashed is not None:  # the new hash is kept even when the person stops at the next page
                async with self.app.engine.begin() as c:
                    await c.execute(_REHASH, {"h": rehashed, "uid": user_id})
                rehashed = None
            why = await self.password.needed(user_id, person, now, ip)
            client = self.clients.get(client_id)
            if why is not None and client is not None:
                return await self.password.start(user_id, client, params, amr, now, why)
        cookie_value, sid, cfg = new_token(), new_token(), self.settings.limits
        async with self.app.engine.begin() as c:
            await c.execute(_CLEAR_FAILURES, {"key": f"user:{user_id}"})  # a sign-in that works starts the count again
            if rehashed is not None:
                await c.execute(_REHASH, {"h": rehashed, "uid": user_id})
            old = request.cookies.get(IDP_COOKIE)
            if old:  # rotation: the session this browser held ends here
                await c.execute(_END, {"h": digest(old), "now": now, "cause": "rotated"})
            await c.execute(_INSERT_SESSION, {
                "h": digest(cookie_value), "sid": sid, "uid": user_id, "now": now, "amr": list(amr),
                "idle": min(now + cfg.session_idle, now + cfg.session_absolute),
                "absolute": now + cfg.session_absolute, "ip": ip,
                "ua": (request.headers.get("user-agent") or None) and request.headers["user-agent"][:512]})
        await emit("idp_sign_in_succeeded", user_id=user_id, user_name=person.name, ip=ip, client_id=client_id,
                     amr="pwd+email_code" if "mfa" in amr else "pwd")
        live = _Live(digest(cookie_value), sid, person, now, amr)
        res = await self._authorize(request, params, live, fresh=True)
        _set(res, IDP_COOKIE, cookie_value, int(cfg.session_absolute.total_seconds()), samesite="lax")
        res.delete_cookie(IDP_CSRF_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return res

    def discovery(self) -> dict[str, Any]:
        i = self.settings.issuer
        return {
            "issuer": i, "authorization_endpoint": f"{i}/authorize", "token_endpoint": f"{i}/token",
            "userinfo_endpoint": f"{i}/userinfo", "jwks_uri": f"{i}/jwks", "end_session_endpoint": f"{i}/end_session",
            "response_types_supported": ["code"], "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code"], "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"], "scopes_supported": list(SCOPES),
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "code_challenge_methods_supported": ["S256"], "prompt_values_supported": ["none", "login"],
            "claims_supported": ["sub", "iss", "aud", "exp", "iat", "auth_time", "nonce", "amr", "sid", "name",
                                 "email", "email_verified"],
            "request_parameter_supported": False, "request_uri_parameter_supported": False,
            "authorization_response_iss_parameter_supported": True,
            "backchannel_logout_supported": True, "backchannel_logout_session_supported": True,
        }

    def router(self) -> APIRouter:
        r = APIRouter(tags=["identity provider"])
        me = self

        @r.get("/.well-known/openid-configuration", include_in_schema=False)
        async def discovery() -> JSONResponse:
            return JSONResponse(me.discovery(), headers={"Cache-Control": "public, max-age=300"})

        @r.get("/jwks", include_in_schema=False)
        async def jwks() -> JSONResponse:
            now = clock().now()
            await me.keys.fresh(now)
            return JSONResponse({"keys": me.keys.published(now)}, headers={"Cache-Control": "public, max-age=300"})

        @r.api_route("/authorize", methods=["GET", "POST"], include_in_schema=False)
        async def authorize(request: Request) -> Response:
            """GET with the query, or POST with a form body (OIDC Core 3.1.2.1: both MUST be supported); a POST with
            a query as well, or any other body, is refused (which values would count is not something to guess). A
            POST from another site carries no SameSite=Lax cookie: it finds no provider session and asks for the
            password."""
            if request.method == "POST":
                if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM \
                        or request.url.query:
                    return _page("Sign-in request refused", "<p>This sign-in request is not valid.</p>", status=400)
                params, repeated = _single((await request.form()).multi_items())
            else:
                params, repeated = _single(request.query_params.multi_items())
            if repeated:
                return _page("Sign-in request refused", "<p>This sign-in request is not valid (a parameter is "
                             "repeated).</p>", status=400)
            return await me._authorize(request, params, await me._live(request, clock().now()))

        @r.get("/login", include_in_schema=False)
        async def login_page(request: Request) -> Response:
            params, repeated = _single(request.query_params.multi_items())
            client = me.clients.get(params.get("client_id") or "")
            if client is None or repeated:
                return _page("Sign-in request refused", "<p>Start again from the application.</p>", status=400)
            csrf = new_token()
            res = _login_page(me.settings.prefix, client.name, params, csrf, error=None, form_action=me.form_action)
            _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
            return res

        @r.post("/login", include_in_schema=False)
        async def login(request: Request) -> Response:
            now = clock().now()
            ip = me._ip(request)
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM:
                return _page("Sign-in refused", "<p>Start again from the application.</p>", status=400)
            form, repeated = _single((await request.form()).multi_items())
            params, repeated_in = _single(parse_qsl(form.get("authorize", ""), keep_blank_values=True))
            client = me.clients.get(params.get("client_id") or "")
            h = request.headers
            source = origin_of(h.get("origin")) if h.get("origin") is not None else origin_of(h.get("referer"))
            token, cookie = form.get("csrf") or "", request.cookies.get(IDP_CSRF_COOKIE) or ""
            if source != me.settings.origin or not token or not hmac.compare_digest(token.encode(), cookie.encode()):
                await emit("idp_sign_in_failed", ip=ip, reason="csrf")
                return _page("Sign-in refused", "<p>This form did not come from this page. Start again from the "
                             "application.</p>", status=403)
            if client is None or repeated or repeated_in:
                return _page("Sign-in request refused", "<p>Start again from the application.</p>", status=400)

            name, password = (form.get("login") or "").strip()[:255], form.get("password") or ""
            async with me.app.engine.connect() as c:
                rows = (await c.execute(_FIND_PERSON, {"name": name})).all() if name else []
            row = rows[0] if rows and (rows[0].by_login or len(rows) == 1) else None
            account = f"user:{row.user_id}" if row is not None else "name:" + digest(name.lower())
            keys = [account, *([f"ip:{ip}"] if ip else [])]

            def again(message: str, status: int) -> Response:
                csrf = new_token()
                res = _login_page(me.settings.prefix, client.name, params, csrf, error=message, login=name,
                                  status=status, form_action=me.form_action)
                _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
                return res

            def refused(locked: set[str]) -> Any:
                return emit("idp_sign_in_failed", user_id=row.user_id if row is not None else None,
                              user_name=row.display_name if row is not None else None, ip=ip,
                              reason="locked", locked="account" if account in locked else "address",
                              client_id=client.client_id)

            locked, reserved = await me._reserve(keys, now)
            if locked:  # the same words for every account; the password is not looked at (one dummy check: timing)
                await asyncio.to_thread(verify_password, password, None)
                await refused(locked)
                return again(LOCKED, 429)
            # always one bcrypt check (100-300 ms of CPU), in a worker thread: on the event loop it would stop every
            # other request of this process for as long
            ok = await asyncio.to_thread(verify_password, password, row.password_hash if row is not None else None)
            reason = ("unknown_name" if row is None else "no_password" if row.password_hash is None
                      else "wrong_password" if not ok else "user_inactive" if not row.active else None)
            if reason is not None:
                await emit("idp_sign_in_failed", user_id=row.user_id if row is not None else None,
                             user_name=row.display_name if row is not None else None, ip=ip,
                             reason=reason, client_id=client.client_id)
                if reason == "user_inactive":  # the right password: nothing guessed, nothing counted (the same
                    await me._release(keys, reserved, now)  # database work as a failure's: no faster answer)
                    return again(WRONG, 401)
                if await me._failed(keys, row.user_id if row is not None else None,
                                    row.display_name if row is not None else None, now, ip):
                    return again(LOCKED, 429)  # this failure set the lock
                return again(WRONG, 401)
            locked = await me._release(keys, reserved, now)
            if locked:  # locked by attempts that failed in parallel: the right password is refused all the same
                await refused(locked)
                return again(LOCKED, 429)

            # a hash below today's cost is made again now (the password is at hand only here): the dummy check for a
            # name nobody has costs today's, so the answer's time tells nothing once every hash has it
            rehashed = await asyncio.to_thread(hash_password, password) if needs_rehash(row.password_hash) else None
            person = Person(str(row.user_id), row.display_name, row.email)
            if me.second_step.on():  # the e-mailed code before the session (§5.2)
                if rehashed is not None:
                    async with me.app.engine.begin() as c:
                        await c.execute(_REHASH, {"h": rehashed, "uid": row.user_id})
                return await me.second_step.start(request, row.user_id, person, client, params, now, ip)
            return await me._open(request, params, row.user_id, person, client.client_id, now, ip, ("pwd",),
                                  rehashed=rehashed)

        @r.post("/token", include_in_schema=False)
        async def token(request: Request) -> Response:
            now = clock().now()
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM:
                return _oauth_json({"error": "invalid_request", "error_description": "a form body is required"}, 400)
            form, repeated = _single((await request.form()).multi_items())
            if repeated:
                return _oauth_json({"error": "invalid_request", "error_description": "a parameter is repeated"}, 400)
            client_id, secret = _basic(request.headers.get("authorization"))
            client = me.clients.get(client_id or "")
            authenticated = client is not None and client.check_client_secret(secret or "")
            if not authenticated:
                await me._refused(request, "no_basic_auth" if client_id is None else
                                  "unknown_client" if client is None else "wrong_secret",
                                  client_id or form.get("client_id"))
            issued: IssuedCode | None = None
            code = form.get("code") or ""
            if authenticated and client is not None and code and form.get("grant_type") == "authorization_code":
                h = digest(code)
                async with me.app.engine.begin() as c:  # once, and only for the client that proved its secret
                    row = (await c.execute(_CLAIM_CODE, {"h": h, "client_id": client.client_id,
                                                         "now": now})).one_or_none()
                    reused = row is None and (await c.execute(_USED_CODE, {"h": h, "client_id": client.client_id})
                                              ).first() is not None
                    if reused:  # the row is marked under its lock first: the first redemption's tokens, if not
                        # stored yet, are then refused when they would be (below)
                        await c.execute(_MARK_REUSED, {"h": h, "client_id": client.client_id, "now": now})
                        await c.execute(_REVOKE_FROM_CODE, {"h": h, "now": now})
                if reused:
                    await me._refused(request, "code_reused", client.client_id)
                if row is not None and row.active:
                    issued = IssuedCode(code, client.client_id, Person(str(row.user_id), row.display_name, row.email),
                                        row.sid, row.redirect_uri, row.scope, row.nonce, row.code_challenge,
                                        row.code_challenge_method, int(row.auth_time.timestamp()), tuple(row.amr))
            await me.keys.fresh(now)
            ctx = me._ctx(now, client=client, code=issued)
            req = me._oauth_request(request, "/token", {}, form, "POST")
            response = run_with(ctx, lambda: me.server.create_token_response(req))
            try:
                async with me.app.engine.begin() as c:
                    await c.execute(_PURGE_TOKENS, {"before": now - timedelta(days=1)})
                    if ctx.new_tokens and (await c.execute(_CODE_REUSED, {"h": digest(code)})).scalar():
                        raise _CodeReused  # redeemed again since it was claimed: this answer never leaves
                    if ctx.new_tokens and issued is not None:  # this module now has a sign-in from that session
                        await c.execute(_SESSION_CLIENT, {"sid": issued.sid, "client_id": issued.client_id,
                                                          "uid": issued.person.user_id, "now": now})
                    for t in ctx.new_tokens:
                        await c.execute(_INSERT_TOKEN, {
                            "h": digest(t.access_token), "code_hash": digest(code), "client_id": t.client_id,
                            "uid": t.user_id, "scope": t.scope, "now": now,
                            "expires": now + timedelta(seconds=t.expires_in)})
            except _CodeReused:
                return _oauth_json({"error": "invalid_grant", "error_description": "the code was used twice"}, 400)
            except Exception:  # noqa: BLE001 — a token that was not stored must not leave
                _log.exception("could not store an access token")
                return _oauth_json({"error": "server_error"}, 500)
            response.headers["Cache-Control"] = "no-store"
            return response

        async def userinfo(request: Request) -> Response:
            auth = request.headers.get("authorization") or ""
            scheme, _, value = auth.partition(" ")
            row = None
            if scheme.lower() == "bearer" and value.strip():
                async with me.app.engine.connect() as c:
                    row = (await c.execute(_FIND_TOKEN, {"h": digest(value.strip()),
                                                         "now": clock().now()})).one_or_none()
            if row is None:
                return JSONResponse({"error": "invalid_token"}, status_code=401, headers={
                    "WWW-Authenticate": 'Bearer error="invalid_token"', "Cache-Control": "no-store"})
            info = user_info(Person(str(row.user_id), row.display_name, row.email), row.scope)
            return JSONResponse(dict(info), headers={"Cache-Control": "no-store"})

        r.add_api_route("/userinfo", userinfo, methods=["GET", "POST"], include_in_schema=False)
        me.second_step.routes(r)  # /code, /code/resend (second_step.py)
        me.password.routes(r)  # /password (password.py)
        me.change.routes(r)  # /password/change (change.py)
        me.links.routes(r)  # /password/set (links.py)
        me.logout.routes(r)  # /end_session, /end_session/confirm (logout.py)
        return r


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _single(items: Any) -> tuple[dict[str, str], bool]:
    """The parameters, and whether one was given twice (RFC 6749 §3.1: refused; which value would count is not
    something to guess)."""
    out: dict[str, str] = {}
    repeated = False
    for k, v in items:
        repeated = repeated or k in out
        out.setdefault(k, v)
    return out, repeated


def _too_old(max_age: str | None, auth_time: datetime, now: datetime) -> bool:
    if max_age is None or max_age == "":
        return False
    try:
        seconds = int(max_age)
    except ValueError:
        return True  # unreadable: ask again rather than accept an old sign-in
    return seconds < 0 or (now - auth_time).total_seconds() > seconds


def _basic(header: str | None) -> tuple[str | None, str | None]:
    """RFC 6749 §2.3.1: Basic over the form-encoded id and secret."""
    if not header or not header.lower().startswith("basic "):
        return None, None
    try:
        raw = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None, None
    cid, sep, secret = raw.partition(":")
    if not sep:
        return None, None
    return unquote_plus(cid), unquote_plus(secret)


def _oauth_json(body: dict, status: int) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _set(res: Response, name: str, value: str, max_age: int, *, samesite: str) -> None:
    res.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite=samesite)


_STYLE = ("body{font-family:system-ui,sans-serif;background:#f5f6f8;color:#1f2933;margin:0}"
          "main{max-width:360px;margin:12vh auto;background:#fff;border:1px solid #dde1e6;border-radius:8px;"
          "padding:28px}h1{font-size:20px;margin:0 0 16px}label{display:block;font-size:14px;margin:12px 0 4px}"
          "input{width:100%;box-sizing:border-box;padding:8px;border:1px solid #c1c7cd;border-radius:4px;"
          "font-size:14px}button{margin-top:20px;width:100%;padding:9px;border:0;border-radius:4px;"
          "background:#0f62fe;color:#fff;font-size:14px;cursor:pointer}.err{color:#a2191f;font-size:14px}"
          "p{font-size:14px}button.secondary{background:#fff;color:#0f62fe;border:1px solid #0f62fe}")


def _page(title: str, body: str, *, status: int = 200) -> HTMLResponse:
    t = html.escape(title)
    return HTMLResponse("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
                        f"content='width=device-width, initial-scale=1'><title>{t}</title><style>{_STYLE}</style>"
                        f"</head><body><main><h1>{t}</h1>{body}</main></body></html>",
                        status_code=status, headers=dict(_PAGE_HEADERS))


def _login_page(prefix: str, client_name: str, params: dict[str, str], csrf: str, *, error: str | None,
                form_action: str, login: str = "", status: int = 200) -> HTMLResponse:
    e = html.escape
    body = (f"<p>to {e(client_name)}</p>"
            + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
            + f"<form method='post' action='{e(prefix)}/login'>"
            f"<input type='hidden' name='csrf' value='{e(csrf)}'>"
            f"<input type='hidden' name='authorize' value='{e(urlencode(params))}'>"
            f"<label for='login'>Email or user name</label><input id='login' name='login' value='{e(login)}' "
            "autocomplete='username' required autofocus>"
            "<label for='password'>Password</label><input id='password' name='password' type='password' "
            "autocomplete='current-password' required>"
            "<button type='submit'>Sign in</button></form>"
            f"<p><a href='{e(prefix)}/forgot?{e(urlencode(params))}'>Forgot password?</a></p>")
    res = _page("Sign in", body, status=status)
    res.headers["Content-Security-Policy"] += f"; form-action {form_action}"
    return res
