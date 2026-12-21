"""E-mail (uniops_base/email.py, phase-2 gap 2): Sales' internal-address cases, the real SMTP gateway against a small
SMTP server in the test (delivered, refused before DATA, failed after it, no header injection), the settings from the
environment, and the provider's Mailer behind the guard (switch off: nothing leaves, the summary has no body).
Every refusal has its admission beside it."""
from __future__ import annotations

import ast
import asyncio
import datetime
import email
import hashlib
import logging
import pathlib
import re
from types import SimpleNamespace

import pytest

from uniops_base.email import (ExternalEmail, FakeEmail, GatewayMailer, SmtpEmail, guarded, internal_only,
                               is_internal, plain_address, smtp_from_env, summary)
from uniops_base.guard import GuardedGateway, Suppressed
from uniops_base.outbox import NotAccepted

D = frozenset({"crm.example"})


# ---- Sales' cases (tests/integrations/test_email_internal.py) -------------------------------------------------------

def test_company_addresses_are_internal_with_or_without_a_name():
    assert is_internal(["a@crm.example", "Ann <b@CRM.example>"], D)
    assert plain_address("a.b+c@crm.example") == "a.b+c@crm.example"


@pytest.mark.parametrize("bad", ["x@evil.com#@crm.example", '"x@evil.com"@crm.example', "a@crm.example@evil.com",
                                 "a@evil.com", "", "a", "@crm.example", "a@crm.example>"])
def test_anything_else_is_not(bad):
    assert not is_internal([bad], D)


def test_one_outside_address_makes_the_whole_message_external():
    assert not is_internal(["a@crm.example", "b@partner.example"], D)
    assert not is_internal([], D) and not is_internal(["a@crm.example"], frozenset())


# ---- a small SMTP server --------------------------------------------------------------------------------------------

class Smtp:
    """Speaks enough SMTP for aiosmtplib (no TLS): `refuse_rcpt` answers 550 to RCPT; `drop_after_data` takes the
    message (250) and then closes before QUIT; `drop_in_data` closes once the message is in, before answering."""

    def __init__(self, *, refuse_rcpt: bool = False, drop_after_data: bool = False, drop_in_data: bool = False) -> None:
        self.refuse_rcpt, self.drop_after_data, self.drop_in_data = refuse_rcpt, drop_after_data, drop_in_data
        self.messages: list[tuple[list[str], bytes]] = []
        self.server: asyncio.AbstractServer | None = None

    async def __aenter__(self) -> Smtp:
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        assert self.server is not None
        self.server.close()
        await self.server.wait_closed()

    async def _client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        async def say(line: str) -> None:
            w.write(line.encode() + b"\r\n")
            await w.drain()
        rcpts: list[str] = []
        await say("220 test ESMTP")
        try:
            while line := (await r.readline()).decode().strip():
                verb = line.split(" ", 1)[0].upper()
                if verb in ("EHLO", "HELO"):
                    await say("250 test")
                elif verb == "MAIL":
                    rcpts = []
                    await say("250 ok")
                elif verb == "RCPT":
                    if self.refuse_rcpt:
                        await say("550 no such mailbox")
                    else:
                        rcpts.append(line.split(":", 1)[1].strip(" <>"))
                        await say("250 ok")
                elif verb == "DATA":
                    await say("354 go ahead")
                    data = b""
                    while (chunk := await r.readline()) != b".\r\n":
                        data += chunk
                    self.messages.append((rcpts, data))
                    if self.drop_in_data:
                        w.close()
                        return
                    await say("250 queued")
                    if self.drop_after_data:
                        w.close()
                        return
                elif verb == "QUIT":
                    await say("221 bye")
                    break
                else:
                    await say("250 ok")
        finally:
            w.close()


def gateway(port: int, **kw) -> SmtpEmail:
    return SmtpEmail(host="127.0.0.1", port=port, username=None, password=lambda: None,
                     sender="UniOps <no-reply@crm.example>", starttls=False, timeout=5, **kw)


