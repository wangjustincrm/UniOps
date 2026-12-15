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
    FALSE,
    LIVE_ACTIONS,
    Bindings,
    Cond,
    RuleField,
    any_of,
    compile_block,
    fields_of,
    rule_types,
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
        if record_type not in rule_types():
            return None
        state: RuleState | None = ctx.data.get(STATE) if ctx is not None else None
        if state is None:  # not read for this unit of work: fail closed
            return DENY
        cond = state.conds.get(record_type, FALSE)
        if cond.const is True:
            return None  # All: no WHERE at all
        if cond.const is False:
            return DENY
        return Specification(f"data rules of {record_type}", cond.where, cond.admits)

    def requires_context(self, record_type: str) -> bool:
        return record_type in rule_types()


POLICY_INSTANCE = RuleScopePolicy()


@dataclass
class RuleState:
    """A person's data rules for one unit of work: per opted-in type, the compiled Read, whether it is All, and their
    own live blocks (what they may hand on, §8)."""
    bindings: Bindings
    conds: dict[str, Cond] = field(default_factory=dict)
    own: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def is_all(self, record_type: str) -> bool:
        return self.conds.get(record_type, FALSE).const is True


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


async def read_state(session: Any, actor: Actor, gate: Callable[..., Any] | None) -> RuleState:
    """The person's rules for this request (see the module)."""
    types = rule_types()
    zones = actor.network.zones if actor.network is not None else frozenset()
    read_keys = {rt.read for rt in types.values()}
    rows = [r for r in await key_sources(session, actor.user_id) if r.key in read_keys and counts_from(r, zones)]
    held = {k for k, rt in types.items() if gate is None or await gate(session, actor, rt.read)}
    role_ids = {r.role_id for r in rows if r.role_id is not None}
    unit_ids = {r.org_unit_id for r in rows if r.kind == "org_unit"}
    blocks: list[DataRule] = []
    if role_ids or unit_ids:
        blocks = list((await session.execute(select(DataRule).where(
            DataRule.revoked_at.is_(None), DataRule.action == "read", DataRule.record_type.in_(list(types)),
            or_(DataRule.role_ref.in_(role_ids), DataRule.org_unit_ref.in_(unit_ids))).order_by(DataRule.id)))
            .scalars().all())
    mine = await _my_units(session, actor.user_id)
    named: dict[str, set[int]] = defaultdict(set)
    named["identity.org_unit"].update(mine)
    named["identity.org_unit"].update(unit_ids)
    by_role: dict[tuple[int, str], list[DataRule]] = defaultdict(list)
    by_unit: dict[tuple[int, str], list[DataRule]] = defaultdict(list)
    for b in blocks:
        rt = types[b.record_type]
        for tree, ids in tree_ids_named(b.condition, fields_of(rt)).items():
            named[tree].update(ids)
        if b.role_ref is not None:
            by_role[(b.role_ref, b.record_type)].append(b)
        else:
            by_unit[(b.org_unit_ref, b.record_type)].append(b)
    subtrees: dict[str, dict[int, frozenset[int]]] = {}
    if types:
        any_rt = next(iter(types.values()))
        subtrees = await read_subtrees(session, any_rt, named)
    base = Bindings(actor.user_id, tuple(mine), (), clock().today(), subtrees, _day_start)
    state = RuleState(base)
    for key, rt in types.items():
        conds: list[Cond] = []
        own: list[dict[str, Any]] = []
        if key in held:
            for s in (r for r in rows if r.key == rt.read):
                mine_here = list(by_role.get((s.role_id, key), [])) if s.role_id is not None else []
                if s.kind == "org_unit":
                    mine_here += by_unit.get((s.org_unit_id, key), [])
                b = base.for_source([s.org_unit_id] if s.kind == "org_unit" else [])
                for blk in mine_here:
                    conds.append(compile_block(blk.mode, blk.condition, rt, b))
                    own.append({"mode": blk.mode, "condition": blk.condition})
        state.conds[key] = any_of(conds)
        state.own[key] = own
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
                fields.append({"name": name, "label": rf.label, "kind": rf.kind, "tree": rf.tree,
                               "ops": sorted(rf.ops), "choices": choices,
                               "variables": [{"name": v.name, "label": v.label, "many": v.many, "ops": sorted(v.ops)}
                                             for v in variables_for(rf)]})
            out.append({"key": key, "label": rt.label, "module": key.split(".")[0],
                        "actions": [{"action": "read", "key": rt.read, "key_label": self._label(rt.read),
                                     "live": True}] + [
                            {"action": a, "key": k, "key_label": self._label(k), "live": False}
                            for a, k in (("write", rt.write), ("delete", rt.write), ("export", rt.read))],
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
            mine = [r for r in rows if r.record_type == key and r.action == "read"]
            out.append({"record_type": key, "action": "read", "key": rt.read, "key_label": self._label(rt.read),
                        "gives_key": rt.read in gives,
                        "blocks": [_block_out(b) for b in mine if b.revoked_at is None],
                        "history": [_block_out(b) for b in mine]})
        return {"owner": kind, "owner_id": owner.id, "owner_label": owner.label if kind == "role" else owner.name,
                "owner_active": owner.active, "cells": out}

    def _state(self) -> RuleState | None:
        ctx = self.s.sync_session.info.get(CONTEXT)
        return ctx.data.get(STATE) if ctx is not None else None

    def _admissible(self, key: str, mode: str, condition: Any) -> bool:
        """§8 rows: your own Read of this type is All from here, or the block is (all: [one of yours, verbatim, …])."""
        state = self._state()
        if state is None:
            return False
        if state.is_all(key):
            return True
        if mode != "conditions" or not isinstance(condition, dict):
            return False
        own = [b["condition"] for b in state.own.get(key, []) if b["mode"] == "conditions"]
        if condition in own:
            return True
        parts = condition.get("all") if set(condition) == {"all"} else None
        return isinstance(parts, list) and any(p in own for p in parts)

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
        rt = self._type(record_type)
        if action not in LIVE_ACTIONS:
            raise BusinessError("data_rule.action_later", f"{action} follows read for now (P1.2 slice 2)",
                                status_code=422)
        if mode not in ("all", "conditions", "none"):
            raise BusinessError("data_rule.invalid", "mode: all, conditions or none", status_code=422)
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
        wider = [b.id for b in live if not self._admissible(record_type, b.mode, b.condition)]
        if mode != "none" and not self._admissible(record_type, mode, condition):
            wider.append(0)
        if wider:
            raise BusinessError("data_rule.escalation",
                                "you see only part of these rows: start from one of your own rules "
                                "(All of: your rule, and more conditions)", {"blocks": wider}, status_code=403)
        now = utc_now()
        for b in live:
            b.revoked_at, b.revoked_by, b.revoked_by_name = now, self.actor.user_id, self.actor.name
        if mode != "none":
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
