"""Signing out of the provider (docs/design/identity-provider.md §7; OpenID Connect RP-Initiated Logout 1.0).

`/end_session` (GET or POST):
- `id_token_hint`: an ID token this provider signed (its signature and issuer are checked; an expired one still names
  who it was for, as the spec allows). Its `aud` is the client; its `sid` the provider session it came from.
- `client_id`: the client, when there is no hint (both given: they must agree).
- `post_logout_redirect_uri`: only one the client registered, exactly; otherwise our own page, never a redirect.
- `state`: given back on that redirect.

The browser's provider session ends at once when the hint names it (the module that sent the browser here held an
ID token from this very session). Without a hint, or with one from another session, the provider asks first
("Sign out of UniOps?", a form of its own with a CSRF token): a link on another site must not sign a person out.
Either way the browser ends on the module's registered page, or on the provider's "You are signed out".

**Back-channel logout** (OpenID Connect Back-Channel Logout 1.0): every module that got a sign-in from an ended
provider session (`identity_provider_session_clients`, written at /token) and registered a `backchannel_logout_uri`
gets a logout token (RS256, `typ: logout+jwt`, `sid`, `sub`, the logout event; no nonce), server to server. The
message is queued in the same transaction that ends the session (`identity_provider_logouts`), tried at once after
it, then every LOGOUT_RETRY_SECONDS by `loop()` up to LOGOUT_TRIES; after the last, `idp_backchannel_failed`. A
module that is down meanwhile keeps that session until its own idle timeout (the limit of §7).
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import html
import json
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from joserfc import jwt
from joserfc.errors import JoseError
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.security import emit
from uniops_base.identity.sign_in import new_token, origin_of

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider
    from uniops_base.identity.provider.oauth import ProviderClient

SIGNED_OUT = "You are signed out of UniOps. You can close this tab."
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
WAKE_DELAY = 1.0  # seconds: after "Sign out everywhere" or a deactivation, before the loop sends
_log = logging.getLogger(__name__)
# the modules to tell, for the sessions that just ended (only those with a back-channel URI are queued)
_QUEUE = text("""INSERT INTO identity_provider_logouts (sid, client_id, user_id, cause, created_at, next_at, tries)
SELECT sc.sid, sc.client_id, sc.user_id, :cause, :now, :now, 0 FROM identity_provider_session_clients sc
WHERE sc.sid = ANY(:sids) AND sc.client_id = ANY(:clients)""")
_FORGET = text("DELETE FROM identity_provider_session_clients WHERE sid = ANY(:sids)")
# claimed by one process (SKIP LOCKED): its next try is set before it is sent, so a crash mid-send retries later
_CLAIM = text("""UPDATE identity_provider_logouts SET tries = tries + 1, next_at = :next
WHERE id IN (SELECT id FROM identity_provider_logouts
             WHERE delivered_at IS NULL AND gave_up_at IS NULL AND next_at <= :now
                 AND (CAST(:sids AS text[]) IS NULL OR sid = ANY(CAST(:sids AS text[])))
             ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED)
