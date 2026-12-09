"""The wording of the emails Safety sends to people in the plant (UAT 13).

Kirk: "Create a way to change the default email templates that are sent to
workers to ensure proper grammar and sentence structure. the wording for
assigned CAPA's should include the priority, the original incident number,
CAPA number, the 'what will be done', the detail, and the due date. The
incident and CAPA numbers are clickable."

Each email here has a default subject and body with {placeholders}. HSE may
replace either under Settings → Email wording; what they write is kept in
`ehs_config.email_templates` as {key: {subject, body}}. A placeholder HSE did
not use is simply not in the email; one that does not exist is refused when
saved, so a mistyped name never reaches anybody as "{ownr_name}".

★ UAT 14: "on the email wording registry, include all email templates. new
incident is missing." Every email Safety sends is here now — HSE's own
notices (an incident reported, a status change, a legal clock), the JHSC
ones, the hand-over of a leaver's work and the certificate expiry list too.
For the JHSC recommendation sent to named people, this is the wording the
sender's preview opens on; they may still change that one email as they send.

★ A line whose placeholders are all empty is left out. Many emails say a thing
only when there is something to say — "Where: …" on a record with no place,
the Ministry sentence on an incident that is not reportable — and HSE writes
those as ordinary lines instead of conditions.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    audience: str
    when: str
    subject: str
    body: str
    placeholders: dict[str, str] = field(default_factory=dict)
    sample: dict[str, str] = field(default_factory=dict)
    # The heading it is listed under on Settings → Email wording.
    group: str = "Corrective actions"
    # The placeholders whose value becomes a link to the record in the email.
    linked: tuple[str, ...] = ()
    # ★ UAT 19: an email about an incident, or about an action raised on one —
    # it carries the incident's category in the subject and the kind and the
    # category in the body, whatever wording it is sent in (`with_incident`).
    incident_fields: bool = False


# ★ UAT 19: "all email communications should include the incident category in
# the subject and the 'What kind of incident was this' and the incident
# category in the body of the email."
_INCIDENT_FIELDS = {
    "kind": "What kind of incident was this — as the reporter picked it",
    "category": "The incident category (its type's category, else its type)",
    # ★ UAT 20, TC-09: "the kind of incident created should be in the subject
    # and the body … 'A near miss incident has been created in the 102 –
    # Pretreatment/Dosing area'". Filled for every kind of incident.
    "incident_kind": "The kind of incident in a few words, with its category or injury "
                     "where they add something: near miss, property / equipment damage, "
                     "first aid injury, food safety near miss…",
    "a_incident_kind": "The same with “A” or “An” in front, to start a sentence: "
                       "“A near miss”, “An environmental”",
    "area": "The plant area, from its department down (“102 – Pretreatment/Dosing”)",
}
# The placeholders that already name the incident's category.
CATEGORY_NAMES = frozenset({"category", "incident_kind", "a_incident_kind"})
KIND_NAMES = frozenset({"kind", "incident_kind", "a_incident_kind"})
KIND_LINE = "What kind of incident was this: {kind}"
CATEGORY_LINE = "Incident category: {category}"

_ACTION = {
    "owner_name": "Who owns it now",
    "action_no": "The corrective action's number (a link in the email)",
    "source_no": "The incident or record it was raised on (a link in the email)",
    "priority": "Low, Normal or High",
    "title": "What will be done",
    "detail": "The detail",
    "due_date": "The due date",
    "location": "Where the incident happened",
    "cause": "The cause it addresses",
    **{k: v + " — when raised on an incident" for k, v in _INCIDENT_FIELDS.items()},
}
_ACTION_SAMPLE = {
    "owner_name": "Dario Okafor", "action_no": "ACT-2026-0142", "source_no": "INC-2026-0134",
    "priority": "High", "title": "Fit an interlocked guard to the capping head",
    "detail": "Order the guard from the OEM and fit it before the line restarts.",
    "due_date": "20 November 2026", "location": "Production › 104 – Packaging › Line 1",
    "cause": "Guard removed for cleaning and not refitted",
    "kind": "First Aid Injury", "category": "First Aid Injury",
    "incident_kind": "first aid injury", "a_incident_kind": "A first aid injury",
    "area": "104 – Packaging/Line 1",
}
_ACTION_LINKED = ("action_no", "source_no")

_INCIDENT_SAMPLE = {
    "incident_no": "INC-2026-0134", "kind": "Near Miss", "category": "Near Miss",
    "incident_kind": "near miss", "a_incident_kind": "A near miss",
    "area": "102 – Pretreatment/Dosing",
    "title": "Cut on the left hand at the capping head",
    "where": "Production › 104 – Packaging › Line 1", "occurred_at": "16 November 2026, 09:40",
}

# ★ UAT 14: the emails that were not in the registry. Each default is the
# wording the email had, so nothing changes until HSE changes it.
_MORE: tuple[Template, ...] = (
    Template(
        "incident_reported", "A new incident is reported",
        "HSE and the people under Settings → Who is told for that kind of incident, the area's owner, "
        "and the reporter and their supervisor where ticked",
        "When an incident is submitted",
        # ★ UAT 20, TC-09: HSE's own sentence, "A near miss incident has been
        # created in the 102 – Pretreatment/Dosing area".
        "{a_incident_kind} incident has been created in the {area} area",
        "{a_incident_kind} incident has been created in the {area} area: {incident_no}.\n\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n\n"
        "{description}\n\n"
        "{area_owner_note}\n\n"
        "{copied_note}\n\n"
        "{ministry_note}",
        {"incident_no": "The incident's number (a link in the email)",
         **_INCIDENT_FIELDS, "title": "Its title",
         "where": "Where it happened (“the plant” when no place was given)",
         "occurred_at": "When it happened",
         "reported_by": "Who reported it (“Anonymous” when they asked not to be named)",
         "description": "What the reporter wrote (the first 600 characters)",
         "area_owner_note": "Who is copied as the owner of the area, as a sentence — empty when nobody is",
         "copied_note": "“Copied to the reporter and their supervisor.” — when they are",
         "ministry_note": "The sentence about the Ministry's 48 hours — only on one that must be reported",
         "injury_class": "first aid, medical aid or lost time when recorded; otherwise the kind "
                         "of incident, as {incident_kind} (near miss, property / equipment damage…)"},
        {**_INCIDENT_SAMPLE, "reported_by": "Dario Okafor",
         "description": "Reached past the guard to clear a jammed cap and caught my hand.",
         "area_owner_note": "Ken Boucher is copied as the area owner for Production/104 – Packaging.",
         "copied_note": "Copied to the reporter and their supervisor.",
         "ministry_note": "", "injury_class": "near miss"},
        group="Incidents", linked=("incident_no",), incident_fields=True),
    Template(
        "investigation_assigned", "Somebody is asked to investigate an incident",
        "The reporter's supervisor (else the person they told, else HSE) — when a worker reports it",
        "When a worker sends an incident report; the same person gets a task in My Actions",
        "Please investigate {incident_no}: {a_incident_kind} in the {area} area",
        "{assignee_name}, you have been asked to investigate {incident_no}.\n\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n\n"
        "{title}\n"
        "Where: {where}\n"
        "When: {occurred_at}\n"
        "Reported by: {reported_by}\n\n"
        "{description}\n\n"
        "{why}\n\n"
        "Open the incident and press Start the investigation. It stays in your My Actions "
        "until the investigation is signed with Save and sign.",
        {"incident_no": "The incident's number (a link in the email)",
         "assignee_name": "Who is asked to investigate (“HSE” when it has come to HSE)",
         **_INCIDENT_FIELDS, "title": "Its title",
         "where": "Where it happened (“the plant” when no place was given)",
         "occurred_at": "When it happened",
         "reported_by": "Who reported it (“Anonymous” when they asked not to be named)",
         "description": "What the reporter wrote (the first 600 characters)",
         "why": "Why it came to them, as a sentence: “You are Dario Okafor's supervisor.”, "
                "or why it has come to HSE"},
        {**_INCIDENT_SAMPLE, "assignee_name": "Ken Boucher", "reported_by": "Dario Okafor",
         "description": "Reached past the guard to clear a jammed cap and caught my hand.",
         "why": "You are Dario Okafor's supervisor."},
        group="Incidents", linked=("incident_no",), incident_fields=True),
    Template(
        "incident_status", "An incident's status changes",
        "The people under Settings → Who is told for that change, and the reporter and their supervisor where ticked",
        "When an investigation starts or is completed, HSE reviews it, it is closed or reopened, "
        "or its kind is changed",
        "Safety incident {incident_no} — {category}: {change}",
        "{incident_no} — {change}{by}.\n\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n\n"
        "{detail}\n\n"
        "{title}\n"
        "Where: {where}\n\n"
        "{copied_note}\n\n"
        "Sent to the list for this change under Settings → Who is told.",
        {"incident_no": "The incident's number (a link in the email)",
         "change": "investigation started, investigation completed, reviewed by HSE, closed, "
                   "reopened or kind of incident changed",
         "by": "“ by ” and who made the change, when known",
         "detail": "What changed, where there is more to say (the old and new kind, say)",
         "title": "The incident's title", "where": "Where it happened",
         **_INCIDENT_FIELDS, "occurred_at": "When it happened",
         "copied_note": "“Copied to the reporter and their supervisor, as Settings → Who is told asks.” — when they are"},
        {**_INCIDENT_SAMPLE, "change": "closed", "by": " by Marie Tremblay", "detail": "",
         "copied_note": "Copied to the reporter, as Settings → Who is told asks."},
        group="Incidents", linked=("incident_no",), incident_fields=True),
    Template(
        "statutory_escalation", "A legal deadline is close or has passed",
        "HSE",
        "As a Ministry, WSIB or JHSC deadline comes close, and again when it passes",
        "{state}: {what} — {record}",
        "The {what} deadline for {record} {when}.\n\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n\n"
        "{regulation}. Due {due}.",
        {"state": "“Due soon” or “OVERDUE”", "what": "Which deadline (MOL report, WSIB Form 7…)",
         "record": "The record it is for", "when": "“is approaching” or “has passed”",
         "regulation": "The regulation that sets it", "due": "When it is due",
         **{k: v + " — when the deadline is an incident's" for k, v in _INCIDENT_FIELDS.items()}},
        {"state": "Due soon", "what": "mol report", "record": "INC-2026-0134",
         "when": "is approaching", "regulation": "OHSA s.51(1)", "due": "2026-11-18T09:40",
         "kind": "Unconscious", "category": "Unconscious",
         "incident_kind": "unconscious worker (medical aid)",
         "a_incident_kind": "An unconscious worker (medical aid)",
         "area": "104 – Packaging"},
        group="Incidents", linked=("record",), incident_fields=True),
    Template(
        "feedback_left", "Somebody leaves feedback",
        "HSE",
        "When anybody leaves a comment on Feedback",
        "Safety feedback from {who}",
        "{who} left a comment{page}:\n\n{comment}",
        {"who": "Who left it", "page": "“ (from ” and the page they were on, when known",
         "comment": "What they wrote"},
        {"who": "Ken Boucher", "page": " (from /incidents)",
         "comment": "The eyewash at Line 2 is blocked by pallets."},
        group="Feedback"),
    Template(
        "jhsc_recommendation", "The JHSC makes a recommendation",
        "HSE",
        "When a recommendation is added to a JHSC meeting",
        "JHSC recommendation {meeting_no} #{seq}",
        "Where: {where}\n\n"
        "{recommendation}\n\n"
        "OHSA s.9(20) requires a written response within twenty-one days of the recommendation.",
        {"meeting_no": "The meeting's number", "seq": "The recommendation's number in the meeting",
         "where": "Where it is about, when given", "recommendation": "What the committee recommends"},
        {"meeting_no": "JHSC-2026-0011", "seq": "2", "where": "Production › 104 – Packaging",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1."},
        group="JHSC"),
    Template(
        "jhsc_recommendation_sent", "A JHSC recommendation is sent for a reply",
        "The people the committee sends it to",
        "When the committee sends a recommendation to named people — the sender sees this in the preview and may change it",
        "JHSC recommendation {meeting_no} #{seq} — a written response is owed",
        "Where: {where}\n\n"
        "{recommendation}\n\n"
        "OHSA s.9(20) requires a written response within twenty-one days of the recommendation being made.",
        {"meeting_no": "The meeting's number", "seq": "The recommendation's number in the meeting",
         "where": "Where it is about, when given", "recommendation": "What the committee recommends"},
        {"meeting_no": "JHSC-2026-0011", "seq": "2", "where": "Production › 104 – Packaging",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1."},
        group="JHSC"),
    Template(
        "jhsc_recommendation_resent", "An answered JHSC recommendation is sent again",
        "The people the committee sends it to",
        "When the committee sends a recommendation that has already been answered — for information; "
        "nobody is asked to reply",
        "JHSC recommendation {meeting_no} #{seq} — for your information, already answered",
        "Where: {where}\n\n"
        "{recommendation}\n\n"
        "Answered by {answered_by} on {answered_on}:\n{response}\n\n"
        "No reply is needed.",
        {"meeting_no": "The meeting's number", "seq": "The recommendation's number in the meeting",
         "where": "Where it is about, when given", "recommendation": "What the committee recommended",
         "answered_by": "Who answered", "answered_on": "When it was answered",
         "response": "The answer"},
        {"meeting_no": "JHSC-2026-0011", "seq": "2", "where": "Production › 104 – Packaging",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1.",
         "answered_by": "Marie Tremblay", "answered_on": "2026-11-12",
         "response": "Accepted: the guard is on order and will be fitted by 30 November."},
        group="JHSC"),
    Template(
        "jhsc_recommendation_answered", "A JHSC recommendation is answered",
        "The people under Settings → Who is told → JHSC, and whoever sent it",
        "When somebody answers a recommendation",
        "JHSC recommendation {meeting_no} #{seq} answered",
        "Where: {where}\n\n"
        "{recommendation}\n\n"
        "Answered by {answered_by}.\n\n"
        "What will be done: {action_title}\n"
        "{action_detail}\n"
        "Owner: {action_owner} · due {action_due} · {action_priority} priority · {action_no}\n\n"
        "{response}",
        {"meeting_no": "The meeting's number", "seq": "The recommendation's number in the meeting",
         "where": "Where it is about, when given", "recommendation": "What the committee recommended",
         "answered_by": "Who answered",
         "action_title": "What will be done — when the answer is a corrective action",
         "action_detail": "The action's detail", "action_owner": "Who owns the action",
         "action_due": "The action's due date", "action_priority": "Low, Normal or High",
         "action_no": "The action's number (a link in the email)",
         "response": "The written answer — when it is not a corrective action"},
        {"meeting_no": "JHSC-2026-0011", "seq": "2", "where": "Production › 104 – Packaging",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1.",
         "answered_by": "Marie Tremblay", "action_title": "Fit an interlocked guard to the capping head",
         "action_detail": "Order from the OEM.", "action_owner": "Dario Okafor",
         "action_due": "2026-11-30", "action_priority": "high", "action_no": "ACT-2026-0142",
         "response": ""},
        group="JHSC", linked=("action_no",)),
    # ★ UAT 19: "the JHSC recommendations is waiting HSE verification ... it
    # currently sits and waits without notification."
    Template(
        "jhsc_hse_verification", "A JHSC recommendation awaits HSE verification",
        "HSE Manager",
        "When the work on a recommendation is done and its corrective action verified, "
        "or it is set to Awaiting HSE verification by hand",
        "JHSC recommendation {meeting_no} #{seq} — awaiting HSE verification",
        "Where: {where}\n\n"
        "{recommendation}\n\n"
        "Answered by {answered_by}.\n\n"
        "The work is done and its corrective action has been verified. Verify the "
        "recommendation in the JHSC register to complete it; it is on your My Actions.",
        {"meeting_no": "The meeting's number", "seq": "The recommendation's number in the meeting",
         "where": "Where it is about, when given", "recommendation": "What the committee recommended",
         "answered_by": "Who answered it"},
        {"meeting_no": "JHSC-2026-0011", "seq": "2", "where": "Production › 104 – Packaging",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1.",
         "answered_by": "Marie Tremblay"},
        group="JHSC"),
    Template(
        "jhsc_minutes", "JHSC minutes are published",
        "The committee's members and HSE",
        "When a meeting's minutes are published",
        "JHSC minutes — {held_on}",
        "{minutes}",
        {"held_on": "The day of the meeting", "meeting_no": "The meeting's number",
         "minutes": "The minutes (the first 2,000 characters)"},
        {"held_on": "2026-11-12", "meeting_no": "JHSC-2026-0011",
         "minutes": "Present: … \n\n1. Guarding on Line 1 — recommendation #2 raised."},
        group="JHSC"),
    Template(
        "jhsc_reassigned", "A JHSC reply is handed to somebody else",
        "The person who now owes the reply",
        "When HSE hands a leaver's work to somebody else and it includes a recommendation awaiting their reply",
        "JHSC recommendation {reference} now awaits your reply",
        "{leaver}'s work has been reallocated, and HSE has asked you to reply to this "
        "JHSC recommendation in their place.\n\n"
        "{recommendation}\n\n"
        "{due_note}\n\n"
        "Why: {reason}",
        {"leaver": "Whose work it was", "reference": "The recommendation (JHSC-2026-0011 #2)",
         "recommendation": "What the committee recommended",
         "due_note": "When the written reply is due, as a sentence",
         "reason": "Why HSE moved it"},
        {"leaver": "Priya Raman", "reference": "JHSC-2026-0011 #2",
         "recommendation": "Fit an interlocked guard to the capping head on Line 1.",
         "due_note": "The written reply is due 3 Dec 2026 09:00 (OHSA s.9(20), 21 days from when it was sent).",
         "reason": "Priya has left the company."},
        group="Handing over work"),
    Template(
        "work_reassigned", "A leaver's work is handed over",
        "Each person something of the leaver's went to",
        "When HSE hands a leaver's open work to other people",
        "You now have {leaver}'s open work in Safety",
        "{leaver}'s work has been reallocated, and HSE ({by}) has handed you their open work in Safety:\n\n"
        "{work}\n\n"
        "Why: {reason}",
        {"leaver": "Whose work it was", "by": "Who in HSE handed it over",
         "work": "The list of what was handed over, a line each", "reason": "Why HSE moved it"},
        {"leaver": "Priya Raman", "by": "Marie Tremblay",
         "work": "Inspections — 2\n  • INS-2026-0040 Monthly eyewash check\n  • INS-2026-0041 Forklift pre-use",
         "reason": "Priya has left the company."},
        group="Handing over work"),
    Template(
        "cert_expiry_notice", "Certificates are about to expire",
        "The address on each rule under Settings → Training notifications",
        "Once for each certificate, as it comes within the rule's number of days",
        "{count} expiring within {days} days",
        "These certificates expire within {days} days:\n\n"
        "{certificates}\n\n"
        "Each certificate is listed once per rule. Rules are kept under Settings → Training notifications.",
        {"count": "How many, as “3 certificates”", "days": "The rule's number of days",
         "certificates": "The list, a line each: who, what, when it expires"},
        {"count": "2 certificates", "days": "30",
         "certificates": "• Ken Boucher — First Aid — CPR C — expires 2026-12-01 (in 15 days)\n"
                         "• Priya Raman — Forklift — expires 2026-12-10 (in 24 days)"},
        group="Training"),
)

TEMPLATES: dict[str, Template] = {t.key: t for t in (
    Template(
        "action_owner_told", "A corrective action is assigned",
        "Its owner, and whoever Settings → Who is told → Corrective actions adds",
        "When a corrective action is raised for somebody",
        "Corrective action {action_no} assigned to {owner_name}",
        "Hello {owner_name},\n\n"
        "A corrective action has been assigned to you.\n\n"
        "Corrective action: {action_no}\n"
        "Raised on: {source_no}\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n"
        "Priority: {priority}\n"
        "Due: {due_date}\n\n"
        "What will be done:\n{title}\n\n"
        "Detail:\n{detail}\n\n"
        "The cause it addresses: {cause}\n\n"
        "Please complete it by the due date and record your progress in Safety.",
        _ACTION, _ACTION_SAMPLE, linked=_ACTION_LINKED, incident_fields=True),
    Template(
        "action_reassigned", "A corrective action is reassigned",
        "The new owner, the previous owner, and whoever Who is told adds",
        "When a corrective action is given to somebody else, or handed over from somebody who left",
        "Corrective action {action_no} reassigned to {owner_name}",
        "Hello {owner_name},\n\n"
        "Corrective action {action_no} has been reassigned from {previous_owner} to you "
        "by {reassigned_by}.\n"
        "Reason: {reason}\n\n"
        "Raised on: {source_no}\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n"
        "Priority: {priority}\n"
        "Due: {due_date}\n\n"
        "What will be done:\n{title}\n\n"
        "Detail:\n{detail}",
        {**_ACTION, "previous_owner": "Who had it before", "reassigned_by": "Who reassigned it",
         "reason": "Why it was moved"},
        {**_ACTION_SAMPLE, "previous_owner": "Priya Raman", "reassigned_by": "Marie Tremblay",
         "reason": "Priya is on leave until December"}, linked=_ACTION_LINKED,
        incident_fields=True),
    Template(
        "action_escalation", "A corrective action is overdue",
        "Its owner and their supervisor; the HSE Manager at the last step",
        "When a corrective action passes the overdue steps under Settings → Rules",
        "Overdue {days_late} days: corrective action {action_no}",
        "Corrective action {action_no} was due on {due_date} and is still open.\n\n"
        f"{KIND_LINE}\n{CATEGORY_LINE}\n\n"
        "Owner: {owner_name}\n"
        "Priority: {priority}\n\n"
        "What will be done:\n{title}\n\n"
        "Detail:\n{detail}",
        {**_ACTION, "days_late": "How many days overdue it is"},
        {**_ACTION_SAMPLE, "days_late": "7"}, linked=_ACTION_LINKED, incident_fields=True),
    Template(
        "toolbox_chase", "A toolbox talk is still to deliver",
        "The person the talk was handed to",
        "Every fortnight until it is signed off, and when HSE sends a reminder",
        "Reminder: toolbox talk “{talk_title}” is still outstanding",
        "Hello {supervisor_name},\n\n"
        "The toolbox talk “{talk_title}” for {team} has not been signed off yet.\n\n"
        "Please hold it with your team and collect everyone’s signature on one device afterwards.",
        {"supervisor_name": "Who it was handed to", "talk_title": "The talk", "team": "The team or department"},
        {"supervisor_name": "Ken Boucher", "talk_title": "Ladder safety", "team": "Packaging"},
        group="Toolbox talks and inspections"),
    Template(
        "course_reminder", "A course is tomorrow",
        "Everyone booked on the session",
        "The day before a course session",
        "Tomorrow: {course}",
        "This is a reminder that {course} runs tomorrow, {date}, starting at {time}{place}.",
        {"course": "The session’s title", "date": "Its date", "time": "Its start time",
         "place": "“ at ” and where it is, when known"},
        {"course": "First Aid — CPR C", "date": "17 November 2026", "time": "09:00",
         "place": " at Training Room 2"}, group="Training"),
    Template(
        "document_published", "A document to read and sign",
        "Everyone the document is published to",
        "When a document that needs acknowledging is published",
        "Please read and sign: {document}",
        "{document} (version {version}) has been published and needs your acknowledgement.\n\n"
        "Please open it, read it, and sign at the bottom of the page.",
        {"document": "The document’s title", "version": "Its version"},
        {"document": "Lockout / Tagout Policy", "version": "3"}, group="Documents"),
    Template(
        "inspection_due", "An inspection is due",
        "The person a scheduled inspection is assigned to",
        "When a scheduled inspection comes due",
        "Due {due_date}: {form}{where}",
        "{form}{where} is due on {due_date}.",
        {"form": "The form", "where": "“ — ” and the department, when there is one", "due_date": "When it is due"},
        {"form": "Monthly eyewash check", "where": " — Packaging", "due_date": "20 November 2026"},
        group="Toolbox talks and inspections"),
    # ★ UAT 18: "the area supervisor should also be notified that equipment in
    # their area is out of service. make this a 'who is told' editable rule."
    Template(
        "safety_equipment_used", "Safety equipment is reported used",
        "The people under Settings → Who is told → Safety equipment reported used, "
        "and the area's responsible people where ticked",
        "When somebody presses Report usage on a scanned fire extinguisher or eye wash station",
        "Out of service: {asset_no} {name} was used",
        "{asset_no} {name} at {where} was reported used by {used_by} and is now out of service.\n\n"
        "{note}\n\n"
        "{action_note}\n\n"
        "{area_owner_note}\n\n"
        "It stays out of service until it is refilled, recharged or replaced and put back in service.",
        {"asset_no": "The item's number (a link in the email)", "name": "What it is called",
         "kind": "Its kind (Fire Extinguisher, Eye Wash…)", "where": "Where it is",
         "used_by": "Who reported it used", "note": "What they wrote, when they wrote something",
         "action_no": "The corrective action raised for HSE (a link in the email)",
         "action_note": "“Corrective action … was raised for …” — when one was raised",
         "area_owner_note": "Who is copied as the owner of the area, as a sentence — empty when nobody is"},
        {"asset_no": "SA-2026-0003", "name": "Eye wash station 3", "kind": "Eye Wash",
         "where": "Production › 104 – Packaging", "used_by": "Dario Okafor",
         "note": "Chemical splash at the CIP station.", "action_no": "ACT-2026-0150",
         "action_note": "Corrective action ACT-2026-0150 was raised for Kirk Smith.",
         "area_owner_note": "Ken Boucher is copied as the area owner for Production/104 – Packaging."},
        group="Safety equipment", linked=("asset_no", "action_no")),
    Template(
        "feedback_answered", "HSE replies to feedback",
        "The person who left the comment",
        "When HSE answers a comment on Feedback",
        "HSE has replied to your feedback",
        "You wrote:\n\n{comment}\n\nHSE replied:\n\n{reply}",
        {"comment": "What they wrote", "reply": "HSE’s reply"},
        {"comment": "The eyewash at Line 2 is blocked by pallets.", "reply": "Thank you — cleared and marked off."},
        group="Feedback"),
    *_MORE,
)}


class _Missing(dict):
    def __missing__(self, key):  # never reached after validation; a safety net
        return ""


def placeholders_in(text: str) -> list[str]:
    """The names used in {braces}. Raises ValueError on a brace out of place —
    and (review R12) on a format spec or conversion, {name:>99999} or
    {name!r}: a placeholder is a name and nothing else, or one could pad an
    email to hundreds of megabytes."""
    out = []
    for _lit, name, spec, conv in string.Formatter().parse(text):
        if name is None:
            continue
        if spec or conv:
            raise ValueError("format spec")
        out.append(name)
    return out


def problems(key: str, subject: str, body: str) -> list[str]:
    """What is wrong with HSE's wording, in their words — empty when it is fine."""
    t = TEMPLATES[key]
    out: list[str] = []
    if not subject.strip():
        out.append("The subject is empty.")
    if not body.strip():
        out.append("The message is empty.")
    for label, text in (("subject", subject), ("message", body)):
        try:
            names = placeholders_in(text)
        except ValueError as e:
            if str(e) == "format spec":
                out.append(f"The {label} has a placeholder with something after its name. "
                           "Write a placeholder as {name} and nothing else.")
            else:
                out.append(f"The {label} has a {{ or }} that does not pair up. "
                           "Write a placeholder as {name}.")
            continue
        unknown = sorted({n for n in names if n not in t.placeholders})
        if unknown:
            out.append(f"The {label} uses " + ", ".join("{" + n + "}" for n in unknown)
                       + ", which this email does not have. It can use "
                       + ", ".join("{" + n + "}" for n in t.placeholders) + ".")
    return out


