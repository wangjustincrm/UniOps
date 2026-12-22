"""A rule's steps (design §3.2, components.md §8): "Check if …" with a Then and an Otherwise, and actions, one after the
other. A tree, so nothing can loop; the web's twin is `criteria/flow/stepModel.ts`.

    steps: Node | null
    Node = {id, kind: "check", criteria: RuleNode, then: Node | null, otherwise: Node | null}
         | {id, kind: "action", action: "email", config: {users, roles, record, external}, next: Node | null}
         | {id, kind: "action", action: "task", config: {users, roles, record, due_days, urgent}, next: …}

- What an action may be is a registry (`ACTION_KINDS`): another kind is another entry, the shape stays.
- The criteria are the data rules' (data_rules.py), judged on the record as committed by their Python side. Nobody is
  asking when a rule runs, so of the variables only Today means something: "Me" and "My units" are refused.
- An action's external addresses are never stored in the tree: they are personal data, so they stay in the rule's own
  masked text column, a line for each action ("s2: a@x.ca, b@y.ca"), and are put in and taken out here."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from uniops_base.clock import clock
from uniops_base.data_rules import (
    Bindings, Broken, Cond, RuleField, compile_condition, fields_of, tree_ids_named, validate, variable, variables_named,
)
from uniops_base.notifications.events import BEFORE, MANAGERS
from uniops_base.records import RecordType

CHECK, ACTION, EMAIL_ACTION, TASK_ACTION = "check", "action", "email", "task"
MAX_STEPS, MAX_CHECKS_DEEP = 30, 6
VARIABLES = frozenset({"today"})
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
_KEYS = {CHECK: {"id", "kind", "criteria", "then", "otherwise"}, ACTION: {"id", "kind", "action", "config", "next"}}
_BRANCHES = {CHECK: ("then", "otherwise"), ACTION: ("next",)}


class EmailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    users: Annotated[list[uuid.UUID], Field(max_length=50)] = []
    roles: Annotated[list[int], Field(max_length=20)] = []
    record: Annotated[list[str], Field(max_length=20)] = []
    external: Annotated[str, Field(max_length=4000)] | None = None


@dataclass(frozen=True)
class ActionKind:
    key: str
    label: str
    config: type[BaseModel]


class TaskConfig(BaseModel):
    """"Open a task" (docs/design/tasks.md §5): for ONE person, role, or person the record names; the same lists as an
    e-mail's, so whom it names is read the same way. No address: a task is in the application."""
    model_config = ConfigDict(extra="forbid")
    users: Annotated[list[uuid.UUID], Field(max_length=1)] = []
    roles: Annotated[list[int], Field(max_length=1)] = []
    record: Annotated[list[str], Field(max_length=1)] = []
    external: None = None  # the column every action has (with_externals): never an address here
    due_days: Annotated[int, Field(ge=0, le=365)] | None = None
    urgent: bool = False

    @model_validator(mode="after")
    def _one(self) -> TaskConfig:
        if len(self.users) + len(self.roles) + len(self.record) != 1:
            raise ValueError("a task goes to one person, one role, or one person the record names")
        if any(x.endswith(MANAGERS) for x in self.record):
            raise ValueError("a task goes to one person: pick the record's person, not their managers")
        return self


ACTION_KINDS: Mapping[str, ActionKind] = {EMAIL_ACTION: ActionKind(EMAIL_ACTION, "Send e-mail", EmailConfig),
                                          TASK_ACTION: ActionKind(TASK_ACTION, "Open a task", TaskConfig)}


def walk(steps: Any) -> Iterator[dict[str, Any]]:
    """Every step in reading order: a step, what is under Then, then under Otherwise."""
    if steps:
        yield steps
        for b in _BRANCHES[steps["kind"]]:
            yield from walk(steps.get(b))


def actions_of(steps: Any) -> list[dict[str, Any]]:
    return [n for n in walk(steps) if n["kind"] == ACTION]


def mapped(steps: Any, change: Callable[[dict[str, Any]], dict[str, Any]]) -> Any:
    """A copy of the tree with each step changed."""
    if not steps:
        return None
    out = change(dict(steps))
    for b in _BRANCHES[steps["kind"]]:
        out[b] = mapped(steps.get(b), change)
    return out


