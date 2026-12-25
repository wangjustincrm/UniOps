"""Field access (P1.4, docs/design/p1-4-field-access.md), identity's half: the levels a role or a unit sets per field
(`identity_field_access`), a person's plan computed once per unit of work into the data filter's context
(field_access.STATE), and no-escalation (§6).

A person's level of field F of type T (§1.3): among the key sources that count from here, the most visible level of
those giving T's read key, and Editable only where a source giving T's write key says Editable and the field is visible
whole (F1). A source's level: its unit's own setting (a role given through a unit), else its role's, else the field's
default — a key given directly carries no levels (the default).

No escalation (§6): setting a level needs your own level at least the old and the new one (`field_access.escalation`);
granting a role, giving a unit a role, adding a member: what they would give must not be above your own
(`*.field_escalation`); Login-as: the target's plan, both sides, not above yours (`impersonation.field_escalation`).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from sqlalchemy import or_, select

from uniops_base.actors import Actor
from uniops_base.clock import utc_now
from uniops_base.data_filter import CONTEXT, POLICY
from uniops_base.errors import BusinessError
from uniops_base.field_access import (LEVEL_WORDS, LEVELS, RANK, REASONS, STATE, access_fields_of, access_types,
                                      effective, masked_allowed)
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.models import FieldAccessLevel
from uniops_base.identity.org_units import keys_of_roles
from uniops_base.records import RecordType

Levels = dict[tuple[int, str, str], str]  # (owner id, record type, field) -> level


async def owner_levels(session: Any, role_ids: Iterable[int], unit_ids: Iterable[int]) -> tuple[Levels, Levels]:
    """The live levels of these roles and units: (by role, by unit)."""
    role_ids, unit_ids = sorted(set(role_ids)), sorted(set(unit_ids))
    by_role: Levels = {}
    by_unit: Levels = {}
    if not (role_ids or unit_ids):
        return by_role, by_unit
    rows = (await session.execute(select(FieldAccessLevel).where(
        FieldAccessLevel.revoked_at.is_(None),
        or_(FieldAccessLevel.role_ref.in_(role_ids), FieldAccessLevel.org_unit_ref.in_(unit_ids))))).scalars().all()
    for r in rows:
        if r.role_ref is not None:
            by_role[(r.role_ref, r.record_type, r.field)] = r.level
        else:
            by_unit[(r.org_unit_ref, r.record_type, r.field)] = r.level
    return by_role, by_unit


def source_level(s: Any, rt: RecordType, name: str, by_role: Levels, by_unit: Levels) -> str:
    """What one key source gives field `name`: its unit's own setting, else its role's, else the default."""
    if s.kind == "org_unit" and (s.org_unit_id, rt.key, name) in by_unit:
        return by_unit[(s.org_unit_id, rt.key, name)]
    if s.role_id is not None and (s.role_id, rt.key, name) in by_role:
        return by_role[(s.role_id, rt.key, name)]
    return access_fields_of(rt)[name].default


def source_words(side: str, lv: str, writes_here: bool) -> str:
    """What one source gives a field, in words that agree with the level it makes (F1): the View key only decides
    whether the field is seen (hidden, masked, visible); changing it comes from the Edit key. "Visible; no Edit key,
    so read-only" when no source of the Edit key counts from here."""
    if side == "write" or RANK[lv] <= RANK["masked"]:
        return LEVEL_WORDS[lv].capitalize()
    return "Visible" if writes_here else "Visible; no Edit key, so read-only"


def source_name(s: Any) -> str:
    """A key source in a reason's words: its role, through its unit; a key given directly."""
    if s.kind == "direct":
        return "A key given to you directly"
    return f"{s.role_label} (through {s.org_unit_name})" if s.kind == "org_unit" else str(s.role_label)


def _why(rt: RecordType, name: str, lv: str, reads: list[tuple[Any, str]], writes: list[tuple[Any, str]]) -> str:
    """Why a field is below editable for this person (the form's reason, §7): the sources that set it, by name."""
    label = access_fields_of(rt)[name].label

    def gives(pairs: list[tuple[Any, str]]) -> str:
        said = list(dict.fromkeys(f"{source_name(s)} gives {label} {LEVEL_WORDS[slv]}" for s, slv in pairs))
        return "; ".join(said)
    if lv == "masked":
        return f"You see {label} masked: {gives(reads)}."
    if max(RANK[slv] for _, slv in reads) <= RANK["read_only"]:
        return f"You may see {label} but not change it: {gives(reads)}."
    if not writes:
        return f"You may see {label} but not change it: you do not hold the key that changes a {rt.label.lower()}."
    return f"You may see {label} but not change it: {gives(writes)}."


async def compute_plans(session: Any, actor: Actor) -> dict[str, dict[str, str]]:
    """The person's plan per access type: {field: level} for the fields below editable (no read key: all hidden)."""
    return (await compute_plans_and_reasons(session, actor))[0]