async def test_the_smtp_gateway_delivers_text_html_cc_and_an_attachment():
    async with Smtp() as srv:
        await gateway(srv.port).send_external(ExternalEmail(
            to=("ann@crm.example",), cc=("bo@crm.example",), subject="Your report", body_text="Hello Ann",
            body_html="<p>Hello <b>Ann</b></p>", reply_to="desk@crm.example",
            attachments=(("report.pdf", b"%PDF-1.4 x", "application/pdf"),)))
    [(rcpts, data)] = srv.messages
    assert rcpts == ["ann@crm.example", "bo@crm.example"]  # admit: To and Cc both reached
    m = email.message_from_bytes(data)
    assert (m["From"], m["To"], m["Cc"], m["Subject"], m["Reply-To"]) == (
        "UniOps <no-reply@crm.example>", "ann@crm.example", "bo@crm.example", "Your report", "desk@crm.example")
    parts = {p.get_content_type(): p for p in m.walk() if not p.is_multipart()}
    assert "Hello Ann" in parts["text/plain"].get_payload(decode=True).decode()
    assert "<b>Ann</b>" in parts["text/html"].get_payload(decode=True).decode()
    assert parts["application/pdf"].get_filename() == "report.pdf"


async def test_a_refused_recipient_or_a_drop_before_the_answer_is_not_accepted_and_a_drop_after_it_is_sent():
    async with Smtp(refuse_rcpt=True) as srv:
        with pytest.raises(NotAccepted, match="did not take"):  # deny: safe to send again
            await gateway(srv.port).send_external(ExternalEmail(to=("x@crm.example",), subject="s", body_text="b"))
    assert srv.messages == []
    async with Smtp(drop_in_data=True) as srv:
        # As in Sales: no answer to the message is "not taken" (sent again; at worst a second copy, never none).
        with pytest.raises(NotAccepted, match="SMTPServerDisconnected"):
            await gateway(srv.port).send_external(ExternalEmail(to=("x@crm.example",), subject="s", body_text="b"))
    async with Smtp(drop_after_data=True) as srv:  # admit: the server answered 250, a lost QUIT changes nothing
        await gateway(srv.port).send_external(ExternalEmail(to=("x@crm.example",), subject="s", body_text="b"))
    assert len(srv.messages) == 1
    with pytest.raises(NotAccepted, match="no SMTP server configured"):
        await SmtpEmail(host="", port=25, username=None, password=lambda: None, sender="a@crm.example").send_external(
            ExternalEmail(to=("x@crm.example",), subject="s", body_text="b"))


async def test_a_line_break_in_a_header_never_becomes_a_header_of_its_own():
    async with Smtp() as srv:
        for evil in ({"subject": "Hi\r\nBcc: spy@evil.example"}, {"to": ("x@crm.example\r\nBcc: spy@evil.example",)}):
            msg = ExternalEmail(**{"to": ("x@crm.example",), "subject": "s", "body_text": "b", **evil})
            with pytest.raises(Exception):  # deny: refused before anything is sent  # noqa: B017
                await gateway(srv.port).send_external(msg)
    assert srv.messages == []


def test_smtp_settings_come_from_the_application_s_environment_and_the_password_is_read_at_each_send():
    env = {"APP_SMTP_HOST": "mail.crm.example", "APP_SMTP_PORT": "2525", "APP_SMTP_USER": "uniops",
           "APP_SMTP_FROM": "UniOps <no-reply@crm.example>", "APP_SECRET_SMTP": "first"}
    gw = smtp_from_env(env, "APP")
    assert gw is not None and (gw.host, gw.port, gw.username, gw.sender, gw.starttls) == (
        "mail.crm.example", 2525, "uniops", "UniOps <no-reply@crm.example>", True)
    env["APP_SECRET_SMTP"] = "rotated"
    assert gw.password() == "rotated"  # read when sending, never kept
    assert "rotated" not in repr(vars(gw)) and "first" not in repr(vars(gw))
    assert smtp_from_env({}, "APP") is None  # no host: nothing to send with
    assert smtp_from_env({**env, "APP_SMTP_STARTTLS": "0"}, "APP").starttls is False
    for bad, words in (({"APP_SMTP_PORT": "x"}, "not a number"), ({"APP_SMTP_PORT": "70000"}, "out of range"),
                       ({"APP_SMTP_FROM": "a@b@c"}, "not one plain")):
        with pytest.raises(ValueError, match=words):  # deny: refuses to start
            smtp_from_env({**env, **bad}, "APP")


# ---- the provider's Mailer behind the guard -------------------------------------------------------------------------

def guarded_mailer(settings, fake: FakeEmail, refused: list) -> GatewayMailer:
    gw = GuardedGateway(fake, settings=settings, guarded=guarded("email_external", "email_internal"), name="email",
                        allow=internal_only(settings), summarise=summary, on_refused=refused.append)
    return GatewayMailer(gw)


