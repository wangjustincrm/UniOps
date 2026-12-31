"""Email templates for the invitation emails (VMS phase 1, slice D).

Only the emails the invitation feature added are templated; the older VMS
emails (approval, training, PPE per visit, reminders, overdue, cancel) stay
plain text in app.services.notifications.

One template per email type, stored as overrides in `vms_config.email_templates`
(JSONB, keyed by template key). A template that was never edited, or was
reset, uses the code default below, which is the wording VMS sent before
templates existed. Each template has a subject, a body and two copy switches:

  - `copy_host`: a copy goes to the Host (only where the Host is not already
    the recipient; `None` = not applicable);
  - `copy_area_supervisor`: a copy goes to the zone's area supervisor
    (VMS Admin → Zones), off by default; `None` = not applicable.

Placeholders are `{{name}}`, replaced by plain string substitution from a
FIXED allow-list per template. There is no template engine: nothing in a
template is ever evaluated. Unknown placeholders are refused on save. Only
placeholders marked `subject=True` may appear in a subject: those are
system values nobody outside the company types (dates, zone, Host name,
counts) — never text typed on the public form or by the contact.

A line whose placeholders are all empty is left out (for example the PPE line
when no PPE is needed), and a blank line left doubled by that is dropped too.

HTML: every piece of admin text and every placeholder value is escaped with
`html.escape`; the only markup added is our own <p>, <br> and, for system-made
URLs, an <a>. No raw HTML from admins.
"""
from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field

from app.core.config import settings

# ── Values ──────────────────────────────────────────────────────────────────-


@dataclass(frozen=True)
class Link:
    """A system-made URL. Rendered as an <a> in HTML (never a typed value)."""
    url: str


# A placeholder value: plain text, a Link, or a list of text / Link pieces.
Value = str | Link | list


def _plain(value: Value) -> str:
    if isinstance(value, Link):
        return value.url
    if isinstance(value, list):
        return "".join(_plain(v) for v in value)
    return "" if value is None else str(value)


def _anchor(url: str) -> str:
    esc = html_lib.escape(url, quote=True)
    if not (url.startswith("https://") or url.startswith("http://")):
        return esc
    return f'<a href="{esc}">{esc}</a>'


def _html(value: Value) -> str:
    if isinstance(value, Link):
        return _anchor(value.url)
    if isinstance(value, list):
        return "".join(_html(v) for v in value)
    return html_lib.escape("" if value is None else str(value), quote=True)


# ── Registry ────────────────────────────────────────────────────────────────-


@dataclass(frozen=True)
class Placeholder:
    name: str
    description: str
    sample: Value
    subject: bool = False   # allowed in the subject (system values only)


@dataclass(frozen=True)
class TemplateSpec:
    key: str
    label: str
    recipients: str
    subject: str
    body: str
    placeholders: tuple[Placeholder, ...]
    copy_host: bool | None = None
    copy_area_supervisor: bool | None = False
    notes: str = ""
    names: frozenset = field(init=False, default=frozenset())

    def __post_init__(self):
        object.__setattr__(self, "names", frozenset(p.name for p in self.placeholders))


_BASE = settings.VMS_PUBLIC_URL.rstrip("/")


def _p(name, description, sample, subject=False) -> Placeholder:
    return Placeholder(name, description, sample, subject)


HOST_NAME = _p("host_name", "The Host's name", "Harriet Host", subject=True)
ZONE = _p("zone", "The area (zone name)", "Production — GMP Zone", subject=True)
COMPANY = _p("company_or_event", "Company or event, as the Host typed it", "Acme Audit Week")
CONTACT_NAME = _p("contact_name", "The contact's name, as the Host typed it", "Carla Contact")
ARRIVAL = _p("arrival_time", "Planned arrival time (plant time)", "09:00", subject=True)
DEPARTURE = _p("departure_time", "Planned departure time (plant time)", "17:00", subject=True)

TEMPLATES: dict[str, TemplateSpec] = {}


def _register(spec: TemplateSpec) -> None:
    TEMPLATES[spec.key] = spec