async def compute_plans_and_reasons(session: Any, actor: Actor) -> tuple[dict[str, dict[str, str]],
                                                                          dict[str, dict[str, str]]]:
    """The plans, and per field below editable (but hidden) why, naming the sources (`_why`)."""
    types = access_types()
    if not types or actor.user_id is None:
        return {}, {}
    zones = actor.network.zones if actor.network is not None else frozenset()
    rows = [r for r in await key_sources(session, actor.user_id) if counts_from(r, zones)]
    by_role, by_unit = await owner_levels(session, {r.role_id for r in rows if r.role_id is not None},
                                          {r.org_unit_id for r in rows if r.kind == "org_unit"})
    plans: dict[str, dict[str, str]] = {}
    reasons: dict[str, dict[str, str]] = {}
    for key, rt in types.items():
        reads = [r for r in rows if r.key == rt.read]
        writes = [r for r in rows if rt.write is not None and r.key == rt.write]
        plan: dict[str, str] = {}
        why: dict[str, str] = {}
        for name in access_fields_of(rt):
            rl = [(s, source_level(s, rt, name, by_role, by_unit)) for s in reads]
            wl = [(s, source_level(s, rt, name, by_role, by_unit)) for s in writes]
            lv = effective([x for _, x in rl], [x for _, x in wl]) or "hidden"
            if lv != "editable":
                plan[name] = lv
            if lv in ("masked", "read_only"):
                why[name] = _why(rt, name, lv, rl, wl)
        plans[key] = plan
        reasons[key] = why
    return plans, reasons


def prepare_fields(app: Any) -> Callable[[Any], Any]:  # noqa: ARG001
    """The person's plans, once per unit of work (beside identity's data rules)."""
    async def prepare(uow: Any) -> None:
        ctx = uow.session.sync_session.info.get(CONTEXT)
        if ctx is None or ctx.grant is not POLICY or ctx.actor is None or ctx.actor.user_id is None:
            return
        if not access_types():
            return
        ctx.data[STATE], ctx.data[REASONS] = await compute_plans_and_reasons(uow.session, ctx.actor)
    return prepare


def my_field_plans(session: Any) -> tuple[bool, dict[str, dict[str, str]]]:
    """(whether levels are checked, the actor's plans): not for the system or where no type declares access fields."""
    ctx = session.sync_session.info.get(CONTEXT)
    if ctx is None or ctx.grant is not POLICY or not access_types():
        return False, {}
    return True, ctx.data.get(STATE) or {}


def my_level(plans: Mapping[str, Mapping[str, str]], record_type: str, name: str) -> str:
    return plans.get(record_type, {}).get(name, "editable") if record_type in plans else "hidden"


# ── setting a level (§6.1) ────────────────────────────────────────────────────
def _invalid(record_type: str, name: str, message: str) -> BusinessError:
    return BusinessError("field_access.invalid", message, {"record_type": record_type, "field": name}, status_code=422)


async def set_level(session: Any, actor: Actor, kind: str, owner_id: int, record_type: str, name: str,
                    lv: str | None) -> bool:
    """One field's level on a role or a unit (None: Default). Checked: the type and field declare it, the level is
    one of LEVELS (masked only for a sensitive path), and your own level is at least the old and the new one.
    Returns whether anything changed."""
    rt = access_types().get(record_type)
    if rt is None:
        raise _invalid(record_type, name, f"{record_type!r} has no access fields")
    fields = access_fields_of(rt)
    if name not in fields:
        raise _invalid(record_type, name, f"{name!r} is not an access field of {rt.label}")
    if lv is not None and lv not in LEVELS:
        raise _invalid(record_type, name, f"a level is one of {', '.join(LEVELS)}")
    if lv == "masked" and not masked_allowed(rt, name):
        raise _invalid(record_type, name, f"{fields[name].label} is not sensitive: it cannot be masked")
    owner_col = FieldAccessLevel.role_ref if kind == "role" else FieldAccessLevel.org_unit_ref
    live = (await session.execute(select(FieldAccessLevel).where(
        owner_col == owner_id, FieldAccessLevel.record_type == record_type, FieldAccessLevel.field == name,
        FieldAccessLevel.revoked_at.is_(None)).with_for_update())).scalar_one_or_none()
    old = live.level if live is not None else None
    if old == lv:
        return False
    checked, plans = my_field_plans(session)
    if checked:
        yours = my_level(plans, record_type, name)
        top = max(RANK[old or fields[name].default], RANK[lv or fields[name].default])
        if RANK[yours] < top:
            raise BusinessError("field_access.escalation",
                                f"{rt.label} › {fields[name].label}: you see it {yours.replace('_', '-')} yourself, so "
                                f"you cannot set or change it beyond that",
                                {"fields": [{"record_type": record_type, "field": name, "yours": yours}]},
                                status_code=403)
    if live is not None:
        live.revoked_at, live.revoked_by, live.revoked_by_name = utc_now(), actor.user_id, actor.name
    if lv is not None:
        session.add(FieldAccessLevel(role_ref=owner_id if kind == "role" else None,
                                     org_unit_ref=owner_id if kind != "role" else None,
                                     record_type=record_type, field=name, level=lv))
    await session.flush()
    return True


