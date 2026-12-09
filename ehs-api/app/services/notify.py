"""What Safety emails, and to whom.

Every function here answers one question — who needs to be told about this —
and hands the answer to `mail.queue`, which files it and schedules the send.
Keeping the two apart means the routing rules are readable in one place and
testable without a mail server.

The rule this module is built around, from an earlier UniOps post-mortem: a
task in the inbox is for the person who has to *do* something. Email is for
everybody else — the escalation, the copy, the notice. So the two are not
parallel channels. Where somebody must act, a task is opened and an email
merely tells them it is there; where somebody must merely know, there is an
email and no task, because a task nobody can complete never clears.

Recipient lists come from `ehs_config.incident_notify_groups` where HSE has set
them, and fall back to role membership where they have not. Falling back rather
than sending nothing is deliberate: an unconfigured group must not mean an
injury goes unreported to anyone.
"""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config import EhsConfig
from app.models.mirrors import User
from app.services import email_templates, mail
from app.services import tasks as task_service

logger = logging.getLogger(__name__)

# Who hears about an incident when no group has been configured for its
# category. HSE and their coordinator, always — they own the statutory clocks.
DEFAULT_INCIDENT_ROLES = ("ehs_manager", "ehs_coordinator")


async def by_roles(db: AsyncSession, roles: tuple[str, ...]) -> list[User]:
    """Active holders of any of these roles, primary or additional.

    Reads `user_roles` as well as `users.role` for the same reason
    `uniops_authz` does: a first aider or JHSC member holds that in addition to
    their job, and looking only at the primary role would miss all of them.

    Public because the toolbox talk needed the same answer and asked it a
    different way, looking at primary roles only — so a supervisor holding that
    role the way it is designed to be held received nothing, and nothing looked
    wrong because the completion rate counted only the deliveries that existed.
    One implementation, since two of them had already drifted.
    """
    from sqlalchemy import text

    extra = set((await db.execute(
        text("SELECT ur.user_id FROM user_roles ur "
             " JOIN role_defs rd ON rd.code = ur.role_code AND rd.is_active "
             " WHERE ur.role_code = ANY(:roles)"),
        {"roles": list(roles)})).scalars().all())

    rows = (await db.execute(
        select(User).where(User.is_active.is_(True)))).scalars().all()
    return [u for u in rows if u.role in roles or u.id in extra]


async def roles_held_by(db: AsyncSession, user_id: uuid.UUID, primary: str) -> set[str]:
    """Every role this person holds — the one on their record and the ones
    granted alongside it.

    The mirror of `by_roles`, asked from the other end. Same reason: a role
    held in addition to somebody's job is how a JHSC member or a first aider
    holds theirs, and reading only the primary role misses all of them.
    """
    from sqlalchemy import text

    extra = set((await db.execute(
        text("SELECT ur.role_code FROM user_roles ur "
             " JOIN role_defs rd ON rd.code = ur.role_code AND rd.is_active "
             " WHERE ur.user_id = :uid"),
        {"uid": user_id})).scalars().all())
    return extra | ({primary} if primary else set())


async def _config(db: AsyncSession) -> EhsConfig | None:
    return (await db.execute(select(EhsConfig).where(EhsConfig.id == 1))).scalar_one_or_none()


async def _incident_audience(db: AsyncSession, incident_type: str | None) -> list[User]:
    """Who hears about an incident of this kind.

    ★ Keyed on the incident type — first_aid, lost_time, near_miss and the rest
    of HSE's twelve — not on the category.
    #
    Two reasons, and the second is the one that matters. The parameter used to be
    named `category_code` while the caller passed `incident.category_label`, so
    no configured group could ever have matched; nothing had noticed because
    there was no screen to configure one with. But keying it on the category at
    all would have been the same fault wearing a fix: on the dev database 60
    incidents carry 4 categories between them, because only five of the twelve
    types imply one. A list configured per category would have applied to four
    incidents and silently fallen through for the other fifty-six.
    #
    Every incident has a type — 59 of those 60 — it is what the reporter picks on
    the form, and its code is an enum in this codebase rather than a vocabulary
    entry, so it cannot be renamed out from under a recipient list.
    """
    cfg = await _config(db)
    groups = (cfg.incident_notify_groups if cfg else None) or {}
    configured = groups.get(incident_type or "", []) or groups.get("*", [])
    if configured:
        picked = await mail.recipients(
            db, [uuid.UUID(str(u)) for u in configured])
        if picked:
            return picked
    return await mail.recipients(
        db, [u.id for u in await by_roles(db, DEFAULT_INCIDENT_ROLES)])


def _include_flags(cfg, key: str) -> dict:
    return ((cfg.incident_notify_include if cfg else None) or {}).get(key) or {}


def _report_list_key(cfg, incident_type: str | None) -> str:
    """Which new-report list is in force, so its ticks are the ones read.

    The kind of incident's own list when it has been set up at all — somebody
    named or a box ticked — and "Any incident" otherwise, the same fall-through
    the names follow.
    """
    key = incident_type or ""
    groups = (cfg.incident_notify_groups if cfg else None) or {}
    if groups.get(key) or any(_include_flags(cfg, key).values()):
        return key
    return "*"


