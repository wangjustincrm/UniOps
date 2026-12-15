"""Data access (P1.2 slice 1, docs/design/p1-2-data-rules.md): the rules of roles and units, read per request into
the data filter's policy, and the screens' operations on them.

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
from datetime import time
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
    compile_block,
    fields_of,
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

    def is_all(self, record_type: str, action: str = "read") -> bool:
        return self.conds.get((record_type, action), FALSE).const is True

    def own(self, record_type: str, action: str = "read") -> list[dict[str, Any]]:
        return self.own_blocks.get((record_type, action), [])


def _day_start(day: Any) -> Any:
    return clock().at(day, time(0))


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
    state = RuleState(base)

    def compiled(blks: list[DataRule], rt: RecordType, b: Bindings) -> list[Cond]:
        return [compile_block(x.mode, x.condition, rt, b) for x in blks]

    def out(blks: list[DataRule]) -> list[dict[str, Any]]:
        return [{"mode": x.mode, "condition": x.condition} for x in blks]

    for key, rt in types.items():
        read_held = held_keys.get(rt.read, False)
        for action in ACTIONS:
            akey = action_key(rt, action)
            conds: list[Cond] = []
            own: list[dict[str, Any]] = []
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
                    if not acts:  # "Same as read"
                        conds.append(read_s)
                        own += out(reads)
                    else:
                        conds.append(all_of([read_s, any_of(compiled(acts, rt, b))]))
                        if read_s.const is True:
                            own += out(acts)
            state.conds[(key, action)] = any_of(conds)
            state.own_blocks[(key, action)] = own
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
def admissible(state: RuleState | None, key: str, mode: str, condition: Any, action: str = "read") -> bool:
    """§8 rows, per (type, action): your own cell is All from here, or the block is (all: [one of yours, verbatim,
    …]). A `none` block of an action other than read gives nothing (it only narrows read): always."""
    if state is None:
        return False
    if mode == "none" and action != "read":
        return True
    if state.is_all(key, action):
        return True
    if mode != "conditions" or not isinstance(condition, dict):
        return False
    own = [b["condition"] for b in state.own(key, action) if b["mode"] == "conditions"]
    if condition in own:
        return True
    parts = condition.get("all") if set(condition) == {"all"} else None
    return isinstance(parts, list) and any(p in own for p in parts)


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
                  if not admissible(state, b.record_type, b.mode, b.condition, b.action)})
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


def _block_out(b: DataRule) -> dict[str, Any]:
    return {"id": b.id, "mode": b.mode, "condition": b.condition, "label": b.label, "created_at": b.created_at,
            "created_by_name": b.created_by_name, "revoked_at": b.revoked_at, "revoked_by_name": b.revoked_by_name}


class DataRuleService(Service):
    """Data access tables (see the module)."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions) -> None:
        super().__init__(uow)
        self.definitions = definitions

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

    def _admissible(self, key: str, mode: str, condition: Any, action: str = "read") -> bool:
        return admissible(self._state(), key, mode, condition, action)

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
                       condition: Any, reason: str) -> dict[str, Any]:
        """A cell's new state: the live blocks retired and, unless `none`, the new block added — one change."""
        self._checked(record_type, action, mode)
        if not reason.strip():
            raise BusinessError("data_rule.reason_required", "say why", status_code=422)
        owner = await self._owner(kind, owner_id, lock=True)
        await self.apply_cell(kind, owner, record_type, action, mode, condition)
        self.audit_reason(reason.strip())
        await self.s.flush()
        return await self.cells(kind, owner_id)

    async def apply_cell(self, kind: str, owner: Any, record_type: str, action: str, mode: str,
                         condition: Any) -> None:
        """The cell change itself, every rule checked, on an owner the caller has locked; the caller holds
        `identity.data_rules.manage`, gives the reason and flushes (one cell here, or many in the role screen's one
        change: role_access.py)."""
        rt = self._checked(record_type, action, mode)
        if mode == "conditions":
            problems = validate(condition, fields_of(rt))
            if problems:
                raise _invalid(problems)
        else:
            condition = None
        if not owner.active:
            raise BusinessError("data_rule.owner_inactive", "a retired role or an archived unit is not changed",
                                status_code=409)
        await self._may_change(kind, owner)
        live = (await self.s.execute(select(DataRule).where(
            self._owned(kind, owner.id), DataRule.record_type == record_type, DataRule.action == action,
            DataRule.revoked_at.is_(None)).with_for_update())).scalars().all()
        wider = [b.id for b in live if not self._admissible(record_type, b.mode, b.condition, action)]
        if action == "read":
            if mode != "none" and not self._admissible(record_type, mode, condition):
                wider.append(0)
        elif mode == "same":  # back to read's rows: every read block of the owner must be one you may hand on
            reads = (await self.s.execute(select(DataRule).where(
                self._owned(kind, owner.id), DataRule.record_type == record_type, DataRule.action == "read",
                DataRule.revoked_at.is_(None)))).scalars().all()
            if live and not all(self._admissible(record_type, b.mode, b.condition, action) for b in reads):
                wider.append(0)
        elif not self._admissible(record_type, mode, condition, action):
            wider.append(0)
        if wider:
            raise BusinessError("data_rule.escalation",
                                "you see only part of these rows: start from one of your own rules "
                                "(All of: your rule, and more conditions)", {"blocks": wider}, status_code=403)
        now = utc_now()
        for b in live:
            b.revoked_at, b.revoked_by, b.revoked_by_name = now, self.actor.user_id, self.actor.name
        if mode != "same" and (mode != "none" or action != "read"):
            self.s.add(DataRule(role_ref=owner.id if kind == "role" else None,
                                org_unit_ref=owner.id if kind == "org_unit" else None,
                                record_type=record_type, action=action, mode=mode, condition=condition))

    @requires(DATA_RULES_READ)
    async def preview(self, kind: str, owner_id: int, record_type: str, mode: str, condition: Any,
                      for_user: int | None = None) -> dict[str, Any]:
        """How many of the rows you can see this block shows (it is always intersected with your own Read: the
        session's filter applies to both counts) — "as you", or `for_user`: for a person (a holder of the role or a
        member of the unit), with their id and units as "Me" and "My units". For a person needs
        `identity.users.read` and holding every key they hold (`data_rule.preview_escalation`: not a window onto
        someone stronger). `source.org_unit` is the unit itself for a unit's cell, and the units that give the role for
        a role's."""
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
        who = None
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
        named = defaultdict(set, {k: set(v) for k, v in tree_ids_named(condition, fields_of(rt)).items()} if
                            mode == "conditions" else {})
        named["identity.org_unit"].update(sources)
        named["identity.org_unit"].update(base.org_units)
        b = Bindings(base.user_id, base.org_units, tuple(sources), base.today, await read_subtrees(self.s, rt, named),
                     _day_start)
        cond = compile_block(mode, condition, rt, b)
        model = rt.model
        total = await self.s.scalar(select(func.count()).select_from(model))
        shown = await self.s.scalar(select(func.count()).select_from(model).where(cond.where(model)))
        return {"rows": int(shown or 0), "of": int(total or 0), "for": who}
