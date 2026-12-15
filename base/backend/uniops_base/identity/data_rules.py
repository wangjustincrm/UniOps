"""Data access (P1.2, docs/design/p1-2-data-rules.md): the rules of roles and units, read per request into the data
filter's policy, and the screens' operations on them.

Slice 3: a block counts only inside its window (`valid_from` / `valid_until`, §5.2) and only from its zones (`zones`,
§5.3) — outside, it counts for nobody (an expired block stays, greyed, until an administrator retires it: N6); an
export block may carry a cap (`max_rows`, §3.4: the largest cap of the export blocks that count; a source with no cap
means no cap); a condition may name a field of a related record (one hop, §4: the related keys read once here).

- `RuleScopePolicy` is the data filter's installed policy (given by identity's MODULE). For a record type that opted
  in (`uniops_base.data_rules.DataRules`) a person sees the rows of their rules, and none without one (deny by
  default); every other type is unrestricted, as before. A statement on an opted-in type with no scope context is
  refused (`data_scope.missing`), whatever the no-context mode says.
- `prepare_rules` runs in every unit of work of a person (BaseApp → the unit of work's `prepare`): one statement for
  their key sources (`access.KEY_SOURCES`, the one place), one for the live rules of those sources, one for their
  units, one per tree an `under` names; then each opted-in type's condition is compiled once (§7). Nothing is kept
  across units of work: a rule changed, a role revoked or a unit left counts on the next request.
- Which rules count (§3.1): per source row that gives the type's read key and counts from this network — a role
  given to the person: the role's blocks; a role given by unit U: the role's blocks and U's; a key given directly: no
  rows. The person's rows are the OR over those sources. The read key still has to count (the gate: parent chain,
  features); without it, no rows.
- `DataRuleService`: the types and their fields (the editor is built from them), a role's or a unit's cells, setting
  a Read cell (retire the live blocks, add the new one — one change, with a reason), and the preview.
- Who may change a cell (§8): `identity.data_rules.manage`, every key of the role (on a unit: of the unit's roles),
  never a role you hold or a unit you are in (R1, `data_rule.self`), and, for the rows, either your own Read of that
  type is All from here, or the block is `all: [one of your own blocks, verbatim, …]` (`data_rule.escalation`).
  Retiring a block needs the same as adding it.
- `opt_in(session, record_type)`: what a migration runs when a type opts in — every role giving the read key gets
  All on Read, once (§3.2, Q5), so nothing changes on day one.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select

from uniops_base.actors import Actor
from uniops_base.authorization import authorize, requires
from uniops_base.clock import clock, utc_now
from uniops_base.data_filter import CONTEXT, POLICY, Specification
from uniops_base.data_rules import (
    ACTIONS,
    FALSE,
    LIVE_ACTIONS,
    Bindings,
    Cond,
    RuleField,
    action_key,
    all_of,
    any_of,
    Broken,
    compile_block,
    fields_of,
    related_atoms,
    related_cond,
    related_key,
    rule_types,
    state_fields,
    tree_ids_named,
    tree_type,
    validate,
    variables_for,
)
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.models import (DataRule, DataRuleOptIn, OrgUnit, OrgUnitMember, OrgUnitRole, Role,
                                         RolePermission, User)
from uniops_base.identity.org_units import actor_is_in_subtree, check_holds, keys_of_roles
from uniops_base.identity.permissions import DATA_RULES_MANAGE, DATA_RULES_READ, USERS_READ
from uniops_base.permissions import PermissionDefinitions
from uniops_base.records import RecordType
from uniops_base.services import Service

STATE = "data_rules"  # ScopeContext.data key
DENY = Specification("data rules: no rows", lambda c: FALSE.where(c), lambda r: False)  # noqa: ARG005
MAX_CHOICES = 500


class RuleScopePolicy:
    """The data filter's policy once identity is a module: see the module."""
    name = "data_rules"

    def grant(self, actor: Actor) -> Any:  # noqa: ARG002
        return POLICY

    def spec(self, ctx: Any, record_type: str) -> Specification | None:
        return self.action_spec(ctx, record_type, "read")

    def action_spec(self, ctx: Any, record_type: str, action: str) -> Specification | None:
        """The rows of `action` (§3.3: write / delete / export are each at most read, by construction)."""
        if record_type not in rule_types():
            return None
        state: RuleState | None = ctx.data.get(STATE) if ctx is not None else None
        if state is None:  # not read for this unit of work: fail closed
            return DENY
        cond = state.conds.get((record_type, action), FALSE)
        if cond.const is True:
            return None  # All: no WHERE at all
        if cond.const is False:
            return DENY
        return Specification(f"data rules of {record_type} ({action})", cond.where, cond.admits)

    def state_fields(self, record_type: str) -> frozenset[str]:
        rt = rule_types().get(record_type)
        return state_fields(rt) if rt is not None else frozenset()

    def requires_context(self, record_type: str) -> bool:
        return record_type in rule_types()

    def action_words(self, ctx: Any, record_type: str, action: str) -> list[str]:
        """The names of the person's blocks that narrow `action` (what a refusal says: "your Edit rows: While
        Active")."""
        state: RuleState | None = ctx.data.get(STATE) if ctx is not None else None
        return state.words.get((record_type, action), []) if state is not None else []

    def export_cap(self, ctx: Any, record_type: str) -> int | None:
        """The most rows one export of the type may hold for this person (§3.4; None: no cap)."""
        state: RuleState | None = ctx.data.get(STATE) if ctx is not None else None
        return state.caps.get(record_type) if state is not None else None


