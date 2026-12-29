"""The second step (note §5.2): after the right password, a code sent by e-mail, before the provider session.

- **The company switch:** the feature `IDENTITY_EMAIL_CODE` (the server's environment allows it; a stored value can
  turn it off, as today's company config does). It exists where the identity module is given the provider's admin
  (`with_provider`). On, the provider needs a mailer: without one it refuses to start.
- **A person with no e-mail address** cannot get the code: refused, with plain words (reason `no_email`).
- **The code:** `code_length` digits, lasting `code_ttl`, `code_tries` wrong tries, used once. Kept as
  SHA-256(the step cookie's secret, the code): the table alone cannot be tried against every code. Never logged.
- **Resend:** after `code_resend_wait`, at most `code_resends_per_hour` codes a person an hour (the first one too).
  A new code replaces the old one and its tries start again; the step itself lasts at most an hour.
- **The lockout counts a wrong code** as it counts a wrong password (the same keys, reserved before the check).
- `amr` is `["pwd", "mfa"]` in the ID token; the events say `pwd+email_code` (§9).
- **A dev outbox** (DEV ONLY) is the hosting application's (`ProviderSettings.outbox_url`): the code page links it,
  under a plain banner; without it, neither the link nor the banner. The base sends no mail and keeps none.
- **The step cookie** (`__Host-`, HttpOnly, SameSite=Strict) lives as long as the code, set again with each new one.

Pages and posts are as the password page's: the same CSRF check (Origin + the double-submitted token), no-store, the
same form-action.
"""
from __future__ import annotations

import hmac
import html
import logging
import math
import secrets
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import text

from uniops_base.identity.provider import pages
from uniops_base.identity.provider.limits import lock_keys, locked_what
from uniops_base.clock import clock
from uniops_base.features import FeatureDefinition
from uniops_base.identity.provider.mail import SIGN_IN_CODE
from uniops_base.identity.provider.oauth import Person
from uniops_base.security import emit
from uniops_base.identity.sign_in import digest, new_token, origin_of

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider
    from uniops_base.identity.provider.oauth import ProviderClient

EMAIL_CODE = FeatureDefinition("IDENTITY_EMAIL_CODE", "Sign-in code by e-mail",
                               "After the password, a code sent to the person's e-mail address.", default=True,
                               env_is_ceiling=True)
STEP_COOKIE = "__Host-idp-step"
STEP_LIFE = timedelta(hours=1)  # the resend limit's own hour: a step lives no longer than it counts
NO_EMAIL = "There is no e-mail address for your sign-in code. Ask an administrator to add one."
CODE_WRONG = "The code is wrong."
CODE_EXPIRED = "The code has expired. Send a new one."
CODE_SPENT = "Too many wrong tries for this code. Send a new one."
NOT_SENT = "The code could not be sent. Try again later."
DEV_BANNER = ("Development only: the codes sent for this sign-in show on the dev outbox page, in this browser only "
              "(another browser sees none of them).")
_log = logging.getLogger(__name__)

_INSERT = text("""INSERT INTO identity_provider_challenges (id_hash, user_id, client_id, authorize, code_hash,
    created_at, sent_at, expires_at, tries) VALUES (:h, :uid, :client_id, :authorize, :code_hash, :now, :now,
    :expires, 0)""")
_FIND = text("""SELECT c.id_hash, c.user_id, c.client_id, c.authorize, c.code_hash, c.created_at, c.sent_at,
    c.expires_at, c.tries, u.display_name, u.email, u.active
FROM identity_provider_challenges c JOIN identity_users u ON u.user_id = c.user_id
WHERE c.id_hash = :h AND c.used_at IS NULL AND c.created_at > :since""")
_FIND_LOCKED = text(_FIND.text + " FOR UPDATE OF c")
# a try is taken before the code is compared, atomically: parallel posts cannot get past `code_tries`
_TRY = text("""UPDATE identity_provider_challenges SET tries = tries + 1
WHERE id_hash = :h AND used_at IS NULL AND tries < :max RETURNING tries""")
_USE = text("UPDATE identity_provider_challenges SET used_at = :now WHERE id_hash = :h AND used_at IS NULL")
_NEW_CODE = text("""UPDATE identity_provider_challenges SET code_hash = :code_hash, sent_at = :now,
    expires_at = :expires, tries = 0 WHERE id_hash = :h""")
