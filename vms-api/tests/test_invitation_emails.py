"""Invitations, slice D: email templates, HTML emails with the logo, the area
supervisor opt-in, one Host summary, the privacy notice.

Every denial test has a matching admission test, so a check that refuses
everybody cannot pass.
"""
import base64
import email
import uuid
from datetime import timedelta
from email import policy
from email.message import EmailMessage

import pytest
from sqlalchemy import select, update

from app.core.plant_time import fmt_date, plant_today
from app.models.invitation import InvitationEntry
from app.models.vms_config import VmsConfig
from app.models.zone import Zone
from app.services import email_templates as et
from app.services import notifications as notifications_svc
from tests.conftest import authed_client, make_token, make_user
from tests.test_invitations import (  # noqa: F401  (fixtures used by name)
    GMP_ANSWERS,
    Browser,
    _audit_rows,
    _create,
    _factory,
    _fresh_limiter,
    public_client,
    sent_emails,
)

# A real 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
SUPERVISOR = "supervisor@vms-test.com"


# ── Fixtures / helpers ──────────────────────────────────────────────────────-

async def _reset_config(test_engine) -> None:
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(
            email_templates={}, email_logo=None, email_logo_type=None, notification_contacts={},
        ))
        await db.execute(update(Zone).values(supervisor_email=None))
        await db.commit()


@pytest.fixture(autouse=True)
async def _clean_config(test_engine):
    """Templates, logo, contacts and supervisors are shared by the whole test
    session: start and end every test with none."""
    await _reset_config(test_engine)
    yield
    await _reset_config(test_engine)