async def reporter_and_supervisor(
    db: AsyncSession, incident, flags: dict,
) -> tuple[list[User], list[str]]:
    """The reporter and their supervisor, where the list asks for them.

    The supervisor is the one recorded against the reporter under Portal →
    Admin → Users; where none is recorded, the person the reporter said they
    told on the form. Returns the people and a line for each saying why they
    are on it.

    ★ Neither for an anonymous report. Copying the reporter would put their
    address on the same email as everybody else's, and copying their supervisor
    would tell the supervisor who reported it — either undoes the anonymity the
    reporter asked for.
    """
    if incident.is_anonymous or not any(flags.values()):
        return [], []
    ids: list[uuid.UUID] = []
    why: list[str] = []
    reporter = await db.get(User, incident.reported_by) if incident.reported_by else None
    if flags.get("reporter") and reporter is not None:
        ids.append(reporter.id)
        why.append("the person who reported it")
    if flags.get("supervisor"):
        boss = reporter.supervisor_id if reporter is not None else None
        boss = boss or incident.reported_to_id
        if boss:
            ids.append(boss)
            why.append("their supervisor")
    return await mail.recipients(db, ids), why


# ── Incidents ────────────────────────────────────────────────────────────────

async def incident_reported(db: AsyncSession, incident) -> None:
    """Tell the people who need to know that something happened.

    Not a task: nobody on this list has been assigned anything yet. Whoever
    ends up investigating gets a task when the incident is classified.
    """
    kind = (incident.extra or {}).get("incident_type")
    people = await _incident_audience(db, kind)

    # ★ Round 6, TC-07: the reporter and their supervisor, where the list in
    # force has them ticked. Added to whoever else is told, never instead.
    cfg = await _config(db)
    also, also_why = await reporter_and_supervisor(
        db, incident, _include_flags(cfg, _report_list_key(cfg, kind)))
    known_ids = {u.id for u in people}
    people = people + [u for u in also if u.id not in known_ids]

    # ★ And whoever is answerable for the area it happened in. Round 4: "when the
    # location where the incident is recorded on a form, ensure the area
    # responsible owner is included in the initial notification message."
    #
    # An owner named for a building is included for anything inside it, so the
    # notice reaches the right supervisor without HSE forwarding it. No task:
    # nobody on this list has been assigned the investigation, and a task
    # nobody can complete never clears.
    from app.services import area_scope

    owners = await area_scope.owners_of(db, incident.location_id)
    named_here = ""
    if owners:
        extra = await mail.recipients(db, [uid for uid, _, _ in owners])
        known = {u.id for u in people}
        people = people + [u for u in extra if u.id not in known]
        # ★ Named in the third person, because this is one email to everybody.
        # It read "You are receiving this because you are down for …", which is
        # addressed to the area owner and goes to HSE and the notify group as
        # well — so most recipients were told they are responsible for an area
        # they are not. Found in review by uniops-9a. Still stated, because an
        # email with no reason reads as a circular and the area is the reason.
        who = ", ".join(sorted({name for _, name, _ in owners if name}))
        where = ", ".join(sorted({path for _, _, path in owners}))
        named_here = (f"{who} is copied as the area owner for {where}."
                      if who else f"Nobody is down for {where}.")

    if not people:
        return

    # ★ UAT 14: HSE's wording (Settings → Email wording → A new incident is
    # reported); each sentence that may not apply is its own placeholder, and
    # its line drops out when it is empty.
    values, links = _incident_values(incident)
    values.update(
        description=(incident.description or "")[:600],
        area_owner_note=named_here,
        copied_note=f"Copied to {' and '.join(also_why)}." if also_why else "",
        ministry_note=("This has been flagged as reportable to the Ministry. "
                       "OHSA s.51(1) allows forty-eight hours from the occurrence "
                       "for the written report.") if incident.mol_reportable else "",
        # ★ UAT 20, TC-09: "a near miss, or an equipment damage incident do
        # not carry over the {injury_class}". HSE's wording reads it as the
        # kind of incident ("A {injury_class} incident has been created"), and
        # it was empty on every incident with no injury. The injury class when
        # one is recorded; the kind of incident otherwise.
        injury_class=_injury_words(incident) or values["incident_kind"],
    )
    values["area"] = await _area_words(db, incident)
    subject, body = await email_templates.compose(db, "incident_reported", values)

    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        links=links,
        doc_type=task_service.DOC_INCIDENT,
        doc_id=incident.id,
        template_key="incident_reported",
        link=mail.module_link(f"/incidents/{incident.id}"),
        link_label="Open the incident",
    )


async def investigation_assignee(db: AsyncSession, incident) -> tuple[User | None, str]:
    """Who is asked to investigate a worker's report, and why (UAT 22).

    The reporter's supervisor, as recorded against them under Portal → Admin
    → Users; where none is recorded, the person the reporter said they told on
    the form — the order `reporter_and_supervisor` follows. Either only if they
    can investigate (`ehs.incident.investigate`): a task somebody cannot do
    never clears. Otherwise, and always for an anonymous report — naming the
    supervisor would tell them who reported it — None: it goes to HSE.
    """
    from uniops_authz import has_permission
    reporter = await db.get(User, incident.reported_by) if incident.reported_by else None
    if incident.is_anonymous or reporter is None:
        return None, ("It was reported anonymously, so it has come to HSE."
                      if incident.is_anonymous else "")
    tried = []
    for uid, as_what in ((reporter.supervisor_id, "supervisor"),
                         (incident.reported_to_id, "the person they told")):
        if uid is None or uid == reporter.id or uid in tried:
            continue
        tried.append(uid)
        u = await db.get(User, uid)
        if u is not None and u.is_active and await has_permission(
                db, u.id, u.role or "", "ehs.incident.investigate"):
            name = reporter.full_name or "the reporter"
            return u, (f"You are {name}'s supervisor." if as_what == "supervisor"
                       else f"{name} said on the report that they told you.")
    return None, ("Nobody who can investigate is recorded as the reporter's supervisor, "
                  "so it has come to HSE.")


