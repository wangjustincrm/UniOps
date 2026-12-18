"""E-mail (phase-2 plan gap 2, ported from the first module's integrations/email.py): the gateway protocol, an in-memory
fake, the SMTP gateway, and what the outbound guard (guard.py) needs — the two writes and the "would have sent"
summary (recipients, subject, keyed digests of the body and attachments with a per-process key; never the body, never
a plain hash of it).

- `SmtpEmail` (aiosmtplib): a send the server did not take is `outbox.NotAccepted` (safe to send again); a failure
  after it took the message is `outbox.AcceptedThenFailed` (never resent). STARTTLS or plain only: implicit TLS (port
  465) is not supported, as in the original.
- `smtp_from_env(env, prefix)`: the account from the hosting application's environment — `<prefix>_SMTP_HOST`,
  `_SMTP_PORT` (587), `_SMTP_USER`, `_SMTP_FROM`, `_SMTP_STARTTLS` (1), the password in `<prefix>_SECRET_SMTP`, read
  at each send and never kept. No host: None (nothing to send with).
- `send_internal` reaches only the company's own domains (`internal_only`, read at call time); `send_external` anyone.
  Each has its own switch in the guard (`guarded`), both named by the application.
- `GatewayMailer`: the identity provider's `Mailer` (codes, password links) over a gateway, normally the guarded SMTP
  one. Its `kind` is not sent; the provider already catches a failed or refused send (it logs only the error's type).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import parseaddr
from typing import Any, Protocol


@dataclass(frozen=True)
class ExternalEmail:
    to: tuple[str, ...]
    subject: str
    body_text: str
    body_html: str | None = None
    cc: tuple[str, ...] = ()
    reply_to: str | None = None
    attachments: tuple[tuple[str, bytes, str], ...] = field(default_factory=tuple)  # (name, data, mime)


class EmailGateway(Protocol):
    async def send_external(self, msg: ExternalEmail) -> None:
        """Raises outbox.NotAccepted when the server did not take the message
        (connection failure, refusal before DATA completed) and
        outbox.AcceptedThenFailed when it did and something later failed."""

    async def send_internal(self, msg: ExternalEmail) -> None:
        """The same send, to the company's own addresses only (its own switch and allow check)."""


WRITES = ("send_external", "send_internal")
READS: tuple[str, ...] = ()


def guarded(external_switch: str, internal_switch: str | None = None) -> dict[str, str]:
    return {"send_external": external_switch, "send_internal": internal_switch or external_switch}


_PLAIN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$")


def plain_address(text: str) -> str | None:
    """The address in `text` ("Name <a@b.ca>" or "a@b.ca") when it is one plain mailbox: exactly one
    "@", no quotes, comments or routes; else None. What the internal-mail check and the settings accept."""
    _, addr = parseaddr(text or "")
    addr = addr.strip()
    return addr if addr and addr.count("@") == 1 and _PLAIN.match(addr) else None


def domain(address: str) -> str | None:
    addr = plain_address(address)
    return addr.rpartition("@")[2].lower() if addr else None


def is_internal(addresses, domains) -> bool:
    """Every address is one plain mailbox in one of the company's domains (and there is at least one).
    "x@evil.com#@company.com" and the like are not internal: they are not one plain mailbox."""
    addresses = [a for a in addresses if a]
    return bool(addresses) and bool(domains) and all(domain(a) in domains for a in addresses)


def internal_only(settings: Any, attr: str = "internal_email_domains") -> Callable[[str, tuple, dict], str | None]:
    """The guard's allow check: send_internal reaches only the company's domains (`settings.<attr>`, read at call
    time)."""
    def allow(method: str, args: tuple, kwargs: dict) -> str | None:
        if method != "send_internal":
            return None
        msg: ExternalEmail = args[0] if args else kwargs["msg"]
        domains = getattr(settings, attr, frozenset())
        if not is_internal([*msg.to, *msg.cc], domains):
            return "a recipient is not in the company's e-mail domains"
        return None
    return allow


# The summary's digests are keyed with a random key of this process, never written anywhere: a plain hash of a short
# body (the sign-in code mail is fixed text plus 6 digits) gives the body back after a million tries. Two refusals of
# one message in a process still match; across restarts they do not.
_DIGEST_KEY = secrets.token_bytes(32)


def _digest(data: bytes | str | None) -> str | None:
    if data is None:
        return None
    return hmac.new(_DIGEST_KEY, data.encode() if isinstance(data, str) else bytes(data), hashlib.sha256).hexdigest()


def summary(method: str, args: tuple, kwargs: dict) -> dict[str, Any]:  # noqa: ARG001
    msg: ExternalEmail = args[0] if args else kwargs["msg"]
    return {
        "recipients": [*msg.to, *msg.cc],
        "subject": msg.subject,
        "body_hmac": _digest(msg.body_text),
        "body_html_hmac": _digest(msg.body_html),
        "attachments": [{"name": n, "size": len(d), "hmac": _digest(d)} for n, d, _ in msg.attachments],
    }