_register(TemplateSpec(
    key="invitation_link",
    label="Invitation link (and resend)",
    recipients="The invitation's contact",
    copy_host=True,
    subject="VMS — Visitor registration invitation",
    body=(
        "Hello {{contact_name}},\n"
        "\n"
        "{{host_name}} has invited your visitors to our site. Please enter each "
        "person who will come, one row per visitor, using this link:\n"
        "\n"
        "{{link}}\n"
        "\n"
        "Company / event: {{company_or_event}}\n"
        "Date(s):         {{dates}}\n"
        "Planned times:   {{arrival_time}} to {{departure_time}} (plant time)\n"
        "Area:            {{zone}}\n"
        "Visitors:        about {{expected_visitors}}\n"
        "Host:            {{host_name}}\n"
        "PPE:             {{ppe}}\n"
        "\n"
        "{{host_message}}\n"
        "\n"
        "The link works until the end of {{end_date}}. No login is needed.\n"
        "{{reminder}}\n"
        "\n"
        "If you were not expecting this email, you can ignore it.\n"
    ),
    placeholders=(
        CONTACT_NAME, HOST_NAME, COMPANY, ZONE, ARRIVAL, DEPARTURE,
        _p("link", "The registration link", Link(f"{_BASE}/register/sample-token")),
        _p("dates", "The day, or the first and last day", "2027-JAN-11 to 2027-JAN-15", subject=True),
        _p("end_date", "The last day", "2027-JAN-15", subject=True),
        _p("expected_visitors", "Expected number of visitors", "5", subject=True),
        _p("ppe", "Says PPE will be provided; empty when no PPE is needed",
           "protective equipment is needed and will be provided"),
        _p("host_message", "\"Message from the Host:\" and the Host's message; empty when none",
           "Message from the Host:\nPlease bring ID."),
        _p("reminder", "Says this is a reminder; empty in the first email",
           "This is a reminder: the link is the same as in the earlier email."),
    ),
))

_register(TemplateSpec(
    key="send_back",
    label="Send back to the contact",
    recipients="The invitation's contact",
    copy_host=True,
    subject="VMS — Please check your visitor list",
    body=(
        "Hello {{contact_name}},\n"
        "\n"
        "{{host_name}} has looked at the visitor list for {{company_or_event}} "
        "and asks you to check it. Their note:\n"
        "\n"
        "{{note}}\n"
        "\n"
        "Please open the same link as before to change or remove your rows, or "
        "to add the ones that are missing:\n"
        "\n"
        "{{link}}\n"
        "\n"
        "Rows your host has already confirmed cannot be changed on the form; "
        "please contact your host about those.\n"
    ),
    placeholders=(
        CONTACT_NAME, HOST_NAME, COMPANY,
        _p("note", "The Host's note", "Two visitors are missing."),
        _p("link", "The registration link", Link(f"{_BASE}/register/sample-token")),
    ),
))

_register(TemplateSpec(
    key="rows_added",
    label="Visitors added (to the Host)",
    recipients="The Host",
    subject="VMS — Visitors added to your invitation",
    body=(
        "Hello {{host_name}},\n"
        "\n"
        "Visitors were added to your invitation for {{company_or_event}} ({{dates}}).\n"
        "Waiting for your review: {{waiting}}\n"
        "\n"
        "Open the invitation to review the list, then confirm it (or remove rows, "
        "or send it back to the contact):\n"
        "\n"
        "{{link}}\n"
        "\n"
        "You get at most one of these emails every {{interval_minutes}} minutes per invitation.\n"
    ),
    placeholders=(
        HOST_NAME, COMPANY,
        _p("dates", "The day, or the first and last day", "2027-JAN-11 to 2027-JAN-15", subject=True),
        _p("waiting", "How many rows wait for review", "3", subject=True),
        _p("link", "The invitation in VMS (login needed)", Link(f"{_BASE}/invitations/sample")),
        _p("interval_minutes", "Minutes between these emails", "15", subject=True),
    ),
))

_register(TemplateSpec(
    key="my_visit",
    label="Visitor's personal QR code link",
    recipients="Each confirmed visitor with an email address",
    copy_area_supervisor=None,
    notes="The Host gets one summary instead of a copy of each (see \"QR code links sent (to the Host)\").",
    subject="VMS — Your visit and your check-in QR code",
    body=(
        "Hello {{visitor_first_name}},\n"
        "\n"
        "{{host_name}} has confirmed your visit to our site.\n"
        "\n"
        "Date:            {{visit_date}}\n"
        "Planned times:   {{arrival_time}} to {{departure_time}} (plant time)\n"
        "Area:            {{zone}}\n"
        "Host:            {{host_name}}\n"
        "\n"
        "When you arrive, show your personal QR code to your host. Open this "
        "link on your phone to see it:\n"
        "\n"
        "{{link}}\n"
        "\n"
        "Please do not share this link: it is yours only.\n"
    ),
    placeholders=(
        _p("visitor_first_name", "The visitor's first name, as the contact typed it", "Vera"),
        HOST_NAME, ZONE, ARRIVAL, DEPARTURE,
        _p("visit_date", "The visit day", "2027-JAN-11", subject=True),
        _p("link", "The visitor's own page with the QR code", Link(f"{_BASE}/my-visit/sample-token")),
    ),
))