async def investigation_assigned(db: AsyncSession, incident) -> None:
    """★ UAT 22: "when a worker creates an incident, assign it to their
    supervisor with a task to perform an investigation. Create a task for the
    supervisor My action as well as an editable email message to go to them."

    A worker is somebody who cannot investigate: a supervisor or HSE reporting
    one investigates it themselves, as before. The task closes when the
    investigation is signed (or the incident is closed without one); the email
    is HSE's wording under Settings → Email wording → "Somebody is asked to
    investigate an incident".
    """
    from uniops_authz import has_permission
    from app.services.capa_review import REVIEWER_ROLE
    reporter = await db.get(User, incident.reported_by) if incident.reported_by else None
    if reporter is None or await has_permission(
            db, reporter.id, reporter.role or "", "ehs.incident.investigate"):
        return
    assignee, why = await investigation_assignee(db, incident)
    await task_service.open_task(
        db, task_type=task_service.TASK_INVESTIGATE, doc_type=task_service.DOC_INCIDENT,
        doc_id=incident.id, doc_number=incident.incident_no,
        title=f"Investigate {incident.incident_no}: {incident.title}",
        assigned_role=task_service.ROLE_ANY_EMPLOYEE if assignee else REVIEWER_ROLE,
        assigned_user_id=assignee.id if assignee else None,
        description="Open the incident and press Start the investigation. This closes when "
                    "the investigation is signed with Save and sign.")
    await db.flush()
    ids = [assignee.id] if assignee else [u.id for u in await by_roles(db, (REVIEWER_ROLE,))]
    people = await mail.recipients(db, ids)
    if not people:
        return
    values, links = _incident_values(incident)
    values.update(
        assignee_name=assignee.full_name if assignee and assignee.full_name else "HSE",
        why=why, area=await _area_words(db, incident),
        description=(incident.description or "")[:600])
    subject, body = await email_templates.compose(db, "investigation_assigned", values)
    await mail.queue(
        db, to=[u.email for u in people], subject=subject, body=body, links=links,
        doc_type=task_service.DOC_INCIDENT, doc_id=incident.id,
        template_key="investigation_assigned",
        link=mail.module_link(f"/incidents/{incident.id}"),
        link_label="Open the incident")


# The status changes HSE can name people for. Round 5, TC-15. "Reported" is not
# here: it already has its own lists, per kind of incident, above.
STATUS_EVENTS: dict[str, str] = {
    "under_investigation": "Investigation started",
    # ★ UAT 22: the investigation's Save and sign.
    "investigated": "Investigation completed",
    "hse_reviewed": "Reviewed by HSE",
    "closed": "Closed",
    "reopened": "Reopened",
    # Round 8, TC-13: "add a notification that the incident class has changed
    # and email it. log the communication on the form."
    "kind_changed": "Kind of incident changed",
}


async def incident_status_changed(
    db: AsyncSession, incident, event: str, *, by_name: str | None,
    detail: str | None = None,
) -> None:
    """Tell the people HSE named for this change that it happened.

    Round 5, TC-15: "provide a way to manage the recipients list on incidents
    when every status changes on an incident form."

    ★ An empty list sends nothing, unlike a new report. A report must never go
    to nobody, so it falls back to HSE; these changes never sent anything
    before the lists existed, and HSE is usually who made the change.

    Email and no task: nobody on the list is being asked to do anything.
    """
    label = STATUS_EVENTS[event]
    cfg = await _config(db)
    ids = ((cfg.incident_status_notify if cfg else None) or {}).get(event) or []
    people = await mail.recipients(db, [uuid.UUID(str(i)) for i in ids])
    # ★ Round 6: "when there are status changes on the incident (investigation,
    # closed) notify the reporter and their supervisor. Make this a rule that
    # can be modified down the road." The two boxes on each list are the rule.
    also, also_why = await reporter_and_supervisor(
        db, incident, _include_flags(cfg, f"status:{event}"))
    known_ids = {u.id for u in people}
    people = people + [u for u in also if u.id not in known_ids]
    if not people:
        return

    values, links = _incident_values(incident)
    values.update(
        change=label.lower(), by=f" by {by_name}" if by_name else "", detail=detail or "",
        where=incident.location_path or "",
        copied_note=(f"Copied to {' and '.join(also_why)}, as Settings → Who is told asks."
                     if also_why else ""),
    )
    values["area"] = await _area_words(db, incident)
    subject, body = await email_templates.compose(db, "incident_status", values)

    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        links=links,
        doc_type=task_service.DOC_INCIDENT,
        doc_id=incident.id,
        template_key=f"incident_{event}",
        link=mail.module_link(f"/incidents/{incident.id}"),
        link_label="Open the incident",
    )