RETURNING id, sid, client_id, user_id, cause, tries,
    (SELECT display_name FROM identity_users u WHERE u.user_id = identity_provider_logouts.user_id) AS name""")
_DELIVERED = text("UPDATE identity_provider_logouts SET delivered_at = :now, last_error = NULL WHERE id = :id")
_FAILED = text("UPDATE identity_provider_logouts SET last_error = :error WHERE id = :id")
_GAVE_UP = text("UPDATE identity_provider_logouts SET gave_up_at = :now, last_error = :error WHERE id = :id")
_PURGE = text("DELETE FROM identity_provider_logouts WHERE created_at < :before AND "
              "(delivered_at IS NOT NULL OR gave_up_at IS NOT NULL)")
_END_LIVE = text("""UPDATE identity_provider_sessions SET ended_at = :now, end_cause = :cause
WHERE id_hash = :h AND ended_at IS NULL
RETURNING sid, user_id, (SELECT display_name FROM identity_users u WHERE u.user_id = identity_provider_sessions.user_id)
    AS name""")


def _home(client: ProviderClient) -> str | None:
    """The module's own home page (its first redirect URI's origin): "Stay signed in" goes back there."""
    return f"{o}/" if (o := origin_of(client.redirect_uris[0])) else None


class Hint:
    """What a valid id_token_hint says."""

    def __init__(self, client_id: str, sid: str | None, sub: str | None) -> None:
        self.client_id, self.sid, self.sub = client_id, sid, sub


_END_ALL = text("""UPDATE identity_provider_sessions SET ended_at = :now, end_cause = :cause
WHERE user_id = :uid AND ended_at IS NULL AND sid IS DISTINCT FROM CAST(:keep AS text) RETURNING sid""")
# why the base ended all of a person's sessions → the provider sessions' end cause (note §6)
_CAUSES = {"signed_out_everywhere": "everywhere", "user_deactivated": "deactivated",
           "password_changed": "password_changed"}


class Logout:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider
        self._client: httpx.AsyncClient | None = None
        self._wake: asyncio.Event | None = None

    async def everywhere(self, c: Any, user_id: Any, reason: str, now: datetime, *,
                         keep_idp_sid: str | None = None) -> None:
        """The base's `revoke_sessions` hook: "Sign out everywhere" and deactivation end the person's provider
        sessions too, in the same transaction, and their modules are told (the loop, woken, sends them once that
        transaction has committed). Not for `provider_signed_out`: that message came from a provider. Whatever the
        reason, the person's sign-ins still waiting (on the e-mailed code, on "choose a new password") end too: a
        cookie taken before must not finish one afterwards (co's review)."""
        from uniops_base.identity.provider.links import end_pending
        await end_pending(c, user_id, now)
        cause = _CAUSES.get(reason)
        if cause is None:
            return
        sids = list((await c.execute(_END_ALL, {"uid": user_id, "now": now, "cause": cause,
                                                "keep": keep_idp_sid})).scalars())
        if not sids:
            return
        await self.queue(c, sids, cause, now)
        await emit("idp_session_ended", user_id=user_id, cause=cause, sessions=len(sids))
        if self._wake is not None:
            self._wake.set()

    # the back-channel ───────────────────────────────────────────────────────────────────────────────────────────────
    async def queue(self, c: Any, sids: Iterable[str], cause: str, now: datetime) -> None:
        """In the transaction that ends these provider sessions: their modules' logouts, to send after it."""
        sids = list(sids)
        if not sids:
            return
        told = [cl.client_id for cl in self.p.clients.values() if cl.backchannel_logout_uri]
        await c.execute(_QUEUE, {"sids": sids, "clients": told, "cause": cause, "now": now})
        await c.execute(_FORGET, {"sids": sids})

    def token(self, client_id: str, sid: str, sub: str, now: datetime) -> str:
        from joserfc import jwt as _jwt

        from uniops_base.identity.sign_in import new_token as _jti
        key = self.p.keys.current(now)
        iat = int(now.timestamp())
        return _jwt.encode({"alg": "RS256", "kid": key.kid, "typ": "logout+jwt"},
                           {"iss": self.p.settings.issuer, "aud": client_id, "iat": iat, "exp": iat + 120,
                            "jti": _jti(), "sub": sub, "sid": sid, "events": {LOGOUT_EVENT: {}}}, key.private)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(transport=self.p.settings.backchannel_transport, follow_redirects=False,
                                             timeout=self.p.settings.limits.logout_timeout.total_seconds())
        return self._client

    async def deliver(self, sids: Iterable[str] | None = None) -> int:
        """Send what is due (every process may run it: each message is claimed by one). The number delivered.
        `sids`: only those sessions' (a sign-out sends its own at once; anyone else's backlog is the loop's)."""
        lim, now = self.p.settings.limits, clock().now()
        await self.p.keys.fresh(now)  # the logout tokens are signed with the current key
        async with self.p.app.engine.begin() as c:
            await c.execute(_PURGE, {"before": now - timedelta(days=7)})
            rows = (await c.execute(_CLAIM, {"now": now, "next": now + lim.logout_retry,
                                             "sids": list(sids) if sids is not None else None})).all()
        sent = await asyncio.gather(*(self._send(row, now) for row in rows))
        return sum(sent)

    async def _send(self, row: Any, now: datetime) -> bool:
        client = self.p.clients.get(row.client_id)
        error: str | None = None
        if client is None or not client.backchannel_logout_uri:
            error = "the module no longer has a back-channel logout URI"
        else:
            try:
                res = await self._http().post(client.backchannel_logout_uri,
                                              data={"logout_token": self.token(row.client_id, row.sid,
                                                                               str(row.user_id), now)},
                                              headers={"Cache-Control": "no-store"})
                if res.status_code not in (200, 204):
                    error = f"HTTP {res.status_code}"
            except httpx.HTTPError as e:
                error = type(e).__name__
        async with self.p.app.engine.begin() as c:
            if error is None:
                await c.execute(_DELIVERED, {"id": row.id, "now": now})
                return True
            last = row.tries >= self.p.settings.limits.logout_tries
            await c.execute(_GAVE_UP if last else _FAILED, {"id": row.id, "now": now, "error": error[:200]})
        _log.warning("back-channel logout to %s, try %d: %s", row.client_id, row.tries, error)
        if last:
            await emit("idp_backchannel_failed", user_id=row.user_id, user_name=row.name, client_id=row.client_id,
                         tries=row.tries,
                         reason=error, cause=row.cause)
        return False

    async def loop(self, stop: asyncio.Event) -> None:
        """Retries until `stop`: every LOGOUT_RETRY_SECONDS (a failure of one round never ends the loop)."""
        wait = self.p.settings.limits.logout_retry.total_seconds()
        self._wake = wake = asyncio.Event()
        while not stop.is_set():
            try:
                await self.deliver()
            except Exception:  # noqa: BLE001 — the next round tries again
                _log.exception("back-channel logout round failed")
            stopping = asyncio.ensure_future(stop.wait())
            woken = asyncio.ensure_future(wake.wait())
            done, pending = await asyncio.wait({stopping, woken}, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if woken in done and not stop.is_set():
                wake.clear()
                await asyncio.sleep(WAKE_DELAY)  # the waking transaction commits first (else: the next round)
        self._wake = None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # /end_session ───────────────────────────────────────────────────────────────────────────────────────────────────

    def _dropped(self, value: str) -> bool:
        """A well-formed hint for this issuer whose kid is no longer published: a module whose sessions outlive the
        provider's KEY_KEEP holds one. It proves nothing (it cannot be verified), so it counts as no hint: the person
        is asked, as without one. A bad signature under a key still published is not this."""
        parts = value.split(".")
        if len(parts) != 3:
            return False
        try:
            header, claims = (json.loads(base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))) for x in parts[:2])
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(header, dict) or not isinstance(claims, dict) or header.get("alg") != "RS256":
            return False
        kid = header.get("kid")
        published = {k.get("kid") for k in self.p.keys.published(clock().now())}
        return isinstance(kid, str) and kid not in published and claims.get("iss") == self.p.settings.issuer

    def hint(self, value: str) -> Hint | None | bool:
        """The hint, when this provider signed it (any key it publishes: a module may hold a hint signed before a
        rotation) and it names one client; False for a hint under a key no longer published (`_dropped`: no hint);
        else None. The caller has read the ring (`keys.fresh`)."""
        if self._dropped(value):
            return False
        try:
            tok = jwt.decode(value, self.p.keys.keyset(clock().now()), algorithms=["RS256"])
        except (JoseError, ValueError):
            return None
        c = tok.claims
        aud = c.get("aud")
        aud = aud[0] if isinstance(aud, list) and len(aud) == 1 else aud
        if c.get("iss") != self.p.settings.issuer or not isinstance(aud, str) or aud not in self.p.clients:
            return None
        sid, sub = c.get("sid"), c.get("sub")
        return Hint(aud, sid if isinstance(sid, str) else None, sub if isinstance(sub, str) else None)

    async def _params(self, request: Request) -> tuple[dict[str, str], bool]:
        from uniops_base.identity.provider.endpoints import _FORM, _single
        if request.method == "POST":
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM:
                return {}, True
            return _single((await request.form()).multi_items())
        return _single(request.query_params.multi_items())

    def _where(self, params: dict[str, str]) -> tuple[ProviderClient | None, str | None, Hint | None, str | None]:
        """(the client, the redirect after, the hint, an error): an error is shown on our page, never redirected."""
        hint = None
        if params.get("id_token_hint"):
            said = self.hint(params["id_token_hint"])
            if said is None:
                return None, None, None, "The sign-out request carries a sign-in this provider did not give."
            hint = said or None  # False: under a dropped key, as if there were no hint (the person is asked)
        client_id = params.get("client_id") or (hint.client_id if hint else None)
        if hint is not None and params.get("client_id") and params["client_id"] != hint.client_id:
            return None, None, None, "The sign-out request names two applications."
        client = self.p.clients.get(client_id or "")
        if client_id and client is None:
            return None, None, None, "The sign-out request names an unknown application."
        after = params.get("post_logout_redirect_uri")
        if after:
            if client is None or after not in client.post_logout_redirect_uris:
                return None, None, None, "The sign-out request asks to go back to a page the application did not " \
                                         "register."
            if params.get("state"):
                after += ("&" if "?" in after else "?") + urlencode({"state": params["state"]})
        return client, after, hint, None

    def _done(self, after: str | None) -> Response:
        from uniops_base.identity.provider.endpoints import IDP_COOKIE, IDP_CSRF_COOKIE, _page
        res: Response = RedirectResponse(after, status_code=302, headers={"Cache-Control": "no-store"}) if after \
            else _page("Signed out", f"<p role='status'>{html.escape(SIGNED_OUT)}</p>")
        res.delete_cookie(IDP_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        res.delete_cookie(IDP_CSRF_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return res

    async def end(self, request: Request, client: ProviderClient | None, after: str | None) -> Response:
        """This browser's provider session ends (when it has one), then the browser goes on."""
        from uniops_base.identity.provider.endpoints import IDP_COOKIE
        from uniops_base.identity.sign_in import digest
        now, cookie = clock().now(), request.cookies.get(IDP_COOKIE)
        if cookie:
            async with self.p.app.engine.begin() as c:
                row = (await c.execute(_END_LIVE, {"h": digest(cookie), "now": now, "cause": "signed_out"})).first()
                if row is not None:
                    await self.queue(c, [row.sid], "signed_out", now)
            if row is not None:
                await self.deliver([row.sid])
                await emit("idp_session_ended", user_id=row.user_id, user_name=row.name, ip=self.p._ip(request),
                             cause="signed_out",
                             client_id=client.client_id if client else None)
        return self._done(after)

    def _ask(self, client: ProviderClient | None, params: dict[str, str], csrf: str) -> Response:
        from uniops_base.identity.provider.endpoints import _page
        e, prefix = html.escape, self.p.settings.prefix
        keep = {k: v for k, v in params.items() if k in ("id_token_hint", "client_id", "post_logout_redirect_uri",
                                                         "state")}
        body = ((f"<p>{e(client.name)} asks to sign you out.</p>" if client else "")
                + "<p>You will be signed out of UniOps in this browser.</p>"
                + f"<form method='post' action='{e(prefix)}/end_session/confirm'>"
                f"<input type='hidden' name='csrf' value='{e(csrf)}'>"
                f"<input type='hidden' name='request' value='{e(urlencode(keep))}'>"
                "<button type='submit'>Sign out</button></form>"
                + (f"<p><a href='{e(home)}'>Stay signed in</a> and go back to {e(client.name)}.</p>"
                   if client and (home := _home(client)) else "<p>To stay signed in, close this tab.</p>"))
        return _page("Sign out of UniOps?", body)

    def routes(self, r: APIRouter) -> None:
        me = self

        async def end_session(request: Request) -> Response:
            from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _page, _set
            params, bad = await me._params(request)
            if bad:
                return _page("Sign-out request refused", "<p>This sign-out request is not valid.</p>", status=400)
            await me.p.keys.fresh(clock().now())  # the hint is checked against every published key
            client, after, hint, error = me._where(params)
            if error is not None:
                return _page("Sign-out request refused", f"<p>{html.escape(error)}</p>", status=400)
            live = await me.p._live(request, clock().now())
            if live is None:
                return me._done(after)  # nothing to end
            if hint is not None and hint.sid is not None and hmac.compare_digest(hint.sid, live.sid):
                return await me.end(request, client, after)
            csrf = new_token()
            res = me._ask(client, params, csrf)
            _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
            return res

        async def confirm(request: Request) -> Response:
            from urllib.parse import parse_qsl

            from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _FORM, _page, _single
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM:
                return _page("Sign-out refused", "<p>Start again from the application.</p>", status=400)
            form, repeated = _single((await request.form()).multi_items())
            h = request.headers
            source = origin_of(h.get("origin")) if h.get("origin") is not None else origin_of(h.get("referer"))
            token, cookie = form.get("csrf") or "", request.cookies.get(IDP_CSRF_COOKIE) or ""
            if source != me.p.settings.origin or not token or not hmac.compare_digest(token.encode(), cookie.encode()):
                return _page("Sign-out refused", "<p>This form did not come from this page. Start again from the "
                             "application.</p>", status=403)
            params, repeated_in = _single(parse_qsl(form.get("request", ""), keep_blank_values=True))
            await me.p.keys.fresh(clock().now())
            client, after, _hint, error = me._where(params)
            if repeated or repeated_in or error is not None:
                return _page("Sign-out request refused", f"<p>{html.escape(error or 'Start again.')}</p>", status=400)
            return await me.end(request, client, after)

        r.add_api_route("/end_session", end_session, methods=["GET", "POST"], include_in_schema=False)
        r.add_api_route("/end_session/confirm", confirm, methods=["POST"], include_in_schema=False)