_register(TemplateSpec(
    key="contact_links",
    label="QR code links for visitors without email (to the contact)",
    recipients="The invitation's contact",
    copy_area_supervisor=None,
    notes="The Host gets one summary instead of a copy (see \"QR code links sent (to the Host)\").",
    subject="VMS — Check-in QR codes for your visitors",
    body=(
        "Hello {{contact_name}},\n"
        "\n"
        "{{host_name}} has confirmed these visitors for {{company_or_event}}. "
        "They gave no email address, so here is each one's personal check-in "
        "QR code link. Please pass each link on to that visitor only; they "
        "show the QR code to their host when they arrive.\n"
        "\n"
        "Planned times:   {{arrival_time}} to {{departure_time}} (plant time)\n"
        "Area:            {{zone}}\n"
        "Host:            {{host_name}}\n"
        "\n"
        "{{visitor_links}}\n"
    ),
    placeholders=(
        CONTACT_NAME, HOST_NAME, COMPANY, ZONE, ARRIVAL, DEPARTURE,
        _p("visitor_links", "Each visitor's name, day and own link",
           ["Vera Visitor (2027-JAN-11):\n", Link(f"{_BASE}/my-visit/sample-token")]),
    ),
))

_register(TemplateSpec(
    key="check_in_summary",
    label="QR code links sent (to the Host)",
    recipients="The Host",
    subject="VMS — Check-in QR codes sent to {{visitor_count}} visitor(s)",
    body=(
        "Hello {{host_name}},\n"
        "\n"
        "You confirmed visitors for {{company_or_event}}. Their personal "
        "check-in QR code links were sent as below.\n"
        "\n"
        "{{sent_to_visitors}}\n"
        "\n"
        "{{sent_to_contact}}\n"
        "\n"
        "Area:            {{zone}}\n"
        "\n"
        "Each visitor's link is also on the invitation in VMS:\n"
        "{{link}}\n"
    ),
    placeholders=(
        HOST_NAME, COMPANY, ZONE,
        _p("visitor_count", "How many visitors this email covers", "3", subject=True),
        _p("sent_to_visitors", "Visitors emailed their own link; empty when none",
           "Emailed to the visitor:\n- Vera Visitor (2027-JAN-11) <vera@example.com>"),
        _p("sent_to_contact", "Visitors without email whose links went to the contact; empty when none",
           "Sent to the contact Carla Contact <carla@example.com>, as these visitors gave no email:\n"
           "- Victor Other (2027-JAN-11)"),
        _p("link", "The invitation in VMS (login needed)", Link(f"{_BASE}/invitations/sample")),
    ),
))

_register(TemplateSpec(
    key="health_failed",
    label="Health declaration failed (to the Host and Quality)",
    recipients="The Host and the Quality contact",
    subject="VMS — A visitor's health declaration failed",
    body=(
        "Hello,\n"
        "\n"
        "The health declaration of {{visitor}} for their visit on "
        "{{visit_date}} to {{zone}} has failed. This visitor cannot "
        "enter this area and their badge does not print. Other visitors of the "
        "same invitation are not affected.\n"
        "\n"
        "Host:            {{host_name}}\n"
        "\n"
        "The visit in VMS (login needed):\n"
        "{{link}}\n"
        "\n"
        "The answers are not in this email; they are on the visit in VMS.\n"
    ),
    placeholders=(
        _p("visitor", "The visitor's name and company, as the contact typed them", "Vera Visitor (Acme)"),
        HOST_NAME, ZONE,
        _p("visit_date", "The visit day", "2027-JAN-11", subject=True),
        _p("link", "The visit in VMS (login needed)", Link(f"{_BASE}/sample-visit")),
    ),
))