async def test_the_mailer_sends_internal_mail_only_while_its_switch_is_on_and_only_to_company_addresses():
    settings = SimpleNamespace(email_external=False, email_internal=False, internal_email_domains=D)
    fake, refused = FakeEmail(), []
    mailer = guarded_mailer(settings, fake, refused)
    with pytest.raises(Suppressed):  # deny: the switch is off
        await mailer.send("ann@crm.example", "Your UniOps sign-in code", "Your code is 123456.", kind="sign_in_code")
    assert fake.sent == [] and refused[-1].reason == "switch off"
    assert "123456" not in repr(refused[-1].summary) and refused[-1].summary["body_hmac"]  # never the body
    settings.email_internal = True
    await mailer.send("ann@crm.example", "Your UniOps sign-in code", "Your code is 123456.", kind="sign_in_code")
    assert [(m.to, m.subject) for m in fake.sent] == [(("ann@crm.example",), "Your UniOps sign-in code")]  # admit
    with pytest.raises(Suppressed):  # deny: not a company address, though the switch is on
        await mailer.send("ann@gmail.example", "Your UniOps sign-in code", "Your code is 654321.", kind="sign_in_code")
    assert refused[-1].reason == "a recipient is not in the company's e-mail domains" and len(fake.sent) == 1
    with pytest.raises(ValueError):
        GatewayMailer(fake, method="send_anything")


def _hex_strings(text: str) -> set[str]:
    return set(re.findall(r"[0-9a-f]{32,}", text))


@pytest.mark.parametrize("to", ["ann@crm.example", "ann@gmail.example"])  # switch off; an outside address
async def test_a_refused_code_mail_leaves_nothing_a_brute_force_over_every_code_can_match(caplog, to):
    """The code mail is fixed text plus 6 digits: a plain digest of it gives the code back after 10^6 tries. Here the
    log and the refusal record are searched for the code and for any digest of any of the million possible bodies."""
    from uniops_base.identity.provider.second_step import SecondStep
    settings = SimpleNamespace(email_external=False, email_internal=to.endswith("@gmail.example"),
                               internal_email_domains=D)
    refused: list = []
    mailer = guarded_mailer(settings, FakeEmail(), refused)
    caught = CaughtMailer(mailer)
    step = SecondStep.__new__(SecondStep)
    step.p = SimpleNamespace(settings=SimpleNamespace(mailer=caught, limits=SimpleNamespace(
        code_ttl=datetime.timedelta(minutes=10))))
    caplog.set_level(logging.DEBUG)
    sent = await step._send(SimpleNamespace(email=to), "987654")
    assert sent is False  # the page says it could not be sent
    [(subject, body)] = caught.calls
    assert "987654" in body and "987654" not in subject  # admit: this is the code mail, the code only in its body
    leaked = f"{caplog.text} {refused!r}"
    assert "987654" not in leaked and "Suppressed" in caplog.text
    found = _hex_strings(leaked)
    assert found, "the record should carry a digest (else this test proves nothing)"
    prefix, suffix = body.split("987654")
    for code in range(10 ** 6):
        text = f"{prefix}{code:06d}{suffix}".encode()
        for algo in (hashlib.sha256, hashlib.sha1, hashlib.md5, hashlib.sha512):
            assert algo(text).hexdigest() not in found, f"code {code:06d} recovered via {algo.__name__}"


class CaughtMailer:
    """Passes to the real mailer, keeping what it was asked to send (to know the body the brute force rebuilds)."""

    def __init__(self, inner: GatewayMailer) -> None:
        self.inner, self.calls = inner, []

    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None:
        self.calls.append((subject, text))
        await self.inner.send(to, subject, text, kind=kind)


def test_no_provider_mail_subject_carries_a_code_or_a_link():
    """Every subject the provider mails is a fixed string: read from the source, each `mailer.send(` call's second
    argument is a plain literal (no f-string, no variable), or a choice between two."""
    root = pathlib.Path(__file__).resolve().parents[1] / "uniops_base" / "identity" / "provider"
    calls = []
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "send" \
                    and "mailer" in ast.unparse(node.func.value):
                calls.append((path.name, node.args[1]))
    assert len(calls) == 3  # the code, the password link, and the notice to an old address (EMAIL_CHANGED)
    for name, subject in calls:
        for one in (subject.body, subject.orelse) if isinstance(subject, ast.IfExp) else (subject,):
            assert isinstance(one, ast.Constant) and isinstance(one.value, str), name
            assert not re.search(r"\d|https?:", one.value), (name, one.value)