# ── what may be saved ────────────────────────────────────────────────────────
class Problems(list):
    """In words, each with its step's id, so the screen marks the card."""

    def add(self, node: str | None, problem: str, path: str | None = None) -> None:
        self.append({"node": node, "problem": problem, **({"path": path} if path else {})})


def _config(kind: ActionKind, config: Any, p: Problems, node: str) -> dict[str, Any]:
    try:
        return kind.config.model_validate(config).model_dump(mode="json")
    except ValidationError as e:
        for x in e.errors(include_input=False, include_url=False):
            said = str(x["ctx"]["error"]) if x["type"] == "value_error" and "error" in x.get("ctx", {}) else x["msg"]
            p.add(node, f"{where}: {said}" if (where := ".".join(str(i) for i in x["loc"])) else said)
        return {}


def check_criteria(criteria: Any, fields: Mapping[str, RuleField], p: Problems, node: str) -> None:
    if not criteria or criteria in ({"all": []}, {"any": []}):
        p.add(node, "say what to check: it has no criteria yet")
        return
    for x in validate(criteria, fields):
        p.add(node, x["problem"], x["path"])
    for name in sorted(variables_named(criteria) - VARIABLES):
        if (v := variable(name)) is not None:
            p.add(node, f"“{v.label}” means nothing here: nobody is asking when a rule runs")


def check_steps(steps: Any, fields: Mapping[str, RuleField]) -> tuple[Any, Problems]:
    """(the tree as it is stored, still with its external addresses; every problem that needs no database)."""
    p, seen, count = Problems(), set(), [0]

    def one(n: Any, parent: str | None, checks: int) -> Any:
        if n is None or count[0] > MAX_STEPS:
            return None
        count[0] += 1
        if count[0] > MAX_STEPS:
            p.add(None, f"at most {MAX_STEPS} steps")
            return None
        kind = n.get("kind") if isinstance(n, dict) else None
        if kind not in (CHECK, ACTION):
            p.add(parent, "a step is a check or an action")
            return None
        id = n.get("id")
        if not isinstance(id, str) or not _ID.fullmatch(id):
            p.add(parent, "a step's id is a letter, then letters, digits, - and _ (40 at most)")
            return None
        if id in seen:
            p.add(id, "two steps have this id")
        seen.add(id)
        if extra := set(n) - _KEYS[kind]:
            p.add(id, f"a {kind} has no {', '.join(sorted(map(str, extra)))}")
        out: dict[str, Any] = {"id": id, "kind": kind}
        if kind == CHECK:
            checks += 1
            if checks == MAX_CHECKS_DEEP + 1:
                p.add(id, f"at most {MAX_CHECKS_DEEP} checks one after the other")
            check_criteria(n.get("criteria"), fields, p, id)
            out["criteria"] = n.get("criteria")
        else:
            found = ACTION_KINDS.get(n["action"]) if isinstance(n.get("action"), str) else None
            if found is None:
                p.add(id, f"an action is one of: {', '.join(k.label for k in ACTION_KINDS.values())}")
            else:
                out |= {"action": found.key, "config": _config(found, n.get("config") or {}, p, id)}
        return out | {b: one(n.get(b), id, checks) for b in _BRANCHES[kind]}

    clean = one(steps, None, 0)
    if not p and not actions_of(clean):
        p.add(clean["id"] if clean else None, "nothing is ever done: add an action")
    return clean, p


# ── the external addresses, apart ────────────────────────────────────────────
def externals(text: str | None) -> dict[str, str]:
    """The column's lines: step id → its addresses."""
    return dict(line.split(": ", 1) for line in (text or "").splitlines() if ": " in line)


def external_text(by_step: Mapping[str, str | None]) -> str | None:
    return "\n".join(f"{k}: {v}" for k, v in by_step.items() if v) or None


def without_externals(steps: Any) -> Any:
    def bare(n: dict[str, Any]) -> dict[str, Any]:
        if n["kind"] == ACTION:
            n["config"] = {k: v for k, v in n["config"].items() if k != "external"}
        return n
    return mapped(steps, bare)


def with_externals(steps: Any, text: str | None) -> Any:
    """The tree as it is sent: MaskedRead masks the addresses in it (declare: "steps.**.external")."""
    own = externals(text)

    def full(n: dict[str, Any]) -> dict[str, Any]:
        if n["kind"] == ACTION:
            n["config"] = {**n["config"], "external": own.get(n["id"])}
        return n
    return mapped(steps, full)