async def statutory_escalated(db: AsyncSession, deadline, *, overdue: bool) -> None:
    """A legal clock is close, or has passed.

    Goes to HSE by email as well as by task, because this is the one category
    where an inbox somebody has not opened today is not good enough.
    """
    people = await mail.recipients(
        db, [u.id for u in await by_roles(db, DEFAULT_INCIDENT_ROLES)])
    if not people:
        return

    kind = category = phrase = a_phrase = area = ""
    if deadline.source_type == "incident":
        from app.models.incident import Incident
        incident = await db.get(Incident, deadline.source_id)
        if incident is not None:
            kind, category = _incident_kind_and_category(incident)
            phrase = incident_kind_words(incident)
            a_phrase = with_article(phrase)
            area = await _area_words(db, incident)
    subject, body = await email_templates.compose(db, "statutory_escalation", {
        "kind": kind, "category": category,
        "incident_kind": phrase, "a_incident_kind": a_phrase, "area": area,
        "state": "OVERDUE" if overdue else "Due soon",
        "what": deadline.kind.replace("_", " "),
        "record": deadline.source_ref or "a Safety record",
        "when": "has passed" if overdue else "is approaching",
        "regulation": deadline.regulation_ref or "Statutory obligation",
        "due": deadline.due_at.isoformat(timespec="minutes"),
    })
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_INCIDENT,
        doc_id=deadline.source_id,
        template_key="statutory_escalation",
        link=mail.module_link("/calendar"),
        link_label="Open the compliance calendar",
    )


# ── Corrective actions ───────────────────────────────────────────────────────

async def _incident_of(db: AsyncSession, action, *, cause=None):
    """The incident an action was raised on, if it was. Found by its id,
    directly or through the cause — not by the source_type sent (round 7): an
    id that is not an incident's finds nothing."""
    from app.models.incident import Cause, Incident
    if cause is None and action.cause_id:
        cause = await db.get(Cause, action.cause_id)
    incident_id = cause.incident_id if cause and cause.incident_id else action.source_id
    return await db.get(Incident, incident_id) if incident_id else None


async def action_assigned(
    db: AsyncSession, action, *, previous_owner_id: uuid.UUID | None = None,
    reason: str | None = None, by_name: str | None = None,
) -> None:
    """★ Round 12, WHO-01 / TC-13 / D13: whenever a corrective action is given
    to somebody — raised, reassigned, or handed over from somebody who left —
    its owner is emailed, and Settings → Who is told → Corrective actions adds
    the rest: people named there, the previous owner, the person who reported
    it and the owner's supervisor.

    Until now only an action on an incident was emailed (round 7, TC-09), and
    a reassignment told nobody. An action on an incident is still filed on the
    incident, so it is listed under its Notifications sent; any other is filed
    on the action itself.

    ★ "Reported it" is the incident's reporter, never for an anonymous report:
    putting them on the mail, or naming them in it, undoes the anonymity they
    asked for. On anything else it is whoever raised the action (D13).
    """
    from app.models.incident import Cause

    cfg = await _config(db)
    rule = (cfg.action_assigned_notify if cfg else None) or {}
    owner = await db.get(User, action.owner_id) if action.owner_id else None
    if owner is None:
        return

    cause = await db.get(Cause, action.cause_id) if action.cause_id else None
    incident = await _incident_of(db, action, cause=cause)

    ids: list[uuid.UUID] = [owner.id]
    ids += [uuid.UUID(str(i)) for i in rule.get("people") or []]
    if previous_owner_id and rule.get("previous_owner", True):
        ids.append(previous_owner_id)
    if rule.get("supervisor") and owner.supervisor_id:
        ids.append(owner.supervisor_id)
    if rule.get("reporter"):
        if incident is not None:
            if not incident.is_anonymous and incident.reported_by:
                ids.append(incident.reported_by)
        elif action.raised_by:
            ids.append(action.raised_by)
    people = await mail.recipients(db, list(dict.fromkeys(ids)))
    if not people:
        return

    moved = previous_owner_id is not None
    previous = await db.get(User, previous_owner_id) if moved else None
    on_incident = incident is not None
    values, links = _action_values(action, owner_name=owner.full_name, incident=incident,
                                   cause=cause)
    if incident is not None:
        values["area"] = await _area_words(db, incident)
    values.update(previous_owner=previous.full_name if previous else "somebody else",
                  reassigned_by=by_name or "Safety", reason=reason or "No reason was given.")
    # ★ UAT 13: the wording is HSE's (Settings → Email wording), with the
    # priority, the incident's and the action's numbers (linked), what will be
    # done, the detail and the due date.
    key = "action_reassigned" if moved else "action_owner_told"
    subject, body = await email_templates.compose(db, key, values)
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_INCIDENT if on_incident else task_service.DOC_ACTION,
        doc_id=incident.id if on_incident else action.id,
        template_key=key,
        link=mail.module_link(f"/actions/{action.id}"),
        link_label="Open the corrective action",
        links=links,
    )


_SOURCE_PATHS = {
    "hazard": "/hazards/{id}", "permit": "/permits/{id}", "inspection": "/forms/submissions/{id}",
    "asset": "/equipment?asset={id}", "feedback": "/feedback",
}


def _action_values(action, *, owner_name: str | None, incident=None, cause=None) -> tuple[dict, dict]:
    """What an action email can say, and which of it links where."""
    source_no = incident.incident_no if incident is not None else (action.source_ref or "")
    kind, category = _incident_kind_and_category(incident) if incident is not None else ("", "")
    values = {
        "owner_name": owner_name or "the owner",
        "action_no": action.action_no,
        "source_no": source_no or "—",
        "priority": (action.priority or "normal").capitalize(),
        "title": action.title,
        "detail": (action.description or "").strip() or "—",
        "due_date": action.due_date.strftime("%-d %B %Y") if action.due_date else "—",
        "location": (incident.location_path or "").replace("/", " › ") if incident is not None else "",
        "cause": cause.label if cause is not None else "—",
        # ★ UAT 19: on an action raised from an incident (empty otherwise).
        "kind": kind,
        "category": category,
        # ★ UAT 20, TC-09; the area is filled in by the caller (`_area_words`).
        "incident_kind": incident_kind_words(incident) if incident is not None else "",
        "a_incident_kind": (with_article(incident_kind_words(incident))
                            if incident is not None else ""),
        "area": "",
    }
    links = {action.action_no: mail.module_link(f"/actions/{action.id}")}
    if incident is not None:
        links[incident.incident_no] = mail.module_link(f"/incidents/{incident.id}")
    elif source_no and action.source_id and action.source_type in _SOURCE_PATHS:
        links[source_no] = mail.module_link(_SOURCE_PATHS[action.source_type].format(id=action.source_id))
    return values, links


