"""A person changes their own password (docs/design/identity-provider.md §20.5): the provider's /password/change.

The module's "Change password" (the base's `/auth/password`) sends the browser here with its `client_id`, where to
go back to (`return_to`) and where to sign in again (`sign_in`), both absolute and on an origin the client registered
(no open redirect). Without a provider session the browser goes to `sign_in`: the module's sign-in, which comes back
here once signed in.

The page asks for the current password, then the new one twice:
- the current password is checked with bcrypt in a worker thread, and a wrong one counts toward the lockout as a
  failed sign-in does (the person's key and the address's: a stolen session must not make a free guessing page);
- the new one follows the rules of "must change" and the links (length, at most 72 bytes, not the one in use).
Once saved: `changed_at` is now and `must_change` cleared; every other session of the person ends
(`revoke_sessions(password_changed)`: the base's, the provider's, and the modules told by the back-channel), but the
provider session that made the change stays, with the module sessions it signed in; `idp_password_changed`.
"""
from __future__ import annotations

import asyncio
import html
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import text

from uniops_base.identity.provider import pages
from uniops_base.identity.provider.limits import lock_keys
from uniops_base.clock import clock
from uniops_base.identity.provider.crypto import hash_password, verify_password
from uniops_base.identity.provider.password import new_password_refused
from uniops_base.security import emit, send
from uniops_base.identity.sign_in import new_token, origin_of, revoke_sessions, safe_return_to

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider
    from uniops_base.identity.provider.oauth import ProviderClient

WRONG_CURRENT = "The current password is wrong."
CHANGED = "Your password is changed. Your other sign-ins were signed out."

_HASH = text("SELECT password_hash FROM identity_credentials WHERE user_id = :uid")
_SET = text("""UPDATE identity_credentials SET password_hash = :hash, must_change = false, changed_at = :now
WHERE user_id = :uid""")


class ChangePassword:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider

    def _where(self, q: dict[str, str]) -> tuple[ProviderClient, str, str] | None:
        """(the client, back to, sign in again) when the client is known and both are on an origin it registered,
        each as that origin and a plain path (no `//`, no backslash, no control character: `safe_return_to`). A
        `return_to` whose path is not plain goes to the client's home (its origin's `/`); a `sign_in` that is not is
        refused."""
        client = self.p.clients.get(q.get("client_id") or "")
        if client is None:
            return None
        origins = {origin_of(u) for u in client.redirect_uris}

        def split(url: str) -> tuple[str | None, str]:
            origin = origin_of(url)
            if origin is None or not url.lower().startswith(origin):
                return None, ""
            return origin, url[len(origin):] or "/"
        back_origin, back_path = split(q.get("return_to") or "")
        sign_origin, sign_path = split(q.get("sign_in") or "")
        if back_origin not in origins or sign_origin not in origins or safe_return_to(sign_path) != sign_path:
            return None
        return client, f"{back_origin}{safe_return_to(back_path)}", f"{sign_origin}{sign_path}"

    @staticmethod
    def _refused() -> Response:
        return pages.page("Request refused", "<p>Start again from the application.</p>", status=400)

    def _form(self, client: ProviderClient, back: str, q: dict[str, str], csrf: str, *, error: str | None = None,
              status: int = 200) -> Response:
        e, n = html.escape, self.p.settings.limits.password_min_length
        action = f"{self.p.settings.prefix}/password/change?{urlencode(q)}"
        body = (f"<p>for {e(client.name)}</p>"
                + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
                + f"<form method='post' action='{e(action)}'><input type='hidden' name='csrf' value='{e(csrf)}'>"
                "<label for='current'>Current password</label><input id='current' name='current' type='password' "
                "autocomplete='current-password' required autofocus>"
                f"<label for='new'>New password</label><input id='new' name='new' type='password' "
                f"autocomplete='new-password' minlength='{n}' required aria-describedby='rule'>"
                f"<p id='rule'>At least {n} characters.</p>"
                "<label for='again'>The new password again</label><input id='again' name='again' type='password' "
                "autocomplete='new-password' required><button type='submit'>Change password</button></form>"
                f"<p><a href='{e(back)}'>Cancel</a></p>")
        res = pages.page("Change your password", body, status=status)
        pages.set_cookie(res, pages.IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    async def page(self, request: Request) -> Response:
        q = dict(request.query_params)
        where = self._where(q)
        if where is None:
            return self._refused()
        client, back, sign_in = where
        if await self.p._live(request, clock().now()) is None:  # signed in first, then back here (the module's)
            res = RedirectResponse(sign_in, status_code=302)
            res.headers["Cache-Control"] = "no-store"
            return res
        return self._form(client, back, q, new_token())

    async def change(self, request: Request) -> Response:
        now, ip = clock().now(), self.p._ip(request)
        q = dict(request.query_params)
        where = self._where(q)
        if where is None:
            return self._refused()
        client, back, sign_in = where
        form, refused = await self.p.second_step._form(request)  # the same form checks: type, Origin, CSRF
        if form is None:
            assert refused is not None
            return refused
        live = await self.p._live(request, now)
        if live is None:
            e = html.escape
            return pages.page("Signed out", f"<p>Your sign-in has ended. <a href='{e(sign_in)}'>Sign in again</a> to "
                                       "change your password.</p>", status=401)
        uid, name = uuid.UUID(live.person.user_id), live.person.name
        keys = lock_keys(f"user:{uid}", ip)

        async def again(error: str, status: int) -> Response:
            return self._form(client, back, q, new_token(), error=error, status=status)

        locked, reserved = await self.p._reserve(keys, now)
        if locked:
            await emit("idp_password_change_refused", user_id=uid, user_name=name, ip=ip, reason="locked")
            return await again(pages.LOCKED, 429)
        async with self.p.app.engine.connect() as c:
            current_hash = (await c.execute(_HASH, {"uid": uid})).scalar_one_or_none()
        if not await asyncio.to_thread(verify_password, form.get("current") or "", current_hash):
            await emit("idp_password_change_refused", user_id=uid, user_name=name, ip=ip,
                         reason="wrong_current_password")
            if await self.p._failed(keys, uid, name, now, ip):
                return await again(pages.LOCKED, 429)
            return await again(WRONG_CURRENT, 401)
        if await self.p._release(keys, reserved, now):  # locked meanwhile by failures in parallel
            await emit("idp_password_change_refused", user_id=uid, user_name=name, ip=ip, reason="locked")
            return await again(pages.LOCKED, 429)
        new = form.get("new") or ""
        problem = await new_password_refused(new, form.get("again") or "", current_hash,
                                             self.p.settings.limits.password_min_length)
        if problem is not None:
            return await again(problem, 400)
        hashed = await asyncio.to_thread(hash_password, new)
        revoked: list[Any] = []
        async with self.p.app.engine.begin() as c:
            await c.execute(_SET, {"hash": hashed, "uid": uid, "now": now})
            await revoke_sessions(c, uid, "password_changed", target_name=name, keep_idp_sid=live.sid, after=revoked)
        for ev in revoked:  # committed: said
            await send(ev)
        await emit("idp_password_changed", user_id=uid, user_name=name, ip=ip)
        e = html.escape
        return pages.page("Password changed", f"<p role='status'>{e(CHANGED)}</p>"
                                         f"<p><a href='{e(back)}'>Back to {e(client.name)}</a></p>")

    def routes(self, r: APIRouter) -> None:
        r.add_api_route("/password/change", self.page, methods=["GET"], include_in_schema=False)
        r.add_api_route("/password/change", self.change, methods=["POST"], include_in_schema=False)
