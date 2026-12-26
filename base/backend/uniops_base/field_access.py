"""Field access (P1.4, docs/design/p1-4-field-access.md): which fields of a record a person sees and changes.
This module is the generic half — what a record type declares, the levels, and how a person's plan is applied on
every path; identity (identity/field_access.py) stores the levels per role and unit, computes a person's plan once per
unit of work and keeps it in the data filter's context (`STATE`).

A record type opts in by declaring the fields that may be restricted, in its class line (the `FieldAccess` capability):

    class Contact(Record, FieldAccess, …, access_fields={"phone": AccessField("Phone"), "email": AccessField("Email")}):

A field has one of four levels (§1.1), least to most: `hidden` (absent: as a field the list does not have), `masked`
(only a sensitive path, `sensitive.declare`: masked, no eye, only whole-value filters), `read_only` and `editable`.
Nothing set: a declared field is at its default (`editable` unless declared otherwise) — what was there before.

A person's plan is `{field: level}` for the fields below `editable` (§3): the system actor, and every person where no
policy restricts rows (no identity), have the empty plan. Every path reads `plan_of`; the read schema (`MaskedRead`)
drops the hidden fields when it writes JSON, from the plan the service attached to each row (`attach`) — a row with
no plan attached loses every declared field (fail closed: a path that forgot is visible, never a leak).

Sensitive paths (Q8, closed for everyone): a sensitive column is filtered only on its whole value (`eq` / `in`, and
the list's search finds it only by the whole value); never sorted, grouped, suggested or matched by a part.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from uniops_base.errors import BusinessError
from uniops_base.records import Capability, RecordType, record_type_of

LEVELS = ("hidden", "masked", "read_only", "editable")
RANK: Mapping[str, int] = MappingProxyType({lv: i for i, lv in enumerate(LEVELS)})
STATE = "field_access"  # ScopeContext.data key: {record type: {field: level below editable}}
REASONS = "field_access_reasons"  # ScopeContext.data key: {record type: {field: why it is below editable, in words}}
WHOLE_VALUE_OPS = frozenset({"eq", "in"})  # what a sensitive (or masked) field may be filtered by (§4.3)
NEVER = frozenset({"id", "version", "active", "created_at", "created_by", "created_by_name", "updated_at",
                   "updated_by", "updated_by_name"})
LEVEL_WORDS = {"hidden": "hidden", "masked": "masked", "read_only": "read-only", "editable": "editable"}


@dataclass(frozen=True)
class AccessField:
    label: str
    default: str = "editable"
    # Not a column: a part of the record given the same levels (record files' `files`: hidden = no tab, masked = the
    # names only, read_only = no change). Masked is allowed on it; nothing filters, sorts or edits it as a field.
    pseudo: bool = False


_ACCESS_MODELS: list[type] = []


class FieldAccess(Capability):
    """The record type opts in to field access (see the module): `access_fields={column: AccessField(...)}`."""

    capability = "fields"
    kwargs = ("access_fields",)

    @classmethod
    def configure(cls, model: type, **kw: Any) -> Any:
        fields = kw.get("access_fields")
        if not isinstance(fields, Mapping) or not fields:
            raise TypeError(f"{model.__name__}: FieldAccess needs access_fields={{column: AccessField(...)}}")
        columns = model.__mapper__.columns
        pk = {c.key for c in model.__mapper__.primary_key}
        for name, af in fields.items():
            if not isinstance(af, AccessField):
                raise TypeError(f"{model.__name__}: access field {name!r} is not an AccessField")
            if name not in columns and not af.pseudo:
                raise TypeError(f"{model.__name__}: access field {name!r} is not a column")
            if name in pk or name in NEVER:
                raise TypeError(f"{model.__name__}: access field {name!r}: the system needs it, it is never restricted")
            if af.default not in LEVELS:
                raise TypeError(f"{model.__name__}: access field {name!r}: default is one of {LEVELS}")
        _ACCESS_MODELS.append(model)
        return MappingProxyType(dict(fields))


def access_fields_of(model_or_rt: Any) -> Mapping[str, AccessField]:
    rt = model_or_rt if isinstance(model_or_rt, RecordType) else record_type_of(model_or_rt)
    return rt.capabilities.get("fields", {}) if rt is not None else {}


def access_types() -> dict[str, RecordType]:
    out: dict[str, RecordType] = {}
    for m in _ACCESS_MODELS:
        rt = record_type_of(m)
        if rt is not None:
            out[rt.key] = rt
    return out


def masked_allowed(rt: RecordType, name: str) -> bool:
    """Masked is a level only of a sensitive path (sensitive.declare), and of a pseudo-field (record files)."""
    from uniops_base.sensitive import sensitive_of
    af = access_fields_of(rt).get(name)
    return name in sensitive_of(rt.model) or (af is not None and af.pseudo)


def check_access_fields() -> list[str]:
    """The start's check (§2): a declared field is not one a data rule or the system needs (a person or tree field, a
    state field, the key), and a masked default is a sensitive path."""
    problems: list[str] = []
    for key, rt in access_types().items():
        rules = rt.capabilities.get("rules", {})
        for name, af in access_fields_of(rt).items():
            rf = rules.get(name)
            if name == rt.key_field or name == rt.parent_key:
                problems.append(f"{key}: access field {name!r} is the record's key")
            elif rf is not None and (rf.role == "state" or rf.kind in ("person", "tree")):
                problems.append(f"{key}: access field {name!r}: a data rule needs it whole (an owner, a unit, a state)")
            elif af.default == "masked" and not masked_allowed(rt, name):
                problems.append(f"{key}: access field {name!r}: masked is only for a sensitive path")
    return problems


def defaults_of(rt: RecordType) -> dict[str, str]:
    return {n: af.default for n, af in access_fields_of(rt).items() if af.default != "editable"}


def effective(read_levels: Iterable[str], write_levels: Iterable[str]) -> str | None:
    """One field's level from its sources (§1.3): the most visible among those giving the read key; Editable only if
    a source giving the write key says so and the field is visible whole (F1: you cannot edit what you cannot see).
    None: no source gives the read key."""
    reads = [RANK[lv] for lv in read_levels]
    if not reads:
        return None
    top = max(reads)
    if top <= RANK["masked"]:
        return LEVELS[top]
    return "editable" if "editable" in set(write_levels) else "read_only"


def plan_of(session: Any, model: Any) -> Mapping[str, str]:
    """The acting person's plan for `model`'s record type: {field: level} for the fields below editable (§3)."""
    from uniops_base.data_filter import CONTEXT, sync_of
    return plan_in(sync_of(session).info.get(CONTEXT), model)


def plan_in(ctx: Any, model: Any) -> Mapping[str, str]:
    """The plan of the person of a data-filter context (`plan_of` reads the session's own; a notification another
    person's, `UnitOfWorkFactory.context_of`)."""
    from uniops_base.data_filter import POLICY
    rt = model if isinstance(model, RecordType) else record_type_of(model)
    if rt is None or "fields" not in rt.capabilities:
        return {}
    if ctx is None or ctx.grant is not POLICY:
        return {}  # the system actor; a person where no policy restricts (no identity): as rows, unrestricted
    plans = ctx.data.get(STATE)
    if plans is None:
        return defaults_of(rt)
    return plans.get(rt.key, defaults_of(rt))


def reasons_of(session: Any, model: Any) -> Mapping[str, str]:
    """Why each field of the acting person's plan is below editable, in words naming its sources (identity's; slice 2:
    the form's reason). Empty where nothing says (the system, no identity)."""
    from uniops_base.data_filter import CONTEXT, sync_of
    rt = model if isinstance(model, RecordType) else record_type_of(model)
    if rt is None or "fields" not in rt.capabilities:
        return {}
    ctx = sync_of(session).info.get(CONTEXT)
    if ctx is None:
        return {}
    return (ctx.data.get(REASONS) or {}).get(rt.key, {})


def reason_for(rt: RecordType, name: str, lv: str, reasons: Mapping[str, str] | None = None) -> str | None:
    """A field's reason for this person: their sources' words, else the level's own. None for hidden and editable."""
    if lv in ("hidden", "editable"):
        return None
    if reasons and reasons.get(name):
        return reasons[name]
    label = access_fields_of(rt)[name].label if name in access_fields_of(rt) else name
    return f"You see {label} masked." if lv == "masked" else f"You may see {label} but not change it."


def field_levels(rt: RecordType, plan: Mapping[str, str], reasons: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`{field: {level, reason}}` for every declared field below editable (§4.6): what a form and a list are built
    from. A hidden field has no reason (the form simply leaves it out)."""
    return {n: {"level": lv, "reason": reason_for(rt, n, lv, reasons)}
            for n in access_fields_of(rt) if (lv := plan.get(n, "editable")) != "editable"}


def level(plan: Mapping[str, str], name: str) -> str:
    return plan.get(name, "editable")


def hidden(plan: Mapping[str, str]) -> frozenset[str]:
    return frozenset(n for n, lv in plan.items() if lv == "hidden")


def whole_value_only(model: type, plan: Mapping[str, str]) -> frozenset[str]:
    """The fields filtered only by their whole value, never sorted, grouped or suggested (§4.3): every sensitive
    column (Q8) and every masked one."""
    from uniops_base.sensitive import sensitive_of
    return frozenset({p for p in sensitive_of(model) if "." not in p} | {n for n, lv in plan.items() if lv == "masked"})


def for_person(state: Any, gone: frozenset[str], whole: frozenset[str]) -> Any:
    """A saved or system view's state as this person may run it (§4.3): what names a field hidden from them, and a
    sort, a group or a partial filter on a whole-value-only field (sensitive, Q8; masked), is left out — the rest of
    the view stays. The view itself is not changed (a direct request naming them is still refused)."""
    if not isinstance(state, dict) or not (gone or whole):
        return state
    out = dict(state)

    def keep(entries: Any, drop: Any) -> Any:
        return [e for e in entries if not (isinstance(e, dict) and drop(e))] if isinstance(entries, list) else entries
    for part in ("sort", "group"):
        if part in out:
            out[part] = keep(out[part], lambda e: e.get("field") in gone or e.get("field") in whole)
    if "filters" in out:
        out["filters"] = keep(out["filters"], lambda e: e.get("field") in gone
                              or (e.get("field") in whole and e.get("op") not in WHOLE_VALUE_OPS))
    for part in ("columns", "hidden"):
        if isinstance(out.get(part), list):
            out[part] = [c for c in out[part] if c not in gone]
    return out


# ── reads ────────────────────────────────────────────────────────────────────
PLAN_ATTR = "_field_plan"


def attach(rows: Iterable[Any], plan: Mapping[str, str]) -> None:
    """The plan each row is written by (MaskedRead's serializer): set by the service on every row it reads."""
    for r in rows:
        private = getattr(r, "__pydantic_private__", None)
        if private is not None and PLAN_ATTR in private:
            private[PLAN_ATTR] = dict(plan)


def drop_hidden(data: dict[str, Any], model: type, plan: Mapping[str, str] | None) -> dict[str, Any]:
    """A row as JSON without its hidden fields; with no plan, without any declared field (fail closed)."""
    fields = access_fields_of(model)
    if not fields or not isinstance(data, dict):
        return data
    gone = set(fields) if plan is None else hidden(plan)
    return {k: v for k, v in data.items() if k not in gone} if gone else data


def withhold(side: dict[str, Any] | None, plan: Mapping[str, str]) -> tuple[dict[str, Any] | None, int]:
    """An audit side without its hidden fields, and how many were left out."""
    if not side:
        return side, 0
    gone = hidden(plan)
    kept = {k: v for k, v in side.items() if k not in gone}
    return kept, len(side) - len(kept)


# ── writes ───────────────────────────────────────────────────────────────────
def denied(rt: RecordType, name: str, lv: str, reasons: Mapping[str, str] | None = None) -> BusinessError:
    label = access_fields_of(rt)[name].label if name in access_fields_of(rt) else name
    # A hidden field's reason never says it is hidden, nor names who hides it (§4.2)
    reason = (reason_for(rt, name, lv, reasons) if lv in ("read_only", "masked") else "You may not change this field.")
    return BusinessError("field_access.denied", f"you may not change {label}",
                         {"record_type": rt.key, "field": name, "level": "read_only" if lv == "read_only" else "denied",
                          "reason": reason}, status_code=403)


def check_writes(model: type, plan: Mapping[str, str], changes: Mapping[str, Any], stored: Any = None,
                 reasons: Mapping[str, str] | None = None) -> None:
    """§4.2: a change to a field below editable is refused (the first one named; nothing is saved). `stored`: the row
    being changed (an unchanged value is not a change); None for a new row (a value other than empty or the column's
    default is a change)."""
    if not plan:
        return
    rt = record_type_of(model)
    if rt is None:
        return
    for name in changes:
        lv = level(plan, name)
        if lv == "editable" or name not in access_fields_of(rt):
            continue
        value = changes[name]
        if stored is not None:
            if getattr(stored, name, None) == value:
                continue
        else:
            col = model.__mapper__.columns.get(name)
            default = getattr(getattr(col, "default", None), "arg", None) if col is not None else None
            if value is None or value == "" or (default is not None and not callable(default) and value == default):
                continue
        raise denied(rt, name, lv, reasons)


def snapshot(record: Any, plan: Mapping[str, str]) -> dict[str, Any]:
    """The values of a record's fields below editable, before a record action runs (`check_changed` after)."""
    return {n: getattr(record, n, None) for n in plan if plan[n] != "editable"}


def check_changed(record: Any, plan: Mapping[str, str], before: Mapping[str, Any],
                  reasons: Mapping[str, str] | None = None) -> None:
    """§4.2 for a record action (one record or many): a field below editable whose value the action changed is
    refused (`field_access.denied`); the action's savepoint undoes the record."""
    rt = record_type_of(type(record))
    if rt is None:
        return
    for name, was in before.items():
        if getattr(record, name, None) != was:
            raise denied(rt, name, plan[name], reasons)