POLICY_INSTANCE = RuleScopePolicy()


@dataclass
class RuleState:
    """A person's data rules for one unit of work: per (opted-in type, action) the compiled rows, whether they are All,
    and the blocks they may hand on (§8): for read their own read blocks; for another action, per source, its read
    blocks when the source has no block of that action ("Same as read"), or its action blocks when its read is All
    (then they are exactly its rows) — a source that narrows a partial read is not handed on (conservative)."""
    bindings: Bindings
    conds: dict[tuple[str, str], Cond] = field(default_factory=dict)
    own_blocks: dict[tuple[str, str], list[dict[str, Any]]] = field(default_factory=dict)
    caps: dict[str, int | None] = field(default_factory=dict)  # per type: the export cap (§3.4; None: none)
    # per (type, action other than read): the names of the blocks that narrow it (a refusal's words, UX round 2 H3)
    words: dict[tuple[str, str], list[str]] = field(default_factory=dict)

    def is_all(self, record_type: str, action: str = "read") -> bool:
        return self.conds.get((record_type, action), FALSE).const is True

    def own(self, record_type: str, action: str = "read") -> list[dict[str, Any]]:
        return self.own_blocks.get((record_type, action), [])


def _day_start(day: Any) -> Any:
    return clock().at(day, time(0))


def counts_now(b: Any, zones: Iterable[str], now: datetime | None = None) -> bool:
    """Whether a stored block counts for this request: inside its window (§5.2) and from one of its zones (§5.3)."""
    now = now or clock().now()
    if b.valid_from is not None and now < b.valid_from:
        return False
    if b.valid_until is not None and now >= b.valid_until:
        return False
    return b.zones is None or bool(set(b.zones) & set(zones))


def limits_of(b: Any) -> dict[str, Any]:
    """A block's limits as the no-escalation test reads them (a stored block or a block about to be)."""
    get = b.get if isinstance(b, dict) else (lambda k: getattr(b, k))
    return {"valid_until": get("valid_until"), "zones": get("zones"), "max_rows": get("max_rows")}


def within(new: Mapping[str, Any], mine: Mapping[str, Any], action: str) -> bool:
    """§8: a block's limits may only narrow the limits of the grantor's block it comes from — a window that does not
    outlast it, zones among its zones, a cap no bigger (export)."""
    if mine.get("valid_until") is not None and (new.get("valid_until") is None
                                               or new["valid_until"] > mine["valid_until"]):
        return False
    if mine.get("zones") is not None and (not new.get("zones") or not set(new["zones"]) <= set(mine["zones"])):
        return False
    return not (action == "export" and mine.get("max_rows") is not None
                and (new.get("max_rows") is None or new["max_rows"] > mine["max_rows"]))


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
            b.related[key] = frozenset((await session.execute(q)).scalars().all())


async def _my_units(session: Any, user_id: uuid.UUID) -> list[int]:
    return list((await session.execute(
        select(OrgUnit.id).join(OrgUnitMember, OrgUnitMember.org_unit_ref == OrgUnit.id)
        .join(User, User.id == OrgUnitMember.user_ref)
        .where(User.user_id == user_id, OrgUnitMember.revoked_at.is_(None), OrgUnit.active)
        .order_by(OrgUnit.id))).scalars().all())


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
        paths = dict((await session.execute(select(t.c.id, t.c.path).where(t.c.id.in_(ids)))).all())
        if not paths:
            out[key] = {}
            continue
        nodes = (await session.execute(select(t.c.id, t.c.path).where(
            or_(*(t.c.path.startswith(p, autoescape=True) for p in set(paths.values())))))).all()
        out[key] = {i: frozenset(n for n, path in nodes if path.startswith(p)) for i, p in paths.items()}
    return out


def _source_blocks(s: Any, by_role: Mapping[tuple[int, str, str], list[DataRule]],
                   by_unit: Mapping[tuple[int, str, str], list[DataRule]], key: str, action: str) -> list[DataRule]:
    """A source's blocks for (type, action): a role given directly — the role's; a role given by unit U — the role's
    and U's (§3.1)."""
    out = list(by_role.get((s.role_id, key, action), [])) if s.role_id is not None else []
    if s.kind == "org_unit":
        out += by_unit.get((s.org_unit_id, key, action), [])
    return out


