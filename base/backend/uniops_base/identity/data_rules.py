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
- A transition with criteria of its own (`move:<workflow>.<transition>`, components.md §4) is one more action. Its rows
  are the person's Edit rows AND, over the sources that give the transition's key, the OR of their blocks for it; a
  source without one adds no limit, so with no rule at all it is the Edit cell alone.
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
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select

from uniops_base.network import RequestNetwork
from uniops_base.actors import Actor
from uniops_base.authorization import authorize, requires
from uniops_base.clock import clock, utc_now
from uniops_base.data_filter import CONTEXT, POLICY, Specification
from uniops_base.data_rules import (
    ACTIONS,
    FALSE,
    TRUE,
    ORG_UNIT_TREE,
    Bindings,
    Cond,
    RuleField,
    action_key,
    action_words,
    actions_of,
    all_of,
    any_of,
    Broken,
    compile_block,
    fields_of,
    is_move,
    moves_of,
    OP_WORDS,
    _literal,
    _operand,
    related_atoms,
    related_cond,
    related_key,
    related_type,
    tree_named,
    variable,
    why_not,
    rule_types,
    state_fields,
    tree_ids_named,
    tree_type,
    unit_attributes,
    validate,
    variables_for,
    variables_named,
)
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.models import (DataRule, DataRuleOptIn, OrgUnit, OrgUnitAttribute, OrgUnitManager,
                                         OrgUnitMember, OrgUnitRole, Role, RolePermission, User)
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

    def action_blocks(self, ctx: Any, record_type: str, action: str) -> list[dict[str, Any]]:
        """The person's blocks that narrow `action` ({mode, label, condition}): what a refusal to the person says in
        their own words (UX round 3 H1)."""
        state: RuleState | None = ctx.data.get(STATE) if ctx is not None else None
        return state.narrowing.get((record_type, action), []) if state is not None else []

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
    # the same blocks as {mode, label, condition}: the person's own words for a refusal (UX round 3 H1)
    narrowing: dict[tuple[str, str], list[dict[str, Any]]] = field(default_factory=dict)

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
            # a rule means the same related rows for everyone (they are only the IN list of the person's own spec, never
            # shown): every row, said so (data_filter.CORE_BYPASS)
            q = q.execution_options(unscoped="a data rule's related keys mean the same rows for everyone")
            b.related[key] = frozenset((await session.execute(q)).scalars().all())


async def _my_unit_paths(session: Any, user_id: uuid.UUID) -> list[tuple[int, str]]:
    return [(i, p) for i, p in (await session.execute(
        select(OrgUnit.id, OrgUnit.path).join(OrgUnitMember, OrgUnitMember.org_unit_ref == OrgUnit.id)
        .join(User, User.id == OrgUnitMember.user_ref)
        .where(User.user_id == user_id, OrgUnitMember.revoked_at.is_(None), OrgUnit.active)
        .order_by(OrgUnit.id))).all()]


async def managed_by(session: Any, user_id: uuid.UUID) -> tuple[list[int], list[uuid.UUID]]:
    """§5.4: the active units the person manages (a live Manager grant), and the active people who are live members of
    those units or of a unit below them — plus the person (one statement each)."""
    units = (await session.execute(
        select(OrgUnit.id, OrgUnit.path).join(OrgUnitManager, OrgUnitManager.org_unit_ref == OrgUnit.id)
        .join(User, User.id == OrgUnitManager.user_ref)
        .where(User.user_id == user_id, OrgUnitManager.revoked_at.is_(None), OrgUnit.active)
        .order_by(OrgUnit.id))).all()
    people: set[uuid.UUID] = {user_id}
    if units:
        people |= set((await session.execute(
            select(User.user_id).join(OrgUnitMember, OrgUnitMember.user_ref == User.id)
            .join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
            .where(OrgUnitMember.revoked_at.is_(None), OrgUnit.active, User.active,
                   or_(*(OrgUnit.path.startswith(p, autoescape=True) for _, p in units))))).scalars().all())
    return [i for i, _ in units], sorted(people)


