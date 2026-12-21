"""Workflow on records (docs/design/components.md §4, workflow.md §2–3): one declaration per status field, next to the
model, over the state machine (state.py):

    CONTACT_FLOW = Workflow(Contact, name="contact", field="status", states=[
        State("lead", "Lead", tone="info", help="Not yet a customer."),
        State("active", "Active", tone="success"),
        State("archived", "Archived", tone="neutral", final=True),
    ], transitions=[
        Transition("activate", "lead", "active", key="contacts.manage", label="Activate"),
        Transition("archive", ["lead", "active"], "archived", key="contacts.manage", label="Archive", reason="required"),
    ])

The first state is where a record starts. Each transition a person may take is a record action (bulk_actions.Action),
built here, so the table and the buttons cannot drift (Q1); the resource says `Resource(workflow=CONTACT_FLOW)` and its
/actions route, /meta, /allowed and /transitions come from it. A `system=True` transition is never a button: the
scheduler or an integration calls `Workflow.move`.

Checked when declared: every state is declared once; each from/to is a state; a final state has no way out; each label
is unique per from-state; a non-final state with no way out is refused. A state with no way in (other than the first)
is a warning in the log and a flag in /meta. Each key is a declared permission: checked when the app is built
(`check_keys`).

When a person runs a transition, in order, under the record's lock (run_action):
- the record must still be in a from-state, else someone else moved it: 409, "Someone else changed this record: it is
  now Confirmed." (one record asked by id; among many, that record fails with the same words); then the version read
  (the base's Versioned) as for every action;
  Among many, one that stands elsewhere and did not change since is only a mixed selection: skipped, "Not while it is
  Active."
- the module's guard (`guard(uow, record) -> None | str`): skipped with its words;
- the transition's criteria, on the server: the role's Edit cell (P1.2; Q2's default) and, inside it, the transition's
  own when it has any (`condition=True`, below). A record outside them is
  refused with words naming the transition (403) and a security log row (`transition_refused`); the dry run only says
  so. The data filter's own check at flush stays behind it.
- then the move: the state machine's transition (its StatusChanged event and audit row), the audit reason
  "<label>: <reason>".

The status may be a rule field too (`RuleField(kind="enum", choices=…, role="state")` on the model): which records a role
sees or edits, by their state. It is never an access field (refused when declared). Its choices are the workflow's states, checked here. A step that takes the record out of the
person's own View rows still runs; the dry run says so first (`leaves_sight`).

`condition=True` gives a transition criteria of its own on Data access (components.md §4): one more data-rule action,
`move:<workflow>.<transition>`, that a role or a unit narrows with the same conditions. Always inside the Edit cell;
no rule for it: the Edit cell alone. It needs a record type with data rules, and a person's transition.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Literal

from uniops_base import security
from uniops_base.actors import Actor
from uniops_base.authorization import may
from uniops_base.bulk_actions import Action, ActionContext, ActionRegistry
from uniops_base.correlation import current as current_correlation
from uniops_base.data_filter import parent_admits, plural_of, row_with, spec_for
from uniops_base.data_rules import MOVE, Move, declare_moves, fields_of
from uniops_base.entities import Versioned
from uniops_base.errors import BusinessError
from uniops_base.events import DomainEvent
from uniops_base.field_access import access_fields_of
from uniops_base.records import record_type_of
from uniops_base.request_log import current_route
from uniops_base.state import StateMachine

log = logging.getLogger(__name__)

Guard = Callable[[Any, Any], Awaitable["str | None"]]  # (uow, record) → None, or why not in words; reads only
NO_WAY_IN = "No transition leads here"


@dataclass(frozen=True)
class State:
    key: str
    label: str
    tone: Literal["neutral", "info", "success", "warning", "danger"] = "neutral"
    help: str = ""
    final: bool = False


@dataclass(frozen=True)
class Transition:
    id: str
    from_: tuple[str, ...]
    to: str
    key: str = ""
    label: str = ""
    verb: str = ""                       # for the sentence ("archive"); default: the label in lower case
    reason: Literal["none", "optional", "required"] = "none"
    confirm: str | None = None           # what the confirm step says
    sends: str | None = None             # what leaves the building
    then: tuple[str, ...] = ()           # what follows, for the sentence ("the host is told")
    guard: Guard | None = None
    condition: bool = False              # its own criteria on Data access, inside the Edit cell
    system: bool = False                 # the scheduler or an integration only, never a button

    def __init__(self, id: str, from_: str | Iterable[str], to: str, **kw: Any) -> None:  # noqa: A002
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "from_", (from_,) if isinstance(from_, str) else tuple(from_))
        object.__setattr__(self, "to", to)
        for f in ("key", "label", "verb", "reason", "confirm", "sends", "then", "guard", "condition", "system"):
            object.__setattr__(self, f, kw.pop(f, type(self).__dataclass_fields__[f].default))
        if kw:
            raise TypeError(f"transition {id}: unknown {sorted(kw)}")
        object.__setattr__(self, "then", tuple(self.then))
        if not self.label:
            object.__setattr__(self, "label", id.replace("_", " ").capitalize())
        if not self.verb:
            object.__setattr__(self, "verb", self.label.lower())


class TransitionConflict(BusinessError):
    """The record left the transition's from-states meanwhile (someone else moved it). Refuses the request when one
    record was asked for; among many, that record fails with these words."""
    status_code = 409
    refuses_request = True


class TransitionRefused(BusinessError):
    """The record is outside the transition's criteria: a request the page never offers (a hand-built one)."""
    status_code = 403
    refuses_request = True