# The three report forms, as the report names them (IncidentReportPage).
_FORM_LABELS = {"medical": "Someone was hurt", "equipment": "Equipment was involved",
                "near_miss": "Near miss or good catch"}


def _incident_kind_and_category(incident) -> tuple[str, str]:
    """The answer to "What kind of incident was this?", and the incident's
    category.

    ★ UAT 19: "all email communications should include the incident category
    in the subject and the 'What kind of incident was this' and the incident
    category in the body of the email." The category as the reports read it
    (services.reporting, UAT 13: "Every type of incident has a category"): the
    category its type carries (Food Safety, Environmental…), else the type
    itself; the form it was reported on when it has no type at all."""
    from app.services import incident_type
    code = (incident.extra or {}).get("incident_type")
    t = incident_type.BY_CODE.get(code) if code else None
    kind = (t.label.split(" — ")[0] if t else (incident.extra or {}).get("incident_type_label")) or ""
    category = (getattr(incident, "category_label", None) or kind
                or _FORM_LABELS.get(incident.form_kind or "", ""))
    return kind, category


# ★ UAT 20, TC-09: "the kind of incident created should be in the subject and
# the body of the communication. I want to write it like 'A near miss incident
# has been created in the 102 – Pretreatment/Dosing area'". Each type in a few
# words that read after "A … incident". HSE's own types use their name.
_KIND_WORDS = {
    "report_only": "report only / no injury",
    "near_miss": "near miss",
    "near_miss_food_safety": "food safety near miss",
    "first_aid": "first aid injury",
    "medical_aid": "medical aid injury",
    "lost_time": "lost time injury",
    "property_damage": "property / equipment damage",
    "occupational_illness": "occupational illness",
    "environmental": "environmental",
    "security": "security",
    "drug_alcohol": "drug / alcohol related",
    "fatality": "fatality",
    "unconscious": "unconscious worker",
}
# The three types that are an injury class themselves: the class recorded
# (which HSE may correct) is what they read as.
_INJURY_TYPES = frozenset({"first_aid", "medical_aid", "lost_time"})
_INJURY_WORDS = {"first_aid": "first aid", "medical_aid": "medical aid", "lost_time": "lost time"}
# With no type at all, the form it was reported on.
_FORM_KIND_WORDS = {"near_miss": "near miss", "equipment": "equipment damage", "medical": "injury"}


def _injury_words(incident) -> str:
    return _INJURY_WORDS.get(incident.injury_class or "", "")


def incident_kind_words(incident) -> str:
    """The kind of incident in a few words, for "A … incident has been
    created": its type, with the injury class and the category in brackets
    where they add something the words do not already say."""
    from app.services import incident_type
    code = (incident.extra or {}).get("incident_type")
    injury = _injury_words(incident)
    if code in _INJURY_TYPES and injury:
        words = f"{injury} injury"
    elif code in _KIND_WORDS:
        words = _KIND_WORDS[code]
    else:
        t = incident_type.BY_CODE.get(code) if code else None
        label = (t.label.split(" — ")[0] if t
                 else (incident.extra or {}).get("incident_type_label")) or ""
        words = label.strip().lower()
        if words.endswith(" incident"):
            words = words[:-len(" incident")]
        words = words or _FORM_KIND_WORDS.get(incident.form_kind or "", "incident")
    extra = []
    if injury and code not in _INJURY_TYPES:
        extra.append(injury)
    category = (getattr(incident, "category_label", None) or "").strip()
    if category and category.lower() not in words and words not in category.lower():
        extra.append(category)
    return words + (f" ({', '.join(extra)})" if extra else "")


def with_article(words: str) -> str:
    """"A near miss", "An environmental" — for the start of a sentence."""
    if not words:
        return ""
    return ("An " if words[0].lower() in "aeiou" else "A ") + words


async def _area_words(db: AsyncSession, incident) -> str:
    """The incident's plant area as HSE writes it: from its department down,
    "102 – Pretreatment/Dosing" for Production/102 – Pretreatment/Dosing. The
    whole path where no level of it is a department; the path recorded on the
    incident where its area is no longer in the tree."""
    from app.models.mirrors import Location
    chain: list = []  # the area and every level above it, top first
    loc = await db.get(Location, incident.location_id) if incident.location_id else None
    seen: set = set()
    while loc is not None and loc.id not in seen:
        seen.add(loc.id)
        chain.insert(0, loc)
        loc = await db.get(Location, loc.parent_id) if loc.parent_id else None
    if not chain:
        return incident.location_path or "unspecified"
    start = next((i for i, x in enumerate(chain) if x.level == "department"), 0)
    return "/".join(x.name for x in chain[start:])


