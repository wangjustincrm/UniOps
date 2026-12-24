"""Choosing a new password at sign-in (docs/design/identity-provider.md §5.1): "must change" and expiry.

After the password (and the e-mailed code where it is on), just before the provider session opens, the provider looks
at the person's credential:
- `must_change` (an administrator or an import set it), or
- a password older than PASSWORD_EXPIRY_DAYS (0: never, as today's company setting allows), which sets `must_change`
  first and says so (`idp_password_expired`).

Either way the session does not open yet. The sign-in waits in `identity_provider_password_steps` behind the
browser's `__Host-idp-pw` cookie (HttpOnly, SameSite=Strict, PASSWORD_CHANGE_SECONDS), and the page asks for the new
password twice. It must have PASSWORD_MIN_LENGTH characters, at most 72 bytes (refused, never cut), and must not be
the password in use. Once set: `must_change` is cleared, `changed_at` is now, `idp_password_changed`; every other
session of the person ends, as "Sign out everywhere" does (the base's sessions, the provider's, and the modules told
by the back-channel; OWASP: a password change ends the other sessions), and the sign-in goes on as before with the
one new session.
"""
from __future__ import annotations

import asyncio
import html
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.identity.provider.crypto import hash_password, new_password_problem, verify_password
from uniops_base.security import emit
from uniops_base.identity.sign_in import digest, new_token, revoke_sessions

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider
    from uniops_base.identity.provider.oauth import Person, ProviderClient

STEP_COOKIE = "__Host-idp-pw"
MUST_CHANGE = "Choose a new password before you go on."
EXPIRED = "Your password has expired. Choose a new one before you go on."
NOT_THE_SAME = "The two passwords are not the same."
SAME_AS_NOW = "Choose a password you have not been using."

_CREDENTIAL = text("SELECT must_change, changed_at FROM identity_credentials WHERE user_id = :uid")
_MARK = text("UPDATE identity_credentials SET must_change = true WHERE user_id = :uid AND NOT must_change")
_INSERT = text("""INSERT INTO identity_provider_password_steps (id_hash, user_id, client_id, authorize, amr,
    created_at, expires_at) VALUES (:h, :uid, :client_id, :authorize, :amr, :now, :expires)""")
_FIND = text("""SELECT s.user_id, s.client_id, s.authorize, s.amr, u.display_name, u.email, u.active, c.password_hash
FROM identity_provider_password_steps s JOIN identity_users u ON u.user_id = s.user_id
LEFT JOIN identity_credentials c ON c.user_id = s.user_id
WHERE s.id_hash = :h AND s.used_at IS NULL AND s.expires_at > :now""")
_USE = text("""UPDATE identity_provider_password_steps SET used_at = :now
WHERE id_hash = :h AND used_at IS NULL AND expires_at > :now""")
_SET = text("""UPDATE identity_credentials SET password_hash = :hash, must_change = false, changed_at = :now
WHERE user_id = :uid""")
_PURGE = text("DELETE FROM identity_provider_password_steps WHERE expires_at < :before")


def new_password_form(action: str, csrf: str, min_length: int, button: str) -> str:
    """The new password, twice: the "choose a new password" page's form and the "set your password" link's."""
    e = html.escape
    return (f"<form method='post' action='{e(action)}'><input type='hidden' name='csrf' value='{e(csrf)}'>"
            f"<label for='new'>New password</label><input id='new' name='new' type='password' "
            f"autocomplete='new-password' minlength='{min_length}' required autofocus aria-describedby='rule'>"
            f"<p id='rule'>At least {min_length} characters.</p>"
            "<label for='again'>The new password again</label><input id='again' name='again' type='password' "
            f"autocomplete='new-password' required><button type='submit'>{e(button)}</button></form>")


async def new_password_refused(new: str, again: str, current_hash: str | None, min_length: int) -> str | None:
    """Why this new password is refused, in words (None: it is fine): the two entries differ, the length rule (at
    least `min_length` characters, at most 72 bytes), or it is the password in use (the current one only; "must
    change", expiry and a reset would otherwise be met by typing it again)."""
    if new != again:
        return NOT_THE_SAME
    problem = new_password_problem(new, min_length)
    if problem is None and current_hash and await asyncio.to_thread(verify_password, new, current_hash):
        problem = SAME_AS_NOW
    return problem


