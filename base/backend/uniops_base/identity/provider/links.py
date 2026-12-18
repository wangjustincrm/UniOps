"""One-time "set your password" links (docs/design/identity-provider.md §5.4).

A link is made by an administrator's "Send a password link" (admin.py; later "Forgot password") and mailed
through the provider's Mailer (kind PASSWORD_LINK). Only the SHA-256 of its secret is stored. It works once, for
PASSWORD_LINK_SECONDS (30 min), and a newer link for the same person replaces it.

The pages, at the provider:
- `GET <prefix>/password/set?t=<secret>`: a live link puts its secret in the `__Host-idp-link` cookie and sends the
  browser on to the same address without it, so the secret leaves the address bar and the history. Nothing is used
  up by a GET: a mail scanner opening the link spends nothing.
- `GET <prefix>/password/set`: the form, the new password twice (the rules of password.py: length, 72 bytes, not the
  password in use).
- `POST <prefix>/password/set`: sets it (a person with no password yet gets one), clears "must change", ends the link
  and the person's other live links, and ends every session of the person, as "Sign out everywhere" does. Then the
  page says to sign in from the application: the link signs nobody in.
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.identity.provider.crypto import hash_password
from uniops_base.identity.provider.mail import PASSWORD_LINK
from uniops_base.identity.provider.password import new_password_form, new_password_refused
from uniops_base.identity.sign_in import _event, digest, new_token, revoke_sessions

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider

_log = logging.getLogger(__name__)
LINK_COOKIE = "__Host-idp-link"
DEAD = ("This link does not work any more: it was used, replaced by a newer one, or it expired. Ask your "
        "administrator for a new one.")

_END_LIVE = text("""UPDATE identity_provider_password_links SET ended_at = :now, ended_cause = :cause
WHERE user_id = :uid AND ended_at IS NULL AND expires_at > :now""")
_FIND = text("""SELECT l.id, l.user_id, l.kind, u.display_name, u.active, c.password_hash
FROM identity_provider_password_links l JOIN identity_users u ON u.user_id = l.user_id
LEFT JOIN identity_credentials c ON c.user_id = l.user_id
WHERE l.token_hash = :h AND l.ended_at IS NULL AND l.expires_at > :now""")
_USE = text("""UPDATE identity_provider_password_links SET ended_at = :now, ended_cause = 'used'
WHERE id = :id AND ended_at IS NULL AND expires_at > :now""")
_SET = text("""INSERT INTO identity_credentials (user_id, password_hash, must_change, changed_at)
VALUES (:uid, :hash, false, :now)
ON CONFLICT (user_id) DO UPDATE SET password_hash = :hash, must_change = false, changed_at = :now""")


class PasswordLinks:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider

    async def send(self, to: str, secret: str) -> bool:
        """The mail (never logged: the link is in it). False when it could not be sent."""
        minutes = int(self.p.settings.limits.password_link_ttl.total_seconds() // 60)
        try:
            assert self.p.settings.mailer is not None
            await self.p.settings.mailer.send(
                to, "Set your UniOps password",
                f"Open this link to set your UniOps password:\n\n{self.p.settings.issuer}/password/set?t={secret}\n\n"
                f"It works once, for {minutes} minutes. If you did not expect it, tell your administrator.",
                kind=PASSWORD_LINK)
            return True
        except Exception as e:  # noqa: BLE001 — never the message (the link is in it)
            _log.error("could not send a password link: %s", type(e).__name__)
            return False

    # the pages ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _dead(self) -> Response:
        from uniops_base.identity.provider.endpoints import _page
        res = _page("Set your password", f"<p class='err' role='alert'>{html.escape(DEAD)}</p>", status=400)
        res.delete_cookie(LINK_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return res

    def _form(self, name: str, *, error: str | None = None, status: int = 200) -> Response:
        from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _page, _set
        csrf, e = new_token(), html.escape
        body = (f"<p>for {e(name)}</p>" + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
                + new_password_form(f"{self.p.settings.prefix}/password/set", csrf,
                                    self.p.settings.limits.password_min_length, "Set password"))
        res = _page("Set your password", body, status=status)
        res.headers["Content-Security-Policy"] += f"; form-action {self.p.form_action}"
        _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    async def _live(self, secret: str, now: datetime) -> Any:
        if not secret:
            return None
        async with self.p.app.engine.connect() as c:
            row = (await c.execute(_FIND, {"h": digest(secret), "now": now})).first()
        return row if row is not None and row.active else None

    async def open(self, request: Request) -> Response:
        from uniops_base.identity.provider.endpoints import _set
        now, given = clock().now(), request.query_params.get("t")
        if given is not None:  # from the mail: into the cookie, out of the address
            if await self._live(given, now) is None:
                return self._dead()
            res = RedirectResponse(f"{self.p.settings.prefix}/password/set", status_code=303)
            # Lax: the mail's link is a navigation from another site, and its redirect must carry the cookie
            _set(res, LINK_COOKIE, given, int(self.p.settings.limits.password_link_ttl.total_seconds()),
                 samesite="lax")
            res.headers["Cache-Control"] = "no-store"
            res.headers["Referrer-Policy"] = "no-referrer"
            return res
        row = await self._live(request.cookies.get(LINK_COOKIE) or "", now)
        return self._dead() if row is None else self._form(row.display_name)

    async def set(self, request: Request) -> Response:
        from uniops_base.identity.provider.endpoints import _page
        now, ip = clock().now(), self.p._ip(request)
        form, refused = await self.p.second_step._form(request)  # the same form checks: type, Origin, CSRF
        if form is None:
            assert refused is not None
            return refused
        row = await self._live(request.cookies.get(LINK_COOKIE) or "", now)
        if row is None:
            return self._dead()
        new = form.get("new") or ""
        problem = await new_password_refused(new, form.get("again") or "", row.password_hash,
                                             self.p.settings.limits.password_min_length)
        if problem is not None:
            return self._form(row.display_name, error=problem, status=400)
        hashed = await asyncio.to_thread(hash_password, new)
        async with self.p.app.engine.begin() as c:
            if not (await c.execute(_USE, {"id": row.id, "now": now})).rowcount:  # once
                return self._dead()
            await c.execute(_END_LIVE, {"uid": row.user_id, "now": now, "cause": "replaced"})
            await c.execute(_SET, {"uid": row.user_id, "hash": hashed, "now": now})
            await revoke_sessions(c, row.user_id, "password_changed", target_name=row.display_name)
        await _event("idp_reset_completed", user_id=row.user_id, user_name=row.display_name, ip=ip, kind=row.kind)
        res = _page("Password set", "<p role='status'>Your password is set. Sign in from the application with "
                                    "it.</p>")
        res.delete_cookie(LINK_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return res

    def routes(self, r: APIRouter) -> None:
        r.add_api_route("/password/set", self.open, methods=["GET"], include_in_schema=False)
        r.add_api_route("/password/set", self.set, methods=["POST"], include_in_schema=False)


__all__ = ["DEAD", "LINK_COOKIE", "PasswordLinks"]