@pytest.fixture
def smtp_out(monkeypatch):
    """The real MIME message, via the real _send_email, with SMTP faked."""
    out: list[EmailMessage] = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):  # noqa: ARG002
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            pass

        def login(self, *a):
            pass

        def send_message(self, msg):
            out.append(email.message_from_bytes(msg.as_bytes(), policy=policy.default))

    async def _cfg(db):  # noqa: ARG001
        return {"host": "smtp.test", "port": 25, "from_email": "vms@vms-test.com"}

    monkeypatch.setattr(notifications_svc.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(notifications_svc, "_load_smtp_config", _cfg)
    return out


async def _put_template(admin_client, key: str, **over):
    current = next(t for t in (await admin_client.get("/api/v1/admin/email-templates")).json()
                   if t["key"] == key)
    body = {"subject": current["subject"], "body": current["body"],
            "copy_host": current["copy_host"],
            "copy_area_supervisor": current["copy_area_supervisor"]}
    body.update(over)
    return await admin_client.put(f"/api/v1/admin/email-templates/{key}", json=body)


async def _add_rows(token: str, rows: list[dict]) -> None:
    async with public_client() as pc:
        b = Browser(pc, token)
        for r in rows:
            resp = await b.add(**r)
            assert resp.status_code == 201, resp.text


async def _set_supervisor(test_engine, code: str, address: str | None) -> None:
    async with _factory(test_engine)() as db:
        await db.execute(update(Zone).where(Zone.code == code).values(supervisor_email=address))
        await db.commit()


def _days(start, end) -> str:
    return fmt_date(start) if start == end else f"{fmt_date(start)} to {fmt_date(end)}"


# ── 1. Default templates = today's wording ──────────────────────────────────-

async def test_default_invitation_email_is_todays_wording(requester, sent_emails):
    user, client = requester
    today = plant_today()
    body, _ = await _create(client)
    contact = sent_emails[0]
    assert contact["subject"] == "VMS — Visitor registration invitation"
    assert contact["body"] == "\n".join([
        "Hello Carla Contact,",
        "",
        f"{user.full_name} has invited your visitors to our site. Please enter each "
        "person who will come, one row per visitor, using this link:",
        "",
        body["registration_url"],
        "",
        "Company / event: Acme Audit Week",
        f"Date(s):         {_days(today, today + timedelta(days=4))}",
        "Planned times:   09:00 to 17:00 (plant time)",
        "Area:            Office",
        "Visitors:        about 5",
        f"Host:            {user.full_name}",
        "PPE:             protective equipment is needed and will be provided",
        "",
        "Message from the Host:",
        "Please bring ID.",
        "",
        f"The link works until the end of {fmt_date(today + timedelta(days=4))}. No login is needed.",
        "",
        "If you were not expecting this email, you can ignore it.",
        "",
    ])
    host_copy = sent_emails[1]
    assert host_copy["subject"] == "VMS — Copy of your visitor registration invitation"
    assert host_copy["body"] == (
        "This is a copy of the invitation sent to Carla Contact <carla@acme.example>.\n\n"
        + contact["body"]
    )


async def test_default_without_optional_lines_and_resend(requester, sent_emails):
    user, client = requester
    today = plant_today()
    body, _ = await _create(client, message=None, ppe_needed=False, ppe_notes=None,
                            end_date=today.isoformat())
    lines = sent_emails[0]["body"].split("\n")
    i = lines.index(f"Host:            {user.full_name}")
    # No PPE line, no message block, no doubled blank line.
    assert lines[i + 1:i + 3] == ["", f"The link works until the end of {fmt_date(today)}. No login is needed."]
    assert "Date(s):         " + fmt_date(today) in lines
    sent_emails.clear()
    resp = await client.post(f"/api/v1/invitations/{body['id']}/resend")
    assert resp.status_code == 200, resp.text
    lines = sent_emails[0]["body"].split("\n")
    j = lines.index(f"The link works until the end of {fmt_date(today)}. No login is needed.")
    assert lines[j + 1:j + 4] == [
        "This is a reminder: the link is the same as in the earlier email.", "",
        "If you were not expecting this email, you can ignore it.",
    ]


async def test_default_ppe_request_is_todays_wording(requester, test_engine, sent_emails):
    user, client = requester
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(notification_contacts={"ppe_email": "ppe@vms-test.com"}))
        await db.commit()
    today = plant_today()
    body, token = await _create(client, end_date=today.isoformat())
    await _add_rows(token, [{"first_name": "A"}, {"first_name": "B"}])
    assert (await client.post(f"/api/v1/invitations/{body['id']}/confirm")).status_code == 200
    ppe = [m for m in sent_emails if m["to"] == "ppe@vms-test.com"]
    assert len(ppe) == 1
    assert ppe[0]["subject"] == f"VMS — PPE prep needed for 2 visitors ({fmt_date(today)})"
    text = ppe[0]["body"]
    assert text.startswith("Visitors invited by the Host were confirmed and the Host requested PPE.\n\n"
                           f"Visit date:     {fmt_date(today)}\nVisitors:       2\nPlanned arrival:")
    assert text.endswith(f"Access area:    Office\nHost:           {user.full_name}\n\n"
                         "Host notes: Safety shoes\n\n"
                         "Please pre-stage the gear before the visitors' planned arrival.\n")
    # Default: no copy of the PPE request to the Host (as before templates).
    assert not [m for m in sent_emails if m["subject"] == notifications_svc.PPE_HOST_COPY_SUBJECT]


def test_every_default_template_passes_its_own_check():
    for spec in et.TEMPLATES.values():
        et.check(spec, spec.subject, spec.body)   # raises on a problem
    # Admission counterpart of the checks below: the registry is not empty.
    assert {"invitation_link", "send_back", "rows_added", "my_visit", "contact_links",
            "check_in_summary", "health_failed", "ppe_request"} == set(et.TEMPLATES)


# ── 2. Edited templates, placeholders ───────────────────────────────────────-