_SENT = text("INSERT INTO identity_provider_code_sends (user_id, at) VALUES (:uid, :now)")
_SENT_LAST_HOUR = text("SELECT count(*) FROM identity_provider_code_sends WHERE user_id = :uid AND at > :since")
_PURGE_SENDS = text("DELETE FROM identity_provider_code_sends WHERE at < :before")
def _cookie_life(created_at: datetime, now: datetime) -> int:
    """The step cookie (it holds the code's secret) lives as long as the step, not the code: an expired code can still
    be replaced with "Send a new code" (the server holds each code to its own minutes). Set again with each new code."""
    return max(0, int((created_at + STEP_LIFE - now).total_seconds()))


_PURGE_STEPS = text("DELETE FROM identity_provider_challenges WHERE created_at < :before")


def masked(email: str) -> str:
    """Where the code went, without the whole address: a…@example.com."""
    name, _, domain = email.partition("@")
    return f"{name[:1]}…@{domain}" if domain else "your e-mail address"


class SecondStep:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider

    # the switch ────────────────────────────────────────────────────────────────────────────────────────────────────
    def on(self) -> bool:
        f = self.p.app.features
        return EMAIL_CODE.name in f.definitions and f.effective(EMAIL_CODE.name)

    async def asks(self, row: Any) -> bool:
        """Whether this person (the sign-in's row: `ask_sign_in_code`) is asked for the code: the server's switch, the
        company's mode, their flag (sign_in_code.py)."""
        from uniops_base.identity.provider.sign_in_code import asked, stored_mode
        if not self.on():
            return False
        async with self.p.app.engine.connect() as c:
            mode = await stored_mode(c)
        return asked(True, mode, bool(row.ask_sign_in_code))

    def check(self) -> None:
        """At bind: a switch the server allows needs a mailer (a stored value cannot turn it on past the server)."""
        f = self.p.app.features
        if EMAIL_CODE.name in f.definitions and f.env.get(EMAIL_CODE, f.settings) and self.p.settings.mailer is None:
            raise RuntimeError("IDENTITY_EMAIL_CODE is on, but the identity provider has no mailer to send the code")

    # pieces ────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _new_code(self, secret: str) -> tuple[str, str]:
        n = self.p.settings.limits.code_length
        code = str(secrets.randbelow(10 ** n)).zfill(n)
        return code, digest(f"{secret}:{code}")

    async def _send(self, person: Person, code: str) -> bool:
        minutes = int(self.p.settings.limits.code_ttl.total_seconds() // 60)
        try:
            assert self.p.settings.mailer is not None and person.email
            await self.p.settings.mailer.send(
                person.email, "Your UniOps sign-in code",
                f"Your UniOps sign-in code is {code}.\n\nIt works for {minutes} minutes. If you did not just try to "
                "sign in, tell your administrator: someone may know your password.", kind=SIGN_IN_CODE)
            return True
        except Exception as e:  # noqa: BLE001 — never the message (the code is in it)
            _log.error("could not send a sign-in code: %s", type(e).__name__)
            return False

    def _page(self, client: ProviderClient | None, email: str | None, csrf: str, *, error: str | None = None,
              notice: str | None = None, status: int = 200) -> Response:
        e, prefix, lim = html.escape, self.p.settings.prefix, self.p.settings.limits
        minutes = int(lim.code_ttl.total_seconds() // 60)
        outbox = self.p.settings.outbox_url
        body = ((f"<p>to {e(client.name)}</p>" if client else "")
                + f"<p>We sent a {lim.code_length}-digit code to {e(masked(email or ''))}. It works for {minutes} "
                "minutes.</p>"
                + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
                + (f"<p role='status'>{e(notice)}</p>" if notice else "")
                + f"<form method='post' action='{e(prefix)}/code'><input type='hidden' name='csrf' value='{e(csrf)}'>"
                f"<label for='code'>Code</label><input id='code' name='code' inputmode='numeric' "
                f"autocomplete='one-time-code' maxlength='{lim.code_length}' required autofocus>"
                "<button type='submit'>Sign in</button></form>"
                f"<form method='post' action='{e(prefix)}/code/resend'>"
                f"<input type='hidden' name='csrf' value='{e(csrf)}'>"
                "<button type='submit' class='secondary'>Send a new code</button></form>"
                + (f"<p class='err' role='note'>{e(DEV_BANNER)} <a href='{e(outbox)}' target='_blank' "
                   "rel='noopener'>Open the dev outbox</a></p>" if outbox else ""))
        res = pages.page("Enter the code", body, status=status)
        res.headers["Content-Security-Policy"] += f"; form-action {self.p.form_action}"
        return res

    def _with_csrf(self, client: ProviderClient | None, email: str | None, **kw: Any) -> Response:
        csrf = new_token()
        res = self._page(client, email, csrf, **kw)
        pages.set_cookie(res, pages.IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    async def _purge(self, c: Any, now: datetime) -> None:
        await c.execute(_PURGE_SENDS, {"before": now - timedelta(days=1)})
        await c.execute(_PURGE_STEPS, {"before": now - timedelta(days=1)})

    # the steps ─────────────────────────────────────────────────────────────────────────────────────────────────────
    async def start(self, request: Request, user_id: Any, person: Person, client: ProviderClient,
                    params: dict[str, str], now: datetime, ip: str | None) -> Response:
        """The right password: a code to the person's address, and the page that asks for it."""
        lim = self.p.settings.limits
        if not person.email:
            await emit("idp_sign_in_failed", user_id=user_id, user_name=person.name, ip=ip, reason="no_email",
                         client_id=client.client_id)
            return self._login_again(client, params, NO_EMAIL, 403)
        secret = new_token()
        code, code_hash = self._new_code(secret)
        async with self.p.app.engine.begin() as c:
            await self._purge(c, now)
            sent = (await c.execute(_SENT_LAST_HOUR, {"uid": user_id, "since": now - timedelta(hours=1)})).scalar_one()
            if sent >= lim.code_resends_per_hour:
                refused = True
            else:
                refused = False
                await c.execute(_INSERT, {"h": digest(secret), "uid": user_id, "client_id": client.client_id,
                                          "authorize": urlencode(params), "code_hash": code_hash, "now": now,
                                          "expires": now + lim.code_ttl})
                await c.execute(_SENT, {"uid": user_id, "now": now})
        if refused:
            await emit("idp_code_resend_refused", user_id=user_id, user_name=person.name, ip=ip, reason="hourly")
            return self._login_again(client, params, "Too many codes were sent in the last hour. Try again later.",
                                     429)
        if not await self._send(person, code):
            return self._login_again(client, params, NOT_SENT, 503)
        await emit("idp_code_sent", user_id=user_id, user_name=person.name, ip=ip, client_id=client.client_id)
        res = self._with_csrf(client, person.email)
        pages.set_cookie(res, STEP_COOKIE, secret, _cookie_life(now, now), samesite="strict")
        return res

    def _login_again(self, client: ProviderClient, params: dict[str, str], error: str, status: int) -> Response:
        csrf = new_token()
        res = pages.login_page(self.p.settings.prefix, client.name, params, csrf, error=error, status=status,
                          form_action=self.p.form_action)
        pages.set_cookie(res, pages.IDP_CSRF_COOKIE, csrf, 3600, samesite="strict")
        return res

    def _csrf_ok(self, request: Request, form: dict[str, str]) -> bool:
        h = request.headers
        source = origin_of(h.get("origin")) if h.get("origin") is not None else origin_of(h.get("referer"))
        token, cookie = form.get("csrf") or "", request.cookies.get(pages.IDP_CSRF_COOKIE) or ""
        return source == self.p.settings.origin and bool(token) and hmac.compare_digest(token.encode(),
                                                                                         cookie.encode())

    async def _form(self, request: Request) -> tuple[dict[str, str] | None, Response | None]:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != pages.FORM:
            return None, pages.page("Sign-in refused", "<p>Start again from the application.</p>", status=400)
        form, repeated = pages.single((await request.form()).multi_items())
        if repeated:
            return None, pages.page("Sign-in refused", "<p>Start again from the application.</p>", status=400)
        if not self._csrf_ok(request, form):
            await emit("idp_sign_in_failed", ip=self.p._ip(request), reason="csrf")
            return None, pages.page("Sign-in refused", "<p>This form did not come from this page. Start again from the "
                                                  "application.</p>", status=403)
        return form, None

    @staticmethod
    def _ended() -> Response:
        return pages.page("Sign-in ended", "<p>This sign-in has ended. Start again from the application.</p>", status=400)

    async def code(self, request: Request) -> Response:
        now, ip = clock().now(), self.p._ip(request)
        form, refused = await self._form(request)
        if form is None:
            assert refused is not None
            return refused
        secret = request.cookies.get(STEP_COOKIE) or ""
        typed = "".join((form.get("code") or "").split())[:20]
        lim = self.p.settings.limits
        async with self.p.app.engine.connect() as c:
            step = (await c.execute(_FIND, {"h": digest(secret), "since": now - STEP_LIFE})).first() if secret \
                else None
        if step is None:
            return self._ended()
        client = self.p.clients.get(step.client_id)
        person = Person(str(step.user_id), step.display_name, step.email)
        keys = lock_keys(f"user:{step.user_id}", ip)
        locked, reserved = await self.p._reserve(keys, now)
        if locked:
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="locked",
                         locked=locked_what(locked), client_id=step.client_id)
            return self._with_csrf(client, step.email, error=pages.LOCKED, status=429)
        if step.expires_at <= now:
            await self.p._release(keys, reserved, now)  # not a guess: nothing was compared
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="code_expired",
                         client_id=step.client_id)
            return self._with_csrf(client, step.email, error=CODE_EXPIRED, status=401)
        async with self.p.app.engine.begin() as c:
            tries = (await c.execute(_TRY, {"h": step.id_hash, "max": lim.code_tries})).scalar_one_or_none()
        if tries is None:  # this code's tries are spent (or it was just used)
            await self.p._release(keys, reserved, now)
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="code_spent",
                         client_id=step.client_id)
            return self._with_csrf(client, step.email, error=CODE_SPENT, status=401)
        if not hmac.compare_digest(digest(f"{secret}:{typed}").encode(), step.code_hash.encode()):
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="code_wrong",
                         client_id=step.client_id)
            if await self.p._failed(keys, step.user_id, step.display_name, now, ip):
                return self._with_csrf(client, step.email, error=pages.LOCKED, status=429)
            return self._with_csrf(client, step.email, error=CODE_SPENT if tries >= lim.code_tries else CODE_WRONG,
                                   status=401)
        async with self.p.app.engine.begin() as c:  # used once: a second post of the same code finds no step
            used = (await c.execute(_USE, {"h": step.id_hash, "now": now})).rowcount
        locked = await self.p._release(keys, reserved, now)
        if not used:
            return self._ended()
        if locked:
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="locked",
                         locked=locked_what(locked), client_id=step.client_id)
            return self._with_csrf(client, step.email, error=pages.LOCKED, status=429)
        if not step.active or client is None:  # deactivated while the code was on its way
            await emit("idp_sign_in_failed", user_id=step.user_id,
                         user_name=step.display_name, ip=ip, reason="user_inactive",
                         client_id=step.client_id)
            return self._ended()
        params = dict(parse_qsl(step.authorize, keep_blank_values=True))
        res = await self.p._open(request, params, step.user_id, person, step.client_id, now, ip, ("pwd", "mfa"))
        res.delete_cookie(STEP_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return res

    async def resend(self, request: Request) -> Response:
        now, ip = clock().now(), self.p._ip(request)
        form, refused = await self._form(request)
        if form is None:
            assert refused is not None
            return refused
        secret = request.cookies.get(STEP_COOKIE) or ""
        lim = self.p.settings.limits
        code, code_hash = self._new_code(secret)
        async with self.p.app.engine.begin() as c:
            step = (await c.execute(_FIND_LOCKED, {"h": digest(secret), "since": now - STEP_LIFE})).first() \
                if secret else None
            if step is None:
                return self._ended()
            client = self.p.clients.get(step.client_id)
            wait = step.sent_at + lim.code_resend_wait - now
            sent = (await c.execute(_SENT_LAST_HOUR, {"uid": step.user_id,
                                                      "since": now - timedelta(hours=1)})).scalar_one()
            why = "wait" if wait > timedelta(0) else "hourly" if sent >= lim.code_resends_per_hour else None
            if why is None:
                await c.execute(_NEW_CODE, {"h": step.id_hash, "code_hash": code_hash, "now": now,
                                            "expires": now + lim.code_ttl})
                await c.execute(_SENT, {"uid": step.user_id, "now": now})
        person = Person(str(step.user_id), step.display_name, step.email)
        if why is not None:
            await emit("idp_code_resend_refused", user_id=step.user_id, user_name=step.display_name, ip=ip,
                         reason=why)
            error = (f"Wait {math.ceil(wait.total_seconds())} seconds before asking for another code." if why == "wait"
                     else "Too many codes were sent in the last hour. Try again later.")
            return self._with_csrf(client, step.email, error=error, status=429)
        if not await self._send(person, code):
            return self._with_csrf(client, step.email, error=NOT_SENT, status=503)
        await emit("idp_code_sent", user_id=step.user_id, user_name=step.display_name, ip=ip,
                     client_id=step.client_id, resent=True)
        res = self._with_csrf(client, step.email, notice="A new code was sent. The old one no longer works.")
        pages.set_cookie(res, STEP_COOKIE, secret, _cookie_life(step.created_at, now), samesite="strict")
        return res

    def routes(self, r: APIRouter) -> None:
        r.add_api_route("/code", self.code, methods=["POST"], include_in_schema=False)
        r.add_api_route("/code/resend", self.resend, methods=["POST"], include_in_schema=False)


__all__ = ["EMAIL_CODE", "STEP_COOKIE", "SecondStep", "masked"]