def fill(text: str, values: dict, *, drop_empty_lines: bool = True) -> str:
    """The text with its placeholders filled in.

    A line whose placeholders are all empty is left out, and the blank lines
    that leaves behind close up (see the module's note). The subject is filled
    with `drop_empty_lines=False`: it is one line, and never left out.
    """
    vals = _Missing({k: ("" if v is None else str(v)) for k, v in values.items()})
    if not drop_empty_lines:
        return text.format_map(vals)
    out: list[str] = []
    for line in text.split("\n"):
        try:
            names = placeholders_in(line)
        except ValueError:   # refused when saved; a safety net
            names = []
        if names and all(not vals.get(n, "").strip() for n in names):
            continue
        out.append(line.format_map(vals))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


async def wording(db: AsyncSession, key: str) -> tuple[str, str]:
    """HSE's subject and body for this email, or the defaults."""
    from app.models.config import EhsConfig
    t = TEMPLATES[key]
    cfg = await db.get(EhsConfig, 1)
    mine = ((cfg.email_templates if cfg else None) or {}).get(key) or {}
    subject, body = mine.get("subject") or t.subject, mine.get("body") or t.body
    if problems(key, subject, body):
        # Saved before a placeholder was withdrawn, say: the default, not a broken email.
        return t.subject, t.body
    return subject, body