def _incident_values(incident) -> tuple[dict, dict]:
    """What an incident email can say, and its number as a link (UAT 14)."""
    from app.services import statutory
    kind, category = _incident_kind_and_category(incident)
    phrase = incident_kind_words(incident)
    at = incident.occurred_at
    values = {
        "incident_no": incident.incident_no,
        "kind": kind,
        "category": category,
        "incident_kind": phrase,
        "a_incident_kind": with_article(phrase),
        "title": incident.title or "",
        "where": (incident.location_path or "the plant"),
        "occurred_at": (at.astimezone(statutory.ONTARIO).strftime("%-d %B %Y, %H:%M") if at else ""),
        "reported_by": "Anonymous" if incident.is_anonymous else (incident.reported_by_name or ""),
    }
    links = {incident.incident_no: mail.module_link(f"/incidents/{incident.id}")}
    return values, links


async def action_escalated(
    db: AsyncSession, action, *, level: int, days_late: int,
    supervisor_id: uuid.UUID | None,
) -> None:
    """HSE's escalation ladder, by email as well as by task.

    Level 1 is the owner's own reminder and is not mailed — they already hold
    the task, and a mail saying "the thing in your list is due tomorrow" is the
    kind of message that teaches people to ignore the sender.
    """
    if level < 2:
        return

    ids: list[uuid.UUID | None] = [action.owner_id]
    if level >= 2:
        ids.append(supervisor_id)
    role_people: list[User] = []
    if level >= 3:
        role_people = await by_roles(db, ("ehs_manager",))
    people = await mail.recipients(db, ids + [u.id for u in role_people])
    if not people:
        return

    incident = await _incident_of(db, action)
    values, links = _action_values(action, owner_name=action.owner_name or "unassigned",
                                   incident=incident)
    if incident is not None:
        values["area"] = await _area_words(db, incident)
    values["days_late"] = str(days_late)
    subject, body = await email_templates.compose(db, "action_escalation", values)
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_ACTION,
        doc_id=action.id,
        template_key="action_escalation",
        link=mail.module_link(f"/actions/{action.id}"),
        link_label="Open the action",
        links=links,
    )


# ── Safety equipment ─────────────────────────────────────────────────────────

# ★ UAT 18: the "Who is told" list for a fire extinguisher or eye wash station
# reported used. Kept in the same two JSON settings the incident lists use —
# the people under `incident_notify_groups`, the boxes under
# `incident_notify_include` — under a key no incident type can have, so no
# schema change. The area box is on until HSE turns it off: HSE asked for
# "the area supervisor should also be notified".
ASSET_USED_LIST = "safety_equipment_used"
ASSET_USED_DEFAULTS = {"area_owners": True, "reporter": False}


def asset_used_flags(cfg) -> dict:
    return {**ASSET_USED_DEFAULTS, **_include_flags(cfg, ASSET_USED_LIST)}


async def safety_equipment_used(
    db: AsyncSession, asset, *, by_id: uuid.UUID | None, note: str | None, action=None,
) -> None:
    """Tell the people on "Safety equipment reported used" that an item is out
    of service because somebody used it.

    Email and no task: the work is the corrective action, which reaches its
    owner (HSE) on its own. The area's responsible people (Settings → Plant
    areas) are the defaults, as on a new incident report.
    """
    from app.services import area_scope

    cfg = await _config(db)
    flags = asset_used_flags(cfg)
    groups = (cfg.incident_notify_groups if cfg else None) or {}
    ids: list[uuid.UUID] = [uuid.UUID(str(i)) for i in groups.get(ASSET_USED_LIST) or []]
    owners = await area_scope.owners_of(db, asset.location_id) if flags["area_owners"] else []
    ids += [uid for uid, _, _ in owners]
    if flags["reporter"] and by_id:
        ids.append(by_id)
    people = await mail.recipients(db, list(dict.fromkeys(ids)))
    if not people:
        return

    reporter = await db.get(User, by_id) if by_id else None
    who = ", ".join(sorted({name for _, name, _ in owners if name}))
    where = ", ".join(sorted({path for _, _, path in owners}))
    values = {
        "asset_no": asset.asset_no,
        "name": asset.name,
        "kind": asset.asset_type_label or "",
        "where": (asset.location_path or "").replace("/", " › ") or "the plant",
        "used_by": reporter.full_name if reporter is not None else "Somebody",
        "note": note or "",
        "action_no": action.action_no if action is not None else "",
        "action_note": (f"Corrective action {action.action_no} was raised for "
                        f"{action.owner_name or 'HSE'}.") if action is not None else "",
        "area_owner_note": (f"{who} is copied as the area owner for {where}." if who else ""),
    }
    links = {asset.asset_no: mail.module_link(f"/equipment?asset={asset.id}")}
    if action is not None:
        links[action.action_no] = mail.module_link(f"/actions/{action.id}")
    subject, body = await email_templates.compose(db, "safety_equipment_used", values)
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        links=links,
        doc_type=task_service.DOC_ASSET,
        doc_id=asset.id,
        template_key="safety_equipment_used",
        link=mail.module_link(f"/equipment?asset={asset.id}"),
        link_label="Open the item",
    )


# ── Scheduled work ───────────────────────────────────────────────────────────