async def test_edited_template_is_used(requester, admin, test_engine, sent_emails):
    _, admin_client = admin
    user, client = requester
    resp = await _put_template(admin_client, "invitation_link",
                               subject="Invite from {{host_name}} for {{dates}}",
                               body="Hi {{contact_name}}!\nOpen {{link}}\n{{ppe}}\nBye")
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_default"] is False
    body, _ = await _create(client, ppe_needed=False, ppe_notes=None)
    contact = sent_emails[0]
    assert contact["subject"].startswith(f"Invite from {user.full_name} for ")
    assert contact["body"] == f"Hi Carla Contact!\nOpen {body['registration_url']}\nBye"
    # Reset brings the default back.
    resp = await admin_client.post("/api/v1/admin/email-templates/invitation_link/reset")
    assert resp.status_code == 200 and resp.json()["is_default"] is True
    assert resp.json()["subject"] == "VMS — Visitor registration invitation"
    rows = await _audit_rows(test_engine, action_type="admin.email_template.update")
    assert rows and rows[-1].old_value["invitation_link"]["is_default"] is True
    assert rows[-1].new_value["invitation_link"]["subject"].startswith("Invite from")




async def test_unknown_placeholder_refused_known_admitted(admin):
    _, c = admin
    resp = await _put_template(c, "send_back", body="Hello {{contact_name}} {{password}}")
    assert resp.status_code == 422
    assert "unknown placeholder {{password}}" in resp.json()["detail"]
    resp = await _put_template(c, "send_back", body="Hello {{contact_name}} {{ unclosed")
    assert resp.status_code == 422
    resp = await _put_template(c, "send_back", body="Hello {{ contact_name }}, see {{link}}")
    assert resp.status_code == 200, resp.text


async def test_typed_text_can_never_reach_a_subject(admin, requester, test_engine, sent_emails):
    _, c = admin
    # Denials: placeholders holding text typed outside the company.
    for key, name in (("invitation_link", "contact_name"), ("invitation_link", "company_or_event"),
                      ("invitation_link", "host_message"), ("send_back", "note"),
                      ("my_visit", "visitor_first_name"), ("health_failed", "visitor"),
                      ("contact_links", "visitor_links"), ("ppe_request", "ppe_notes")):
        resp = await _put_template(c, key, subject=f"VMS {{{{{name}}}}}")
        assert resp.status_code == 422, (key, name)
        assert "cannot be used in a subject" in resp.json()["detail"]
    # Admission: a system value is fine.
    assert (await _put_template(c, "my_visit", subject="Visit on {{visit_date}}")).status_code == 200
    # No subject placeholder anywhere is one a visitor, contact or Host types.
    system = {"host_name", "zone", "dates", "end_date", "expected_visitors", "waiting",
              "interval_minutes", "visit_date", "arrival_time", "departure_time",
              "visitor_count", "visitors", "planned_arrival"}
    for spec in et.TEMPLATES.values():
        assert {p.name for p in spec.placeholders if p.subject} <= system, spec.key
    # Even a subject written straight into the database renders typed text empty.
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(email_templates={
            "invitation_link": {"subject": "X {{contact_name}}{{company_or_event}} Y", "body": "b {{link}}"},
        }))
        await db.commit()
    _, client = requester
    await _create(client, contact_name="Evil Contact", company_or_event="Evil\r\nBcc: x@y.z")
    assert sent_emails[0]["subject"] == "X Y"


async def test_subject_must_be_one_line(admin):
    _, c = admin
    assert (await _put_template(c, "rows_added", subject="A\r\nBcc: x@y.z")).status_code == 422
    assert (await _put_template(c, "rows_added", subject="A {{waiting}}")).status_code == 200


# ── 3. HTML: everything escaped ─────────────────────────────────────────────-