_register(TemplateSpec(
    key="ppe_request",
    label="PPE request per day (to the PPE contact)",
    recipients="The PPE contact (VMS Admin → Notification Contacts)",
    copy_host=False,
    notes="With \"Copy to the Host\" on, the Host gets one copy covering every day of a confirm.",
    subject="VMS — PPE prep needed for {{visitors}} ({{visit_date}})",
    body=(
        "Visitors invited by the Host were confirmed and the Host requested PPE.\n"
        "\n"
        "Visit date:     {{visit_date}}\n"
        "Visitors:       {{visitor_count}}\n"
        "Planned arrival:{{planned_arrival}}\n"
        "Access area:    {{zone}}\n"
        "Host:           {{host_name}}\n"
        "\n"
        "Host notes: {{ppe_notes}}\n"
        "\n"
        "Please pre-stage the gear before the visitors' planned arrival.\n"
    ),
    placeholders=(
        HOST_NAME, ZONE,
        _p("visit_date", "The visit day", "2027-JAN-11", subject=True),
        _p("visitors", "\"1 visitor\" or \"N visitors\"", "3 visitors", subject=True),
        _p("visitor_count", "How many visitors that day", "3", subject=True),
        _p("planned_arrival", "Planned arrival, date and time", "2027-JAN-11 09:00 EST", subject=True),
        _p("ppe_notes", "The Host's PPE note; empty when none", "Safety shoes"),
    ),
))


# ── Validation ──────────────────────────────────────────────────────────────-

_BRACES = re.compile(r"\{\{(.*?)\}\}", re.S)
_NAME = re.compile(r"^[a-z_]+$")


class TemplateError(ValueError):
    pass


def check(spec: TemplateSpec, subject: str, body: str) -> None:
    """Refuse unknown placeholders, placeholders not allowed in the subject,
    and stray braces. Raises TemplateError with a message for the admin."""
    for part, text, allowed in (
        ("Subject", subject, {p.name for p in spec.placeholders if p.subject}),
        ("Body", body, set(spec.names)),
    ):
        for m in _BRACES.finditer(text):
            name = m.group(1).strip()
            if not _NAME.match(name) or name not in spec.names:
                raise TemplateError(
                    f"{part}: unknown placeholder {{{{{name}}}}}. Allowed here: "
                    + ", ".join(f"{{{{{n}}}}}" for n in sorted(allowed))
                )
            if name not in allowed:
                raise TemplateError(
                    f"Subject: {{{{{name}}}}} cannot be used in a subject (it can hold text "
                    f"typed by people outside the company). Allowed in the subject: "
                    + (", ".join(f"{{{{{n}}}}}" for n in sorted(allowed)) or "none")
                )
        rest = _BRACES.sub("", text)
        if "{{" in rest or "}}" in rest:
            raise TemplateError(f"{part}: a placeholder is not closed — use {{{{name}}}}")


# ── Rendering ───────────────────────────────────────────────────────────────-


def _lines(template: str, values: dict[str, Value]) -> list[list]:
    """The template's lines, each as pieces (str literal or ("ph", name)),
    with lines whose placeholders are all empty left out, and a blank line
    doubled by that dropped."""
    out: list[list] = []
    dropped = False
    for line in template.split("\n"):
        pieces: list = []
        pos = 0
        names = []
        for m in _BRACES.finditer(line):
            if m.start() > pos:
                pieces.append(line[pos:m.start()])
            name = m.group(1).strip()
            pieces.append(("ph", name))
            names.append(name)
            pos = m.end()
        if pos < len(line):
            pieces.append(line[pos:])
        if names and all(_plain(values.get(n, "")) == "" for n in names):
            dropped = True
            continue
        blank = not pieces or (len(pieces) == 1 and pieces[0] == "")
        if blank and dropped and out and out[-1] in ([], [""]):
            dropped = False
            continue
        dropped = False
        out.append(pieces)
    return out


def render_text(template: str, values: dict[str, Value]) -> str:
    return "\n".join(
        "".join(p if isinstance(p, str) else _plain(values.get(p[1], "")) for p in line)
        for line in _lines(template, values)
    )


def render_subject(spec: TemplateSpec, subject: str, values: dict[str, Value]) -> str:
    """Only subject-safe placeholders are filled in (the rest were refused on
    save; if one is there anyway it renders empty). One line."""
    allowed = {p.name for p in spec.placeholders if p.subject}

    def fill(m: re.Match) -> str:
        name = m.group(1).strip()
        return _plain(values.get(name, "")) if name in allowed else ""

    return " ".join(_BRACES.sub(fill, subject).split())