async def read_state(session: Any, actor: Actor, gate: Callable[..., Any] | None) -> RuleState:
    """The person's rules for this request (see the module)."""
    types = rule_types()
    zones = actor.network.zones if actor.network is not None else frozenset()
    wanted = {action_key(rt, a) for rt in types.values() for a in ACTIONS} - {None}
    rows = [r for r in await key_sources(session, actor.user_id) if r.key in wanted and counts_from(r, zones)]
    held_keys: dict[str, bool] = {}
    for k in sorted(wanted):
        held_keys[k] = gate is None or bool(await gate(session, actor, k))
    role_ids = {r.role_id for r in rows if r.role_id is not None}
    unit_ids = {r.org_unit_id for r in rows if r.kind == "org_unit"}
    blocks: list[DataRule] = []
    if role_ids or unit_ids:
        blocks = list((await session.execute(select(DataRule).where(
            DataRule.revoked_at.is_(None), DataRule.record_type.in_(list(types)),
            or_(DataRule.role_ref.in_(role_ids), DataRule.org_unit_ref.in_(unit_ids))).order_by(DataRule.id)))
            .scalars().all())
    mine = await _my_units(session, actor.user_id)
    named: dict[str, set[int]] = defaultdict(set)
    named["identity.org_unit"].update(mine)
    named["identity.org_unit"].update(unit_ids)
    by_role: dict[tuple[int, str, str], list[DataRule]] = defaultdict(list)
    by_unit: dict[tuple[int, str, str], list[DataRule]] = defaultdict(list)
    for b in blocks:
        rt = types[b.record_type]
        for tree, ids in tree_ids_named(b.condition, fields_of(rt)).items():
            named[tree].update(ids)
        if b.role_ref is not None:
            by_role[(b.role_ref, b.record_type, b.action)].append(b)
        else:
            by_unit[(b.org_unit_ref, b.record_type, b.action)].append(b)
    subtrees: dict[str, dict[int, frozenset[int]]] = {}
    if types:
        any_rt = next(iter(types.values()))
        subtrees = await read_subtrees(session, any_rt, named)
    base = Bindings(actor.user_id, tuple(mine), (), clock().today(), subtrees, _day_start)
    now = clock().now()
    counting = {b.id for b in blocks if counts_now(b, zones, now)}
    for key, rt in types.items():
        await read_related(session, rt, [b.condition for b in blocks if b.id in counting and b.record_type == key
                                         and b.mode == "conditions"], base)
    state = RuleState(base)

    def compiled(blks: list[DataRule], rt: RecordType, b: Bindings) -> list[Cond]:
        return [compile_block(x.mode, x.condition, rt, b) for x in blks if x.id in counting]

    def out(blks: list[DataRule]) -> list[dict[str, Any]]:
        return [{"mode": x.mode, "condition": x.condition, **limits_of(x)} for x in blks if x.id in counting]

    unlimited = object()
    for key, rt in types.items():
        read_held = held_keys.get(rt.read, False)
        for action in ACTIONS:
            akey = action_key(rt, action)
            conds: list[Cond] = []
            own: list[dict[str, Any]] = []
            caps: list[Any] = []
            words: list[str] = []
            if akey is not None and read_held and held_keys.get(akey, False):
                for s in (r for r in rows if r.key == akey):
                    b = base.for_source([s.org_unit_id] if s.kind == "org_unit" else [])
                    reads = _source_blocks(s, by_role, by_unit, key, "read")
                    read_s = any_of(compiled(reads, rt, b))
                    if action == "read":
                        conds.append(read_s)
                        own += out(reads)
                        continue
                    acts = _source_blocks(s, by_role, by_unit, key, action)
                    if not acts:  # "Same as read" (a block outside its window or zone is still a block: not this)
                        conds.append(read_s)
                        own += out(reads)
                        if read_s.const is not False:
                            caps.append(unlimited)
                    else:
                        given = all_of([read_s, any_of(compiled(acts, rt, b))])
                        words += [("None" if x.mode == "none" else x.label or "a condition") for x in acts
                                  if x.id in counting and x.mode != "all"]
                        conds.append(given)
                        if read_s.const is True:
                            own += out(acts)
                        if given.const is not False:  # §3.4: the largest cap of the blocks that count; none: no cap
                            live = [x for x in acts if x.id in counting and x.mode in ("conditions", "all")]
                            caps += [unlimited if x.max_rows is None else x.max_rows for x in live]
            state.conds[(key, action)] = any_of(conds)
            state.own_blocks[(key, action)] = own
            state.words[(key, action)] = list(dict.fromkeys(words))
            if action == "export":
                state.caps[key] = None if not caps or unlimited in caps else max(caps)
    return state