def with_incident(subject: str, body: str) -> tuple[str, str]:
    """★ UAT 19: the incident's category in the subject, and the kind and the
    category in the body, in whatever wording the email is sent in. HSE's own
    wording saved before this (Settings → Email wording) does not name them —
    five of these emails were reworded on the dev system — so what it leaves
    out is added: the category after the subject, and the two lines at the top
    of the message. Wording that names them already is left as it is. Empty
    values drop out as any line does, so an action not raised on an incident
    reads as before."""
    names_s, names_b = set(placeholders_in(subject)), set(placeholders_in(body))
    # ★ UAT 20, TC-09: {incident_kind} carries the category with it, so a
    # subject naming it is not given the category a second time.
    if not names_s & CATEGORY_NAMES:
        subject = subject + " — {category}"
    top = [line for names, line in ((KIND_NAMES, KIND_LINE), (CATEGORY_NAMES, CATEGORY_LINE))
           if not names_b & names]
    if top:
        body = "\n".join(top) + "\n\n" + body
    return subject, body


async def compose(db: AsyncSession, key: str, values: dict) -> tuple[str, str]:
    subject, body = await wording(db, key)
    if TEMPLATES[key].incident_fields:
        subject, body = with_incident(subject, body)
        if not str(values.get("category") or "").strip():
            # Nothing to add: the subject's " — {category}" goes with it.
            subject = subject.replace(" — {category}", "")
    return one_line(fill(subject, values, drop_empty_lines=False)), fill(body, values).strip()


def one_line(subject: str) -> str:
    """★ Review R15: a subject is one line. A placeholder whose value has line
    breaks ({description}, {minutes}…) put in the subject made the email
    impossible to send; its lines are joined with spaces."""
    return " ".join(subject.split())