async def test_html_escapes_admin_text_and_typed_values(admin, requester, sent_emails):
    _, c = admin
    resp = await _put_template(
        c, "send_back",
        body="<script>alert('admin')</script> \"quoted\" & co\n\n{{contact_name}} said: {{note}}\n{{link}}",
    )
    assert resp.status_code == 200, resp.text
    _, client = requester
    body, _ = await _create(client, contact_name="<img src=x onerror=alert(1)> \"Carla\"")
    sent_emails.clear()
    resp = await client.post(f"/api/v1/invitations/{body['id']}/send-back",
                             json={"note": "<script>steal()</script> it's \"here\""})
    assert resp.status_code == 200, resp.text
    html = sent_emails[0]["html"]
    assert "<script" not in html and "<img" not in html
    assert "&lt;script&gt;alert(&#x27;admin&#x27;)&lt;/script&gt; &quot;quoted&quot; &amp; co" in html
    assert "&lt;img src=x onerror=alert(1)&gt; &quot;Carla&quot;" in html
    assert "&lt;script&gt;steal()&lt;/script&gt; it&#x27;s &quot;here&quot;" in html
    # The only link is the system-made registration URL.
    url = body["registration_url"]
    assert f'<a href="{url}">{url}</a>' in html
    assert html.count("<a ") == 1
    # The plain-text part keeps the text as typed.
    assert "<script>steal()</script>" in sent_emails[0]["body"]


def test_link_value_that_is_not_http_is_not_a_link():
    frag = et.render_html_fragment("{{link}}", {"link": et.Link("javascript:alert(1)")})
    assert "<a" not in frag and "javascript:alert(1)" in frag
    frag = et.render_html_fragment("{{link}}", {"link": et.Link("https://vms.example/x?a=1&b=\"2\"")})
    assert '<a href="https://vms.example/x?a=1&amp;b=&quot;2&quot;">' in frag


# ── 4. Multipart and the inline logo ────────────────────────────────────────-

def _parts(msg) -> list[str]:
    return [p.get_content_type() for p in msg.walk()]


async def test_multipart_without_logo(requester, smtp_out):
    _, client = requester
    await _create(client)
    msg = smtp_out[0]
    assert msg.get_content_type() == "multipart/alternative"
    assert _parts(msg) == ["multipart/alternative", "text/plain", "text/html"]
    html = msg.get_body(("html",)).get_content()
    assert "<img" not in html and "cid:" not in html
    assert "Hello Carla Contact," in msg.get_body(("plain",)).get_content()


async def test_multipart_with_inline_logo(requester, admin, smtp_out):
    _, c = admin
    resp = await c.put("/api/v1/admin/email-logo",
                       json={"content_base64": base64.b64encode(PNG).decode()})
    assert resp.status_code == 200, resp.text
    _, client = requester
    await _create(client)
    msg = smtp_out[0]
    assert _parts(msg) == ["multipart/alternative", "text/plain", "multipart/related",
                           "text/html", "image/png"]
    image = [p for p in msg.walk() if p.get_content_type() == "image/png"][0]
    assert image.get_content() == PNG
    cid = image["Content-ID"].strip("<>")
    html = msg.get_body(("html",)).get_content()
    assert f'src="cid:{cid}"' in html
    assert "http" not in html.split("<img", 1)[1].split(">", 1)[0]   # never a remote URL


async def test_old_email_is_unchanged_plain_text(admin, smtp_out):
    """An older VMS email (the SMTP test) is byte for byte what the code
    before templates built: one text/plain part, no HTML."""
    _, c = admin
    resp = await c.post("/api/v1/admin/smtp-test", json={"to_email": "ops@vms-test.com"})
    assert resp.status_code == 200 and resp.json()["delivered"] is True
    msg = smtp_out[0]
    before = EmailMessage()
    before["From"] = "vms@vms-test.com"
    before["To"] = "ops@vms-test.com"
    before["Subject"] = "VMS SMTP test"
    before.set_content("This is a test email from the VMS Admin panel.\n"
                       "If you can read this, the SMTP settings are correct.\n")
    assert msg.as_bytes() == email.message_from_bytes(before.as_bytes(), policy=policy.default).as_bytes()
    assert not msg.is_multipart() and msg.get_content_type() == "text/plain"


# ── 5. Logo upload ──────────────────────────────────────────────────────────-