def prepare_rules(app: Any) -> Callable[[Any], Any]:
    """The unit of work's `prepare` identity's MODULE gives BaseApp: the person's rules, once per unit of work."""
    async def prepare(uow: Any) -> None:
        ctx = uow.session.sync_session.info.get(CONTEXT)
        if ctx is None or ctx.grant is not POLICY or ctx.actor is None or ctx.actor.user_id is None:
            return
        if not rule_types():
            return
        ctx.data[STATE] = await read_state(uow.session, ctx.actor, uow.permissions)
    return prepare


async def opt_in(session: Any, record_type: str) -> bool:
    """A record type opts in (§3.2): every active role whose live grants give its read key gets All on Read, written
    by whoever runs it (SYSTEM in a migration, reason "opted in"); once — False when it had opted in already."""
    rt = rule_types().get(record_type)
    if rt is None:
        raise ValueError(f"{record_type!r} has not opted in to data rules (no rule_fields)")
    if await session.get(DataRuleOptIn, record_type) is not None:
        return False
    roles = (await session.execute(select(Role.id).join(RolePermission, RolePermission.role_ref == Role.id).where(
        Role.active, RolePermission.revoked_at.is_(None), RolePermission.permission_key == rt.read)
        .order_by(Role.id))).scalars().all()
    session.info["audit_reason"] = "opted in"
    session.add_all(DataRule(role_ref=r, record_type=record_type, action="read", mode="all") for r in roles)
    session.add(DataRuleOptIn(record_type=record_type, opted_in_at=utc_now(), roles_seeded=len(roles)))
    await session.flush()
    return True


# ── no escalation (§8) ──────────────────────────────────────────────────────
def admissible(state: RuleState | None, key: str, mode: str, condition: Any, action: str = "read",
               limits: Mapping[str, Any] | None = None) -> bool:
    """§8 rows, per (type, action): your own cell is All from here (an All block of yours), or the block is (all: [one
    of yours, verbatim, …]) — and its limits only narrow that block's (`within`: window, zones, cap). A `none` block of
    an action other than read gives nothing (it only narrows read): always."""
    if state is None:
        return False
    if mode == "none" and action != "read":
        return True
    limits = limits or {}
    own = state.own(key, action)
    if state.is_all(key, action) and any(within(limits, b, action) for b in own if b["mode"] == "all"):
        return True
    if mode != "conditions" or not isinstance(condition, dict):
        return False
    parts = condition.get("all") if set(condition) == {"all"} else None
    return any(within(limits, b, action) for b in own if b["mode"] == "conditions"
               and (b["condition"] == condition or (isinstance(parts, list) and b["condition"] in parts)))


def _grantor(session: Any) -> tuple[bool, RuleState | None]:
    """(whether the rows are checked, the grantor's rules): not for the system or a session without a person, nor
    where no type opted in."""
    ctx = session.sync_session.info.get(CONTEXT)
    if ctx is None or ctx.grant is not POLICY or not rule_types():
        return False, None
    return True, ctx.data.get(STATE)


async def check_rows(session: Any, *, roles: Iterable[int] = (), units: Iterable[int] = (), code: str,
                     what: str) -> None:
    """§3.7 / §8.4: granting a role, giving a unit a role, adding a member — every live block those roles and units
    carry must be one the grantor may hand on (their own cell All, or a verbatim narrowing of their own); else `code`
    (403) with the (type, action) cells refused."""
    checked, state = _grantor(session)
    roles, units = sorted(set(roles)), sorted(set(units))
    if not checked or not (roles or units):
        return
    blocks = (await session.execute(select(DataRule).where(
        DataRule.revoked_at.is_(None), DataRule.record_type.in_(list(rule_types())),
        or_(DataRule.role_ref.in_(roles), DataRule.org_unit_ref.in_(units))))).scalars().all()
    bad = sorted({(b.record_type, b.action) for b in blocks
                  if not admissible(state, b.record_type, b.mode, b.condition, b.action, limits_of(b))})
    if bad:
        labels = ", ".join(f"{rule_types()[t].label} ({a})" for t, a in bad)
        raise BusinessError(code, f"{what} gives rows you do not see yourself: {labels}",
                            {"cells": [{"record_type": t, "action": a} for t, a in bad]}, status_code=403)


async def check_login_as_rows(session: Any, target: Actor) -> None:
    """§3.7: Login-as shows what the target sees — for every opted-in type where the target sees any row, the real
    person's own View must be All (from this network); else `impersonation.data_escalation` with the record types."""
    checked, state = _grantor(session)
    if not checked:
        return
    theirs = await read_state(session, target, None)
    bad = sorted(k for k in rule_types() if theirs.conds.get((k, "read"), FALSE).const is not False
                 and (state is None or not state.is_all(k)))
    if bad:
        raise BusinessError("impersonation.data_escalation", "this person sees rows you do not see yourself",
                            {"record_types": bad}, status_code=403)