class FakeEmail:
    """`script` (optional) is called with the attempt number and may raise
    NotAccepted / AcceptedThenFailed to simulate the server's answer."""

    def __init__(self, script: Callable[[int], None] | None = None) -> None:
        self.sent: list[ExternalEmail] = []
        self.attempts = 0
        self.script = script

    async def send_external(self, msg: ExternalEmail) -> None:
        self.attempts += 1
        if self.script is not None:
            self.script(self.attempts)
        self.sent.append(msg)

    async def send_internal(self, msg: ExternalEmail) -> None:
        await self.send_external(msg)


class SmtpEmail:
    def __init__(self, *, host: str, port: int, username: str | None, password: Callable[[], str | None],
                 sender: str, starttls: bool = True, timeout: float = 30.0) -> None:
        self.host, self.port, self.username, self.password = host, port, username, password
        self.sender, self.starttls, self.timeout = sender, starttls, timeout

    def _message(self, msg: ExternalEmail):
        from email.message import EmailMessage
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.sender, ", ".join(msg.to), msg.subject
        if msg.cc:
            m["Cc"] = ", ".join(msg.cc)
        if msg.reply_to:
            m["Reply-To"] = msg.reply_to
        m.set_content(msg.body_text)
        if msg.body_html:
            m.add_alternative(msg.body_html, subtype="html")
        for name, data, mime in msg.attachments:
            main, _, sub = mime.partition("/")
            m.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=name)
        return m

    async def send_external(self, msg: ExternalEmail) -> None:
        import aiosmtplib

        from uniops_base.outbox import AcceptedThenFailed, NotAccepted
        if not self.host:
            raise NotAccepted("no SMTP server configured")
        try:
            await aiosmtplib.send(
                self._message(msg), hostname=self.host, port=self.port, username=self.username or None,
                password=(self.password() or None) if self.username else None, start_tls=self.starttls,
                timeout=self.timeout, recipients=[*msg.to, *msg.cc])
        except (aiosmtplib.SMTPConnectError, aiosmtplib.SMTPConnectTimeoutError, aiosmtplib.SMTPAuthenticationError,
                aiosmtplib.SMTPRecipientsRefused, aiosmtplib.SMTPSenderRefused, aiosmtplib.SMTPDataError,
                aiosmtplib.SMTPHeloError, aiosmtplib.SMTPNotSupported, OSError) as e:
            raise NotAccepted(f"the mail server did not take the message: {type(e).__name__}") from e
        except aiosmtplib.SMTPException as e:
            raise AcceptedThenFailed(f"the mail server failed after the message: {type(e).__name__}") from e

    async def send_internal(self, msg: ExternalEmail) -> None:
        await self.send_external(msg)


def smtp_from_env(env: Mapping[str, str], prefix: str) -> SmtpEmail | None:
    """The SMTP gateway from `<prefix>_SMTP_*` and `<prefix>_SECRET_SMTP` (see the module); None without a host. A
    port or a From that is not one plain mailbox refuses to start."""
    host = (env.get(f"{prefix}_SMTP_HOST") or "").strip()
    if not host:
        return None
    try:
        port = int(env.get(f"{prefix}_SMTP_PORT") or 587)
    except ValueError:
        raise ValueError(f"{prefix}_SMTP_PORT is not a number") from None
    if not 0 < port < 65536:
        raise ValueError(f"{prefix}_SMTP_PORT is out of range")
    sender = env.get(f"{prefix}_SMTP_FROM") or ""
    if plain_address(sender) is None:
        raise ValueError(f"{prefix}_SMTP_FROM is not one plain e-mail address")
    secret = f"{prefix}_SECRET_SMTP"
    return SmtpEmail(host=host, port=port, username=env.get(f"{prefix}_SMTP_USER") or None,
                     password=lambda: env.get(secret), sender=sender,
                     starttls=(env.get(f"{prefix}_SMTP_STARTTLS") or "1") != "0")


class GatewayMailer:
    """The identity provider's `Mailer` (identity/provider/mail.py) over an e-mail gateway: `send_internal` by default
    (people's sign-in mail goes to the company's addresses), `send_external` when the application says so."""

    def __init__(self, gateway: Any, *, method: str = "send_internal") -> None:
        if method not in WRITES:
            raise ValueError(f"method is one of {WRITES}")
        self._send = getattr(gateway, method)

    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None:  # noqa: ARG002
        await self._send(ExternalEmail(to=(to,), subject=subject, body_text=text))


__all__ = ["READS", "WRITES", "EmailGateway", "ExternalEmail", "FakeEmail", "GatewayMailer", "SmtpEmail", "domain",
           "guarded", "internal_only", "is_internal", "plain_address", "smtp_from_env", "summary"]
