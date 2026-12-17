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
"""
from __future__ import annotations

import hmac
import html
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from joserfc import jwt
from joserfc.errors import JoseError
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.identity.sign_in import _event, new_token, origin_of

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider
    from uniops_base.identity.provider.oauth import ProviderClient

SIGNED_OUT = "You are signed out of UniOps. You can close this tab."
_END_LIVE = text("""UPDATE identity_provider_sessions SET ended_at = :now, end_cause = :cause
WHERE id_hash = :h AND ended_at IS NULL
RETURNING sid, user_id, (SELECT display_name FROM identity_users u WHERE u.user_id = identity_provider_sessions.user_id)
    AS name""")


class Hint:
    """What a valid id_token_hint says."""

    def __init__(self, client_id: str, sid: str | None, sub: str | None) -> None:
        self.client_id, self.sid, self.sub = client_id, sid, sub


class Logout:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider

    def hint(self, value: str) -> Hint | None:
        """The hint, when this provider signed it (any of its keys) and it names one client; else None."""
        try:
            tok = jwt.decode(value, self.p.settings.key.private, algorithms=["RS256"])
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
            hint = self.hint(params["id_token_hint"])
            if hint is None:
                return None, None, None, "The sign-out request carries a sign-in this provider did not give."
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
                await _event("idp_session_ended", user_id=row.user_id, user_name=row.name, ip=self.p._ip(request), cause="signed_out",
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
                "<button type='submit'>Sign out</button></form>")
        return _page("Sign out of UniOps?", body)

    def routes(self, r: APIRouter) -> None:
        me = self

        async def end_session(request: Request) -> Response:
            from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _page, _set
            params, bad = await me._params(request)
            if bad:
                return _page("Sign-out request refused", "<p>This sign-out request is not valid.</p>", status=400)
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
            client, after, _hint, error = me._where(params)
            if repeated or repeated_in or error is not None:
                return _page("Sign-out request refused", f"<p>{html.escape(error or 'Start again.')}</p>", status=400)
            return await me.end(request, client, after)

        r.add_api_route("/end_session", end_session, methods=["GET", "POST"], include_in_schema=False)
        r.add_api_route("/end_session/confirm", confirm, methods=["POST"], include_in_schema=False)
