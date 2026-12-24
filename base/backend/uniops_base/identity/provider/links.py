"""One-time "set your password" links (docs/design/identity-provider.md §5.4).

A link is made by an administrator's "Send a password link" (admin.py; mail kind PASSWORD_LINK) or by "Forgot
password?" on the sign-in page (`GET|POST <prefix>/forgot`; kind FORGOT_PASSWORD), and mailed through the provider's
Mailer. Only the SHA-256 of its secret is stored. It works once, for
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
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import text

from uniops_base.clock import clock
from uniops_base.identity.provider.crypto import hash_password
from uniops_base.identity.provider.mail import EMAIL_CHANGED, FORGOT_PASSWORD, PASSWORD_LINK
from uniops_base.identity.provider.password import new_password_form, new_password_refused
from uniops_base.security import emit
from uniops_base.identity.sign_in import digest, new_token, revoke_sessions
from uniops_base.sentences import one_line
from uniops_base.uow import on_committed

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider

_log = logging.getLogger(__name__)
MAX_NAME = 80  # a person's name in a mail
LINK_COOKIE = "__Host-idp-link"
DEAD = ("This link does not work any more: it was used, replaced by a newer one, or it expired. Ask for a new one: "
        "\"Forgot password?\" on the sign-in page, or your administrator.")

_END_LIVE = text("""UPDATE identity_provider_password_links SET ended_at = :now, ended_cause = :cause
WHERE user_id = :uid AND ended_at IS NULL AND expires_at > :now""")
_END_STEPS = text("""UPDATE identity_provider_password_steps SET used_at = :now
WHERE user_id = :uid AND used_at IS NULL""")
_END_CHALLENGES = text("""UPDATE identity_provider_challenges SET used_at = :now
WHERE user_id = :uid AND used_at IS NULL""")
_FIND = text("""SELECT l.id, l.user_id, l.kind, u.display_name, u.active, c.password_hash
FROM identity_provider_password_links l JOIN identity_users u ON u.user_id = l.user_id
LEFT JOIN identity_credentials c ON c.user_id = l.user_id
WHERE l.token_hash = :h AND l.ended_at IS NULL AND l.expires_at > :now""")
_USE = text("""UPDATE identity_provider_password_links SET ended_at = :now, ended_cause = 'used'
WHERE id = :id AND ended_at IS NULL AND expires_at > :now""")
# "Forgot password": the same two statements every time. The link is made only for a known, active person with an
# address and under the hourly cap (else no row, and the second statement ends nothing).
_FORGOT = text("""INSERT INTO identity_provider_password_links (user_id, token_hash, kind, expires_at, created_at,
    created_by_name)
SELECT u.user_id, :h, 'forgot', :expires, :now, 'SYSTEM' FROM identity_users u
WHERE u.user_id = CAST(:uid AS uuid) AND u.active AND u.email IS NOT NULL AND u.email <> ''
  AND (SELECT count(*) FROM identity_provider_password_links l
       WHERE l.user_id = u.user_id AND l.kind = 'forgot' AND l.created_at > :since) < :cap