class PasswordStep:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider

    def expired(self, changed_at: datetime, now: datetime) -> bool:
        days = self.p.settings.limits.password_expiry_days
        return bool(days) and now - changed_at >= timedelta(days=days)

    async def needed(self, user_id: Any, person: Person, now: datetime, ip: str | None) -> str | None:
        """Why this person must choose a new password before the session opens (the page's words), or None."""
        async with self.p.app.engine.begin() as c:
            row = (await c.execute(_CREDENTIAL, {"uid": user_id})).first()
            if row is None:
                return None
            if row.must_change:
                return MUST_CHANGE
            if not self.expired(row.changed_at, now):
                return None
            await c.execute(_MARK, {"uid": user_id})  # as today: an expired password sets "must change"
        await emit("idp_password_expired", user_id=user_id, user_name=person.name, ip=ip)
        return EXPIRED

    async def start(self, user_id: Any, client: ProviderClient, params: dict[str, str], amr: tuple[str, ...],
                    now: datetime, why: str) -> Response:
        from uniops_base.identity.provider.endpoints import _set
        secret, lim = new_token(), self.p.settings.limits
        async with self.p.app.engine.begin() as c:
            await c.execute(_PURGE, {"before": now - timedelta(days=1)})
            await c.execute(_INSERT, {"h": digest(secret), "uid": user_id, "client_id": client.client_id,
                                      "authorize": urlencode(params), "amr": list(amr), "now": now,
                                      "expires": now + lim.password_change_ttl})
        res = self._with_csrf(client, notice=why)
        _set(res, STEP_COOKIE, secret, int(lim.password_change_ttl.total_seconds()), samesite="strict")
        return res

    def _page(self, client: ProviderClient | None, csrf: str, *, notice: str | None = None,
              error: str | None = None, status: int = 200) -> Response:
        from uniops_base.identity.provider.endpoints import _page
        e, prefix = html.escape, self.p.settings.prefix
        n = self.p.settings.limits.password_min_length
        body = ((f"<p>to {e(client.name)}</p>" if client else "")
                + (f"<p role='status'>{e(notice)}</p>" if notice else "")
                + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
                + new_password_form(f"{prefix}/password", csrf, n, "Save and continue"))
        res = _page("Choose a new password", body, status=status)
        res.headers["Content-Security-Policy"] += f"; form-action {self.p.form_action}"  # the redirect after it
        return res

    def _with_csrf(self, client: ProviderClient | None, **kw: Any) -> Response:
        from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _set
        csrf = new_token()
        res = self._page(client, csrf, **kw)
        _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    async def choose(self, request: Request) -> Response:
        from uniops_base.identity.provider.oauth import Person
        now, ip = clock().now(), self.p._ip(request)
        form, refused = await self.p.second_step._form(request)  # the same form checks: type, Origin, CSRF
        if form is None:
            assert refused is not None
            return refused
        secret = request.cookies.get(STEP_COOKIE) or ""
        async with self.p.app.engine.connect() as c:
            step = (await c.execute(_FIND, {"h": digest(secret), "now": now})).first() if secret else None
        if step is None:
            return self.p.second_step._ended()
        client = self.p.clients.get(step.client_id)
        new = form.get("new") or ""
        problem = await new_password_refused(new, form.get("again") or "", step.password_hash,
                                             self.p.settings.limits.password_min_length)
        if problem is not None:
            return self._with_csrf(client, error=problem, status=400)
        hashed = await asyncio.to_thread(hash_password, new)
        async with self.p.app.engine.begin() as c:  # once: a second post of the same page finds no step
            if not (await c.execute(_USE, {"h": digest(secret), "now": now})).rowcount:
                return self.p.second_step._ended()
            await c.execute(_SET, {"hash": hashed, "uid": step.user_id, "now": now})
            # every other session ends (the new one opens below, after this): the base's, and by its hook the
            # provider's, whose modules the back-channel tells once this commits
            await revoke_sessions(c, step.user_id, "password_changed", target_name=step.display_name)
        await emit("idp_password_changed", user_id=step.user_id, user_name=step.display_name, ip=ip)
        if not step.active or client is None:  # deactivated meanwhile: the password is set, nobody signs in
            return self.p.second_step._ended()
        params = dict(parse_qsl(step.authorize, keep_blank_values=True))
        person = Person(str(step.user_id), step.display_name, step.email)
        res = await self.p._open(request, params, step.user_id, person, step.client_id, now, ip, tuple(step.amr),
                                 checked=True)
        res.delete_cookie(STEP_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return res

    def routes(self, r: APIRouter) -> None:
        r.add_api_route("/password", self.choose, methods=["POST"], include_in_schema=False)