async def inspection_due(
    db: AsyncSession, run, *, template_name: str, assignee_id: uuid.UUID | None,
) -> None:
    """HSE: due inspections go to the inbox *and* by email.

    The assignee comes from the schedule rather than from the run — a run is
    the occurrence, and who does it is a property of the schedule. A schedule
    assigned to a role rather than a person has nobody to email, and the task
    is then the only channel, which is the correct behaviour rather than a gap.
    """
    people = await mail.recipients(db, [assignee_id])
    if not people:
        return
    where = f" — {run.department_name}" if run.department_name else ""
    subject, body = await email_templates.compose(db, "inspection_due", {
        "form": template_name, "where": where, "due_date": run.due_on.strftime("%-d %B %Y")})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type="ehs_run",
        doc_id=run.id,
        template_key="inspection_due",
        link=mail.module_link("/forms"),
        link_label="Open the form",
    )


async def toolbox_talk_chase(db: AsyncSession, delivery, *, talk_title: str) -> bool:
    """The fortnightly nudge HSE asked for, until the talk is signed off.
    Whether there was anybody to send it to (review C5)."""
    people = await mail.recipients(db, [delivery.supervisor_id] if delivery.supervisor_id else [])
    if not people:
        return False
    subject, body = await email_templates.compose(db, "toolbox_chase", {
        "supervisor_name": delivery.supervisor_name or "there", "talk_title": talk_title,
        "team": delivery.department_name or "your team"})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type="ehs_tbt",
        doc_id=delivery.id,
        template_key="toolbox_chase",
        link=mail.module_link("/toolbox-talks"),
        link_label="Open toolbox talks",
    )
    return True


async def course_tomorrow(db: AsyncSession, delivery, attendee_ids: list[uuid.UUID]) -> None:
    """HSE's step six: attendees are reminded the day before."""
    people = await mail.recipients(db, list(attendee_ids))
    if not people:
        return
    when = delivery.start_time.strftime("%H:%M") if delivery.start_time else "the usual time"
    where = f" at {delivery.location_text}" if delivery.location_text else ""
    subject, body = await email_templates.compose(db, "course_reminder", {
        "course": delivery.title, "date": delivery.session_date.strftime("%-d %B %Y"),
        "time": when, "place": where})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type="ehs_crs",
        doc_id=delivery.id,
        template_key="course_reminder",
        link=mail.module_link(f"/training/sessions/{delivery.id}"),
        link_label="See the session",
    )


async def feedback_left(db: AsyncSession, row) -> None:
    """HSE hears about a general comment.

    ★ An email and nothing else. Nobody is assigned a comment: it may turn out
    to be a defect, a request, or a misunderstanding, and raising a task for
    something that might not be work leaves an item in somebody's list that
    they cannot complete. HSE triages it on the screen instead.
    """
    people = await by_roles(db, DEFAULT_INCIDENT_ROLES)
    if not people:
        return
    subject, body = await email_templates.compose(db, "feedback_left", {
        "who": row.submitted_by_name or "Somebody",
        "page": f" (from {row.page_path})" if row.page_path else "",
        "comment": row.body,
    })
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=None,
        doc_id=None,
        template_key="feedback_left",
        link=mail.module_link("/feedback"),
        link_label="Open feedback",
    )


async def feedback_answered(db: AsyncSession, row) -> None:
    """The person who said something hears that somebody read it.

    ★ Raised in review by uniops-9a: without this, "did anybody look at my
    comment" is answered only by going back to the screen — which is another
    invisible state, and the reason people stop reporting things.
    """
    people = await mail.recipients(db, [row.submitted_by])
    if not people:
        return
    subject, body = await email_templates.compose(db, "feedback_answered", {
        "comment": row.body, "reply": row.reply})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=None,
        doc_id=None,
        template_key="feedback_answered",
        link=mail.module_link("/feedback"),
        link_label="See the reply",
    )


# ── Documents and the committee ──────────────────────────────────────────────

async def document_published(db: AsyncSession, document, audience_ids: list[uuid.UUID]) -> None:
    """A policy that needs acknowledging.

    One message to the whole audience rather than one each: this is a notice,
    the audience is everybody, and two hundred separate sends would take longer
    than the request that triggered them.
    """
    people = await mail.recipients(db, list(audience_ids))
    if not people:
        return
    subject, body = await email_templates.compose(db, "document_published", {
        "document": document.title, "version": document.version})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_DOCUMENT,
        doc_id=document.id,
        template_key="document_published",
        link=mail.module_link(f"/documents/{document.id}"),
        link_label="Read and sign it",
    )


async def jhsc_recommendation(db: AsyncSession, meeting, recommendation) -> None:
    """The committee has recommended something; the employer owes a reply."""
    people = await mail.recipients(
        db, [u.id for u in await by_roles(db, DEFAULT_INCIDENT_ROLES)])
    if not people:
        return
    subject, body = await email_templates.compose(
        db, "jhsc_recommendation", _recommendation_values(meeting, recommendation))
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_JHSC,
        doc_id=meeting.id,
        template_key="jhsc_recommendation",
        link=mail.module_link(f"/jhsc/meetings/{meeting.id}"),
        link_label="Open the meeting",
    )


def _recommendation_values(meeting, recommendation) -> dict:
    """Round 8: "include this info on the email" — where it happened, first."""
    path = getattr(recommendation, "location_path", None)
    return {"meeting_no": meeting.meeting_no, "seq": str(recommendation.seq),
            "where": " › ".join(path.split("/")) if path else "",
            "recommendation": recommendation.recommendation}


