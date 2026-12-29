"""DEV ONLY: the demo mails nothing (note §12, Q10). With DEMO_DEV_OUTBOX=1 (dev.sh's `up`) the provider's mails (the
sign-in codes, the "set your password" links, sent or asked for, and the notice to an old address that it was changed)
stay here, in memory, and `GET /idp/dev-outbox` shows them, under a plain banner, only to whom they are for (#13):

- **A sign-in code** shows only in the browser whose sign-in it is for: the one holding that sign-in's step cookie
  (`__Host-idp-step`, set with the code). Its person's codes since that step began, newest first; no one else's. The code
  page links this page, and the popup it opens is the same browser.
- **Any other mail** (the password links, the address-change notices) shows only to someone signed in to the demo who
  holds `identity.users.manage`, so an administrator can hand a link over. Only those kinds show their body; any other
  kind of mail shows who it was for and its subject. A link's body shows only when the viewer may act on its person
  (as the admin routes judge it, R13: the person holds no key the viewer lacks, from any zone; your own is fine): a
  stronger administrator's link is not one to hand over. A link to an address nobody has shows no body either.
- **Anyone else** (no step, not signed in, or signed in without the key) sees no mail at all, and not whether any exists.

This lives in the demo, never in uniops_base."""
from __future__ import annotations

import html
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, text

from uniops_base.actors import Actor
from uniops_base.clock import clock
from uniops_base.errors import BusinessError
from uniops_base.identity.impersonation import held
from uniops_base.identity.models import User
from uniops_base.identity.permissions import USERS_MANAGE
from uniops_base.identity.provider import EMAIL_CHANGED, FORGOT_PASSWORD, PASSWORD_LINK, SIGN_IN_CODE
from uniops_base.identity.provider.second_step import STEP_COOKIE
from uniops_base.identity.sign_in import digest
from uniops_base.network import RequestNetwork

PATH = "/idp/dev-outbox"
BANNER = ("Demo only: this page shows the sign-in code of the sign-in in progress in this browser, and, to someone "
          "who manages users, the password links sent.")
NOTHING = "No messages for this browser."
STRONGER = "Not shown here: this person holds permissions you do not hold (or no account has this address)."
SHOWN = frozenset({SIGN_IN_CODE, PASSWORD_LINK, FORGOT_PASSWORD, EMAIL_CHANGED})  # the last holds no secret
# the step of this browser: not yet used (a used one has its session); the cookie lives no longer than the step
_STEP = text("""SELECT c.created_at, u.email FROM identity_provider_challenges c
JOIN identity_users u ON u.user_id = c.user_id WHERE c.id_hash = :h AND c.used_at IS NULL""")


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    text: str
    kind: str
    at: datetime


class DevOutbox:
    """The provider's Mailer, kept in memory: the newest first, at most `keep`."""

    def __init__(self, keep: int = 50) -> None:
        self._mails: deque[Mail] = deque(maxlen=keep)

    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None:
        self._mails.appendleft(Mail(to, subject, text, kind, clock().now()))

    def mails(self) -> list[Mail]:
        return list(self._mails)

    async def codes_for(self, app: Any, request: Request) -> list[Mail]:
        """The sign-in codes of the step this browser is in (none without one)."""
        secret = request.cookies.get(STEP_COOKIE)
        if not secret:
            return []
        async with app.engine.connect() as c:
            step = (await c.execute(_STEP, {"h": digest(secret)})).first()
        if step is None or not step.email:
            return []
        to = step.email.lower()
        return [m for m in self.mails() if m.kind == SIGN_IN_CODE and m.to.lower() == to and m.at >= step.created_at]

    async def others_for(self, app: Any, request: Request) -> list[tuple[Mail, bool]]:
        """Every mail but the codes, for someone signed in to the demo who manages users (none for anyone else), each
        with whether its body may show: a notice always; a link only when the viewer may act on its person."""
        sign_in = getattr(app, "sign_in", None)
        if sign_in is None:
            return []
        try:
            person: Actor = await app.actor_here(request, await sign_in.current_actor(request))
        except BusinessError:  # not signed in, or no longer
            return []
        async with app.session_factory() as s:
            if not await app.check_permission(s, person, USERS_MANAGE):
                return []
            mails = [m for m in self.mails() if m.kind != SIGN_IN_CODE]
            links = {m.to.lower() for m in mails if m.kind != EMAIL_CHANGED}
            people = (await s.execute(select(func.lower(User.email), User.user_id, User.display_name, User.login)
                                      .where(func.lower(User.email).in_(links)))).all() if links else []
            everywhere = RequestNetwork(None, app.network.names)  # as admin.py's _may_act_on: from any zone
            mine = await held(app, s, replace(person, network=everywhere))
            may = {}
            for email, uid, name, login in people:
                target = Actor(uid, name, role=login, network=everywhere)
                may[email] = uid == person.user_id or not (await held(app, s, target) - mine)
        return [(m, m.kind == EMAIL_CHANGED or may.get(m.to.lower(), False)) for m in mails]

    def router(self, app: Any) -> APIRouter:
        r = APIRouter()
        me = self

        @r.get(PATH, include_in_schema=False)
        async def outbox(request: Request) -> HTMLResponse:
            e = html.escape
            mine = sorted([*((m, True) for m in await me.codes_for(app, request)), *await me.others_for(app, request)],
                          key=lambda x: x[0].at, reverse=True)
            rows = "".join(
                f"<article><p><b>{e(m.subject)}</b><br>to {e(m.to)} · {e(m.at.isoformat(timespec='seconds'))}</p>"
                + (f"<pre style='white-space:pre-wrap'>{e(m.text)}</pre>" if m.kind in SHOWN and ok
                   else f"<p><i>{e(STRONGER)}</i></p>" if m.kind in SHOWN
                   else "<p><i>Not shown here: only sign-in codes, password links and address-change notices are.</i></p>") + "</article><hr>"
                for m, ok in mine)
            return HTMLResponse(
                "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Dev outbox</title></head>"
                "<body style='font-family:system-ui,sans-serif;max-width:640px;margin:24px auto'><h1>Dev outbox</h1>"
                f"<p role='note' style='background:#fff1f1;padding:8px;border:1px solid #a2191f'>{e(BANNER)} These "
                "messages were not sent: nothing leaves this server. Newest first.</p>"
                + (rows or f"<p>{e(NOTHING)}</p>") + "</body></html>",
                headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                         "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                                    "frame-ancestors 'none'"})

        return r


__all__ = ["BANNER", "NOTHING", "PATH", "DevOutbox", "Mail"]