async def attributes_of(session: Any, paths: Iterable[str]) -> dict[str, tuple[Any, ...]]:
    """N1: per declared attribute, the values of these units — each unit's own, else the nearest unit's above it."""
    declared = unit_attributes()
    paths = list(paths)
    if not declared or not paths:
        return {}
    chains = [[int(x) for x in p.strip("/").split("/") if x] for p in paths]
    ids = sorted({i for c in chains for i in c})
    rows = (await session.execute(select(OrgUnitAttribute.org_unit_ref, OrgUnitAttribute.name, OrgUnitAttribute.value)
                                  .join(OrgUnit, OrgUnit.id == OrgUnitAttribute.org_unit_ref)
                                  .where(OrgUnitAttribute.org_unit_ref.in_(ids), OrgUnitAttribute.revoked_at.is_(None),
                                         OrgUnitAttribute.name.in_(list(declared)), OrgUnit.active))).all()
    have = {(u, n): v for u, n, v in rows}
    out: dict[str, tuple[Any, ...]] = {}
    for name in declared:
        vals = []
        for chain in chains:
            v = next((have[(u, name)] for u in reversed(chain) if (u, name) in have), None)
            if v is not None and v not in vals:
                vals.append(v)
        out[name] = tuple(vals)
    return out


async def bind_person(session: Any, user_id: uuid.UUID, today: date) -> tuple[Bindings, dict[str, set[int]]]:
    """A person's variables (their units, the units and people they manage, their units' attributes) and the tree
    nodes whose subtrees `under` will need (filled in by the caller with the rules' own)."""
    mine = await _my_unit_paths(session, user_id)
    managed, people = await managed_by(session, user_id)
    attrs = await attributes_of(session, [p for _, p in mine])
    named: dict[str, set[int]] = defaultdict(set)
    named[ORG_UNIT_TREE].update(i for i, _ in mine)
    named[ORG_UNIT_TREE].update(managed)
    for name, attr in unit_attributes().items():
        if attr.kind == "tree":
            named[attr.tree].update(v for v in attrs.get(name, ()) if isinstance(v, int))
    return Bindings(user_id, tuple(i for i, _ in mine), (), today, {}, _day_start, managed_units=tuple(managed),
                    managed_people=tuple(people), unit_attrs=attrs), named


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


def _source_blocks(s: Any, by_role: Mapping[tuple[int, str, str], list[DataRule]],
                   by_unit: Mapping[tuple[int, str, str], list[DataRule]], key: str, action: str) -> list[DataRule]:
    """A source's blocks for (type, action): a role given directly — the role's; a role given by unit U — the role's
    and U's (§3.1)."""
    out = list(by_role.get((s.role_id, key, action), [])) if s.role_id is not None else []
    if s.kind == "org_unit":
        out += by_unit.get((s.org_unit_id, key, action), [])
    return out


@dataclass
class Gathered:
    """What a person's rules are made of for one request (read_state composes it; the explainer walks it)."""
    types: dict[str, RecordType]
    zones: frozenset[str]
    all_rows: list[Any]                  # every key source of the person (the explainer shows those not from here)
    rows: list[Any]                      # those that count from here, for the types' keys
    held_keys: dict[str, bool]
    blocks: list[DataRule]
    by_role: dict[tuple[int, str, str], list[DataRule]]
    by_unit: dict[tuple[int, str, str], list[DataRule]]
    base: Bindings
    counting: set[int]


async def gather(session: Any, actor: Actor, gate: Callable[..., Any] | None) -> Gathered:
    """One statement for the key sources, one for their live blocks, the person's variables (bind_person), the
    subtrees `under` needs and the related keys (§4)."""
    types = rule_types()
    zones = actor.network.zones if actor.network is not None else frozenset()
    wanted = {action_key(rt, a) for rt in types.values() for a in actions_of(rt)} - {None}
    all_rows = await key_sources(session, actor.user_id)
    rows = [r for r in all_rows if r.key in wanted and counts_from(r, zones)]
    held_keys: dict[str, bool] = {}
    for k in sorted(wanted):
        held_keys[k] = gate is None or bool(await gate(session, actor, k))
    role_ids = {r.role_id for r in all_rows if r.role_id is not None}
    unit_ids = {r.org_unit_id for r in all_rows if r.kind == "org_unit"}
    blocks: list[DataRule] = []
    if role_ids or unit_ids:
        blocks = list((await session.execute(select(DataRule).where(
            DataRule.revoked_at.is_(None), DataRule.record_type.in_(list(types)),
            or_(DataRule.role_ref.in_(role_ids), DataRule.org_unit_ref.in_(unit_ids))).order_by(DataRule.id)))
            .scalars().all())
    person, named = await bind_person(session, actor.user_id, clock().today())
    named[ORG_UNIT_TREE].update(unit_ids)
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
    base = replace(person, subtrees=subtrees)
    now = clock().now()
    counting = {b.id for b in blocks if counts_now(b, zones, now)}
    for key, rt in types.items():
        await read_related(session, rt, [b.condition for b in blocks if b.id in counting and b.record_type == key
                                         and b.mode == "conditions"], base)
    return Gathered(types, zones, all_rows, rows, held_keys, blocks, by_role, by_unit, base, counting)