# ── the screens' operations ─────────────────────────────────────────────────
def _invalid(problems: list[dict[str, str]]) -> BusinessError:
    first = problems[0]
    where = f" at {first['path']}" if first["path"] else ""
    return BusinessError("data_rule.invalid", f"this condition cannot be stored{where}: {first['problem']}",
                         {"problems": problems}, status_code=422)


def _last_day(until: datetime | None) -> date | None:
    """A window's end as its last business day (stored: the start of the next day)."""
    return None if until is None else clock().to_business(until - timedelta(microseconds=1)).date()


def _block_out(b: DataRule) -> dict[str, Any]:
    """A block as the screens show it: its rows, its limits (the window also as business days: from, until —
    inclusive), and where the window stands now ("pending": not started; "expired": counts for nobody, N6)."""
    now = clock().now()
    status = "pending" if b.valid_from is not None and now < b.valid_from else \
        "expired" if b.valid_until is not None and now >= b.valid_until else "active"
    until = _last_day(b.valid_until)
    return {"id": b.id, "mode": b.mode, "condition": b.condition, "label": b.label, "created_at": b.created_at,
            "created_by_name": b.created_by_name, "revoked_at": b.revoked_at, "revoked_by_name": b.revoked_by_name,
            "zones": list(b.zones) if b.zones is not None else None, "max_rows": b.max_rows,
            "valid_from": b.valid_from, "valid_until": b.valid_until,
            "valid_from_day": clock().to_business(b.valid_from).date().isoformat() if b.valid_from else None,
            "valid_until_day": until.isoformat() if until else None,
            "days_left": (until - clock().today()).days if until is not None else None, "status": status}