_WORKFLOWS: list[Workflow] = []


@dataclass(frozen=True, kw_only=True)
class StepTaken(DomainEvent):
    """A transition was taken, a person's or the system's: which one (StatusChanged has the states only, and two
    transitions may join the same two)."""
    workflow: Workflow
    transition: Transition
    record: Any
    old: str
    new: str
    reason: str | None = None


@dataclass
class Workflow:
    model: type
    name: str
    states: Sequence[State]
    transitions: Sequence[Transition]
    field: str = "status"
    holds: Mapping[str, Iterable[str]] | None = None
    warnings: list[str] = dc_field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.states, self.transitions = tuple(self.states), tuple(self.transitions)
        self._check()
        table: dict[str, set[str]] = {s.key: set() for s in self.states}
        for t in self.transitions:
            for f in t.from_:
                table[f].add(t.to)
        self.machine = StateMachine(table, self.name, field=self.field, initial=[self.states[0].key], holds=self.holds)
        self.machine.bind(self.model)
        rt = record_type_of(self.model)
        if rt is not None:
            declare_moves(rt, (Move(self.action_of(t), t.label, t.verb, t.key) for t in self.transitions if t.condition))
        self._registries: dict[Any, ActionRegistry] = {}
        for w in self.warnings:
            log.warning("workflow %s: %s", self.name, w)
        _WORKFLOWS.append(self)

    # ── the declaration's checks ─────────────────────────────────────────────
    def _check(self) -> None:
        fail = lambda why: ValueError(f"workflow {self.name}: {why}")  # noqa: E731
        if not self.states:
            raise fail("no states")
        keys = [s.key for s in self.states]
        if len(set(keys)) != len(keys):
            raise fail(f"a state is declared twice: {sorted(k for k in set(keys) if keys.count(k) > 1)}")
        ids = [t.id for t in self.transitions]
        if len(set(ids)) != len(ids):
            raise fail(f"a transition id is used twice: {sorted(i for i in set(ids) if ids.count(i) > 1)}")
        known = set(keys)
        final = {s.key for s in self.states if s.final}
        for t in self.transitions:
            unknown = sorted({*t.from_, t.to} - known)
            if unknown:
                raise fail(f"transition {t.id} names states that are not declared: {unknown}")
            if not t.from_:
                raise fail(f"transition {t.id} starts from no state")
            if set(t.from_) & final:
                raise fail(f"transition {t.id} leaves a final state: {sorted(set(t.from_) & final)}")
            if not t.system and not t.key:
                raise fail(f"transition {t.id} has no key: a person's transition needs one")
            if t.reason not in ("none", "optional", "required"):
                raise fail(f"transition {t.id}: reason is none, optional or required, not {t.reason!r}")
            if t.condition and t.system:
                raise fail(f"transition {t.id}: the system's transitions have no criteria (condition=True)")
            if t.condition and record_type_of(self.model) is None:
                raise fail(f"transition {t.id}: criteria need a record type with data rules")
        for s in keys:
            labels = [t.label for t in self.transitions if s in t.from_]
            if len(set(labels)) != len(labels):
                raise fail(f"two transitions from {s} have the same label: {sorted(x for x in set(labels) if labels.count(x) > 1)}")
        stuck = [s.key for s in self.states if not s.final and not any(s.key in t.from_ for t in self.transitions)]
        if stuck:
            raise fail(f"no way out, and not final: {stuck} (mark it final or add a transition out of it)")
        rt = record_type_of(self.model)
        rf = fields_of(rt).get(self.field) if rt is not None else None
        if rf is not None and (rf.kind, rf.role, dict(rf.choices)) != ("enum", "state", self.labels):
            raise fail(f"the rule field {self.field!r} must be an enum of the states with their labels, role=\"state\"")
        if rt is not None and "fields" in rt.capabilities and self.field in access_fields_of(rt):
            raise fail(f"{self.field} is an access field: a role it is hidden from would read it in the steps and their "
                       "refusals")
        entered = {t.to for t in self.transitions}
        self.warnings = [f"{NO_WAY_IN}: {s.key}" for s in self.states[1:] if s.key not in entered]

    def check_keys(self, declared: Iterable[str]) -> None:
        """At app build: every transition's key is a declared permission (a typo would refuse everyone)."""
        missing = sorted({t.key for t in self.transitions if t.key} - set(declared))
        if missing:
            raise ValueError(f"workflow {self.name}: keys not declared by any module: {missing}")

    # ── words ───────────────────────────────────────────────────────────────
    def state(self, key: Any) -> State | None:
        return next((s for s in self.states if s.key == key), None)

    @property
    def labels(self) -> dict[str, str]:
        """Each state's label, in order: a list's `enums` for the status field."""
        return {s.key: s.label for s in self.states}

    def label_of(self, key: Any) -> str:
        s = self.state(key)
        return s.label if s is not None else str(key)

    def action_of(self, t: Transition) -> str:
        """The data-rule action whose rows the transition may take: its own, or Edit."""
        return f"{MOVE}{self.name}.{t.id}" if t.condition else "write"

    def transition(self, id: str) -> Transition:  # noqa: A002
        for t in self.transitions:
            if t.id == id:
                return t
        raise KeyError(id)

    def _nouns(self) -> tuple[str, str]:
        rt = record_type_of(self.model)
        if rt is None:
            one = self.model.__name__.lower()
            return one, f"{one}s"
        return rt.label.lower(), plural_of(rt)

    def flags(self) -> dict[str, list[str]]:
        entered = {t.to for t in self.transitions}
        return {s.key: [NO_WAY_IN] for s in self.states[1:] if s.key not in entered}

    def meta(self) -> dict[str, Any]:
        """For /meta: the states, the transitions and each one's sentence parts (RuleSentence adds who)."""
        one, many = self._nouns()
        flags = self.flags()
        return {
            "name": self.name, "field": self.field,
            "states": [{"key": s.key, "label": s.label, "tone": s.tone, "help": s.help, "final": s.final,
                        "flags": flags.get(s.key, [])} for s in self.states],
            "transitions": [{"id": t.id, "label": t.label, "from": list(t.from_), "to": t.to, "key": t.key or None,
                             "reason": t.reason, "confirm": t.confirm, "sends": t.sends, "system": t.system,
                             "condition": t.condition,
                             "parts": {"verb": t.verb, "one": one, "many": many,
                                       "from": [self.label_of(f) for f in t.from_], "criteria": None,
                                       "reason": t.reason, "then": list(t.then), "system": t.system}}
                            for t in self.transitions],
        }

    # ── who may, which record ───────────────────────────────────────────────
    async def _outside(self, uow: Any, record: Any, t: Transition) -> str | None:
        """Why the record is outside the transition's criteria, in words (None: inside): the person's Edit cell, then
        the transition's own within it. A child: the Edit cell of its parent, as the save would judge it."""
        rt = record_type_of(self.model)
        if rt is None:
            return None
        one, many = self._nouns()
        if rt.parent is not None:
            if await parent_admits(uow.session, record):
                return None
            parent = rt.model.__record_registry__.get(rt.parent)
            return f"You may not {t.verb} this {one}: its {parent.label.lower()} is outside the {plural_of(parent)} " \
                   "you may change."
        for action, words in (("write", "may change"), (self.action_of(t), f"may {t.verb}")):
            spec = spec_for(uow.session, self.model, action)
            if spec is not None and not spec.admits(record):
                return f"You may not {t.verb} this {one}: it is outside the {many} you {words}."
        return None

    def _leaves_sight(self, uow: Any, record: Any, t: Transition) -> bool:
        """Whether the step takes the record out of what this person may see (their View rows name the state, say)."""
        spec = spec_for(uow.session, self.model, "read")
        return spec is not None and not spec.admits(row_with(record, **{self.field: t.to}))

    async def why_not(self, uow: Any, record: Any, t: Transition, *, holds_key: bool) -> str | None:
        """Why this person may not take `t` on `record` now, in words; None: they may. A question: nothing is logged."""
        if t.system:
            return "Only the system does this."
        state = getattr(record, self.field)
        if state not in t.from_:
            return f"Not while it is {self.label_of(state)}."
        if not holds_key:
            one, _ = self._nouns()
            return f"Your role does not let you {t.verb} a {one}."
        if t.guard is not None and (why := await t.guard(uow, record)):
            return why
        return await self._outside(uow, record, t)

    async def open_for(self, uow: Any, records: Iterable[Any]) -> dict[Any, list[dict[str, Any]]]:
        """Per record: the transitions out of its state a person could take, each {id, label, allowed, why_not}. The
        keys are asked once; the rows are the ones the caller read (one query for a page)."""
        held = {t.key: await may(uow, t.key) for t in self.transitions if t.key and not t.system}
        out: dict[Any, list[dict[str, Any]]] = {}
        for r in records:
            state = getattr(r, self.field)
            items = []
            for t in self.transitions:
                if t.system or state not in t.from_:
                    continue
                why = await self.why_not(uow, r, t, holds_key=held[t.key])
                items.append({"id": t.id, "label": t.label, "to": t.to, "reason": t.reason, "allowed": why is None,
                              "why_not": why})
            out[r.id] = items
        return out

    # ── the transitions as record actions ───────────────────────────────────
    def actions(self) -> list[Action]:
        versioned = issubclass(self.model, Versioned)
        return [Action(t.id, permission=t.key, run=self._run(t), check=self._check_run(t), label=t.label,
                       reason=t.reason, confirm=t.confirm, sends=t.sends, versioned=versioned, context=True,
                       check_context=True) for t in self.transitions if not t.system]

    def registry(self, repo_cls: type, extra: Sequence[Action] = ()) -> ActionRegistry:
        """The record actions of `repo_cls`'s list: the transitions, and the module's own (`extra`)."""
        cached = self._registries.get((repo_cls, tuple(a.id for a in extra)))
        if cached is not None:
            return cached
        moves = self.actions()
        clash = sorted({a.id for a in moves} & {a.id for a in extra})
        if clash:
            raise ValueError(f"workflow {self.name}: an action and a transition share an id: {clash}")
        reg = ActionRegistry(repo_cls, [*moves, *extra])
        self._registries[(repo_cls, tuple(a.id for a in extra))] = reg
        return reg

    def _check_run(self, t: Transition) -> Callable[..., Awaitable[str | None]]:
        async def check(uow: Any, record: Any, ctx: ActionContext) -> str | None:
            state = getattr(record, self.field)
            if state not in t.from_:
                # Chosen among others and not changed since: a mixed selection, nobody moved it.
                if ctx.by_query or (ctx.many and ctx.seen is not None and ctx.seen == getattr(record, "version", None)):
                    return f"Not while it is {self.label_of(state)}."
                raise TransitionConflict("workflow.moved",
                                         f"Someone else changed this record: it is now {self.label_of(state)}.",
                                         {"transition": t.id, "state": state})
            if t.guard is not None and (why := await t.guard(uow, record)):
                return why
            if words := await self._outside(uow, record, t):
                if ctx.dry_run or ctx.by_query:  # "all matching": nobody asked for this one by name
                    return words
                await _refused(uow, self, t, record)
                raise TransitionRefused("workflow.outside_criteria", words,
                                        {"transition": t.id, "id": getattr(record, "id", None)})
            ctx.leaves_sight = self._leaves_sight(uow, record, t)
            return None
        return check

    def _run(self, t: Transition) -> Callable[..., Awaitable[None]]:
        async def run(uow: Any, record: Any, data: Any, ctx: ActionContext) -> None:  # noqa: ARG001
            uow.set_reason(f"{t.label}: {ctx.reason}" if ctx.reason else t.label)
            self._take(uow, record, t, ctx.reason)
        return run

    def _take(self, uow: Any, record: Any, t: Transition, reason: str | None) -> None:
        old = getattr(record, self.field)
        self.machine.transition(record, t.to, actor=uow.actor, events=uow.events, reason=reason)
        uow.events.raise_(StepTaken(actor=uow.actor, workflow=self, transition=t, record=record, old=old, new=t.to,
                                    reason=reason))

    async def move(self, uow: Any, record: Any, transition_id: str, *, reason: str | None = None) -> None:
        """A system transition (the scheduler, an integration): no key, no criteria; still only from its states.
        It takes no lock itself: the caller loads `record` FOR UPDATE (`session.get(..., with_for_update=True)`), or a
        person's transition running at the same time could be overwritten."""
        t = self.transition(transition_id)
        state = getattr(record, self.field)
        if state not in t.from_:
            raise TransitionConflict("workflow.moved", f"It is now {self.label_of(state)}: {t.label} does not apply.",
                                     {"transition": t.id, "state": state})
        uow.set_reason(f"{t.label}: {reason}" if reason else t.label)
        self._take(uow, record, t, reason)


async def _refused(uow: Any, wf: Workflow, t: Transition, record: Any) -> None:
    """A security log row: who tried which transition on which record outside its criteria."""
    a: Actor = uow.actor
    rt = record_type_of(wf.model)
    ip = getattr(getattr(a, "network", None), "ip", None)
    await security.record(security.SecurityEvent(
        action="transition_refused", user_id=str(a.user_id) if a.user_id else None, user_name=a.name, role=a.role,
        permission=t.key, route=current_route(), correlation_id=current_correlation(),
        client_ip=str(ip) if ip is not None else None,
        detail={"workflow": wf.name, "transition": t.id, "label": t.label,
                "record_type": rt.key if rt is not None else wf.model.__name__, "id": getattr(record, "id", None),
                **security.login_as(a)}))


def workflows() -> list[Workflow]:
    return list(_WORKFLOWS)


__all__ = ["NO_WAY_IN", "State", "StepTaken", "Transition", "TransitionConflict", "TransitionRefused", "Workflow", "workflows"]