async def read_state(session: Any, actor: Actor, gate: Callable[..., Any] | None) -> RuleState:
    """The person's rules for this request (see the module)."""
    g = await gather(session, actor, gate)
    types, rows, held_keys, by_role, by_unit, base, counting = (g.types, g.rows, g.held_keys, g.by_role, g.by_unit,
                                                                g.base, g.counting)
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
            narrowing: list[dict[str, Any]] = []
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
                        narrowing += [{"mode": x.mode, "label": x.label, "condition": x.condition} for x in acts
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
            state.narrowing[(key, action)] = narrowing
            if action == "export":
                state.caps[key] = None if not caps or unlimited in caps else max(caps)
        for action, move in moves_of(rt).items():
            edit = state.conds[(key, "write")]
            conds, own, narrowing = [], [], []
            for s in (r for r in rows if r.key == move.key and held_keys.get(move.key, False)):
                acts = _source_blocks(s, by_role, by_unit, key, action)
                if not acts:  # no criteria from this source: the Edit cell alone
                    conds.append(TRUE)
                    own += state.own(key, "write")
                    continue
                conds.append(any_of(compiled(acts, rt, base.for_source([s.org_unit_id] if s.kind == "org_unit" else []))))
                narrowing += [{"mode": x.mode, "label": x.label, "condition": x.condition} for x in acts
                              if x.id in counting]
                if edit.const is True:
                    own += out(acts)
            state.conds[(key, action)] = all_of([edit, any_of(conds)])  # always inside Edit
            state.own_blocks[(key, action)] = own
            state.words[(key, action)] = list(dict.fromkeys(
                "None" if x["mode"] == "none" else x["label"] or "a condition" for x in narrowing))
            state.narrowing[(key, action)] = narrowing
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
def _judged(key: str, action: str) -> str:
    """The action a stored block is judged by: its own; a transition's that takes no criteria any more, as Edit."""
    rt = rule_types().get(key)
    return "write" if is_move(action) and (rt is None or action not in moves_of(rt)) else action


def admissible(state: RuleState | None, key: str, mode: str, condition: Any, action: str = "read",
               limits: Mapping[str, Any] | None = None) -> bool:
    """§8 rows, per (type, action): your own cell is All from here (an All block of yours), or the block is (all: [one
    of yours, verbatim, …]) — and its limits only narrow that block's (`within`: window, zones, cap). A `none` block of
    an action other than read gives nothing (it only narrows read): always."""
    if state is None:
        return False
    action = _judged(key, action)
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
        labels = ", ".join(f"{rule_types()[t].label} ({action_words(rule_types()[t], a)})" for t, a in bad)
        raise BusinessError(code, f"{what} gives rows you do not see yourself: {labels}",
                            {"cells": [{"record_type": t, "action": a} for t, a in bad]}, status_code=403)


async def check_variable_rows(session: Any, variables: Iterable[str], code: str, what: str) -> None:
    """§8.5: a grant that changes what a variable means (a Manager grant: `me.managed_*`; a unit's attribute:
    `me.unit_attr.<name>`) gives rows wherever a live rule names it — so the grantor's own cell must be All on every
    (type, action) where one does; else `code` (403) with those cells."""
    checked, state = _grantor(session)
    names = set(variables)
    if not checked or not names:
        return
    blocks = (await session.execute(select(DataRule.record_type, DataRule.action, DataRule.condition).where(
        DataRule.revoked_at.is_(None), DataRule.mode == "conditions",
        DataRule.record_type.in_(list(rule_types()))))).all()
    cells = sorted({(t, a) for t, a, c in blocks if variables_named(c) & names})
    bad = [(t, a) for t, a in cells if state is None or not state.is_all(t, _judged(t, a))]
    if bad:
        labels = ", ".join(f"{rule_types()[t].label} ({action_words(rule_types()[t], a)})" for t, a in bad)
        raise BusinessError(code, f"{what} gives rows through rules you do not see all of yourself: {labels}",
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
        m = tree.model  # its attributes: only the nodes the person sees (never a node they cannot, by its name)
        label = m.name if "name" in m.__table__.c else m.id
        rows = (await self.s.execute(select(m.id, label, m.path, m.depth).order_by(m.path)
                                     .limit(MAX_CHOICES))).all()
        return [{"value": r[0], "label": str(r[1]), "depth": r[3]} for r in rows]

    async def _people(self) -> list[dict[str, Any]]:
        rows = (await self.s.execute(select(User.user_id, User.display_name).where(User.active)
                                     .order_by(User.display_name).limit(MAX_CHOICES))).all()
        return [{"value": str(u), "label": n} for u, n in rows]

    async def describe_fields(self, rt: RecordType, people: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The type's rule fields as the criteria editor reads them, but those hidden for this person (P1.4 §4.9).
        `people`: the caller's list, read once however many types ask for it."""
        fields = []
        unseen = unseen_fields(self.s, rt)
        for name, rf in fields_of(rt).items():
            if name in unseen:
                continue
            choices: list[dict[str, Any]] = [{"value": c, "label": lbl} for c, lbl in rf.choices]
            if rf.kind == "tree":
                choices = await self._tree_choices(rt, rf)
            elif rf.kind == "person":
                if not people:
                    people += await self._people()
                choices = list(people)
            fields.append({"name": name, "label": rf.label, "kind": rf.kind, "tree": rf.tree, "role": rf.role,
                           "through": rf.through.target if rf.through else None,
                           "currency": rf.currency, "help": rf.help,
                           "ops": sorted(rf.ops), "choices": choices,
                           "variables": [{"name": v.name, "label": v.label, "many": v.many, "ops": sorted(v.ops)}
                                         for v in variables_for(rf)]})
        return fields

    @requires(DATA_RULES_READ)
    async def types(self) -> list[dict[str, Any]]:
        out = []
        people: list[dict[str, Any]] = []
        for key, rt in sorted(rule_types().items()):
            fields = await self.describe_fields(rt, people)
            out.append({"key": key, "label": rt.label, "module": key.split(".")[0],
                        "actions": [{"action": a, "key": action_key(rt, a), "key_label": self._label(action_key(rt, a)),
                                     "live": True} for a in ACTIONS]
                        + [{"action": a, "key": m.key, "key_label": self._label(m.key), "live": True, "label": m.label,
                            "verb": m.verb} for a, m in moves_of(rt).items()],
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
            for action in actions_of(rt):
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

    def _known(self, rt: RecordType, action: str) -> None:
        """One of the four actions, or one of the type's transitions with criteria of their own."""
        if is_move(action) and action not in moves_of(rt):
            raise BusinessError("data_rule.action_unknown", f"{rt.label} has no transition with criteria of its own "
                                f"called {action!r}", {"action": action}, status_code=422)
        if action not in actions_of(rt):
            raise BusinessError("data_rule.action_unknown", f"{action}: read, write, delete or export",
                                status_code=422)

    def _checked(self, record_type: str, action: str, mode: str) -> RecordType:
        """Read: all / conditions / none (no block). Write, delete, export: same (no block: "Same as read") /
        conditions (narrows read) / none (a block that gives nothing); never all — they are at most read (§3.3). A
        transition: the same three, inside Edit (`same`: as Edit)."""
        rt = self._type(record_type)
        self._known(rt, action)
        modes = ("all", "conditions", "none") if action == "read" else ("same", "conditions", "none")
        if mode not in modes:
            raise BusinessError("data_rule.invalid", f"{action}: the mode is one of {', '.join(modes)}"
                                + ("" if action == "read" else " (it is at most what read shows: Same as read)" if not is_move(action) else
                                   " (it is at most what Edit gives: Same as Edit)"),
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
                refuse_unseen(self.s, rt, cond, f"blocks.{i}")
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

    async def _live(self, kind: str, owner_id: int, record_type: str, action: str) -> list[DataRule]:
        return list((await self.s.execute(select(DataRule).where(
            self._owned(kind, owner_id), DataRule.record_type == record_type, DataRule.action == action,
            DataRule.revoked_at.is_(None)))).scalars().all())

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
            reads = await self._live(kind, owner.id, record_type, "read")
            if is_move(action):  # back to Edit's rows: its own blocks, or read's when it is "Same as read"
                reads = await self._live(kind, owner.id, record_type, "write") or reads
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
    async def explain(self, user_id: int, record_type: str, record_id: int, action: str = "read",
                      field: str | None = None, zones: list[str] | None = None) -> dict[str, Any]:
        """Why a person sees a row, or not (§10): per source that gives the action's key — the key and where it comes
        from, whether it counts from here, each block (its window or zone, and the first part of its condition the
        row fails, with the person's values: "Organization unit is under My organization units (East): this contact's
        organization unit is Toronto"). Needs `identity.users.read`; the person's keys ⊆ yours
        (`data_rule.explain_escalation`, Q7); and you must see the row yourself (else the one 404). Their rows are
        judged from your network. `sees` is the data filter's own answer (read_state), the reasons the same
        compiler's, node by node. `field` (P1.4 §4.7): also why they see that field of it as they do — each source's
        level and whether it counts from here. `zones` (UX round 4 M6): the answer if they connect from these network
        zones instead ([]: outside every zone); unknown names are refused."""
        return await explain(self, user_id, record_type, record_id, action, field, zones)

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
        yours: "Eve may edit 19 of the 24 rows she sees". A transition's criteria count inside the Edit rows: the person's
        (every source); as you, the owner's, as far as it gives any."""
        rt = self._type(record_type)
        self._known(rt, action)
        owner = await self._owner(kind, owner_id)
        if mode == "conditions":
            problems = validate(condition, fields_of(rt))
            if problems:
                raise _invalid(problems)
            refuse_unseen(self.s, rt, condition)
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
            base, _ = await bind_person(self.s, person.user_id, base.today)
            who = person.display_name
            person_actor = Actor(person.user_id, person.display_name, network=self.actor.network)
        named = defaultdict(set, {k: set(v) for k, v in tree_ids_named(condition, fields_of(rt)).items()} if
                            mode == "conditions" else {})
        named[ORG_UNIT_TREE].update(sources)
        named[ORG_UNIT_TREE].update(base.org_units)
        named[ORG_UNIT_TREE].update(base.managed_units)
        for name, attr in unit_attributes().items():
            if attr.kind == "tree":
                named[attr.tree].update(v for v in base.unit_attrs.get(name, ()) if isinstance(v, int))
        b = replace(base, source_units=tuple(sources), subtrees=await read_subtrees(self.s, rt, named), related={})
        reads: list[DataRule] = []
        edits: list[DataRule] = []
        if action != "read":
            zones = self.actor.network.zones if self.actor.network is not None else frozenset()
            reads = await self._live(kind, owner.id, record_type, "read")
            edits = await self._live(kind, owner.id, record_type, "write") if is_move(action) else []
            any_reads, any_edits = bool(reads), bool(edits)
            reads, edits = ([x for x in xs if counts_now(x, zones)] for xs in (reads, edits))
            for x in (*reads, *edits):
                for tree, ids in tree_ids_named(x.condition, fields_of(rt)).items():
                    named[tree].update(ids)
            b.subtrees = await read_subtrees(self.s, rt, named)
        await read_related(self.s, rt, ([condition] if mode == "conditions" else [])
                           + [x.condition for x in (*reads, *edits) if x.mode == "conditions"], b)
        cond = compile_block(mode, condition, rt, b)
        model = rt.model
        within: Cond | None = None
        if action != "read":  # an action narrows View: the owner's View rows AND the block
            view = any_of(compile_block(x.mode, x.condition, rt, b) for x in reads)
            theirs = await read_state(self.s, person_actor, None) if person_actor is not None else None
            if is_move(action):  # inside Edit; a role may give the transition alone, and no rows
                cond = all_of([cond, theirs.conds.get((record_type, "write"), FALSE)] if theirs is not None else
                              [cond, view if any_reads else TRUE,
                               any_of(compile_block(x.mode, x.condition, rt, b) for x in edits) if any_edits else TRUE])
            else:
                cond = all_of([view, cond])
            if theirs is not None:  # counted against what the person sees
                within = theirs.conds.get((record_type, "read"), FALSE)
        q = select(func.count()).select_from(model)
        total = await self.s.scalar(q.where(within.where(model)) if within is not None else q)
        both = all_of([within, cond]) if within is not None else cond
        shown = await self.s.scalar(q.where(both.where(model)))
        return {"rows": int(shown or 0), "of": int(total or 0), "for": who, "action": action,
                "within": None if action == "read" else "theirs" if within is not None else "yours"}


# ── field access (P1.4 §4.7, §4.9): what the asker cannot see ───────────────────
def unseen_fields(session: Any, rt: RecordType, *, whole: bool = False) -> set[str]:
    """The rule fields of `rt` naming a field hidden for the acting person (`whole`: or not seen whole — masked too),
    a related record's field through its own type's levels. None for the system or where no type declares any."""
    from uniops_base.field_access import access_fields_of
    from uniops_base.identity.field_access import _mine, my_level
    checked, plans = _mine(session)
    if not checked:
        return set()
    out = set()
    for name, rf in fields_of(rt).items():
        owner, col = rt, name
        if rf.through is not None:
            owner, col = related_type(rt, rf.through.target), rf.through.column_of(name)
        if owner is None or "fields" not in owner.capabilities or col not in access_fields_of(owner):
            continue
        lv = my_level(plans, owner.key, col)
        if lv == "hidden" or (whole and lv == "masked"):
            out.add(name)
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


def refuse_unseen(session: Any, rt: RecordType, condition: Any, path: str = "") -> None:
    """§4.9: a condition on a field hidden for you is not stored nor previewed (its count would tell the value)."""
    bad = sorted(fields_named(condition) & unseen_fields(session, rt))
    if bad:
        raise _invalid([{"path": path, "problem": f"{fields_of(rt)[n].label}: a field you cannot see"} for n in bad])


# ── the explainer (§10): why a person sees a row, or not ─────────────────────
class _Words:
    """Values in words for the explainer: a tree's node names, people's names, a variable with its bound values."""

    def __init__(self, session: Any, rt: RecordType, b: Bindings) -> None:
        self.s, self.rt, self.b = session, rt, b
        self.names: dict[tuple[str, Any], str] = {}
        self.unseen = unseen_fields(session, rt, whole=True)  # P1.4 §4.7: the asker's, never shown

    async def _names(self, rf: RuleField, values: Iterable[Any]) -> list[str]:
        values = list(values)
        want = [v for v in values if (rf.kind, v) not in self.names]
        if want and rf.kind == "tree":
            tree = tree_type(self.rt, rf.tree) or tree_named(rf.tree)
            if tree is not None:
                m = tree.model  # its attributes: a node the person cannot see keeps its id, never its name
                label = m.name if "name" in m.__table__.c else m.id
                for i, n in (await self.s.execute(select(m.id, label).where(m.id.in_(
                        [v for v in want if isinstance(v, int)])))).all():
                    self.names[("tree", i)] = str(n)
        elif want and rf.kind == "person":
            for u, n in (await self.s.execute(select(User.user_id, User.display_name).where(
                    User.user_id.in_([v for v in want if isinstance(v, uuid.UUID)])))).all():
                self.names[("person", u)] = n
        return [self.names.get((rf.kind, v), str(v)) for v in values]

    async def operand(self, rf: RuleField, v: Any) -> str:
        if isinstance(v, dict):
            var = variable(v.get("var"))
            if var is None:
                return "an unknown variable"
            if var.name == "today":
                return var.label if not v.get("days") else f"{var.label} {v['days']:+d} days"
            bound = _operand(rf, "in", v, self.b)
            bound = bound if isinstance(bound, list) else [bound]
            shown = await self._names(rf, bound)
            return f"{var.label} ({', '.join(shown) if shown else 'none'})"
        if isinstance(v, list):
            vals = [None if x is None else _literal(rf, x) if not isinstance(x, dict) else x for x in v]
            parts = [await self.operand(rf, x) if isinstance(x, dict) else
                     ("open" if x is None else (await self._names(rf, [x]))[0]) for x in vals]
            return ", ".join(parts)
        if rf.kind == "text" and isinstance(v, str):
            return f'"{v}"'
        if rf.kind == "enum":
            return dict(rf.choices).get(v, str(v))
        return (await self._names(rf, [_literal(rf, v)]))[0]

    async def row_value(self, name: str, rf: RuleField, row: Any) -> str:
        if name in self.unseen:
            return "a value you cannot see"
        if rf.through is not None:
            target = related_type(self.rt, rf.through.target)
            fk = getattr(row, rf.through.fk)
            if target is None or fk is None:
                return "none"
            m, t = target.model, target.model.__table__
            pk = m.__mapper__.get_property_by_column(list(t.primary_key.columns)[0]).class_attribute
            col = m.__mapper__.get_property_by_column(t.c[rf.through.column_of(name)]).class_attribute
            found = (await self.s.execute(select(pk, col).where(pk == fk))).first()  # the person's rows only
            if found is None:
                return "a value you cannot see"
            value = found[1]
        else:
            value = getattr(row, name, None)
        if value is None or value == "":
            return "empty"
        if rf.kind in ("tree", "person"):
            return (await self._names(rf, [value]))[0]
        if rf.kind == "enum":
            return dict(rf.choices).get(value, str(value))
        return f'"{value}"' if rf.kind == "text" else str(value)

    async def miss(self, m: Any, row: Any, label: str) -> str:
        if m.broken:
            return m.broken
        rf = fields_of(self.rt).get(m.field)
        if rf is None:
            return f"{m.field}: no longer a rule field"
        said = f"{rf.label} {OP_WORDS.get(m.op, m.op)}" + ("" if m.op == "is_empty" else
                                                           f" {await self.operand(rf, m.value)}")
        here = f"this {label.lower()}'s {rf.label.lower()} is {await self.row_value(m.field, rf, row)}"
        return f"it matches “{said}”, which this rule excludes ({here})" if m.negated else f"“{said}”: {here}"


def _block_state(b: DataRule, zones: frozenset[str]) -> str | None:
    """Why a stored block does not count now (None: it counts)."""
    now = clock().now()
    if b.valid_from is not None and now < b.valid_from:
        return f"counts from {clock().to_business(b.valid_from).date().isoformat()}"
    if b.valid_until is not None and now >= b.valid_until:
        return f"expired: its last day was {_last_day(b.valid_until).isoformat()}"
    if b.zones is not None and not set(b.zones) & set(zones):
        return f"counts only from {' or '.join(b.zones)}, not from here"
    return None


async def explain(svc: Any, user_id: int, record_type: str, record_id: int, action: str,
                  field: str | None = None, zones: list[str] | None = None) -> dict[str, Any]:
    """§10, see DataRuleService.explain."""
    rt = svc._type(record_type)
    svc._known(rt, action)
    move = moves_of(rt).get(action)
    unknown = sorted(set(zones or ()) - svc.zone_names)
    if unknown:
        raise BusinessError("data_rule.zone_unknown", "connects from: one of the configured network zones, or none",
                            {"zones": unknown}, status_code=422)
    await authorize(svc.uow, USERS_READ)
    person = (await svc.s.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if person is None:
        raise NotFound("User", user_id)
    await check_holds(svc, {r.key for r in await key_sources(svc.s, person.user_id)}, "data_rule.explain_escalation",
                      "explaining for this person")
    model = rt.model
    row = (await svc.s.execute(select(model).where(model.id == record_id))).scalar_one_or_none()
    if row is None:  # you see it, or it is the one 404 (§10)
        raise NotFound(rt.label, record_id)
    here = svc.actor.network
    # Their rows judged from your network, or from the one chosen (the row itself: you must see it from yours, above)
    network = here if zones is None else (replace(here, zones=frozenset(zones)) if here is not None
                                          else RequestNetwork(None, frozenset(zones)))
    actor = Actor(person.user_id, person.display_name, network=network)
    gate = svc.uow.permissions
    g = await gather(svc.s, actor, gate)
    state = await read_state(svc.s, actor, gate)
    sees = state.conds.get((record_type, action), FALSE).admits(row)
    label, verb = rt.label, move.verb if move is not None else VERB_WORDS[action]
    akey = action_key(rt, action)
    out = {"person": person.display_name, "user_id": person.id, "record_type": record_type, "record_label": label,
           "record_id": record_id, "action": action, "key": akey, "key_label": svc._label(akey), "sees": sees,
           "network": sorted(g.zones), "network_here": sorted(here.zones if here is not None else ()),
           "zones_known": sorted(svc.zone_names), "sources": []}
    if field is not None:
        out["field"] = await explain_field(svc, person, rt, field, g.zones)
    missing = [k for k in dict.fromkeys([rt.read, akey]) if k and not g.held_keys.get(k, False)]
    if missing:
        out["summary"] = (f"{person.display_name} does not {verb} this {label.lower()}: the permission "
                          f"“{svc._label(missing[0])}” does not count for them here.")
        return out
    if move is not None and not state.conds.get((record_type, "write"), FALSE).admits(row):  # outside Edit: why
        edit = await explain(svc, user_id, record_type, record_id, "write", None, zones)
        out["sources"] = edit["sources"]
        out["summary"] = (f"{person.display_name} may {verb} only what they may edit. {edit['summary']}")
        return out
    words = _Words(svc.s, rt, g.base)
    fields = fields_of(rt)
    reasons: list[str] = []
    for s in (r for r in g.all_rows if r.key == akey):
        src = {"kind": s.kind, "role_label": s.role_label, "org_unit_name": s.org_unit_name,
               "role_zone": s.role_zone, "counts_here": counts_from(s, g.zones), "admits": False, "blocks": []}
        out["sources"].append(src)
        where = "given directly" if s.kind == "direct" else s.role_label + (
            f" (through {s.org_unit_name})" if s.kind == "org_unit" else "")
        src["name"] = where
        if s.kind == "direct" and move is None:
            src["why"] = "a permission given directly gives no rows"
            continue
        if not src["counts_here"]:
            src["why"] = f"{s.role_label or 'it'} counts only from {s.role_zone}, not from here"
            continue
        b = g.base.for_source([s.org_unit_id] if s.kind == "org_unit" else [])
        words.b = b  # this source's values in the words too: "The unit that gives the role" is its unit (UX round 3 M5)

        async def judge(blks: list[DataRule], cell: str, b: Any = b, src: dict = src) -> bool:
            ok = False
            for x in blks:
                why = _block_state(x, g.zones)
                if why is None and x.mode == "all":
                    admits = True
                elif why is None and x.mode == "none":  # said once (UX round 3 L3): "gives no rows to delete"
                    admits, why = False, f"gives no rows to {move.verb if move is not None else CELL_VERB[cell]}"
                elif why is None:
                    misses = why_not(x.condition, model, fields, b, row)
                    admits = not misses
                    why = "; ".join([await words.miss(m, row, label) for m in misses]) or None
                else:
                    admits = False
                src["blocks"].append({"cell": cell, "label": x.label or ("All" if x.mode == "all" else None),
                                      "mode": x.mode, "admits": admits, "why": why})
                ok = ok or admits
            return ok
        if move is not None:  # inside Edit already: this source's criteria for the transition, or none
            acts = _source_blocks(s, g.by_role, g.by_unit, record_type, action)
            src["admits"] = await judge(acts, move.label.lower()) if acts else True
            if not src["admits"]:
                src["why"] = f"its criteria for {move.label} do not include it"
                reasons += [f"{where}: {x['why']}" for x in src["blocks"] if x["why"]][:1] or [f"{where}: {src['why']}"]
            continue
        reads = _source_blocks(s, g.by_role, g.by_unit, record_type, "read")
        read_ok = await judge(reads, "view")
        if not reads:
            src["why"] = "it gives no View rows"
        ok = read_ok
        if action != "read" and read_ok:
            acts = _source_blocks(s, g.by_role, g.by_unit, record_type, action)
            ok = await judge(acts, ACTION_CELL[action]) if acts else True
            if not ok:
                src["why"] = f"its {ACTION_CELL[action].title()} rows do not include it"
        elif not read_ok and reads:
            src["why"] = "its View rows do not include it"
        src["admits"] = ok
        if not ok:
            reasons += [f"{where} {x['why']}" if x["why"].startswith("gives no rows") else f"{where}: {x['why']}"
                        for x in src["blocks"] if x["why"]][:1] or [f"{where}: {src.get('why')}"]
    who_not = f"{person.display_name} does not {verb} this {label.lower()}"
    if sees:
        by = next((x["name"] for x in out["sources"] if x["admits"]), "a rule")
        out["summary"] = f"{person.display_name} may {verb} this {label.lower()}, through {by}."
    elif not out["sources"]:
        out["summary"] = f"{who_not}: nothing gives them the permission."
    else:
        out["summary"] = f"{who_not}. " + (reasons[0] if reasons else "")
    return out


async def explain_field(svc: Any, person: Any, rt: RecordType, name: str, zones: frozenset[str]) -> dict[str, Any]:
    """Why a person sees field `name` of type `rt` as they do (P1.4 §4.7): their level from here, and per source of
    the read or the write key the level it gives and whether it counts from here."""
    from uniops_base.field_access import LEVEL_WORDS, access_fields_of
    from uniops_base.identity.field_access import person_fields
    if "fields" not in rt.capabilities or name not in access_fields_of(rt):
        raise BusinessError("field_access.invalid", f"{name!r} is not an access field of {rt.label}",
                            {"record_type": rt.key, "field": name}, status_code=422)
    f = next(x for x in (await person_fields(svc.s, person.user_id, zones))[rt.key] if x["name"] == name)
    sources = []
    for s in f["sources"]:
        who = "given directly" if s["kind"] == "direct" else s["role_label"] + (
            f" (through {s['org_unit_name']})" if s["kind"] == "org_unit" else "")
        sources.append({"name": who, "key": s["key"], "level": s["level"], "words": s["words"],
                        "counts_here": s["counts_here"], "role_zone": s["role_zone"]})
    words = {"hidden": "does not see", "masked": "sees only masked", "read_only": "sees but may not change",
             "editable": "sees and may change"}[f["level"]]
    return {"name": name, "label": f["label"], "level": f["level"], "level_words": LEVEL_WORDS[f["level"]],
            "summary": f"{person.display_name} {words} {f['label']}.", "sources": sources}


VERB_WORDS = {"read": "see", "write": "edit", "delete": "delete", "export": "export"}
ACTION_CELL = {"write": "edit", "delete": "delete", "export": "export"}
CELL_VERB = {"view": "see", "edit": "edit", "delete": "delete", "export": "export"}