async def jhsc_recommendation_message(db: AsyncSession, meeting, recommendation) -> tuple[str, str]:
    """The subject and body of the notice, as one function.

    ★ The committee asked to see the message before it goes out and to be able
    to change it. A preview that composes the text separately from the send
    drifts from it — silently, and in the direction of showing something nicer
    than what was sent. Both call this. ★ UAT 14: in HSE's wording.
    """
    values = _recommendation_values(meeting, recommendation)
    # ★ Review R2: sending one already answered asks nobody for a reply (no
    # task is opened), so the email must not say a response is owed.
    answered = getattr(recommendation, "responded_at", None)
    if answered is not None:
        values.update(answered_by=getattr(recommendation, "responded_by_name", None) or "someone",
                      answered_on=answered.astimezone(_ontario()).date().isoformat(),
                      response=getattr(recommendation, "response", None) or "")
        return await email_templates.compose(db, "jhsc_recommendation_resent", values)
    return await email_templates.compose(db, "jhsc_recommendation_sent", values)


def _ontario():
    from app.services.statutory import ONTARIO
    return ONTARIO


async def jhsc_recommendation_sent(
    db: AsyncSession, meeting, recommendation, people, *, body: str | None = None,
) -> None:
    """Named recipients, rather than whoever holds a role.

    The role-based notice above goes out when the recommendation is raised.
    This is the committee putting it in front of particular people and
    recording that they did — which is what makes an unanswered recommendation
    somebody's to answer rather than nobody's.

    ``body`` is what the sender approved in the preview, when they edited it.
    """
    addressable = await mail.recipients(db, [p.id for p in people])
    if not addressable:
        return
    default_subject, default_body = await jhsc_recommendation_message(db, meeting, recommendation)
    await mail.queue(
        db,
        to=[u.email for u in addressable],
        subject=default_subject,
        body=body if body and body.strip() else default_body,
        doc_type=task_service.DOC_JHSC,
        doc_id=meeting.id,
        template_key="jhsc_recommendation_sent",
        # Round 9: to the recommendation, which the people asked can open.
        link=mail.module_link(f"/jhsc/recommendations/{recommendation.id}"),
        link_label="Open the recommendation",
    )


async def jhsc_recommendation_answered(db: AsyncSession, meeting, recommendation, action) -> None:
    """★ Round 9: the people under Settings → Who is told → JHSC, and whoever
    sent the recommendation unless that is switched off, when it is answered.
    Filed against the recommendation itself, so it is listed on it."""
    cfg = await _config(db)
    rule = (cfg.jhsc_answered_notify if cfg else None) or {"people": [], "sender": True}
    ids = [uuid.UUID(str(i)) for i in rule.get("people") or []]
    if rule.get("sender", True) and recommendation.sent_by:
        ids.append(recommendation.sent_by)
    people = await mail.recipients(db, list(dict.fromkeys(ids)))
    if not people:
        return
    values = _recommendation_values(meeting, recommendation)
    values["answered_by"] = recommendation.responded_by_name or "someone"
    links: dict[str, str] = {}
    if action is not None:
        values.update(action_title=action.title, action_detail=action.description or "",
                      action_owner=action.owner_name or "—",
                      action_due=action.due_date.isoformat() if action.due_date else "—",
                      action_priority=action.priority, action_no=action.action_no, response="")
        links[action.action_no] = mail.module_link(f"/actions/{action.id}")
    else:
        values.update(action_title="", action_detail="", action_owner="", action_due="",
                      action_priority="", action_no="", response=recommendation.response or "")
    subject, body = await email_templates.compose(db, "jhsc_recommendation_answered", values)
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        links=links,
        doc_type=task_service.DOC_JHSC,
        doc_id=recommendation.id,
        template_key="jhsc_recommendation_answered",
        link=mail.module_link(f"/jhsc/recommendations/{recommendation.id}"),
        link_label="Open the recommendation",
    )


async def jhsc_awaiting_hse_verification(db: AsyncSession, meeting, recommendation) -> None:
    """★ UAT 19: a recommendation waiting for HSE's verification "sits and
    waits without notification". HSE Manager — whose My Actions now carries
    the verification (crud.jhsc.ask_hse_to_verify) — is emailed with it."""
    from app.services.capa_review import REVIEWER_ROLE
    people = await mail.recipients(db, [u.id for u in await by_roles(db, (REVIEWER_ROLE,))])
    if not people:
        return
    values = _recommendation_values(meeting, recommendation)
    values["answered_by"] = getattr(recommendation, "responded_by_name", None) or ""
    subject, body = await email_templates.compose(db, "jhsc_hse_verification", values)
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_JHSC,
        doc_id=recommendation.id,
        template_key="jhsc_hse_verification",
        link=mail.module_link(f"/jhsc?rec={recommendation.id}"),
        link_label="Open the recommendation",
    )


async def jhsc_minutes_published(db: AsyncSession, meeting, member_ids: list[uuid.UUID]) -> None:
    """HSE: minutes go to management and to every member."""
    people = await mail.recipients(
        db, list(member_ids) + [u.id for u in await by_roles(db, DEFAULT_INCIDENT_ROLES)])
    if not people:
        return
    subject, body = await email_templates.compose(db, "jhsc_minutes", {
        "held_on": meeting.held_on.isoformat(), "meeting_no": meeting.meeting_no,
        "minutes": (meeting.minutes or "")[:2000]})
    await mail.queue(
        db,
        to=[u.email for u in people],
        subject=subject,
        body=body,
        doc_type=task_service.DOC_JHSC,
        doc_id=meeting.id,
        template_key="jhsc_minutes",
        link=mail.module_link(f"/jhsc/meetings/{meeting.id}"),
        link_label="Open the minutes",
    )
