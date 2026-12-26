"""What a module may tell people about (docs/design/notification-rules.md §3.1, §3.4): the events it declares
(`ModuleDef.notification_events`) and the text of each, written in the code.

    CONTACT_DEACTIVATED = NotificationEvent(
        key="contacts.contact.deactivated", label="Contact deactivated", happens="a contact is deactivated",
        model=Contact, on="updated", fields=("active",), when=lambda c: not c.active,
        variables=(Variable("number", "Contact number", safe_for_subject=True), Variable("name", "Name")),
        values=lambda c: {"number": c.id, "name": c.name},
        subject="Contact {number} was deactivated", body="{name} was deactivated.", link="/contacts/{id}")

- `on` "created" / "updated" (with `fields`: one of them changed; `when`: the record as it is now): the base raises it
  from the record's own write. Without `on`, the module raises it: `notify(uow, EVENT, record, name=…)`.
- The text is a template of `{name}` placeholders of the declared variables. A subject may only use variables marked
  `safe_for_subject` (a code, a date, a record's number: never something a person typed); it is refused here, when the
  module loads. Every value loses its line breaks, control characters and text-direction marks; in the HTML part each
  is escaped, and the text part always goes beside it.
- Who may read the record decides who is told (engine.py): a person the record's own read would refuse is not told.
  A variable that shows a field of the record says which (`Variable(..., field="amount")`): a reader the field is
  hidden from reads "—" in its place, and a sensitive field (`sensitive.declare`) is always masked, as everywhere. A
  variable that names no field is shown to everyone the rule tells: give it only what no role may be denied (a number,
  a name, a state).
- `link` is the record's page in the application, `{id}` the record's key: built from the application's own address,
  never from a value.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from uniops_base.clock import clock
from uniops_base.data_rules import RuleField, fields_of
from uniops_base.events import DomainEvent
from uniops_base.records import RecordType, record_type_of
from uniops_base.sentences import format_day, one_line

ACTION, NOTIFY = "action", "notify"  # someone must act; for information
CREATED, UPDATED = "created", "updated"
MANAGERS = ":managers"  # a person field's managers: "owner_id:managers"
BEFORE = "step.from"  # the state a workflow's step left, as a check names it (never a column)
MAX_SUBJECT = 200
_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_PLACE = re.compile(r"\{(\w+)\}")


@dataclass(frozen=True)
class Variable:
    name: str
    label: str
    safe_for_subject: bool = False
    field: str | None = None  # the record's column it shows: hidden from a reader whose level hides it, masked if sensitive


@dataclass(frozen=True)
class NotificationEvent:
    key: str
    label: str
    happens: str  # the sentence's words: "a contact is deactivated"
    model: type
    variables: tuple[Variable, ...]
    subject: str
    body: str  # paragraphs, an empty line between them
    kind: str = NOTIFY
    on: str | None = None
    fields: tuple[str, ...] = ()
    when: Callable[[Any], bool] | None = None
    values: Callable[[Any], Mapping[str, Any]] | None = None
    link: str | None = None
    step: tuple[str, str] | None = None  # a workflow's transition (flow_events.py): the workflow raises it
    before: tuple[tuple[str, str], ...] = ()  # the states that step may leave (key, label), where there is a choice

    def __post_init__(self) -> None:
        def refuse(why: str) -> None:
            raise ValueError(f"notification event {self.key!r}: {why}")
        if not _KEY.fullmatch(self.key) or len(self.key) > 100:
            refuse("its key is '<module>.<name>', at most 100 characters")
        if self.kind not in (ACTION, NOTIFY):
            refuse(f"kind is {ACTION!r} or {NOTIFY!r}")
        if record_type_of(self.model) is None:
            refuse(f"{self.model.__name__} is not a record type")
        names = [v.name for v in self.variables]
        if len(set(names)) != len(names):
            refuse("a variable is declared twice")
        if unknown := places(self.body) - set(names):
            refuse(f"its body names {sorted(unknown)}, which it does not declare")
        if unsafe := places(self.subject) - {v.name for v in self.variables if v.safe_for_subject}:
            refuse(f"its subject names {sorted(unsafe)}, not marked safe_for_subject")
        if stray := {v.field for v in self.variables if v.field is not None} - set(self.model.__mapper__.columns.keys()):
            refuse(f"variables name fields that are not columns: {sorted(stray)}")
        if self.link is not None and (not self.link.startswith("/") or self.link.startswith("//")
                                      or places(self.link) - {"id"}):
            refuse("its link is a path of the application, with {id} at most")
        if self.on is None:
            if self.fields or self.when or (self.values and self.step is None):
                refuse("fields, when and values belong to an event the base raises (on=)")
            return
        if self.step is not None:
            refuse("a workflow's step is raised by the workflow, not on a write (on=)")
        if self.on not in (CREATED, UPDATED):
            refuse(f"on is {CREATED!r} or {UPDATED!r}")
        if self.values is None:
            refuse("the base raises it, so it says how its variables are read (values=)")
        if self.fields and self.on != UPDATED:
            refuse("fields belong to an update")
        if stray := set(self.fields) - set(self.model.__mapper__.columns.keys()):
            refuse(f"{sorted(stray)} are not columns")

    @property
    def record_type(self) -> RecordType:
        return record_type_of(self.model)

    def rule_fields(self) -> dict[str, RuleField]:
        """What a rule's checks may name: the record's rule fields, and the state before the step."""
        out = dict(fields_of(self.record_type))
        if self.before:
            out[BEFORE] = RuleField("State before", kind="enum", choices=self.before, role="state",
                                    help="The state the record was in just before this step.")
        return out

    def people(self) -> dict[str, str]:
        """The people a rule may take from the record: each `person` rule field, and that person's managers."""
        out: dict[str, str] = {}
        for name, rf in fields_of(self.record_type).items():
            if rf.kind == "person" and rf.through is None:
                out[name] = rf.label
                out[name + MANAGERS] = f"{rf.label}'s managers"
        return out

    def check_values(self, values: Mapping[str, Any]) -> dict[str, Any]:
        want, got = {v.name for v in self.variables}, set(values)
        if want != got:
            raise ValueError(f"notification event {self.key!r}: values for {sorted(want)}, not {sorted(got)}")
        return dict(values)

    def samples(self) -> dict[str, Any]:
        """A test's values: each variable's own label."""
        return {v.name: f"[{v.label}]" for v in self.variables}