# ── which way a record goes ──────────────────────────────────────────────────
@dataclass(frozen=True)
class _Known:
    """A check whose answer the state before the step already gives."""
    yes: bool

    def __bool__(self) -> bool:  # it is an answer, also when that is no
        return True

    def admits(self, _: Any) -> bool:
        return self.yes


def given(node: Any, before: str) -> Any:
    """The criteria with "State before" answered: True, False, or what is left to ask of the record."""
    if "not" in node:
        x = given(node["not"], before)
        return (not x) if isinstance(x, bool) else {"not": x}
    for key, ends in (("all", False), ("any", True)):
        if key in node:
            left = [x for x in (given(c, before) for c in node[key]) if x is not (not ends)]
            if any(x is ends for x in left):
                return ends
            return {key: left} if left else not ends
    if node["field"] != BEFORE:
        return node
    v = node.get("value")
    return before in v if isinstance(v, list) else before == v


@dataclass
class Flow:
    """One rule's steps, its criteria compiled once for all the records of a commit."""
    steps: Any
    conds: dict[Any, Cond | Broken | _Known] = field(default_factory=dict)
    order: dict[str, int] = field(default_factory=dict)  # a step's number, in reading order

    def path(self, record: Any, before: str | None = None) -> list[tuple[dict[str, Any], bool | None]]:
        """The steps this record passes, a check with its answer. A check that can no longer be judged (it names
        something gone) is neither yes nor no: it comes last, with None, and the record goes no further. `before`: the
        state a workflow's step left, where a check asks for it."""
        out: list[tuple[dict[str, Any], bool | None]] = []
        n = self.steps
        while n:
            if n["kind"] == ACTION:
                out.append((n, None))
                n = n.get("next")
                continue
            cond = self.conds.get((n["id"], before)) or self.conds[n["id"]]
            if isinstance(cond, Broken):
                return [*out, (n, None)]
            yes = cond.admits(record)
            out.append((n, yes))
            n = n.get("then" if yes else "otherwise")
        return out


def stuck(path: list[tuple[dict[str, Any], bool | None]]) -> bool:
    return bool(path) and path[-1][0]["kind"] == CHECK and path[-1][1] is None


async def bind(session: Any, rt: RecordType, conditions: Iterable[Any]) -> Bindings:
    """What the criteria need, read once: today, the subtrees they name, the related records they match."""
    from uniops_base.identity.data_rules import _day_start, read_related, read_subtrees
    conditions = list(conditions)
    named: dict[str, set[int]] = {}
    for c in conditions:
        for tree, ids in tree_ids_named(c, fields_of(rt)).items():
            named.setdefault(tree, set()).update(ids)
    b = Bindings(None, today=clock().today(), zone_of_day=_day_start)
    b.subtrees = await read_subtrees(session, rt, named)
    await read_related(session, rt, conditions, b)
    return b


async def flows(session: Any, rt: RecordType, trees: Iterable[Any],
                befores: Iterable[str] = ()) -> tuple[list[Flow], Bindings]:
    """`befores`: the states the event's step may leave."""
    from uniops_base.identity.data_rules import fields_named
    trees, befores = list(trees), tuple(befores)
    checks = [[n for n in walk(t) if n["kind"] == CHECK] for t in trees]
    b = await bind(session, rt, [n["criteria"] for found in checks for n in found])
    out = []
    for tree, found in zip(trees, checks, strict=True):
        flow = Flow(tree, order={n["id"]: i for i, n in enumerate(walk(tree), 1)})
        for n in found:
            asks = [((n["id"], x), given(n["criteria"], x)) for x in befores] \
                if BEFORE in fields_named(n["criteria"]) else []
            for key, criteria in [(n["id"], n["criteria"]), *asks]:
                try:
                    flow.conds[key] = _Known(criteria) if isinstance(criteria, bool) \
                        else compile_condition(criteria, rt.model, fields_of(rt), b)
                except Broken as e:
                    flow.conds[key] = e
        out.append(flow)
    return out, b


__all__ = ["ACTION", "ACTION_KINDS", "CHECK", "EMAIL_ACTION", "MAX_CHECKS_DEEP", "MAX_STEPS", "TASK_ACTION", "ActionKind",
           "EmailConfig", "TaskConfig",
           "Flow", "Problems", "actions_of", "check_criteria", "check_steps", "external_text", "externals", "flows", "given",
           "mapped", "stuck", "walk", "with_externals", "without_externals"]