async def test_logo_upload_refusals_and_admission(admin, requester):
    _, c = admin

    async def put(data: bytes):
        return await c.put("/api/v1/admin/email-logo",
                           json={"content_base64": base64.b64encode(data).decode()})

    # Denials: SVG, a text file renamed .png, an oversize PNG, not base64.
    assert (await put(SVG)).status_code == 422
    assert (await put(b"just some text, saved as logo.png")).status_code == 422
    assert (await put(PNG + b"\0" * (200 * 1024))).status_code == 422
    assert (await c.put("/api/v1/admin/email-logo", json={"content_base64": "%%%"})).status_code == 422
    assert (await c.get("/api/v1/admin/email-logo")).json() is None
    # A non-admin may not upload.
    _, client = requester
    assert (await client.put("/api/v1/admin/email-logo",
                             json={"content_base64": base64.b64encode(PNG).decode()})).status_code == 403
    # Admission: a real PNG (and a JPEG header).
    resp = await put(PNG)
    assert resp.status_code == 200 and resp.json()["content_type"] == "image/png"
    got = (await c.get("/api/v1/admin/email-logo")).json()
    assert base64.b64decode(got["data_base64"]) == PNG and got["size"] == len(PNG)
    assert et.logo_subtype(b"\xff\xd8\xff\xe0" + b"\0" * 10) == "jpeg"
    assert (await c.delete("/api/v1/admin/email-logo")).status_code == 204
    assert (await c.get("/api/v1/admin/email-logo")).json() is None


# ── 6. Area supervisor opt-in ───────────────────────────────────────────────-

async def test_zone_supervisor_email_is_validated(admin, test_engine):
    _, c = admin
    async with _factory(test_engine)() as db:
        zone_id = (await db.execute(select(Zone.id).where(Zone.code == "office"))).scalar_one()
    assert (await c.patch(f"/api/v1/admin/zones/{zone_id}",
                          json={"supervisor_email": "not-an-email"})).status_code == 422
    resp = await c.patch(f"/api/v1/admin/zones/{zone_id}", json={"supervisor_email": SUPERVISOR})
    assert resp.status_code == 200 and resp.json()["supervisor_email"] == SUPERVISOR
    # Another change leaves it alone; "" clears it.
    resp = await c.patch(f"/api/v1/admin/zones/{zone_id}", json={"sort_order": 10})
    assert resp.json()["supervisor_email"] == SUPERVISOR
    resp = await c.patch(f"/api/v1/admin/zones/{zone_id}", json={"supervisor_email": ""})
    assert resp.status_code == 200 and resp.json()["supervisor_email"] is None


async def test_supervisor_copy_only_when_opted_in_and_set(admin, requester, test_engine, sent_emails):
    _, c = admin
    _, client = requester

    def to_supervisor():
        return [m for m in sent_emails if m["to"] == SUPERVISOR]

    # Set but not opted in (the default): no copy.
    await _set_supervisor(test_engine, "office", SUPERVISOR)
    await _create(client)
    assert to_supervisor() == []
    # Opted in but the zone has none: no copy.
    assert (await _put_template(c, "invitation_link", copy_area_supervisor=True)).status_code == 200
    await _set_supervisor(test_engine, "office", None)
    sent_emails.clear()
    await _create(client)
    assert to_supervisor() == []
    # Opted in and set: one copy.
    await _set_supervisor(test_engine, "office", SUPERVISOR)
    sent_emails.clear()
    await _create(client)
    copies = to_supervisor()
    assert len(copies) == 1
    assert copies[0]["subject"] == "Copy: VMS — Visitor registration invitation"
    assert copies[0]["body"].startswith("This is a copy of the invitation sent to Carla Contact")


async def test_copy_host_can_be_switched_off(admin, requester, sent_emails):
    _, c = admin
    user, client = requester
    assert (await _put_template(c, "invitation_link", copy_host=False)).status_code == 200
    await _create(client)
    assert [m["to"] for m in sent_emails] == ["carla@acme.example"]


# ── 7. One summary to the Host ──────────────────────────────────────────────-