async def owner_fields(session: Any, kind: str, owner_id: int) -> dict[str, dict[str, str]]:
    """A role's or a unit's own levels: {record type: {field: level}}."""
    col = FieldAccessLevel.role_ref if kind == "role" else FieldAccessLevel.org_unit_ref
    out: dict[str, dict[str, str]] = {}
    live = select(FieldAccessLevel).where(col == owner_id, FieldAccessLevel.revoked_at.is_(None))
    for r in (await session.execute(live.order_by(FieldAccessLevel.id))).scalars():
        out.setdefault(r.record_type, {})[r.field] = r.level
    return out


# ── granting (§6.2) and Login-as (§4.8) ──────────────────────────────────────
async def check_fields(session: Any, *, roles: Iterable[int] = (), units: Iterable[int] = (), code: str,
                       what: str) -> None:
    """Granting a role, giving a unit a role, adding a member: every level these roles and units would give (a role
    giving a type's read key: its setting or the default, Read-only at most without the write key; a unit's own
    setting) must not be above your own; else `code` (403) with the fields."""
    checked, plans = my_field_plans(session)
    roles, units = sorted(set(roles)), sorted(set(units))
    if not checked or not (roles or units):
        return
    by_role, by_unit = await owner_levels(session, roles, units)
    keys = {r: await keys_of_roles(session, [r]) for r in roles}
    bad: list[dict[str, str]] = []
    for key, rt in access_types().items():
        writes = any(rt.write is not None and rt.write in ks for ks in keys.values())
        for name, af in access_fields_of(rt).items():
            gives: list[str] = []
            for r, ks in keys.items():
                if rt.read in ks:
                    lv = by_role.get((r, key, name), af.default)
                    gives.append(lv if rt.write in ks or RANK[lv] <= RANK["read_only"] else "read_only")
            for u in units:
                if (u, key, name) in by_unit:
                    lv = by_unit[(u, key, name)]
                    gives.append(lv if writes or RANK[lv] <= RANK["read_only"] else "read_only")
            yours = my_level(plans, key, name)
            if any(RANK[g] > RANK[yours] for g in gives):
                bad.append({"record_type": key, "field": name, "yours": yours})
    if bad:
        types = access_types()
        words = ", ".join(f"{types[b['record_type']].label} › "
                          f"{access_fields_of(types[b['record_type']])[b['field']].label}" for b in bad)
        raise BusinessError(code, f"{what} shows or lets change fields you do not see or change yourself: {words}",
                            {"fields": bad}, status_code=403)


async def check_login_as_fields(session: Any, target: Actor) -> None:
    """Login-as (§4.8, F4): the target's plan, read and write side (the effective level), not above yours."""
    checked, plans = my_field_plans(session)
    if not checked:
        return
    theirs = await compute_plans(session, target)
    bad = []
    for key, rt in access_types().items():
        for name in access_fields_of(rt):
            t, y = my_level(theirs, key, name), my_level(plans, key, name)
            if RANK[t] > RANK[y]:
                bad.append({"record_type": key, "field": name})
    if bad:
        raise BusinessError("impersonation.field_escalation",
                            "this person sees or changes fields you do not see or change yourself",
                            {"fields": bad}, status_code=403)


# ── a person's levels and where they come from (the Access read) ─────────────
async def person_fields(session: Any, user_id: Any, here: frozenset[str]) -> dict[str, list[dict[str, Any]]]:
    """Per access type: each field with the person's level from here and each source giving the read or write key,
    with the level it gives and whether it counts from here."""
    types = access_types()
    if not types:
        return {}
    rows = await key_sources(session, user_id)
    by_role, by_unit = await owner_levels(session, {r.role_id for r in rows if r.role_id is not None},
                                          {r.org_unit_id for r in rows if r.kind == "org_unit"})
    out: dict[str, list[dict[str, Any]]] = {}
    for key, rt in types.items():
        fields = []
        for name, af in access_fields_of(rt).items():
            srcs = []
            for s in rows:
                side = "read" if s.key == rt.read else "write" if rt.write is not None and s.key == rt.write else None
                if side is None:
                    continue
                srcs.append({"key": side, "kind": s.kind, "role_label": s.role_label, "org_unit_name": s.org_unit_name,
                             "role_zone": s.role_zone, "counts_here": counts_from(s, here),
                             "level": source_level(s, rt, name, by_role, by_unit)})
            here_rows = [x for x in srcs if x["counts_here"]]
            lv = effective([x["level"] for x in here_rows if x["key"] == "read"],
                           [x["level"] for x in here_rows if x["key"] == "write"]) or "hidden"
            writes_here = any(x["key"] == "write" for x in here_rows)
            for x in srcs:
                x["words"] = source_words(x["key"], x["level"], writes_here)
            fields.append({"name": name, "label": af.label, "default": af.default, "level": lv, "sources": srcs})
        out[key] = fields
    return out
