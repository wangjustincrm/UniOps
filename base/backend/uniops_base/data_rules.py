"""Data rules (P1.2, docs/design/p1-2-data-rules.md): which rows of a record type a person sees, as conditions stored
per role and per organization unit. This module is the generic half — what an entity exposes and what a condition
means; identity (identity/data_rules.py) stores the rules, reads a person's per request and installs the policy.

An entity opts in by declaring its rule fields in the class line (the `DataRules` capability):

    class Contact(Record, DataRules, Audited, …, record_type="contacts.contact", …,
                  rule_fields={"owner_id": RuleField("Owner", kind="person"),
                               "org_unit_id": RuleField("Organization unit", kind="tree", tree=ORG_UNIT_TREE)}):

A type that opts in is deny by default: a person sees its rows only through a rule (§3). A type that has not stays
unrestricted. The start refuses a field that is not a column, a kind that does not fit the column, a column with no
index, a personal field (`__audit_redacted__`, Q9) and rule fields on a child type (a child follows its parent).

A condition is JSON (§2):

    {"all": [node, …]}  {"any": [node, …]}  {"not": node}  {"field": "<rule field>", "op": "<op>", "value": <operand>}

An operand is a literal, a list, or a variable `{"var": "me.user_id"}` (dates: `{"var": "today", "days": -90}`).
`validate` names every problem of a condition; `compile_block` turns one into a `Cond` with an SQL side and a Python
side that agree — the data filter's Specification — given a person's `Bindings` (their id, their units, the source's
unit, today, and the subtrees `under` needs, read once per request). A node that cannot be evaluated (a field no longer
exposed) is false: a broken rule denies, it is never ignored (§6).

Slice 1 (P1.2): the read action, the operators eq / in / contains / starts_with / under / is_empty and comparisons,
AND / OR / NOT, the variables below. Slice 2: write / delete / export (each at most read, §3.3) and the row's state:
a rule field is a `scope` field (whose the row is) or a `state` field (where it is in its life, §5.1) — the after-change
check reads a state field as it was before the change. Slice 3: a field of a related record, one hop (`Through`, §4:
compiled to `fk IN (the related keys whose field matches)`, the related keys read once per request like `under`'s
subtrees — the related row's own visibility does not apply). Windows, zones and export caps are columns of the stored
block (identity). Slice 4: the manager variables (`me.managed_units`, `me.managed_people`: §5.4, a per-unit Manager
grant in identity) and a unit's typed attributes (`me.unit_attr.<name>`, N1: declared here by the application,
`unit_attribute`; a unit without the value takes it from the nearest unit above that has one).
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any

from sqlalchemy import (Boolean, Date, DateTime, Float, Integer, Numeric, String, Text, Uuid, and_, false, not_, or_,
                        select, true)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from uniops_base.clock import clock
from uniops_base.records import Capability, RecordType, record_type_of

log = logging.getLogger(__name__)

ORG_UNIT_TREE = "identity.org_unit"  # the base's own tree of organization units (identity)
KINDS = ("text", "enum", "number", "date", "datetime", "bool", "tree", "person")
OPS: Mapping[str, frozenset[str]] = MappingProxyType({
    "text": frozenset({"eq", "in", "contains", "starts_with", "is_empty"}),
    "enum": frozenset({"eq", "in", "is_empty"}),
    "number": frozenset({"eq", "in", "gt", "gte", "lt", "lte", "between", "is_empty"}),
    "date": frozenset({"eq", "gt", "gte", "lt", "lte", "between", "is_empty"}),
    "datetime": frozenset({"gt", "gte", "lt", "lte", "between", "is_empty"}),
    "bool": frozenset({"eq", "is_empty"}),
    "tree": frozenset({"eq", "in", "under", "is_empty"}),
    "person": frozenset({"eq", "in", "is_empty"}),
})
COMPARISONS = frozenset({"gt", "gte", "lt", "lte"})
ACTIONS = ("read", "write", "delete", "export")
MOVE = "move:"    # a workflow transition's own action: move:<workflow>.<transition> (Move)
ACTION_MAX = 100  # the column's length (identity_data_rules.action)
ROLES = ("scope", "state")
MAX_NODES, MAX_DEPTH, MAX_LIST, MAX_DAYS = 50, 6, 200, 3660


@dataclass(frozen=True)
class Variable:
    name: str
    label: str
    many: bool                   # a list (me.org_units) or one value
    kinds: frozenset[str]        # the field kinds it fits
    ops: frozenset[str]          # the operators it fits
    tree: str | None = None      # for a tree field: only this tree


VARIABLES: Mapping[str, Variable] = MappingProxyType({v.name: v for v in (
    Variable("me.user_id", "Me", False, frozenset({"person"}), frozenset({"eq", "in"})),
    Variable("me.org_units", "My organization units", True, frozenset({"tree"}), frozenset({"in", "under"}),
             ORG_UNIT_TREE),
    # §5.4: the units I manage (a Manager grant), and the live members of those units and of every unit below, plus me
    Variable("me.managed_units", "Units I manage", True, frozenset({"tree"}), frozenset({"in", "under"}),
             ORG_UNIT_TREE),
    Variable("me.managed_people", "People I manage (and me)", True, frozenset({"person"}), frozenset({"in"})),
    Variable("source.org_unit", "The unit that gives the role", False, frozenset({"tree"}),
             frozenset({"eq", "in", "under"}), ORG_UNIT_TREE),
    Variable("today", "Today", False, frozenset({"date", "datetime"}),
             frozenset({"eq", "gt", "gte", "lt", "lte", "between"})),
)})


UNIT_ATTR = "me.unit_attr."
MANAGER_VARIABLES = frozenset({"me.managed_units", "me.managed_people"})
ATTR_KINDS = ("tree", "text", "enum")


@dataclass(frozen=True)
class UnitAttribute:
    """A typed attribute of an organization unit (N1: a unit's region, its cost centre), declared by the application
    (`unit_attribute`): a node of a tree, a text, or one of some choices. A rule names it as `me.unit_attr.<name>`: the
    values of the person's units, each unit's own or, when unset, the nearest unit's above it."""
    name: str
    label: str
    kind: str = "tree"
    tree: str | None = None
    choices: tuple[tuple[str, str], ...] = ()

    @property
    def variable(self) -> Variable:
        ops = frozenset({"in", "under"}) if self.kind == "tree" else frozenset({"eq", "in"})
        return Variable(f"{UNIT_ATTR}{self.name}", f"My unit's {self.label.lower()}", True, frozenset({self.kind}), ops,
                        self.tree)


_UNIT_ATTRIBUTES: dict[str, UnitAttribute] = {}


def unit_attribute(attr: UnitAttribute) -> UnitAttribute:
    """Declare a unit attribute (at import, beside the models): a name once, a kind among tree / text / enum, a tree
    for a tree, choices for an enum. The same declaration again is a no-op."""
    if attr.kind not in ATTR_KINDS:
        raise TypeError(f"unit attribute {attr.name!r}: kind is one of {ATTR_KINDS}")
    if (attr.kind == "tree") != (attr.tree is not None) or (attr.kind == "enum") != bool(attr.choices):
        raise TypeError(f"unit attribute {attr.name!r}: a tree names its tree, an enum its choices (and only they)")
    if not attr.name.isidentifier():
        raise TypeError(f"unit attribute {attr.name!r}: a name is an identifier")
    known = _UNIT_ATTRIBUTES.get(attr.name)
    if known is not None and known != attr:
        raise TypeError(f"unit attribute {attr.name!r} is declared twice, differently")
    _UNIT_ATTRIBUTES[attr.name] = attr
    return attr


def unit_attributes() -> dict[str, UnitAttribute]:
    return dict(_UNIT_ATTRIBUTES)


def variable(name: Any) -> Variable | None:
    """A variable by name: the fixed ones, and `me.unit_attr.<a declared attribute>`."""
    if not isinstance(name, str):
        return None
    if name.startswith(UNIT_ATTR):
        attr = _UNIT_ATTRIBUTES.get(name[len(UNIT_ATTR):])
        return attr.variable if attr is not None else None
    return VARIABLES.get(name)


def all_variables() -> list[Variable]:
    return [*VARIABLES.values(), *(a.variable for a in _UNIT_ATTRIBUTES.values())]


def variables_named(condition: Any) -> set[str]:
    """Every variable a condition names (what a grant that changes a variable's values must check, §8.5)."""
    out: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                walk(x)
        elif isinstance(node, dict):
            if isinstance(node.get("var"), str):
                out.add(node["var"])
            for v in node.values():
                walk(v)
    walk(condition)
    return out


def _fits(rf: RuleField, v: Variable) -> bool:
    """A variable fits a field of its kind (and tree); a related field never takes the source's unit (its related
    keys are read once per request, not per source)."""
    return (rf.kind in v.kinds and (v.tree is None or v.tree == rf.tree)
            and not (rf.through and v.name == "source.org_unit"))


def variables_for(rf: RuleField) -> list[Variable]:
    return [v for v in all_variables() if _fits(rf, v)]


@dataclass(frozen=True)
class Through:
    """One hop to a related record (§4): the row's `fk` column holds the key of a `target` record; the rule field is
    the target's `column` (default: the field's name after its last dot, "company.region_id" → region_id)."""
    target: str
    fk: str
    column: str | None = None

    def column_of(self, name: str) -> str:
        return self.column or name.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class RuleField:
    """A field a rule may name: its label in the editor, its kind (the query kinds plus `person`, a user's uuid), for a
    tree the Hierarchical record type it points into, for an enum its choices; `through`: a field of a related record
    (one hop, §4)."""
    label: str
    kind: str = "text"
    tree: str | None = None
    choices: tuple[tuple[str, str], ...] = ()
    # "scope": whose the row is (owner, unit); "state": where it is in its life (status, active) — the after-change
    # check takes a state field's value from before the change (§5.1)
    role: str = "scope"
    through: Through | None = None
    # components.md §1: a number that is money names its currency (ISO 4217, shown with it, to the cent); `help` is
    # the note under the field in the criteria editor
    currency: str | None = None
    help: str | None = None

    @property
    def ops(self) -> frozenset[str]:
        return OPS[self.kind]


_PY: Mapping[str, tuple[type, ...]] = MappingProxyType({
    "text": (str,), "enum": (str,), "number": (int, float, Decimal), "date": (date,), "datetime": (datetime,),
    "bool": (bool,), "tree": (int,), "person": (uuid.UUID,)})
_SQL: Mapping[str, tuple[type, ...]] = MappingProxyType({
    "text": (String, Text), "enum": (String, Text), "number": (Integer, Numeric, Float), "date": (Date,),
    "datetime": (DateTime,), "bool": (Boolean,), "tree": (Integer,), "person": (PG_UUID, Uuid)})

# the models that opted in (their record type is looked up when asked: configure runs before it is registered)
_RULE_MODELS: list[type] = []


def _indexed(model: type, name: str) -> bool:
    table = model.__table__
    col = table.c[name]
    if col.primary_key or col.index or col.unique:
        return True
    lead = [list(i.columns)[0].name for i in table.indexes if i.columns]
    lead += [list(c.columns)[0].name for c in table.constraints if getattr(c, "columns", None) and len(c.columns)
             and c.__class__.__name__ == "UniqueConstraint"]
    return name in lead


def _check_currency(owner: str, name: str, rf: RuleField) -> None:
    if rf.currency is not None and (rf.kind != "number" or not re.fullmatch(r"[A-Z]{3}", rf.currency)):
        raise TypeError(f"{owner}: rule field {name!r}: a currency is a number field's, as a 3-letter code")


def _check_kind(owner: str, name: str, rf: RuleField, col_type: Any) -> None:
    if not isinstance(col_type, _SQL[rf.kind]) or (rf.kind == "date" and isinstance(col_type, DateTime)):
        raise TypeError(f"{owner}: rule field {name!r}: a {rf.kind} field, but the column is {col_type!r}")


def _check_through(model: type, name: str, rf: RuleField, columns: Any, personal: set[str]) -> None:
    """What the class line can check of a related field: its foreign key column (indexed, not personal), the kind, a
    scope field. The related type and its column are checked at the start (`check_relations`): it may be declared
    later."""
    th = rf.through
    if not isinstance(th, Through):
        raise TypeError(f"{model.__name__}: rule field {name!r}: through is a Through(target, fk)")
    if th.fk not in columns:
        raise TypeError(f"{model.__name__}: rule field {name!r}: {th.fk!r} is not a column")
    if th.fk in personal:
        raise TypeError(f"{model.__name__}: rule field {name!r}: {th.fk!r} is personal data (Q9)")
    if rf.kind not in KINDS:
        raise TypeError(f"{model.__name__}: rule field {name!r}: unknown kind {rf.kind!r}")
    if rf.role != "scope":
        raise TypeError(f"{model.__name__}: rule field {name!r}: a related field is a scope field")
    if (rf.kind == "tree") != (rf.tree is not None):
        raise TypeError(f"{model.__name__}: rule field {name!r}: a tree field names its tree (and only it)")
    if rf.kind == "enum" and not rf.choices:
        raise TypeError(f"{model.__name__}: rule field {name!r}: an enum field lists its choices")
    _check_currency(model.__name__, name, rf)
    if not _indexed(model, columns[th.fk].name):
        raise TypeError(f"{model.__name__}: rule field {name!r}: {th.fk!r} has no index: every list would scan "
                        "the table")


class DataRules(Capability):
    """The record type opts in to data rules (see the module): `rule_fields={column: RuleField(...)}`."""

    capability = "rules"
    kwargs = ("rule_fields",)

    @classmethod
    def configure(cls, model: type, **kw: Any) -> Any:
        fields = kw.get("rule_fields")
        if not isinstance(fields, Mapping) or not fields:
            raise TypeError(f"{model.__name__}: DataRules needs rule_fields={{column: RuleField(...)}}")
        columns = model.__mapper__.columns
        personal = set(getattr(model, "__audit_redacted__", ()))
        for name, rf in fields.items():
            if not isinstance(rf, RuleField):
                raise TypeError(f"{model.__name__}: rule field {name!r} is not a RuleField")
            if rf.through is not None:
                _check_through(model, name, rf, columns, personal)
                continue
            if name not in columns:
                raise TypeError(f"{model.__name__}: rule field {name!r} is not a column")
            if rf.kind not in KINDS:
                raise TypeError(f"{model.__name__}: rule field {name!r}: unknown kind {rf.kind!r}")
            if rf.role not in ROLES:
                raise TypeError(f"{model.__name__}: rule field {name!r}: role is 'scope' or 'state', not {rf.role!r}")
            if name in personal:
                raise TypeError(f"{model.__name__}: rule field {name!r} is personal data (__audit_redacted__): "
                                "a rule never names one (Q9)")
            _check_kind(model.__name__, name, rf, columns[name].type)
            if (rf.kind == "tree") != (rf.tree is not None):
                raise TypeError(f"{model.__name__}: rule field {name!r}: a tree field names its tree (and only it)")
            if rf.kind == "enum" and not rf.choices:
                raise TypeError(f"{model.__name__}: rule field {name!r}: an enum field lists its choices")
            _check_currency(model.__name__, name, rf)
            if not _indexed(model, columns[name].name):
                raise TypeError(f"{model.__name__}: rule field {name!r} has no index: every list would scan the table")
        _RULE_MODELS.append(model)
        return MappingProxyType(dict(fields))

    @classmethod
    def finalize(cls, model: type, record_type: RecordType) -> None:  # noqa: ARG003
        if record_type.parent is not None:
            raise TypeError(f"{record_type.key}: a child type has no rule fields (it follows {record_type.parent})")


def rule_types() -> dict[str, RecordType]:
    """Every record type that opted in (never a child: it follows its parent)."""
    out: dict[str, RecordType] = {}
    for m in _RULE_MODELS:
        rt = record_type_of(m)
        if rt is not None and rt.parent is None:
            out[rt.key] = rt
    return out


def related_type(rt: RecordType, key: str) -> RecordType | None:
    """The record type `key` (a relation's target), in the opted-in type's registry or the global one."""
    return tree_type(rt, key)


def check_relations() -> list[str]:
    """The start's check of every related field (§6): the related type exists, its column exists, is indexed and fits
    the kind, and the foreign key points at the related table (when it has a foreign key at all: a type in another
    MetaData, identity's, has none)."""
    problems: list[str] = []
    for attr in _UNIT_ATTRIBUTES.values():  # N1: a tree attribute's tree is a record type
        if attr.kind == "tree" and tree_named(attr.tree) is None:
            problems.append(f"unit attribute {attr.name!r}: the tree {attr.tree!r} is not a record type")
    for rt in rule_types().values():
        for name, rf in fields_of(rt).items():
            th = rf.through
            if th is None:
                continue
            target = related_type(rt, th.target)
            if target is None or not hasattr(target.model, "__table__"):
                problems.append(f"{rt.key}: rule field {name!r}: {th.target!r} is not a record type")
                continue
            table = target.model.__table__
            column = th.column_of(name)
            if column not in table.c:
                problems.append(f"{rt.key}: rule field {name!r}: {th.target} has no column {column!r}")
                continue
            try:
                _check_kind(rt.key, name, rf, table.c[column].type)
            except TypeError as e:
                problems.append(str(e))
            if not _indexed(target.model, column):
                problems.append(f"{rt.key}: rule field {name!r}: {th.target}.{column} has no index")
            fks = rt.model.__table__.c[th.fk].foreign_keys
            if fks and not any(fk.column.table is table for fk in fks):
                problems.append(f"{rt.key}: rule field {name!r}: {th.fk} is not a foreign key to {th.target}")
            if rf.kind == "tree" and tree_type(rt, rf.tree) is None:
                problems.append(f"{rt.key}: rule field {name!r}: the tree {rf.tree!r} is not a record type")
    return problems


def fields_of(rt: RecordType) -> Mapping[str, RuleField]:
    return rt.capabilities.get("rules") or MappingProxyType({})


def state_fields(rt: RecordType) -> frozenset[str]:
    """The type's state fields (§5.1): read as they were before a change by the after-change check."""
    return frozenset(n for n, rf in fields_of(rt).items() if rf.role == "state")


# ── a transition's own criteria (components.md §4: `Transition(condition=True)`) ──
@dataclass(frozen=True)
class Move:
    """A transition whose criteria a role or a unit may set on Data access: one more action of its record type, always
    inside the Edit cell. Declared by the workflow (workflow.py), in the transition's own words."""
    action: str
    label: str
    verb: str
    key: str


_MOVES: dict[str, dict[str, Move]] = {}  # record type key → action → the transition


def is_move(action: str) -> bool:
    return action.startswith(MOVE)


def declare_moves(rt: RecordType, moves: Iterable[Move]) -> None:
    """The record type's transitions with criteria of their own; refused: a type without data rules, a name that does
    not fit the action, an action declared before."""
    moves, known = list(moves), _MOVES.get(rt.key, {})
    for m in moves:
        if "rules" not in rt.capabilities:
            raise ValueError(f"{m.label}: criteria need the data rules of {rt.key} (rule_fields)")
        if not re.fullmatch(r"move:\w+\.\w+", m.action, re.ASCII) or len(m.action) > ACTION_MAX:
            raise ValueError(f"{m.action!r}: a workflow's and a transition's name are letters, digits and _, at most "
                             f"{ACTION_MAX - len(MOVE) - 1} characters together")
        if m.action in known:
            raise ValueError(f"{m.action!r} is declared twice on {rt.key}")
    if moves:
        _MOVES.setdefault(rt.key, {}).update({m.action: m for m in moves})


def moves_of(rt: RecordType) -> Mapping[str, Move]:
    return MappingProxyType(_MOVES.get(rt.key, {}))


def actions_of(rt: RecordType) -> tuple[str, ...]:
    """Every action the type's rules may be for: the four, then its transitions with criteria."""
    return (*ACTIONS, *moves_of(rt))


def action_words(rt: RecordType, action: str) -> str:
    """An action in a sentence for an administrator: a transition by its label."""
    m = moves_of(rt).get(action)
    return m.label if m is not None else action


def action_key(rt: RecordType, action: str) -> str | None:
    """The key an action of the type needs (§3.1): read and export the read key (the export route checks its own key
    too); write and delete the write key (no type declares a delete key of its own yet); a transition its own."""
    if is_move(action):
        m = moves_of(rt).get(action)
        return m.key if m is not None else None
    return rt.read if action in ("read", "export") else rt.write


def tree_named(key: str | None) -> RecordType | None:
    """A record type by key, in the global registry or in an opted-in type's (a unit attribute's tree)."""
    from uniops_base.records import RECORD_TYPES
    if key is None:
        return None
    if key in RECORD_TYPES.keys():
        return RECORD_TYPES.get(key)
    for rt in rule_types().values():
        found = tree_type(rt, key)
        if found is not None:
            return found
    return None


def tree_type(rt: RecordType, key: str) -> RecordType | None:
    """The Hierarchical record type `key`, in the opted-in type's registry or the global one."""
    from uniops_base.records import RECORD_TYPES
    for reg in (rt.model.__record_registry__, RECORD_TYPES):
        if key in reg.keys():
            return reg.get(key)
    return None


# ── validation (what the editor may store) ─────────────────────────────────
class Problems(list):
    def add(self, path: str, problem: str) -> None:
        self.append({"path": path, "problem": problem})


def rule_literal(rf: RuleField, v: Any) -> Any:
    """The JSON literal as the field's Python value; ValueError when it is not one."""
    if v is None or isinstance(v, (dict, list)):
        raise ValueError("a value is required")
    k = rf.kind
    if k in ("text", "enum"):
        if not isinstance(v, str) or not v or len(v) > 255:
            raise ValueError("text of 1 to 255 characters")
        if k == "enum" and v not in {c for c, _ in rf.choices}:
            raise ValueError(f"one of {', '.join(c for c, _ in rf.choices)}")
        return v
    if k == "number":
        if isinstance(v, bool):
            raise ValueError("a number")
        try:
            return Decimal(str(v))
        except InvalidOperation:
            raise ValueError("a number") from None
    if k == "date":
        if not isinstance(v, str):
            raise ValueError("a date (YYYY-MM-DD)")
        return date.fromisoformat(v)
    if k == "datetime":
        if not isinstance(v, str):
            raise ValueError("a date and time (ISO 8601)")
        out = datetime.fromisoformat(v)
        if out.tzinfo is None:
            raise ValueError("a date and time with its offset")
        return out
    if k == "bool":
        if not isinstance(v, bool):
            raise ValueError("true or false")
        return v
    if k == "tree":
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("a node id")
        return v
    if k == "person":
        return uuid.UUID(str(v))
    raise ValueError("unknown kind")


def _var_ok(rf: RuleField, op: str, operand: dict, p: Problems, path: str) -> None:
    name = operand.get("var")
    var = variable(name)
    extra = set(operand) - {"var", "days"}
    if var is None:
        p.add(path, f"unknown variable {name!r}")
    elif extra:
        p.add(path, f"unknown keys {sorted(extra)}")
    elif not _fits(rf, var) or op not in var.ops:
        p.add(path, f"{var.label} does not fit this field with {op}")
    elif "days" in operand and (var.name != "today" or isinstance(operand["days"], bool)
                                or not isinstance(operand["days"], int) or abs(operand["days"]) > MAX_DAYS):
        p.add(path, f"days: a whole number of days (at most {MAX_DAYS}), only with today")
    elif var.name == "today" and op == "eq" and rf.kind == "datetime":
        p.add(path, "a date and time is compared, never equal to a day")


def validate(condition: Any, fields: Mapping[str, RuleField]) -> Problems:
    """Every problem of a condition, with where it is ("all.1.not"): empty when it may be stored."""
    p = Problems()
    count = [0]

    def walk(node: Any, path: str, depth: int) -> None:
        count[0] += 1
        if depth > MAX_DEPTH:
            p.add(path, f"nested deeper than {MAX_DEPTH}")
            return
        if not isinstance(node, dict) or not node:
            p.add(path, "a node is an object")
            return
        if "all" in node or "any" in node:
            key = "all" if "all" in node else "any"
            if set(node) != {key} or not isinstance(node[key], list) or not node[key]:
                p.add(path, f"{key}: a non-empty list, alone")
                return
            for i, child in enumerate(node[key]):
                walk(child, f"{path}.{key}.{i}" if path else f"{key}.{i}", depth + 1)
            return
        if "not" in node:
            if set(node) != {"not"}:
                p.add(path, "not: alone")
                return
            walk(node["not"], f"{path}.not" if path else "not", depth + 1)
            return
        if "field" not in node:
            p.add(path, "all / any / not / field")
            return
        extra = set(node) - {"field", "op", "value"}
        if extra:
            p.add(path, f"unknown keys {sorted(extra)}")
            return
        name, op = node.get("field"), node.get("op")
        rf = fields.get(name) if isinstance(name, str) else None
        if rf is None:
            p.add(path, f"not a rule field: {name!r}")
            return
        if op not in rf.ops:
            p.add(path, f"{rf.label}: {op!r} does not fit a {rf.kind} field")
            return
        v = node.get("value")
        try:
            if op == "is_empty":
                if v is not None:
                    p.add(path, "is_empty takes no value")
            elif isinstance(v, dict):
                _var_ok(rf, op, v, p, path)
            elif op in ("in", "under"):
                if not isinstance(v, list) or not v or len(v) > MAX_LIST:
                    p.add(path, f"{op}: a list of 1 to {MAX_LIST} values, or a variable")
                else:
                    for x in v:
                        rule_literal(rf, x)
            elif op == "between":
                if not isinstance(v, list) or len(v) != 2 or (v[0] is None and v[1] is None):
                    p.add(path, "between: [from, to], either side open (null)")
                else:
                    for x in v:
                        if isinstance(x, dict):
                            _var_ok(rf, "gte", x, p, path)
                        elif x is not None:
                            rule_literal(rf, x)
            elif op in ("contains", "starts_with"):
                if not isinstance(v, str) or not v.strip() or len(v) > 255:
                    p.add(path, f"{op}: text of 1 to 255 characters")
            else:
                rule_literal(rf, v)
        except (ValueError, TypeError) as e:
            p.add(path, f"{rf.label}: {e}")

    walk(condition, "", 0)
    if count[0] > MAX_NODES:
        p.add("", f"more than {MAX_NODES} nodes")
    return p


def tree_ids_named(condition: Any, fields: Mapping[str, RuleField]) -> dict[str, set[int]]:
    """The literal node ids each tree's `under` / `eq` / `in` names (what the bindings read the subtrees of)."""
    out: dict[str, set[int]] = {}

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for key in ("all", "any"):
            for child in node.get(key) or []:
                walk(child)
        if "not" in node:
            walk(node["not"])
        rf = fields.get(node.get("field")) if isinstance(node.get("field"), str) else None
        if rf is not None and rf.kind == "tree" and node.get("op") == "under" and isinstance(node.get("value"), list):
            out.setdefault(rf.tree, set()).update(x for x in node["value"] if isinstance(x, int))
    walk(condition)
    return out


def related_key(name: str, op: str, value: Any) -> str:
    """One related atom's name in `Bindings.related` (the same atom, the same keys)."""
    return json.dumps([name, op, value], sort_keys=True, default=str)


def related_atoms(condition: Any, fields: Mapping[str, RuleField]) -> list[tuple[str, RuleField, str, Any]]:
    """The atoms on a related field (name, field, op, value): what the bindings read the related keys of."""
    out: list[tuple[str, RuleField, str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for key in ("all", "any"):
            for child in node.get(key) or []:
                walk(child)
        if "not" in node:
            walk(node["not"])
        rf = fields.get(node.get("field")) if isinstance(node.get("field"), str) else None
        if rf is not None and rf.through is not None and node.get("op") in rf.ops:
            out.append((node["field"], rf, node["op"], node.get("value")))
    walk(condition)
    return out


def related_cond(rt: RecordType, name: str, rf: RuleField, op: str, value: Any, b: Bindings) -> tuple[Any, Cond]:
    """(the related table, the atom compiled on it): its SQL side runs on the table's columns (a Core statement: the
    related type's own data rules do not apply, §4). Raises Broken when the relation or the atom cannot be."""
    target = related_type(rt, rf.through.target)
    if target is None:
        raise Broken(f"relation {rf.through.target!r}")
    plain = RuleField(rf.label, rf.kind, rf.tree, rf.choices, currency=rf.currency)
    try:
        return target.model.__table__, _atom(target.model, rf.through.column_of(name), plain, op, value, b, False)
    except (ValueError, TypeError) as e:
        raise Broken(str(e)) from None


# ── what a condition means for one person ───────────────────────────────────
@dataclass
class Bindings:
    """A person's values for one request: who, their units, the units that give the source's role, today, and the
    subtrees read for `under` (tree key → node id → the ids at and below it)."""
    user_id: uuid.UUID | None
    org_units: tuple[int, ...] = ()
    source_units: tuple[int, ...] = ()
    today: date = field(default_factory=date.today)
    subtrees: dict[str, dict[int, frozenset[int]]] = field(default_factory=dict)
    zone_of_day: Callable[[date], datetime] | None = None
    # a related atom (related_key) → the related keys it matches, read once per request (§4)
    related: dict[str, frozenset[Any]] = field(default_factory=dict)
    # §5.4: the units I manage, and the people of those units and below (and me); N1: my units' attributes
    managed_units: tuple[int, ...] = ()
    managed_people: tuple[uuid.UUID, ...] = ()
    unit_attrs: dict[str, tuple[Any, ...]] = field(default_factory=dict)

    def for_source(self, units: Iterable[int]) -> Bindings:
        return replace(self, source_units=tuple(units))

    def below(self, tree: str, ids: Iterable[int]) -> frozenset[int]:
        known = self.subtrees.get(tree, {})
        out: set[int] = set()
        for i in ids:
            out |= known.get(i, frozenset())
        return frozenset(out)


@dataclass(frozen=True)
class Cond:
    """A compiled node: `const` True / False when it does not depend on the row, else an SQL side (on the mapped class)
    and a Python side (on a loaded row) that agree."""
    const: bool | None = None
    sql: Callable[[type], Any] | None = None
    py: Callable[[Any], bool] | None = None

    def where(self, cls: type) -> Any:
        if self.const is not None:
            return true() if self.const else false()
        return self.sql(cls)

    def admits(self, row: Any) -> bool:
        return self.const if self.const is not None else bool(self.py(row))


TRUE, FALSE = Cond(True), Cond(False)


def any_of(conds: Iterable[Cond]) -> Cond:
    rest = []
    for c in conds:
        if c.const is True:
            return TRUE
        if c.const is None:
            rest.append(c)
    if not rest:
        return FALSE
    if len(rest) == 1:
        return rest[0]
    return Cond(None, lambda m: or_(*(c.sql(m) for c in rest)), lambda r: any(c.py(r) for c in rest))


def all_of(conds: Iterable[Cond]) -> Cond:
    rest = []
    for c in conds:
        if c.const is False:
            return FALSE
        if c.const is None:
            rest.append(c)
    if not rest:
        return TRUE
    if len(rest) == 1:
        return rest[0]
    return Cond(None, lambda m: and_(*(c.sql(m) for c in rest)), lambda r: all(c.py(r) for c in rest))


class Broken(ValueError):
    """A stored condition that cannot be evaluated any more (a field no longer exposed): the block is false."""


def _day(b: Bindings, operand: dict, rf: RuleField) -> Any:
    day = b.today + timedelta(days=int(operand.get("days", 0)))
    if rf.kind == "date":
        return day
    return b.zone_of_day(day) if b.zone_of_day else datetime.combine(day, time(0)).astimezone()


def rule_operand(rf: RuleField, op: str, v: Any, b: Bindings) -> list[Any] | Any:
    """A literal or a variable as the field's value(s): a list for in / under / a many variable."""
    if isinstance(v, dict):
        name = v.get("var")
        if name == "me.user_id":
            return [b.user_id] if b.user_id is not None else []
        if name == "me.org_units":
            return list(b.org_units)
        if name == "source.org_unit":
            return list(b.source_units)
        if name == "me.managed_units":
            return list(b.managed_units)
        if name == "me.managed_people":
            return list(b.managed_people)
        if isinstance(name, str) and name.startswith(UNIT_ATTR) and variable(name) is not None:
            return list(b.unit_attrs.get(name[len(UNIT_ATTR):], ()))
        if name == "today":
            return _day(b, v, rf)
        raise Broken(f"variable {name!r}")
    if isinstance(v, list):
        return [rule_literal(rf, x) for x in v]
    return rule_literal(rf, v)


def _atom(model: type, name: str, rf: RuleField, op: str, v: Any, b: Bindings, negated: bool) -> Cond:
    if rf.through is not None:  # one hop: the row's foreign key is one of the related keys the atom matches
        keys = b.related.get(related_key(name, op, v))
        if keys is None:
            raise Broken(f"related field {name!r} not read")
        if not keys:
            return FALSE
        fk, ordered = rf.through.fk, sorted(keys)
        return Cond(None, (lambda m: getattr(m, fk).in_(ordered).is_(True)) if negated
                    else (lambda m: getattr(m, fk).in_(ordered)), lambda r: getattr(r, fk) in keys)
    attr = name
    get = (lambda r: getattr(r, attr))  # noqa: E731

    def made(sql: Callable[[Any], Any], py: Callable[[Any], bool]) -> Cond:
        # Under a NOT, a comparison with NULL must be false (as on the Python side), not unknown: `x IS TRUE`.
        return Cond(None, (lambda m: sql(getattr(m, attr)).is_(True)) if negated else (lambda m: sql(getattr(m, attr))),
                    lambda r: py(get(r)))

    if op == "is_empty":
        if rf.kind == "text":
            return made(lambda c: or_(c.is_(None), c == ""), lambda x: x is None or x == "")
        return made(lambda c: c.is_(None), lambda x: x is None)
    if op == "between":
        lo, hi = (None if x is None else rule_operand(rf, "gte", x, b) for x in v)
        parts = []
        if lo is not None:
            parts.append(made(lambda c, lo=lo: c >= lo, lambda x, lo=lo: x is not None and x >= lo))
        if hi is not None:
            parts.append(made(lambda c, hi=hi: c <= hi, lambda x, hi=hi: x is not None and x <= hi))
        return all_of(parts)
    if op in ("contains", "starts_with"):
        s = str(v)
        if op == "contains":
            return made(lambda c: c.icontains(s, autoescape=True), lambda x: x is not None and s.lower() in x.lower())
        return made(lambda c: c.istartswith(s, autoescape=True),
                    lambda x: x is not None and x.lower().startswith(s.lower()))
    val = rule_operand(rf, op, v, b)
    if op == "under":
        ids = b.below(rf.tree, val)
        if not ids:
            return FALSE
        ordered = sorted(ids)
        return made(lambda c: c.in_(ordered), lambda x: x in ids)
    if isinstance(val, list):  # eq with a variable that is a list (source.org_unit), or in
        if not val:
            return FALSE
        vals = list(dict.fromkeys(val))
        if len(vals) == 1:
            one = vals[0]
            return made(lambda c: c == one, lambda x: x is not None and x == one)
        as_set = set(vals)
        return made(lambda c: c.in_(vals), lambda x: x in as_set)
    if op == "eq":
        return made(lambda c: c == val, lambda x: x is not None and x == val)
    if op in COMPARISONS:
        sql_op = {"gt": "__gt__", "gte": "__ge__", "lt": "__lt__", "lte": "__le__"}[op]
        return made(lambda c: getattr(c, sql_op)(val), lambda x: x is not None and getattr(x, sql_op)(val))
    raise Broken(f"operator {op!r}")


def compile_condition(condition: Any, model: type, fields: Mapping[str, RuleField], b: Bindings,
                      negated: bool = False) -> Cond:
    """The condition as a Cond for this person; raises Broken for a node it cannot evaluate."""
    node = condition
    if not isinstance(node, dict):
        raise Broken("not a node")
    if "all" in node:
        return all_of(compile_condition(c, model, fields, b, negated) for c in node["all"])
    if "any" in node:
        return any_of(compile_condition(c, model, fields, b, negated) for c in node["any"])
    if "not" in node:
        inner = compile_condition(node["not"], model, fields, b, True)
        if inner.const is not None:
            return Cond(not inner.const)
        return Cond(None, lambda m: not_(inner.sql(m)), lambda r: not inner.py(r))
    name = node.get("field")
    rf = fields.get(name) if isinstance(name, str) else None
    if rf is None or node.get("op") not in rf.ops:
        raise Broken(f"field {name!r} / op {node.get('op')!r}")
    try:
        return _atom(model, name, rf, node["op"], node.get("value"), b, negated)
    except (ValueError, TypeError) as e:
        raise Broken(str(e)) from None


def compile_block(mode: str, condition: Any, rt: RecordType, b: Bindings) -> Cond:
    """One stored block: `all` is true, `none` false, `conditions` its condition — false when it is broken (§6)."""
    if mode == "all":
        return TRUE
    if mode != "conditions":
        return FALSE
    try:
        return compile_condition(condition, rt.model, fields_of(rt), b)
    except Broken as e:
        log.warning("data rule on %s is broken (%s): it denies", rt.key, e)
        return FALSE


# ── the explainer's walk (§10): the same compiler, node by node ─────────────
OP_WORDS: Mapping[str, str] = MappingProxyType({
    "eq": "is", "in": "is one of", "under": "is under", "contains": "contains", "starts_with": "starts with",
    "is_empty": "is empty", "gt": "is more than", "gte": "is at least", "lt": "is less than", "lte": "is at most",
    "between": "is between"})


@dataclass(frozen=True)
class Miss:
    """Why one node is false for a row: the atom (field, op, operand) and, for `not`, that it matched."""
    field: str | None
    op: str | None
    value: Any
    negated: bool = False
    broken: str | None = None


def why_not(condition: Any, model: type, fields: Mapping[str, RuleField], b: Bindings, row: Any) -> list[Miss]:
    """Why a condition is false for a row (empty: it is true): the first false part of an `all`, every part of an
    `any` (none matched), a `not` whose inside matched, an atom that did not — each judged by compile_condition's
    Python side, the same as the data filter's (never a second implementation)."""
    def truth(node: Any) -> bool | None:
        try:
            return compile_condition(node, model, fields, b).admits(row)
        except Broken:
            return None

    def walk(node: Any, negated: bool) -> list[Miss]:
        t = truth(node)
        if t is None:
            return [Miss(None, None, None, broken="a part of this rule names something that no longer exists")]
        if t != negated:  # true (or, under a NOT, false): nothing to explain here
            return []
        if "all" in node or "any" in node:
            parts = node.get("all") if "all" in node else node.get("any")
            conj = ("all" in node) != negated  # De Morgan: a negated any is an all
            out: list[Miss] = []
            for c in parts:
                m = walk(c, negated)
                if m and conj:
                    return m
                out += m
            return out
        if "not" in node:
            return walk(node["not"], not negated)
        return [Miss(node.get("field"), node.get("op"), node.get("value"), negated)]
    if not isinstance(condition, dict):
        return [Miss(None, None, None, broken="not a condition")]
    return walk(condition, False)


# Read by every module that evaluates a rule's criteria (identity's data rules, notifications' checks): moved
# here from identity.data_rules (DIP D4b, 2026-12-24), unchanged.
def day_start(day: Any) -> Any:
    return clock().at(day, time(0))


async def read_related(session: Any, rt: RecordType, conditions: Iterable[Any], b: Bindings) -> None:
    """The related keys each related atom of these conditions matches (§4), into `b.related`: one Core statement per
    atom on the related table (its own data rules do not apply: the subquery is a condition, not a read). An atom that
    cannot be evaluated is left out (its block is then broken: it denies)."""
    fields = fields_of(rt)
    for condition in conditions:
        for name, rf, op, value in related_atoms(condition, fields):
            key = related_key(name, op, value)
            if key in b.related:
                continue
            try:
                table, cond = related_cond(rt, name, rf, op, value, b)
            except Broken:
                continue
            pk = list(table.primary_key.columns)[0]
            if cond.const is False:
                b.related[key] = frozenset()
                continue
            q = select(pk) if cond.const is True else select(pk).where(cond.where(table.c))
            # a rule means the same related rows for everyone (they are only the IN list of the person's own spec, never
            # shown): every row, said so (data_filter.CORE_BYPASS)
            q = q.execution_options(unscoped="a data rule's related keys mean the same rows for everyone")
            b.related[key] = frozenset((await session.execute(q)).scalars().all())


async def read_subtrees(session: Any, rt: RecordType,
                        named: Mapping[str, Iterable[int]]) -> dict[str, dict[int, frozenset[int]]]:
    """For each tree, each named node → the ids at and below it (by path prefix; one statement per tree for the named
    nodes' paths, one for what is below them). A node that does not exist names nothing."""
    out: dict[str, dict[int, frozenset[int]]] = {}
    for key, ids in named.items():
        ids = sorted(set(ids))
        tree = tree_type(rt, key)
        if tree is None or not ids:
            out[key] = {}
            continue
        t = tree.model.__table__
        whole = {"unscoped": "a rule's subtree is the whole subtree, for everyone (only resolved, never shown)"}
        paths = dict((await session.execute(select(t.c.id, t.c.path).where(t.c.id.in_(ids))
                                            .execution_options(**whole))).all())
        if not paths:
            out[key] = {}
            continue
        nodes = (await session.execute(select(t.c.id, t.c.path).where(
            or_(*(t.c.path.startswith(p, autoescape=True) for p in set(paths.values())))).execution_options(**whole))).all()
        out[key] = {i: frozenset(n for n, path in nodes if path.startswith(p)) for i, p in paths.items()}
    return out


def fields_named(condition: Any) -> set[str]:
    """Every field a condition names."""
    out: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("field"), str):
                out.add(node["field"])
            for k in ("all", "any"):
                for child in node.get(k) or []:
                    walk(child)
            if "not" in node:
                walk(node["not"])
    walk(condition)
    return out