def _paragraphs(escaped: str) -> str:
    paras = [p for p in re.split(r"\n\s*\n", escaped.strip("\n")) if p.strip() != ""]
    return "".join(f'<p style="margin:0 0 12px 0;">{p.replace(chr(10), "<br>")}</p>' for p in paras)


def render_html_fragment(template: str, values: dict[str, Value]) -> str:
    """The body as HTML paragraphs: every literal and value escaped."""
    escaped = "\n".join(
        "".join(html_lib.escape(p, quote=True) if isinstance(p, str) else _html(values.get(p[1], ""))
                for p in line)
        for line in _lines(template, values)
    )
    return _paragraphs(escaped)


def text_fragment(text: str) -> str:
    """Plain text (e.g. a copy's first line) as escaped HTML paragraphs."""
    return _paragraphs(html_lib.escape(text, quote=True))


LOGO_CID = "vms-logo"


def html_document(subject: str, fragment: str, *, logo_src: str | None) -> str:
    """The fixed layout: logo on top (if any), the body, a small footer."""
    logo = (
        f'<tr><td style="padding:20px 24px 0 24px;"><img src="{html_lib.escape(logo_src, quote=True)}" '
        f'alt="Logo" style="display:block;max-height:60px;max-width:240px;border:0;"></td></tr>'
        if logo_src else ""
    )
    font = "font-family:'Segoe UI',Arial,Helvetica,sans-serif;"
    return (
        "<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html_lib.escape(subject, quote=True)}</title></head>"
        '<body style="margin:0;padding:0;background:#f3f4f6;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;">'
        '<tr><td align="center" style="padding:24px 12px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:600px;background:#ffffff;border:1px solid #e5e7eb;border-radius:8px;">'
        f"{logo}"
        f'<tr><td style="padding:20px 24px;{font}font-size:14px;line-height:1.5;color:#111827;'
        f'white-space:pre-wrap;">{fragment}</td></tr>'
        f'<tr><td style="padding:12px 24px;border-top:1px solid #e5e7eb;{font}font-size:11px;'
        'color:#6b7280;">Sent by VMS, the visitor management system.</td></tr>'
        "</table></td></tr></table></body></html>\n"
    )


# ── Effective templates (defaults + admin overrides) ────────────────────────-


@dataclass(frozen=True)
class Effective:
    spec: TemplateSpec
    subject: str
    body: str
    copy_host: bool | None
    copy_area_supervisor: bool | None
    is_default: bool


def effective(spec: TemplateSpec, overrides: dict | None) -> Effective:
    o = (overrides or {}).get(spec.key) or {}
    if not isinstance(o, dict):
        o = {}

    def flag(name: str, default: bool | None) -> bool | None:
        if default is None:
            return None
        v = o.get(name)
        return v if isinstance(v, bool) else default

    return Effective(
        spec=spec,
        subject=o.get("subject") if isinstance(o.get("subject"), str) else spec.subject,
        body=o.get("body") if isinstance(o.get("body"), str) else spec.body,
        copy_host=flag("copy_host", spec.copy_host),
        copy_area_supervisor=flag("copy_area_supervisor", spec.copy_area_supervisor),
        is_default=not o,
    )


def sample_values(spec: TemplateSpec) -> dict[str, Value]:
    return {p.name: p.sample for p in spec.placeholders}


# ── Logo ────────────────────────────────────────────────────────────────────-

MAX_LOGO_BYTES = 200 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"


def logo_subtype(data: bytes) -> str | None:
    """'png' or 'jpeg' from the file's first bytes, None for anything else
    (SVG, GIF, a renamed text file …). The file name is never trusted."""
    if data.startswith(_PNG):
        return "png"
    if data.startswith(_JPEG):
        return "jpeg"
    return None


# ── Privacy notice ──────────────────────────────────────────────────────────-

DEFAULT_PRIVACY_NOTICE = (
    "The details you enter are used only to register and manage this visit to our site."
)
MAX_PRIVACY_NOTICE = 4000


def privacy_notice(stored: dict | None) -> dict:
    """{text, version, updated_at}: the default line, version 0, when none
    was ever saved."""
    s = stored if isinstance(stored, dict) else {}
    text = s.get("text") if isinstance(s.get("text"), str) and s.get("text").strip() else None
    return {
        "text": text or DEFAULT_PRIVACY_NOTICE,
        "version": int(s.get("version") or 0),
        "updated_at": s.get("updated_at"),
    }
