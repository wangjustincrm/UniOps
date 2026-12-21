"""A workflow's steps as events people may be told about, without writing each (design §3.1):

    notification_events=(*workflow_events(CONTACT_FLOW, name=lambda c: c.name, link="/contacts/{id}",
                                          happens={"archive": "a contact is archived"}),)

One event for each transition, `<record type>.<transition>`, raised by the workflow when the step is taken (a person's
or the system's), in the same transaction: a refused or rolled-back step tells nobody.

What its mail says: the record's number and name, the state it left and the one it is in, who did it, the day, and the
reason where the step takes one. The reason and the names are typed by people, so they are in the body only, escaped as
every value; the subject has the number and the state. A record type whose state a role may be denied is refused: a
mail does not know field access.

A check may ask for the state before the step ("State before is Lead"), where the step can leave more than one; the
state after is what the event itself says. Only for a workflow's state: a write's event names the fields it changed,
never their old values (events.py: RecordUpdated)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from uniops_base.actors import Actor
from uniops_base.clock import clock
from uniops_base.field_access import access_fields_of
from uniops_base.notifications.events import NotificationEvent, Variable
from uniops_base.records import record_type_of
from uniops_base.workflow import StepTaken, Workflow


def workflow_events(flow: Workflow, *, name: Callable[[Any], Any] | None = None, link: str | None = None,
                    happens: Mapping[str, str] | None = None) -> tuple[NotificationEvent, ...]:
    """`name`: how the record's name is read (a field no role may be denied). `happens`: a transition's own words
    ("a contact is archived"); else "a contact becomes Archived"."""
    rt = record_type_of(flow.model)
    if rt is None:
        raise ValueError(f"workflow {flow.name}: {flow.model.__name__} is not a record type")
    if "fields" in rt.capabilities and flow.field in access_fields_of(rt):
        raise ValueError(f"workflow {flow.name}: a role may be denied {flow.field}, so no mail may tell it")
    happens = dict(happens or {})
    if stray := set(happens) - {t.id for t in flow.transitions}:
        raise ValueError(f"workflow {flow.name}: words for steps it does not have: {sorted(stray)}")
    into = [t.to for t in flow.transitions]
    one = rt.label.lower()
    a = "an" if one[:1] in "aeiou" else "a"
    out = []
    for t in flow.transitions:
        words = f"{a} {one} becomes {flow.label_of(t.to)}" + (f" ({t.label})" if into.count(t.to) > 1 else "")
        plain_key = rt.id_type != "str"  # a key somebody typed stays out of the subject
        out.append(NotificationEvent(
            key=f"{rt.key}.{t.id}", label=f"{rt.label}: {t.label}", happens=happens.get(t.id, words), model=flow.model,
            step=(flow.name, t.id), link=link,
            before=tuple((f, flow.label_of(f)) for f in t.from_) if len(t.from_) > 1 else (),
            values=None if name is None else lambda r: {"name": name(r)},
            variables=(Variable("number", f"{rt.label} number", plain_key),
                       *((Variable("name", "Name"),) if name is not None else ()),
                       Variable("from", "State before", True), Variable("to", "State now", True),
                       Variable("who", "Who did it"), Variable("date", "Day", True),
                       *((Variable("reason", "Reason"),) if t.reason != "none" else ())),
            subject=f"{rt.label} {{number}} is now {{to}}" if plain_key else f"{rt.label} is now {{to}}",
            body=f"{rt.label} {{number}}{', {name},' if name is not None else ''} went from {{from}} to {{to}}.\n\n"
                 f"{{who}} did this on {{date}}." + ("\n\nReason: {reason}" if t.reason != "none" else "")))
    return tuple(out)


@dataclass(frozen=True)
class StepValues:
    """A step's variables, read only when a mail is written, and the state it left (a check may ask: events.BEFORE)."""
    read: Callable[[Any], dict[str, Any]]
    before: str

    def __call__(self, record: Any) -> dict[str, Any]:
        return self.read(record)


def _who(actor: Actor) -> str:
    """Both people of a Login-as, in the audit log's words: the mail never says a person did what another did as them."""
    if actor.is_system:
        return "The system"
    return f"{actor.impersonator_name} acting as {actor.name}" if actor.impersonator_name else actor.name


def step_values(ev: NotificationEvent, e: StepTaken) -> StepValues:
    # the states, the day and who: as the step was taken
    said = {"number": getattr(e.record, ev.record_type.key_field), "from": e.workflow.label_of(e.old),
            "to": e.workflow.label_of(e.new), "who": _who(e.actor), "date": clock().today(), "reason": e.reason}
    names = {v.name for v in ev.variables}
    return StepValues(lambda record: {**{k: v for k, v in said.items() if k in names},
                                      **(ev.values(record) if ev.values else {})}, e.old)


__all__ = ["StepValues", "step_values", "workflow_events"]