RETURNING id""")
_REPLACED = text("""UPDATE identity_provider_password_links SET ended_at = :now, ended_cause = 'replaced'
WHERE user_id = CAST(:uid AS uuid) AND id <> CAST(:id AS integer) AND ended_at IS NULL AND expires_at > :now
  AND CAST(:id AS integer) IS NOT NULL""")
_SET = text("""INSERT INTO identity_credentials (user_id, password_hash, must_change, changed_at)
VALUES (:uid, :hash, false, :now)
ON CONFLICT (user_id) DO UPDATE SET password_hash = :hash, must_change = false, changed_at = :now""")


async def end_pending(c: Any, user_id: Any, now: datetime, *, links: str | None = None) -> None:
    """The person's sign-ins waiting on the e-mailed code or on "choose a new password" end (a post of either then
    finds nothing: "This sign-in has ended"), and with `links` (the cause) their live password links too."""
    await c.execute(_END_STEPS, {"uid": user_id, "now": now})
    await c.execute(_END_CHALLENGES, {"uid": user_id, "now": now})
    if links is not None:
        await c.execute(_END_LIVE, {"uid": user_id, "now": now, "cause": links})


async def recovery_changed(c: Any, user_id: Any, now: datetime) -> None:
    """The base's `on_recovery_changed` hook: a new e-mail address or sign-in name ends whatever was sent to, or asked
    for under, the old one."""
    await end_pending(c, user_id, now, links="email_changed")


class PasswordLinks:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider
        self._pending: list[Any] = []  # mails waiting for `flush`, where no background runs (tests)

    async def flush(self) -> None:
        """Where no background runs (tests): send the mails waiting."""
        while self._pending:
            await self._pending.pop(0)

    async def tell_old_address(self, session: Any, user_id: Any, old: str | None, by_name: str | None,
                               now: datetime, removed: bool = False) -> None:
        """The base's `on_email_changed` hook: the OLD address is told that the address changed, by whom and when (a
        mail of its own, EMAIL_CHANGED), so a person whose address someone else moved hears of it where they still
        read. Never the new address. Sent only once the change is committed (refused, rolled back, or undone in
        its savepoint: nothing is sent; uow.on_committed); nothing without a mailer or without an old address.
        The names are what somebody typed: each in one line (`one_line`)."""
        if not old or self.p.settings.mailer is None:
            return
        from sqlalchemy import select
        from uniops_base.identity.models import User
        login, name = (await session.execute(select(User.login, User.display_name)
                                             .where(User.user_id == user_id))).one()
        when = clock().to_business(now)
        by = f"by {one_line(by_name, MAX_NAME)}" if by_name else "by you"
        text_ = (f"The e-mail address of your UniOps account ({one_line(name, MAX_NAME)}, sign-in name {login}) was "
                 f"{'removed' if removed else 'changed'} {by} on {when:%Y-%m-%d at %H:%M} ({when:%Z}).\n\n"
                 + ("The account has no e-mail address now: no sign-in code or password link can be sent. "
                    if removed else "Sign-in codes and password links now go to the new address. ")
                 + "This address gets nothing more from UniOps. If you did not expect this, tell your administrator at once.")
        on_committed(session, lambda: self._later(self._tell(old, text_, removed), name="idp-email-changed-mail"))

    async def _tell(self, to: str, text_: str, removed: bool) -> None:
        try:
            assert self.p.settings.mailer is not None
            await self.p.settings.mailer.send(to, "Your UniOps e-mail address was removed" if removed
                                               else "Your UniOps e-mail address was changed",
                                              text_, kind=EMAIL_CHANGED)
        except Exception as e:  # noqa: BLE001 — never the address in the log
            _log.error("could not tell the old e-mail address of its change: %s", type(e).__name__)

    async def send(self, to: str, secret: str, *, kind: str = PASSWORD_LINK) -> bool:
        """The mail (never logged: the link is in it). False when it could not be sent."""
        minutes = int(self.p.settings.limits.password_link_ttl.total_seconds() // 60)
        url = f"{self.p.settings.issuer}/password/set?t={secret}"
        if kind == FORGOT_PASSWORD:
            text_ = (f"Someone asked to set a new UniOps password for this address. To do it, open this link:\n\n"
                     f"{url}\n\nIt works once, for {minutes} minutes. If it was not you, ignore this mail: your "
                     "password stays as it is.")
        else:
            text_ = (f"Open this link to set your UniOps password:\n\n{url}\n\nIt works once, for {minutes} "
                     "minutes. If you did not expect it, tell your administrator.")
        try:
            assert self.p.settings.mailer is not None
            await self.p.settings.mailer.send(to, "Set your UniOps password", text_, kind=kind)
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
        await emit("idp_reset_completed", user_id=row.user_id, user_name=row.display_name, ip=ip, kind=row.kind)
        res = _page("Password set", "<p role='status'>Your password is set. Sign in from the application with "
                                    "it.</p>")
        res.delete_cookie(LINK_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return res

    # "Forgot password" ─────────────────────────────────────────────────────────────────────────────────────────────
    def _forgot_page(self, client: Any, params: dict[str, str], *, error: str | None = None, login: str = "",
                     status: int = 200) -> Response:
        from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE, _page, _set
        csrf, e, prefix = new_token(), html.escape, self.p.settings.prefix
        body = (f"<p>to {e(client.name)}</p><p>Give your e-mail address or user name: if it is known, a link to set "
                "a new password goes to the e-mail address on file.</p>"
                + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
                + f"<form method='post' action='{e(prefix)}/forgot'><input type='hidden' name='csrf' value='{e(csrf)}'>"
                f"<input type='hidden' name='authorize' value='{e(urlencode(params))}'>"
                f"<label for='login'>Email or user name</label><input id='login' name='login' value='{e(login)}' "
                "autocomplete='username' required autofocus><button type='submit'>Send me a link</button></form>"
                + self._back(params))
        res = _page("Forgot password", body, status=status)
        res.headers["Content-Security-Policy"] += f"; form-action {self.p.form_action}"
        _set(res, IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    def _back(self, params: dict[str, str]) -> str:
        e = html.escape
        return f"<p><a href='{e(self.p.settings.prefix)}/login?{e(urlencode(params))}'>Back to sign in</a></p>"

    def _client_params(self, query: str) -> tuple[Any, dict[str, str]]:
        from uniops_base.identity.provider.endpoints import _single
        params, repeated = _single(parse_qsl(query, keep_blank_values=True))
        client = self.p.clients.get(params.get("client_id") or "")
        return (None if repeated else client), params

    async def forgot_page(self, request: Request) -> Response:
        from uniops_base.identity.provider.endpoints import _page
        client, params = self._client_params(request.url.query)
        if client is None:
            return _page("Request refused", "<p>Start again from the application.</p>", status=400)
        return self._forgot_page(client, params)

    async def forgot(self, request: Request) -> Response:
        """The same answer (words, status, the same statements in the database) whether the name is known, unknown,
        deactivated, without an address or over its hourly links; the mail, sent only for a known active person
        under the cap, goes after the answer (the process's background), so the answer's time tells nothing. Every
        request counts toward the address's limit (the sign-in's: too many lock the address)."""
        from uniops_base.identity.provider.endpoints import _FIND_PERSON, LOCKED, _page
        now, ip = clock().now(), self.p._ip(request)
        form, refused = await self.p.second_step._form(request)  # type, Origin, CSRF
        if form is None:
            assert refused is not None
            return refused
        client, params = self._client_params(form.get("authorize") or "")
        if client is None:
            return _page("Request refused", "<p>Start again from the application.</p>", status=400)
        name = (form.get("login") or "").strip()[:255]
        keys = [f"ip:{ip}"] if ip else []
        if keys:
            locked, _ = await self.p._reserve(keys, now)
            if locked:
                await emit("idp_reset_link_refused", ip=ip, reason="locked")
                return self._forgot_page(client, params, error=LOCKED, login=name, status=429)
        lim, secret = self.p.settings.limits, new_token()
        async with self.p.app.engine.begin() as c:
            rows = (await c.execute(_FIND_PERSON, {"name": name})).all() if name else []
            row = rows[0] if rows and (rows[0].by_login or len(rows) == 1) else None
            uid = row.user_id if row is not None else None
            new_id = (await c.execute(_FORGOT, {"uid": uid, "h": digest(secret), "now": now,
                                                "expires": now + lim.password_link_ttl,
                                                "since": now - timedelta(hours=1),
                                                "cap": lim.forgot_links_per_hour})).scalar()
            await c.execute(_REPLACED, {"uid": uid, "id": new_id, "now": now})
        if keys:
            await self.p._failed(keys, None, None, now, ip)  # the reservation stays: one more toward the limit
        if new_id is not None:
            assert row is not None
            await emit("idp_reset_link_sent", user_id=row.user_id, user_name=row.display_name, ip=ip,
                         reason="forgot")
            self._later(self.send(row.email, secret, kind=FORGOT_PASSWORD))
        else:
            why = ("unknown_name" if row is None else "user_inactive" if not row.active
                   else "no_email" if not row.email else "hourly")
            await emit("idp_reset_link_refused", user_id=uid, user_name=row.display_name if row else None, ip=ip,
                         reason=why)
        minutes = int(lim.password_link_ttl.total_seconds() // 60)
        return _page("Check your e-mail", "<p role='status'>If the address or user name is known, a link to set a "
                     f"new password is on its way to the e-mail address on file. It works once, for {minutes} "
                     "minutes.</p>" + self._back(params))

    def _later(self, coro: Any, *, name: str = "idp-forgot-mail") -> None:
        """After the answer: the process's background when it runs (the server), else at once (tests without it)."""
        bg = self.p.background
        if bg is not None:
            bg.spawn(coro, name=name)
        else:
            self._pending.append(coro)

    def routes(self, r: APIRouter) -> None:
        r.add_api_route("/password/set", self.open, methods=["GET"], include_in_schema=False)
        r.add_api_route("/password/set", self.set, methods=["POST"], include_in_schema=False)
        r.add_api_route("/forgot", self.forgot_page, methods=["GET"], include_in_schema=False)
        r.add_api_route("/forgot", self.forgot, methods=["POST"], include_in_schema=False)


__all__ = ["DEAD", "LINK_COOKIE", "PasswordLinks"]