class DataRuleService(Service):
    """Data access tables (see the module)."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions, zone_names: Iterable[str] = ()) -> None:
        super().__init__(uow)
        self.definitions = definitions
        self.zone_names = frozenset(zone_names)  # what a block's zones may name (§5.3)

    # ── what the editor is built from ──
    def _type(self, key: str) -> RecordType:
        rt = rule_types().get(key)
        if rt is None:
            raise BusinessError("data_rule.type_unknown", f"{key!r} has no data access rules", status_code=404)
        return rt

    def _label(self, key: str | None) -> str | None:
        d = self.definitions.get(key) if key else None
        return d.label if d else key

    async def _tree_choices(self, rt: RecordType, rf: RuleField) -> list[dict[str, Any]]:
        tree = tree_type(rt, rf.tree)
        if tree is None:
            return []
        t = tree.model.__table__
        label = t.c.name if "name" in t.c else t.c.id
        rows = (await self.s.execute(select(t.c.id, label, t.c.path, t.c.depth).order_by(t.c.path)
                                     .limit(MAX_CHOICES))).all()
        return [{"value": r[0], "label": str(r[1]), "depth": r[3]} for r in rows]

    async def _people(self) -> list[dict[str, Any]]:
        rows = (await self.s.execute(select(User.user_id, User.display_name).where(User.active)
                                     .order_by(User.display_name).limit(MAX_CHOICES))).all()
        return [{"value": str(u), "label": n} for u, n in rows]

    @requires(DATA_RULES_READ)
    async def types(self) -> list[dict[str, Any]]:
        out = []
        people: list[dict[str, Any]] | None = None
        for key, rt in sorted(rule_types().items()):
            fields = []
            for name, rf in fields_of(rt).items():
                choices: list[dict[str, Any]] = [{"value": c, "label": lbl} for c, lbl in rf.choices]
                if rf.kind == "tree":
                    choices = await self._tree_choices(rt, rf)
                elif rf.kind == "person":
                    people = people if people is not None else await self._people()
                    choices = people
                fields.append({"name": name, "label": rf.label, "kind": rf.kind, "tree": rf.tree, "role": rf.role,
                               "through": rf.through.target if rf.through else None,
                               "ops": sorted(rf.ops), "choices": choices,
                               "variables": [{"name": v.name, "label": v.label, "many": v.many, "ops": sorted(v.ops)}
                                             for v in variables_for(rf)]})
            out.append({"key": key, "label": rt.label, "module": key.split(".")[0],
                        "actions": [{"action": a, "key": action_key(rt, a), "key_label": self._label(action_key(rt, a)),
                                     "live": True} for a in ACTIONS],
                        "fields": fields})
        return out

    # ── a role's or a unit's cells ──
    async def _owner(self, kind: str, owner_id: int, *, lock: bool = False) -> Any:
        model = Role if kind == "role" else OrgUnit
        q = select(model).where(model.id == owner_id)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        row = (await self.s.execute(q)).scalar_one_or_none()
        if row is None:
            raise NotFound(model.__name__, owner_id)
        return row

    async def _gives(self, kind: str, owner: Any) -> set[str]:
        """The keys the owner gives: a role's live keys; a unit's own roles' live keys (its cells refine those)."""
        if kind == "role":
            return await keys_of_roles(self.s, [owner.id]) if owner.active else set()
        roles = (await self.s.execute(select(OrgUnitRole.role_ref).join(Role, Role.id == OrgUnitRole.role_ref).where(
            OrgUnitRole.org_unit_ref == owner.id, OrgUnitRole.revoked_at.is_(None), Role.active))).scalars().all()
        return await keys_of_roles(self.s, roles)

    def _owned(self, kind: str, owner_id: int) -> Any:
        return DataRule.role_ref == owner_id if kind == "role" else DataRule.org_unit_ref == owner_id

    @requires(DATA_RULES_READ)
    async def cells(self, kind: str, owner_id: int) -> dict[str, Any]:
        owner = await self._owner(kind, owner_id)
        gives = await self._gives(kind, owner)
        rows = (await self.s.execute(select(DataRule).where(self._owned(kind, owner_id))
                                     .order_by(DataRule.created_at.desc(), DataRule.id.desc()))).scalars().all()
        out = []
        for key, rt in sorted(rule_types().items()):
            for action in ACTIONS:
                k = action_key(rt, action)
                mine = [r for r in rows if r.record_type == key and r.action == action]
                out.append({"record_type": key, "action": action, "key": k, "key_label": self._label(k),
                            "gives_key": k in gives,
                            "blocks": [_block_out(b) for b in mine if b.revoked_at is None],
                            "history": [_block_out(b) for b in mine]})
        return {"owner": kind, "owner_id": owner.id, "owner_label": owner.label if kind == "role" else owner.name,
                "owner_active": owner.active, "cells": out}

    def _state(self) -> RuleState | None:
        ctx = self.s.sync_session.info.get(CONTEXT)
        return ctx.data.get(STATE) if ctx is not None else None

    def _admissible(self, key: str, mode: str, condition: Any, action: str = "read",
                    limits: Mapping[str, Any] | None = None) -> bool:
        return admissible(self._state(), key, mode, condition, action, limits)

    async def _may_change(self, kind: str, owner: Any) -> None:
        if kind == "role":
            mine = await key_sources(self.s, self.actor.user_id)
            if any(r.role_id == owner.id for r in mine):
                raise BusinessError("data_rule.self",
                                    "you hold this role: another administrator changes its data access",
                                    status_code=403)
            await check_holds(self, await self._gives(kind, owner), "data_rule.key_escalation",
                              "changing what this role gives")
        else:
            if await actor_is_in_subtree(self.s, self.actor, owner):
                raise BusinessError("data_rule.self",
                                    "you are in this unit: another administrator changes its data access",
                                    status_code=403)
            await check_holds(self, await self._gives(kind, owner), "data_rule.key_escalation",
                              "changing what this unit gives")

    def _checked(self, record_type: str, action: str, mode: str) -> RecordType:
        """Read: all / conditions / none (no block). Write, delete, export: same (no block: "Same as read") /
        conditions (narrows read) / none (a block that gives nothing); never all — they are at most read (§3.3)."""
        rt = self._type(record_type)
        if action not in LIVE_ACTIONS:
            raise BusinessError("data_rule.action_unknown", f"{action}: read, write, delete or export",
                                status_code=422)
        modes = ("all", "conditions", "none") if action == "read" else ("same", "conditions", "none")
        if mode not in modes:
            raise BusinessError("data_rule.invalid", f"{action}: the mode is one of {', '.join(modes)}"
                                + ("" if action == "read" else " (it is at most what read shows: Same as read)"),
                                status_code=422)
        return rt

    @requires(DATA_RULES_MANAGE)
    async def set_cell(self, kind: str, owner_id: int, record_type: str, action: str, mode: str,
                       condition: Any, reason: str, blocks: list[Any] | None = None) -> dict[str, Any]:
        """A cell's new state: the live blocks retired and, unless `none` / `same`, the new blocks added — one
        change."""
        self._checked(record_type, action, mode)
        if not reason.strip():
            raise BusinessError("data_rule.reason_required", "say why", status_code=422)
        owner = await self._owner(kind, owner_id, lock=True)
        await self.apply_cell(kind, owner, record_type, action, mode, condition, blocks)
        self.audit_reason(reason.strip())
        await self.s.flush()
        return await self.cells(kind, owner_id)

    def _blocks(self, rt: RecordType, action: str, mode: str, condition: Any,
                blocks: list[Any] | None) -> list[dict[str, Any]]:
        """The cell's new blocks as stored: `blocks` (each a condition and its limits), or the one `condition` (no
        limits); all: one block, no condition; none / same: none. Each condition validated, each limit checked: zones
        among the configured ones, a window not over before today, a cap only on export (§3.4, §5.2, §5.3)."""
        if blocks is None:
            blocks = [{"condition": condition}] if mode in ("all", "conditions") else []
        elif condition is not None:
            raise BusinessError("data_rule.invalid", "a condition, or blocks: not both", status_code=422)
        blocks = [b if isinstance(b, dict) else b.model_dump() for b in blocks]
        if mode == "same" and action == "export" and blocks:  # Same as View with a cap (§3.4): one block, a cap only
            b = blocks[0]
            if len(blocks) != 1 or b.get("max_rows") is None or any(b.get(k) for k in ("condition", "zones",
                                                                                        "valid_from", "valid_until")):
                raise BusinessError("data_rule.invalid", "same: at most one block, with a cap only", status_code=422)
        elif mode in ("none", "same") and blocks:
            raise BusinessError("data_rule.invalid", f"{mode}: no blocks", status_code=422)
        if mode == "all" and len(blocks) != 1:
            raise BusinessError("data_rule.invalid", "all: one block (its limits)", status_code=422)
        if mode == "conditions" and not blocks:
            raise BusinessError("data_rule.invalid", "conditions: at least one block", status_code=422)
        out = []
        today = clock().today()
        for i, b in enumerate(blocks):
            cond = b.get("condition")
            if mode == "conditions":
                problems = validate(cond, fields_of(rt))
                if problems:
                    raise _invalid([{**x, "path": f"blocks.{i}" + (f".{x['path']}" if x["path"] else "")}
                                    for x in problems])
            elif cond is not None:
                raise BusinessError("data_rule.invalid", f"{mode}: no condition", status_code=422)
            zones = b.get("zones")
            if zones is not None:
                zones = sorted(set(zones))
                unknown = [z for z in zones if z not in self.zone_names]
                if not zones or unknown:
                    raise BusinessError("data_rule.invalid", "zones: one or more of the configured network zones"
                                        + (f" (not: {', '.join(unknown)})" if unknown else ""),
                                        {"zones": unknown}, status_code=422)
            start, end = b.get("valid_from"), b.get("valid_until")
            start = date.fromisoformat(start) if isinstance(start, str) else start
            end = date.fromisoformat(end) if isinstance(end, str) else end
            if end is not None and end < today:
                raise BusinessError("data_rule.invalid", "the window ends before today", status_code=422)
            if start is not None and end is not None and start > end:
                raise BusinessError("data_rule.invalid", "the window starts after it ends", status_code=422)
            cap = b.get("max_rows")
            if cap is not None and (action != "export" or isinstance(cap, bool) or not isinstance(cap, int)
                                    or not 1 <= cap <= 1_000_000):
                raise BusinessError("data_rule.invalid", "a cap: a whole number of rows (1 to 1,000,000), on Export "
                                    "only", status_code=422)
            label = b.get("label")
            out.append({"condition": cond if mode == "conditions" else None, "zones": zones, "max_rows": cap,
                        "valid_from": clock().at(start, time(0)) if start else None,
                        "valid_until": clock().at(end + timedelta(days=1), time(0)) if end else None,
                        "label": (label or "").strip()[:255] or None})
        return out

    async def apply_cell(self, kind: str, owner: Any, record_type: str, action: str, mode: str,
                         condition: Any, blocks: list[Any] | None = None) -> None:
        """The cell change itself, every rule checked, on an owner the caller has locked; the caller holds
        `identity.data_rules.manage`, gives the reason and flushes (one cell here, or many in the role screen's one
        change: role_access.py)."""
        rt = self._checked(record_type, action, mode)
        new = self._blocks(rt, action, mode, condition, blocks)
        if not owner.active:
            raise BusinessError("data_rule.owner_inactive", "a retired role or an archived unit is not changed",
                                status_code=409)
        await self._may_change(kind, owner)
        live = (await self.s.execute(select(DataRule).where(
            self._owned(kind, owner.id), DataRule.record_type == record_type, DataRule.action == action,
            DataRule.revoked_at.is_(None)).with_for_update())).scalars().all()
        wider = [b.id for b in live if not self._admissible(record_type, b.mode, b.condition, action, limits_of(b))]
        if mode == "same":  # back to read's rows: every read block of the owner must be one you may hand on
            reads = (await self.s.execute(select(DataRule).where(
                self._owned(kind, owner.id), DataRule.record_type == record_type, DataRule.action == "read",
                DataRule.revoked_at.is_(None)))).scalars().all()
            cap = {"max_rows": new[0]["max_rows"]} if new else {}
            if (live or new) and not all(self._admissible(record_type, b.mode, b.condition, action,
                                                          {**limits_of(b), **cap}) for b in reads):
                wider.append(0)
        elif mode == "none" and action != "read":
            pass
        else:
            wider += [0 for b in new if not self._admissible(record_type, mode, b["condition"], action, b)]
        if wider:
            raise BusinessError("data_rule.escalation",
                                "you see only part of these rows: start from one of your own rules "
                                "(All of: your rule, and more conditions)", {"blocks": wider}, status_code=403)
        now = utc_now()
        for b in live:
            b.revoked_at, b.revoked_by, b.revoked_by_name = now, self.actor.user_id, self.actor.name
        owned = {"role_ref": owner.id if kind == "role" else None,
                 "org_unit_ref": owner.id if kind == "org_unit" else None}
        if mode == "none" and action != "read":
            self.s.add(DataRule(**owned, record_type=record_type, action=action, mode="none", condition=None))
        for b in new:  # "same" with a cap is stored as an All block (read AND all = read) carrying the cap
            self.s.add(DataRule(**owned, record_type=record_type, action=action, mode="all" if mode == "same" else mode,
                                **b))

    @requires(DATA_RULES_READ)
    async def preview(self, kind: str, owner_id: int, record_type: str, mode: str, condition: Any,
                      for_user: int | None = None, action: str = "read") -> dict[str, Any]:
        """How many of the rows you can see this block shows (it is always intersected with your own Read: the
        session's filter applies to both counts) — "as you", or `for_user`: for a person (a holder of the role or a
        member of the unit), with their id and units as "Me" and "My units". For a person needs
        `identity.users.read` and holding every key they hold (`data_rule.preview_escalation`: not a window onto
        someone stronger). `source.org_unit` is the unit itself for a unit's cell, and the units that give the role for
        a role's.

        Edit, Delete and Export (UX round 2 H2): the block counts inside the owner's View rows (an action only narrows
        View), and is counted against the rows the person sees — for a person, their own View (every source); as you,
        yours: "Eve may edit 19 of the 24 rows she sees"."""
        rt = self._type(record_type)
        owner = await self._owner(kind, owner_id)
        if mode == "conditions":
            problems = validate(condition, fields_of(rt))
            if problems:
                raise _invalid(problems)
        state = self._state()
        if kind == "org_unit":
            sources = [owner.id]
        else:
            sources = list((await self.s.execute(select(OrgUnitRole.org_unit_ref).where(
                OrgUnitRole.role_ref == owner.id, OrgUnitRole.revoked_at.is_(None)))).scalars().all())
        base = state.bindings if state is not None else Bindings(self.actor.user_id, (), (), clock().today(), {},
                                                                     _day_start)
        who, person_actor = None, None
        if for_user is not None:
            await authorize(self.uow, USERS_READ)
            person = (await self.s.execute(select(User).where(User.id == for_user))).scalar_one_or_none()
            if person is None:
                raise NotFound("User", for_user)
            await check_holds(self, {r.key for r in await key_sources(self.s, person.user_id)},
                              "data_rule.preview_escalation", "previewing for this person")
            base = Bindings(person.user_id, tuple(await _my_units(self.s, person.user_id)), (), base.today, {},
                            _day_start)
            who = person.display_name
            person_actor = Actor(person.user_id, person.display_name, network=self.actor.network)
        named = defaultdict(set, {k: set(v) for k, v in tree_ids_named(condition, fields_of(rt)).items()} if
                            mode == "conditions" else {})
        named["identity.org_unit"].update(sources)
        named["identity.org_unit"].update(base.org_units)
        b = Bindings(base.user_id, base.org_units, tuple(sources), base.today, await read_subtrees(self.s, rt, named),
                     _day_start)
        reads: list[DataRule] = []
        if action != "read":
            zones = self.actor.network.zones if self.actor.network is not None else frozenset()
            reads = [x for x in (await self.s.execute(select(DataRule).where(
                self._owned(kind, owner.id), DataRule.record_type == record_type, DataRule.action == "read",
                DataRule.revoked_at.is_(None)))).scalars().all() if counts_now(x, zones)]
            for x in reads:
                for tree, ids in tree_ids_named(x.condition, fields_of(rt)).items():
                    named[tree].update(ids)
            b.subtrees = await read_subtrees(self.s, rt, named)
        await read_related(self.s, rt, ([condition] if mode == "conditions" else [])
                           + [x.condition for x in reads if x.mode == "conditions"], b)
        cond = compile_block(mode, condition, rt, b)
        model = rt.model
        within: Cond | None = None
        if action != "read":  # an action narrows View: the owner's View rows AND the block
            cond = all_of([any_of(compile_block(x.mode, x.condition, rt, b) for x in reads), cond])
            if person_actor is not None:  # counted against what the person sees
                within = (await read_state(self.s, person_actor, None)).conds.get((record_type, "read"), FALSE)
        q = select(func.count()).select_from(model)
        total = await self.s.scalar(q.where(within.where(model)) if within is not None else q)
        both = all_of([within, cond]) if within is not None else cond
        shown = await self.s.scalar(q.where(both.where(model)))
        return {"rows": int(shown or 0), "of": int(total or 0), "for": who, "action": action,
                "within": None if action == "read" else "theirs" if within is not None else "yours"}