@dataclass(frozen=True, kw_only=True)
class NotificationRaised(DomainEvent):
    """An event a module raised itself (`notify`); dispatched before COMMIT, like every event."""
    event: NotificationEvent
    record: Any
    values: Mapping[str, Any]


def notify(uow: Any, event: NotificationEvent, record: Any, **values: Any) -> None:
    """Raise `event` about `record` in this unit of work: its rules are applied before the commit and nothing is sent
    unless the commit holds."""
    if event.on is not None or event.step is not None:
        raise ValueError(f"notification event {event.key!r} is raised by the base, on {event.on or event.step}")
    if not isinstance(record, event.model):
        raise TypeError(f"notification event {event.key!r} is about a {event.model.__name__}")
    uow.events.raise_(NotificationRaised(actor=uow.actor, event=event, record=record,
                                         values=event.check_values(values)))


# ── text ─────────────────────────────────────────────────────────────────────
def places(template: str) -> set[str]:
    return set(_PLACE.findall(template))


def plain(value: Any) -> str:
    """A value in one line of printable text."""
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        t = clock().to_business(value)
        return f"{format_day(t.date().isoformat())} {t:%H:%M} ({t:%Z})"
    if isinstance(value, date):
        return format_day(value.isoformat())
    return one_line(value)


def shown(event: NotificationEvent, values: Mapping[str, Any], plan: Mapping[str, str]) -> dict[str, Any]:
    """The values as one reader may read them (`plan`: their field levels for the record's type): a field hidden
    from them is "—", a sensitive one masked (for everyone)."""
    from uniops_base.sensitive import mask, sensitive_of
    kinds, out = sensitive_of(event.model), dict(values)
    for v in event.variables:
        if v.field is None or v.name not in out:
            continue
        if plan.get(v.field, "editable") == "hidden":
            out[v.name] = None
        elif v.field in kinds:
            out[v.name] = mask(kinds[v.field], out[v.name])
    return out


def variant(event: NotificationEvent, plan: Mapping[str, str]) -> tuple[str, ...]:
    """Which of the event's fields this reader is not shown: readers with the same one read the same mail."""
    return tuple(sorted(v.field for v in event.variables if v.field is not None and plan.get(v.field) == "hidden"))


def fill(template: str, values: Mapping[str, Any]) -> str:
    """The template with its values, in one pass: a value that looks like a placeholder stays as it is."""
    return _PLACE.sub(lambda m: plain(values[m.group(1)]), template)


def subject_line(prefix: str, event: NotificationEvent, values: Mapping[str, Any]) -> str:
    return plain(f"{prefix}{fill(event.subject, values)}")[:MAX_SUBJECT]


def bodies(paragraphs: Iterable[str], url: str | None, open_label: str, footer: str) -> tuple[str, str]:
    """(text, HTML) of a mail. `paragraphs` and `footer` are text already filled in; everything is escaped here."""
    paragraphs, footer = list(paragraphs), one_line(footer)  # it names the rule, as somebody typed it
    text = "\n\n".join([*paragraphs, *([f"{open_label}: {url}"] if url else []), footer])
    e = html.escape  # quote=True by default: safe in the attribute too
    parts = [f"<p>{e(p)}</p>" for p in paragraphs]
    if url:
        parts.append(f'<p><a href="{e(url)}">{e(open_label)}</a></p>')
    parts.append(f'<p style="color:#525252;font-size:12px">{e(footer)}</p>')
    return text, f"<!doctype html><html><body>{''.join(parts)}</body></html>"


def message(event: NotificationEvent, values: Mapping[str, Any]) -> list[str]:
    return [fill(p.strip(), values) for p in re.split(r"\n\s*\n", event.body) if p.strip()]


def more_subject(prefix: str, event: NotificationEvent, more: int) -> str:
    return plain(f"{prefix}{event.label}: {more} more")[:MAX_SUBJECT]


def more_line(event: NotificationEvent, more: int) -> str:
    """For the records past a commit's own mails. Several owners read the same mail: it never says they are all theirs."""
    return (f"The same happened to {more} more record{'s' if more > 1 else ''} in this change ({event.happens}). "
            + ("Some of them may be yours." if more > 1 else "It may be yours."))


def list_url(public_url: str, event: NotificationEvent) -> str | None:
    """The list the records are in, where their page is `<list>/{id}`."""
    if not public_url or event.link is None or not event.link.endswith("/{id}") or event.link == "/{id}":
        return None
    return public_url.rstrip("/") + event.link.removesuffix("/{id}")


def record_url(public_url: str, event: NotificationEvent, record_id: Any) -> str | None:
    if not public_url or event.link is None:
        return None
    return public_url.rstrip("/") + event.link.replace("{id}", quote(str(record_id), safe=""))


__all__ = ["ACTION", "BEFORE", "CREATED", "MANAGERS", "NOTIFY", "UPDATED", "NotificationEvent", "NotificationRaised", "Variable",
           "bodies", "fill", "list_url", "message", "more_line", "more_subject", "notify", "places", "plain",
           "record_url", "shown", "subject_line", "variant"]