async def test_twenty_visitors_twenty_emails_one_host_summary(requester, test_engine, sent_emails):
    user, client = requester
    body, token = await _create(client, expected_visitors=20)
    await _add_rows(token, [{"first_name": f"V{i:02d}", "email": f"v{i:02d}@acme.example"}
                            for i in range(20)])
    sent_emails.clear()
    resp = await client.post(f"/api/v1/invitations/{body['id']}/confirm")
    assert resp.status_code == 200, resp.text
    visitors = [m for m in sent_emails if m["subject"] == notifications_svc.MY_VISIT_SUBJECT]
    assert sorted(m["to"] for m in visitors) == sorted(f"v{i:02d}@acme.example" for i in range(20))
    to_host = [m for m in sent_emails if m["to"] == user.email]
    assert len(to_host) == 1
    assert to_host[0]["subject"] == "VMS — Check-in QR codes sent to 20 visitor(s)"
    for i in range(20):
        assert f"v{i:02d}@acme.example" in to_host[0]["body"]
    # No personal link is in the Host's summary.
    for e in resp.json()["entries"]:
        assert e["my_visit_url"] not in to_host[0]["body"]


async def test_ppe_host_copy_is_one_email_for_all_days(admin, requester, test_engine, sent_emails):
    _, c = admin
    user, client = requester
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(notification_contacts={"ppe_email": "ppe@vms-test.com"}))
        await db.commit()
    assert (await _put_template(c, "ppe_request", copy_host=True)).status_code == 200
    today = plant_today()
    body, token = await _create(client, end_date=(today + timedelta(days=1)).isoformat())
    await _add_rows(token, [{"first_name": "D1", "visit_date": today.isoformat()},
                            {"first_name": "D2", "visit_date": (today + timedelta(days=1)).isoformat()}])
    sent_emails.clear()
    assert (await client.post(f"/api/v1/invitations/{body['id']}/confirm")).status_code == 200
    assert len([m for m in sent_emails if m["to"] == "ppe@vms-test.com"]) == 2
    copies = [m for m in sent_emails if m["subject"] == notifications_svc.PPE_HOST_COPY_SUBJECT]
    assert [m["to"] for m in copies] == [user.email]
    assert fmt_date(today) in copies[0]["body"] and fmt_date(today + timedelta(days=1)) in copies[0]["body"]


# ── 8. Privacy notice ───────────────────────────────────────────────────────-

async def test_privacy_notice_shown_versioned_and_stored(admin, requester, test_engine, sent_emails):
    _, c = admin
    _, client = requester
    before = (await c.get("/api/v1/admin/privacy-notice")).json()
    body, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        form = (await b.form()).json()
        assert form["privacy_notice"] == before["text"]
        assert form["privacy_notice_version"] == before["version"]

        resp = await c.put("/api/v1/admin/privacy-notice",
                           json={"text": "We keep <b>visitor</b> data for 2 years."})
        assert resp.status_code == 200, resp.text
        v1 = resp.json()["version"]
        assert v1 == before["version"] + 1 and resp.json()["updated_at"]
        form = (await b.form()).json()
        assert form["privacy_notice"] == "We keep <b>visitor</b> data for 2 years."   # text, not HTML
        assert form["privacy_notice_version"] == v1

        added = await b.add(first_name="Notice")
        assert added.status_code == 201, added.text
        # The form says it showed an older version: that one is stored.
        resp = await c.put("/api/v1/admin/privacy-notice", json={"text": "Second text."})
        assert resp.json()["version"] == v1 + 1
        stale = await b.add(first_name="Stale", privacy_notice_version=v1)
        assert stale.status_code == 201
        # A made-up version is not stored: the current one is.
        bogus = await b.add(first_name="Bogus", privacy_notice_version=v1 + 50)
        assert bogus.status_code == 201
    async with _factory(test_engine)() as db:
        versions = {e.first_name: e.privacy_notice_version for e in (await db.execute(
            select(InvitationEntry).where(InvitationEntry.invitation_id == uuid.UUID(body["id"]))
        )).scalars().all()}
    assert versions == {"Notice": v1, "Stale": v1, "Bogus": v1 + 1}
    rows = await _audit_rows(test_engine, action_type="admin.privacy_notice.update")
    assert rows[-1].new_value["privacy_notice"]["text"] == "Second text."
    assert rows[-1].old_value["privacy_notice"]["version"] == v1


