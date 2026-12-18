"""DEV ONLY: the demo mails nothing (note §12, Q10). With DEMO_DEV_OUTBOX=1 (dev.sh's `up`) the provider's mails (the
sign-in codes, the "set your password" links, sent or asked for, and the notice to an old address that it was changed)
stay here, in memory, and `GET /idp/dev-outbox` shows them, under a plain banner, to anyone who can reach the page: the
code page links it. Only those kinds show their body; any other kind of mail shows who it was for and its subject. This lives in the demo, never in uniops_base."""
from __future__ import annotations

import html
from collections import deque
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from uniops_base.clock import clock
from uniops_base.identity.provider import EMAIL_CHANGED, FORGOT_PASSWORD, PASSWORD_LINK, SIGN_IN_CODE

PATH = "/idp/dev-outbox"
BANNER = "Demo only: every code and password link sent is visible here to anyone who can open this page."
SHOWN = frozenset({SIGN_IN_CODE, PASSWORD_LINK, FORGOT_PASSWORD, EMAIL_CHANGED})  # the last holds no secret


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

    def router(self) -> APIRouter:
        r = APIRouter()

        @r.get(PATH, include_in_schema=False)
        async def outbox() -> HTMLResponse:
            e = html.escape
            rows = "".join(
                f"<article><p><b>{e(m.subject)}</b><br>to {e(m.to)} · {e(m.at.isoformat(timespec='seconds'))}</p>"
                + (f"<pre style='white-space:pre-wrap'>{e(m.text)}</pre>" if m.kind in SHOWN
                   else "<p><i>Not shown here: only sign-in codes, password links and address-change notices are.</i></p>") + "</article><hr>"
                for m in self.mails())
            return HTMLResponse(
                "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Dev outbox</title></head>"
                "<body style='font-family:system-ui,sans-serif;max-width:640px;margin:24px auto'><h1>Dev outbox</h1>"
                f"<p role='note' style='background:#fff1f1;padding:8px;border:1px solid #a2191f'>{e(BANNER)} These "
                "messages were not sent: nothing leaves this server. Newest first.</p>"
                + (rows or "<p>No messages yet.</p>") + "</body></html>",
                headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                         "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                                    "frame-ancestors 'none'"})

        return r


__all__ = ["BANNER", "PATH", "DevOutbox", "Mail"]