async def test_privacy_notice_on_my_visit(requester, sent_emails):
    _, client = requester
    body, token = await _create(client)
    await _add_rows(token, [{"first_name": "Mine", "email": "mine@acme.example"}])
    detail = (await client.post(f"/api/v1/invitations/{body['id']}/confirm")).json()
    url = detail["entries"][0]["my_visit_url"]
    async with public_client() as pc:
        got = (await pc.get(f"/api/v1/public/my-visit/{url.rsplit('/', 1)[1]}")).json()
    assert got["privacy_notice"] and isinstance(got["privacy_notice_version"], int)


async def test_privacy_notice_refusals(admin):
    _, c = admin
    assert (await c.put("/api/v1/admin/privacy-notice", json={"text": "   "})).status_code == 422
    assert (await c.put("/api/v1/admin/privacy-notice", json={"text": "x" * 4001})).status_code == 422
    assert (await c.put("/api/v1/admin/privacy-notice", json={"text": "x" * 4000})).status_code == 200


# ── 9. Admin only ───────────────────────────────────────────────────────────-

async def test_admin_pages_refuse_non_admins_and_admit_admins(admin, requester, test_engine):
    _, admin_client = admin
    auditor = await make_user(test_engine, role="auditor")
    draft = {"subject": "S", "body": "B {{link}}"}
    calls = [
        ("get", "/api/v1/admin/email-templates", None),
        ("put", "/api/v1/admin/email-templates/rows_added", {**draft, "copy_area_supervisor": False}),
        ("post", "/api/v1/admin/email-templates/rows_added/preview", draft),
        ("post", "/api/v1/admin/email-templates/rows_added/reset", None),
        ("get", "/api/v1/admin/email-logo", None),
        ("get", "/api/v1/admin/privacy-notice", None),
        ("put", "/api/v1/admin/privacy-notice", {"text": "Admin only."}),
    ]
    _, requester_client = requester
    async with authed_client(make_token(auditor.id, auditor.role)) as auditor_client:
        for denied in (requester_client, auditor_client):
            for method, path, payload in calls + [
                ("post", "/api/v1/admin/email-templates/rows_added/send-test", draft),
            ]:
                kw = {"json": payload} if payload is not None else {}
                assert (await getattr(denied, method)(path, **kw)).status_code == 403, path
    for method, path, payload in calls:
        kw = {"json": payload} if payload is not None else {}
        assert (await getattr(admin_client, method)(path, **kw)).status_code == 200, path


async def test_preview_and_send_test_to_me(admin, smtp_out):
    user, c = admin
    resp = await c.post("/api/v1/admin/email-templates/my_visit/preview",
                        json={"subject": "Visit {{visit_date}}", "body": "Hi {{visitor_first_name}} {{link}}"})
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert got["subject"] == "Visit 2027-JAN-11"
    assert got["text"].startswith("Hi Vera http")
    assert "<a href=" in got["html"]
    # Unknown placeholder: refused in the preview too.
    assert (await c.post("/api/v1/admin/email-templates/my_visit/preview",
                         json={"subject": "S", "body": "{{nope}}"})).status_code == 422
    resp = await c.post("/api/v1/admin/email-templates/my_visit/send-test",
                        json={"subject": "Visit {{visit_date}}", "body": "Hi {{visitor_first_name}}"})
    assert resp.status_code == 200 and resp.json()["delivered"] is True
    assert [m["To"] for m in smtp_out] == [user.email]        # the admin only
    assert smtp_out[0]["Subject"] == "[Test] Visit 2027-JAN-11"
    assert (await c.post("/api/v1/admin/email-templates/nope/reset")).status_code == 404
