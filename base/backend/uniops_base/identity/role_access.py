"""The role screen's one matrix (docs/design/role-management-ux.md, option C, approved 2026-12-15): what a role, a unit
or a person may do with each entity, read in one go, and a role's whole change saved as one.

The matrix is derived, never stored:
- **Modules** are the permission groups; **entities** are the application's record types whose read key a module
  defines (never a child type: it is listed under its parent, "follows …").
- **Verbs** map onto the record type's keys: View → `read`, Create / Edit / Delete → `write` (no delete key yet: P1.2
  slice 2), Export → the service's export key (or `read`; none when the list has no export). Verbs sharing a key are
  linked (`shared_with`): one key, ticked once.
- **More**: a module's keys no verb uses. **Security & system** (`system`): the identity group, and every group without
  an entity — its keys as a list.
- **Scope** (an entity that opted in to data rules): the View cell's rows (P1.2). Edit / Delete / Export are "Same as
  View" until slice 2.

Locks say why *you* cannot change something, before you try (the server still decides on save): a key you would give
and do not hold (R3: not held, its feature is off, or it counts only from a zone you are not in); the scopes of a role
you hold or a unit you are in (R1), of a role whose keys you do not all hold, or without `identity.data_rules.manage`;
the whole role without `identity.roles.manage` or once retired. Taking a key away needs no lock.

`change_role_access` is one unit of work: keys, scopes, the zone and Default, with one reason and the role's version
(`entity.stale`). Every part is checked by the same rules as its own endpoint (GrantService, DataRuleService); every
refusal is collected per cell and the whole change is refused (`role_access.refused`, nothing saved). `clone_role` makes
a new role with the same keys, zone and data rules (Default off), checked as one change.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select

from uniops_base.authorization import authorize, may, requires
from uniops_base.clock import utc_now
from uniops_base.commands import check_version, require_reason, touch
from uniops_base.data_rules import moves_of, rule_types
from uniops_base.entities import Audited
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.data_rules import DataRuleService, block_out, limits_of
from uniops_base.identity.field_access import owner_fields, person_fields, set_level
from uniops_base.field_access import access_fields_of, access_types, masked_allowed
from uniops_base.identity.models import (DataRule, OrgUnit, OrgUnitMember, OrgUnitRole, Revocable, Role, RolePermission,
                                         User, UserRole)
from uniops_base.identity.org_units import keys_of_roles
from uniops_base.identity.permissions import (DATA_RULES_MANAGE, DATA_RULES_READ, ORG_UNITS_READ, ROLES_MANAGE,
                                              ROLES_READ, USERS_READ)
from uniops_base.identity.access import live_role_keys, not_held
from uniops_base.identity.lockout import guarded_held, holdable, lacks, still_managed
from uniops_base.permissions import PermissionDefinitions
from uniops_base.records import RECORD_TYPES, RecordType, record_types_of
from uniops_base.services import Service

VERBS = ("view", "create", "edit", "delete", "export")
SYSTEM_GROUPS = frozenset({"identity"})
ACTION_OF = {"edit": "write", "delete": "delete", "export": "export"}  # the verbs whose rows narrow View (P1.2 §3.3)


@dataclass(frozen=True)
class Entity:
    key: str
    label: str
    group: str
    keys: dict[str, str | None]  # verb → key (None: the entity has no such verb)
    children: tuple[str, ...]


def app_entities(app: Any) -> list[Entity]:
    """The application's entities (see the module): its record types, from the global registry and every registry its
    services and data-rule types use, whose read key a module defines."""
    regs = [RECORD_TYPES]
    exports: dict[type, str | None] = {}
    for m in app.modules:
        for svc in m.services:
            repo = getattr(svc, "repo_cls", None)
            if repo is None:
                continue
            reg = getattr(repo.model, "__record_registry__", None)  # a list over a plain table (the audit log): none
            if reg is not None:
                regs.append(reg)
            res = svc.resolved()
            exports[repo.model] = (res.export_permission or svc.read_permission) if res.export else None
    regs += [rt.model.__record_registry__ for rt in rule_types().values()]
    types: dict[str, RecordType] = {}
    for reg in {id(r): r for r in regs}.values():
        for rt in record_types_of(reg):
            types.setdefault(rt.key, rt)
    return entities_of(types.values(), app.permissions, exports)


def entities_of(types: Iterable[RecordType], definitions: PermissionDefinitions,
                exports: dict[type, str | None]) -> list[Entity]:
    types = list(types)
    out = []
    for rt in sorted(types, key=lambda t: (t.label, t.key)):
        d = definitions.get(rt.read)
        if rt.is_child or d is None or d.group in SYSTEM_GROUPS:
            continue
        write = rt.write if rt.write in definitions else None
        export = exports.get(rt.model)
        keys = {"view": rt.read, "create": write, "edit": write, "delete": write,
                "export": export if export in definitions else None}
        children = tuple(sorted(c.label for c in types if c.parent == rt.key))
        out.append(Entity(rt.key, rt.label, d.group, keys, children))
    return out


def _lock(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _scope_mode(blocks: list[dict[str, Any]], action: str = "read") -> str:
    """A cell's mode from its live blocks. Read: all / conditions / none. Another action: same (no block: as read) /
    none (only none blocks) / conditions."""
    if action != "read":
        if not blocks or all(b["mode"] == "all" for b in blocks):  # an All block: Same as read, with a cap (§3.4)
            return "same"
        return "conditions" if any(b["mode"] == "conditions" for b in blocks) else "none"
    if any(b["mode"] == "all" for b in blocks):
        return "all"
    return "conditions" if blocks else "none"


# What a data rule row is besides what it says: its owner, who made and retired it, when
_NOT_CONTENT = {"role_ref", "org_unit_ref", *(c for m in (Audited, Revocable) for k in m.__mro__
                                              for c in getattr(k, "__annotations__", {}))}


def rule_content(b: DataRule) -> dict[str, Any]:
    """Everything a rule says, for a copy of it: every other column of the table, so a limit added later is copied too."""
    return {c.key: getattr(b, c.key) for c in DataRule.__mapper__.column_attrs if c.key not in _NOT_CONTENT}


class RoleAccessService(Service):
    """The matrix (see the module)."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions, entities: list[Entity],
                 feature_on: Callable[[str], bool] = lambda _n: True, zone_names: Iterable[str] = (),
                 feature_labels: dict[str, str] | None = None) -> None:
        super().__init__(uow)
        self.definitions = definitions
        self.entities = entities
        self.feature_on = feature_on
        self.zone_names = frozenset(zone_names)
        self.feature_labels = feature_labels or {}
        self.rules = DataRuleService(uow, definitions, zone_names)
        self.zoned = definitions.zoned()

    # ── reading ──────────────────────────────────────────────────────────────
    def _label(self, key: str) -> str:
        d = self.definitions.get(key)
        return d.label if d else key

    async def _give_lock(self, key: str) -> dict[str, str] | None:
        """Why you cannot give `key` (None: you can)."""
        if await may(self.uow, key):
            return None
        for d in self.definitions.chain(key):
            if d.requires_feature and not self.feature_on(d.requires_feature):
                what = self.feature_labels.get(d.requires_feature, d.requires_feature)
                return _lock("feature_off", f"{what} is off on this server, so nobody holds “{self._label(key)}”")
        zones = self.zoned.get(key)
        net = self.actor.network
        here = net.zones if net is not None else frozenset()
        if zones and not set(zones) & set(here):
            return _lock("zone", f"“{self._label(key)}” counts only from {' or '.join(zones)}; you are outside")
        return _lock("not_held", f"you don't hold “{self._label(key)}”, so you can't give it or take it away")

    async def _key_cell(self, key: str, given: bool, locked: dict[str, str] | None,
                        sources: Any = None) -> dict[str, Any]:
        d = self.definitions.get(key)
        cell: dict[str, Any] = {"key": key, "key_label": self._label(key), "given": given,
                                "parent": d.parent if d else None, "zones": list(self.zoned.get(key, ())) or None,
                                # broader keys that include it: who holds one of them holds this one too
                                "included_in": [{"key": b, "label": self._label(b)}
                                                for b in (d.included_in if d else ())],
                                "lock": locked if locked is not None else await self._give_lock(key)}
        if sources is not None:
            cell["sources"] = sources.get(key, [])
        return cell

    async def _matrix(self, given: set[str], keys_lock: dict[str, str] | None, scope_of: Callable[[Entity], Any],
                      sources: Any = None, fields_of: Callable[[Entity], Any] | None = None) -> list[dict[str, Any]]:
        """The modules with their entities' cells, More, and the Security & system groups at the end."""
        ro = keys_lock is not None
        used = {k for e in self.entities for k in e.keys.values() if k}
        groups = self.definitions.ctx.groups
        modules, system = [], []
        for name, label in groups.items():
            ents = [e for e in self.entities if e.group == name]
            defs = sorted((d for d in self.definitions if d.group == name), key=lambda d: (d.sort, d.key))
            rest = [d for d in defs if d.key not in used] if ents else defs
            more = []
            for d in rest:
                more.append({**await self._key_cell(d.key, d.key in given, keys_lock if ro else None, sources),
                             "depth": len(self.definitions.chain(d.key)) - 1})
            if not ents:
                if more:
                    system.append({"name": name, "label": label, "system": True, "entities": [], "more": more})
                continue
            rows = []
            for e in ents:
                cells: dict[str, Any] = {}
                for verb in VERBS:
                    k = e.keys[verb]
                    if k is None:
                        cells[verb] = None
                        continue
                    cell = await self._key_cell(k, k in given, keys_lock if ro else None, sources)
                    cell["shared_with"] = [v for v in VERBS if v != verb and e.keys[v] == k]
                    cells[verb] = cell
                row = {"record_type": e.key, "label": e.label, "children": list(e.children),
                       "cells": cells, "scope": await scope_of(e)}
                if fields_of is not None and e.key in access_types():
                    row["fields"] = fields_of(e)  # P1.4: the type's access fields and their levels here
                rows.append(row)
            modules.append({"name": name, "label": label, "system": name in SYSTEM_GROUPS, "entities": rows,
                            "more": more})
        return modules + system

    def _yours(self, record_type: str, action: str = "read") -> dict[str, Any]:
        """Your own cell of the type and action (§8): All, or the conditions you may start from."""
        state = self.rules._state()
        if state is None:
            return {"all": False, "conditions": []}
        return {"all": state.is_all(record_type, action),
                "conditions": [b["condition"] for b in state.own(record_type, action) if b["mode"] == "conditions"]}

    async def _owner_scope_lock(self, kind: str, owner: Any) -> dict[str, str] | None:
        """Why you cannot change this owner's scopes at all (None: you may; each cell's rows are still checked)."""
        if not await may(self.uow, DATA_RULES_MANAGE):
            return _lock("no_manage", "you may not change data access")
        if not owner.active:
            return _lock("retired", "a retired role or an archived unit is not changed")
        try:
            await self.rules._may_change(kind, owner)
        except BusinessError as e:
            return _lock(e.code, str(e))
        return None

    async def _owner_scopes(self, kind: str, owner: Any, show: bool) -> Callable[[Entity], Any]:
        types = rule_types()
        rows: list[DataRule] = []
        lock = None
        if show:
            rows = list((await self.s.execute(select(DataRule).where(
                self.rules._owned(kind, owner.id), DataRule.revoked_at.is_(None))
                .order_by(DataRule.id))).scalars().all())
            lock = await self._owner_scope_lock(kind, owner)

        async def scope_of(e: Entity) -> Any:
            if e.key not in types or not show:
                return None
            blocks = [block_out(b) for b in rows if b.record_type == e.key and b.action == "read"]
            actions = {}
            for verb, action in ACTION_OF.items():
                if e.keys[verb] is None:
                    continue
                mine = [block_out(b) for b in rows if b.record_type == e.key and b.action == action]
                actions[action] = {"mode": _scope_mode(mine, action), "blocks": mine,
                                   "yours": self._yours(e.key, action)}
            moves = self._moves(types[e.key])
            for m in moves:
                mine = [block_out(b) for b in rows if b.record_type == e.key and b.action == m["action"]]
                actions[m["action"]] = {"mode": _scope_mode(mine, m["action"]), "blocks": mine,
                                        "yours": self._yours(e.key, m["action"])}
            return {"mode": _scope_mode(blocks), "blocks": blocks, "lock": lock, "yours": self._yours(e.key),
                    "actions": actions, **({"moves": moves} if moves else {})}
        return scope_of

    def _moves(self, rt: RecordType) -> list[dict[str, Any]]:
        """The type's transitions with criteria of their own (components.md §4), a row each under the entity."""
        return [{"action": a, "label": m.label, "verb": m.verb, "key": m.key, "key_label": self._label(m.key)}
                for a, m in moves_of(rt).items()]

    async def _owner_fields(self, kind: str, owner_id: int, show: bool) -> Callable[[Entity], Any] | None:
        """P1.4: per entity with access fields, each field's own level here (None: Default), its default, whether it may
        be masked, and your own level (what you may set up to)."""
        if not show:
            return None
        mine = await owner_fields(self.s, kind, owner_id)
        from uniops_base.identity.field_access import my_field_plans, my_level
        checked, plans = my_field_plans(self.s)

        def fields_of(e: Entity) -> list[dict[str, Any]]:
            rt = access_types()[e.key]
            return [{"name": n, "label": af.label, "default": af.default, "level": mine.get(e.key, {}).get(n),
                     "masked_allowed": masked_allowed(rt, n),
                     "yours": my_level(plans, e.key, n) if checked else "editable"}
                    for n, af in access_fields_of(rt).items()]
        return fields_of

    async def _fields(self, kind: str, owner: Any, changes: list[Any],
                      refuse: Callable[..., None]) -> list[tuple[str, str, str | None, str | None]]:
        """P1.4: each field's new level, checked as the scopes are (identity.data_rules.manage, not your own role or
        unit, a live owner) and by set_level (§6.1). Returns what changed: (type, field, from, to); None is Default."""
        if not changes:
            return []
        changed: list[tuple[str, str, str | None, str | None]] = []
        was = await owner_fields(self.s, kind, owner.id)
        lock = await self._owner_scope_lock(kind, owner)
        for fc in changes:
            where = {"part": "field", "record_type": fc.record_type, "field": fc.field}
            if lock is not None:
                code = "auth.forbidden" if lock["code"] == "no_manage" else lock["code"]
                refuse(where, BusinessError(code, lock["message"], {}, status_code=403 if code != "retired" else 422))
                continue
            try:
                if await set_level(self.s, self.actor, kind, owner.id, fc.record_type, fc.field, fc.level):
                    changed.append((fc.record_type, fc.field, was.get(fc.record_type, {}).get(fc.field), fc.level))
            except BusinessError as e:
                refuse(where, e)
        return changed

    async def _tell(self, kind: str, owner: Any, scopes: list[Any],
                    fields: list[tuple[str, str, str | None, str | None]]) -> None:
        """#14b: after the change is accepted (its reason set): one event per data-access cell and per field level."""
        from uniops_base.identity.services import owner_named, told
        who = owner_named(kind, owner)
        for sc in scopes:
            await told(self, "data_access_changed", **who, record_type=sc.record_type, rule_action=sc.action,
                       mode=sc.mode)
        for t, f, old, new in fields:
            await told(self, "field_access_changed", **who, record_type=t, field=f, level_from=old or "default",
                       level_to=new or "default")

    async def _role(self, role_id: int, *, lock: bool = False) -> Role:
        q = select(Role).where(Role.id == role_id)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        role = (await self.s.execute(q)).scalar_one_or_none()
        if role is None:
            raise NotFound("Role", role_id)
        return role

    async def _role_locks(self, role: Role) -> dict[str, Any]:
        manage = await may(self.uow, ROLES_MANAGE)
        if not role.active:
            keys = _lock("retired", "a retired role is not changed")
        elif not manage:
            keys = _lock("no_manage", "you may not change roles")
        else:
            keys = None
        missing = await not_held(self.uow, await live_role_keys(self.s, role.id)) if keys is None else []
        all_keys = _lock("not_all_held", f"you don't hold every permission of this role: {', '.join(missing)}") \
            if missing else None
        return {"keys": keys, "zone": keys or all_keys, "default": keys or (all_keys if not role.is_default else None)}

    @requires(ROLES_READ)
    async def role_access(self, role_id: int) -> dict[str, Any]:
        role = await self._role(role_id)
        given = set(await live_role_keys(self.s, role.id))
        locks = await self._role_locks(role)
        show = await may(self.uow, DATA_RULES_READ)
        modules = await self._matrix(given, locks["keys"], await self._owner_scopes("role", role, show),
                                     fields_of=await self._owner_fields("role", role.id, show))
        return {"owner": "role", "owner_id": role.id, "owner_label": role.label, "owner_key": role.key,
                "owner_active": role.active, "version": role.version, "zone": role.zone, "is_default": role.is_default,
                "system": role.system, "zones": sorted(self.zone_names), "locks": locks, "scopes_shown": show,
                "modules": modules, "unknown": sorted(k for k in given if k not in self.definitions)}

    @requires(ORG_UNITS_READ)
    async def unit_access(self, unit_id: int) -> dict[str, Any]:
        """A unit's matrix: its keys are its roles' (read-only here: change them on the roles, or give the unit other
        roles); its scopes add to those roles' for its members."""
        unit = (await self.s.execute(select(OrgUnit).where(OrgUnit.id == unit_id))).scalar_one_or_none()
        if unit is None:
            raise NotFound("OrgUnit", unit_id)
        roles = (await self.s.execute(select(Role).join(OrgUnitRole, OrgUnitRole.role_ref == Role.id).where(
            OrgUnitRole.org_unit_ref == unit.id, OrgUnitRole.revoked_at.is_(None), Role.active)
            .order_by(Role.label))).scalars().all()
        sources: dict[str, list[dict[str, Any]]] = {}
        for r in roles:
            for k in sorted(await keys_of_roles(self.s, [r.id])):
                sources.setdefault(k, []).append({"kind": "role", "role_id": r.id, "role_label": r.label,
                                                  "role_zone": r.zone})
        show = await may(self.uow, DATA_RULES_READ)
        given = set(sources)
        lock = _lock("by_roles", "a unit's permissions are its roles': change the roles, or give the unit others")
        modules = await self._matrix(given, lock, await self._owner_scopes("org_unit", unit, show), sources,
                                     await self._owner_fields("org_unit", unit.id, show))
        return {"owner": "org_unit", "owner_id": unit.id, "owner_label": unit.name, "owner_key": unit.code,
                "owner_active": unit.active, "version": unit.version, "zones": sorted(self.zone_names),
                "locks": {"keys": lock, "zone": lock, "default": lock}, "scopes_shown": show, "modules": modules,
                "roles": [{"id": r.id, "label": r.label} for r in roles], "unknown": []}

    @requires(USERS_READ)
    async def user_access(self, user_id: int) -> dict[str, Any]:
        """A person's effective matrix, read-only: each key with where it comes from (direct, a role, a role through a
        unit, and the zone it counts from), and per entity that opted in, the rows of each source that gives View (a
        key given directly gives no rows)."""
        user = (await self.s.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None:
            raise NotFound("User", user_id)
        rows = await key_sources(self.s, user.user_id)
        sources: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            sources.setdefault(r.key, []).append({"kind": r.kind, "role_id": r.role_id, "role_label": r.role_label,
                                                  "role_zone": r.role_zone, "org_unit_id": r.org_unit_id,
                                                  "org_unit_name": r.org_unit_name})
        here = self.actor.network.zones if self.actor.network is not None else frozenset()
        show = await may(self.uow, DATA_RULES_READ)
        types = rule_types()
        blocks: list[DataRule] = []
        if show:
            role_ids = {r.role_id for r in rows if r.role_id is not None}
            unit_ids = {r.org_unit_id for r in rows if r.kind == "org_unit"}
            if role_ids or unit_ids:
                blocks = list((await self.s.execute(select(DataRule).where(
                    DataRule.revoked_at.is_(None),
                    or_(DataRule.role_ref.in_(role_ids), DataRule.org_unit_ref.in_(unit_ids)))
                    .order_by(DataRule.id))).scalars().all())

        def sources_of(e: Entity, key: str | None, action: str) -> list[dict[str, Any]]:
            out = []
            for s in (r for r in rows if key is not None and r.key == key):
                mine = [b for b in blocks if b.record_type == e.key and b.action == action and (
                    (s.role_id is not None and b.role_ref == s.role_id)
                    or (s.kind == "org_unit" and b.org_unit_ref == s.org_unit_id))]
                out.append({"kind": s.kind, "role_label": s.role_label, "org_unit_name": s.org_unit_name,
                            "role_zone": s.role_zone, "counts_here": counts_from(s, here),
                            "blocks": [block_out(b) for b in mine]})
            return out

        async def scope_of(e: Entity) -> Any:
            if e.key not in types or not show:
                return None
            out = sources_of(e, e.keys["view"], "read")
            all_blocks = [b for src in out if src["kind"] != "direct" for b in src["blocks"]]
            # slice 4 (slice 2's deviation 6): Edit, Delete and Export too, per source of their key — a source with no
            # block of the action is Same as View (its own View rows)
            actions = {}
            moves = self._moves(types[e.key])
            for key, action in [*((e.keys[v], a) for v, a in ACTION_OF.items()), *((m["key"], m["action"]) for m in moves)]:
                if key is None:
                    continue
                srcs = sources_of(e, key, action)
                theirs = [b for src in srcs if src["kind"] != "direct" for b in src["blocks"]]
                actions[action] = {"mode": _scope_mode(theirs, action), "blocks": theirs, "sources": srcs,
                                   "yours": {"all": False, "conditions": []}}
            return {"mode": _scope_mode(all_blocks), "blocks": all_blocks, "sources": out, "lock": None,
                    "direct_only": bool(out) and all(s["kind"] == "direct" for s in out), "actions": actions,
                    **({"moves": moves} if moves else {})}

        lock = _lock("person", "a person's access is read here: change their roles, units or own permissions")
        theirs = await person_fields(self.s, user.user_id, here) if show else {}
        modules = await self._matrix(set(sources), lock, scope_of, sources,
                                     (lambda e: theirs.get(e.key, [])) if show else None)
        return {"owner": "user", "owner_id": user.id, "owner_label": user.display_name, "owner_key": user.login,
                "owner_active": user.active, "version": user.version, "zones": sorted(self.zone_names),
                "locks": {"keys": lock, "zone": lock, "default": lock}, "scopes_shown": show, "modules": modules,
                "unknown": sorted(k for k in sources if k not in self.definitions)}

    @requires(ROLES_READ)
    async def holders(self, kind: str, owner_id: int) -> list[dict[str, Any]]:
        """Who holds a role (directly, or as a member of a unit that gives it, or of a unit below that one), or who is
        in a unit or below it: the role's Members tab and the preview's "For" picker. Needs `identity.users.read`."""
        await authorize(self.uow, USERS_READ)
        out: dict[int, dict[str, Any]] = {}

        def add(u: User, via: dict[str, Any] | None) -> None:
            row = out.setdefault(u.id, {"id": u.id, "login": u.login, "display_name": u.display_name,
                                        "active": u.active, "direct": False, "via": []})
            if via is None:
                row["direct"] = True
            else:
                row["via"].append(via)
        if kind == "role":
            role = await self._role(owner_id)
            direct = select(User).join(UserRole, UserRole.user_ref == User.id).where(
                UserRole.role_ref == role.id, UserRole.revoked_at.is_(None)).order_by(User.display_name)
            for u in (await self.s.execute(direct)).scalars():
                add(u, None)
            givers = (await self.s.execute(select(OrgUnit).join(OrgUnitRole, OrgUnitRole.org_unit_ref == OrgUnit.id)
                                           .where(OrgUnitRole.role_ref == role.id, OrgUnitRole.revoked_at.is_(None),
                                                  OrgUnit.active).order_by(OrgUnit.path))).scalars().all()
        else:
            unit = (await self.s.execute(select(OrgUnit).where(OrgUnit.id == owner_id))).scalar_one_or_none()
            if unit is None:
                raise NotFound("OrgUnit", owner_id)
            givers = [unit]
        for g in givers:
            rows = (await self.s.execute(
                select(User, OrgUnit).join(OrgUnitMember, OrgUnitMember.user_ref == User.id)
                .join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
                .where(OrgUnitMember.revoked_at.is_(None), OrgUnit.active,
                       OrgUnit.path.startswith(g.path, autoescape=True))
                .order_by(User.display_name))).all()
            for u, member_of in rows:
                add(u, {"org_unit_id": g.id, "org_unit_name": g.name,
                        "member_of": member_of.name if member_of.id != g.id else None})
        return sorted(out.values(), key=lambda r: (r["display_name"], r["id"]))

    # ── changing a role ─────────────────────────────────────────────────────
    async def _keys(self, role: Role, add: set[str], remove: set[str],
                    refuse: Callable[..., None]) -> tuple[list[str], list[str]]:
        both = sorted(add & remove)
        for k in both:
            refuse({"part": "key", "key": k}, BusinessError("permission.add_and_remove", f"both added and removed: {k}",
                                                            status_code=422))
        for k in sorted(k for k in add if k not in self.definitions):
            refuse({"part": "key", "key": k}, BusinessError("role.permission_unknown", f"not a permission: {k}",
                                                            status_code=422))
        live = {r.permission_key: r for r in (await self.s.execute(select(RolePermission).where(
            RolePermission.role_ref == role.id, RolePermission.revoked_at.is_(None)))).scalars().all()}
        adding = sorted(k for k in add - set(live) - set(both) if k in self.definitions)
        refused = await not_held(self.uow, adding)
        for k in refused:
            refuse({"part": "key", "key": k}, BusinessError(
                "role.permission_escalation", f"you cannot give a permission you do not hold: {k}", {"keys": [k]},
                status_code=403))
        removing = (remove & set(live)) - set(both)
        # taking a key away strips everyone holding the role, as a revoke: it must be held (a dead key needs nothing)
        kept = await lacks(self.uow, holdable(removing, self.definitions, self.feature_on))
        for k in kept:
            refuse({"part": "key", "key": k}, BusinessError(
                "role.permission_escalation", f"you cannot take away a permission you do not hold: {k}", {"keys": [k]},
                status_code=403))
        for k in removing - set(kept):
            row = live[k]
            row.revoked_at, row.revoked_by, row.revoked_by_name = utc_now(), self.actor.user_id, self.actor.name
        # only what may be given is added: a refused key would only make the checks after it (the zone, Default) noisy
        self.s.add_all(RolePermission(role_ref=role.id, permission_key=k) for k in adding if k not in refused)
        await self.s.flush()
        return [k for k in adding if k not in refused], sorted(removing - set(kept))

    @requires(ROLES_READ)
    async def change_role_access(self, role_id: int, data: Any) -> dict[str, Any]:
        """One change of a role (see the module). Every part needs the key its own endpoint needs: the keys, the zone
        and Default `identity.roles.manage`, the scopes `identity.data_rules.manage`."""
        reason = require_reason(data.reason)
        role = await self._role(role_id, lock=True)  # one change of a role at a time
        check_version(role, data.base_version, "this role")
        if not role.active:
            raise BusinessError("role.retired", "a retired role is not changed")
        sent = data.model_fields_set
        changes_zone = "zone" in sent and data.zone != role.zone
        changes_default = data.is_default is not None and data.is_default != role.is_default
        add, remove = set(data.keys.add), set(data.keys.remove)
        if not (add or remove or data.scopes or data.fields or changes_zone or changes_default):
            raise BusinessError("role_access.nothing", "nothing to change", status_code=422)
        refusals: list[dict[str, Any]] = []
        before = await guarded_held(self.s)
        added: list[str] = []
        removed: list[str] = []
        zone_from = role.zone

        def refuse(where: dict[str, Any], e: BusinessError) -> None:
            refusals.append({**where, "code": e.code, "message": str(e), "details": e.details or {},
                             "status": e.status_code})

        manage = await may(self.uow, ROLES_MANAGE)
        denied = BusinessError("auth.forbidden", f"you may not do this (needs {ROLES_MANAGE})",
                               {"permission": ROLES_MANAGE}, status_code=403)
        if add or remove:
            if manage:
                added, removed = await self._keys(role, add, remove, refuse)
            else:
                refuse({"part": "keys"}, denied)
        if data.scopes:
            if not await may(self.uow, DATA_RULES_MANAGE):
                for sc in data.scopes:
                    refuse({"part": "scope", "record_type": sc.record_type, "action": sc.action}, BusinessError(
                        "auth.forbidden", f"you may not do this (needs {DATA_RULES_MANAGE})",
                        {"permission": DATA_RULES_MANAGE}, status_code=403))
            else:
                for sc in data.scopes:
                    try:
                        await self.rules.apply_cell("role", role, sc.record_type, sc.action, sc.mode, sc.condition,
                                                    sc.blocks)
                    except BusinessError as e:
                        refuse({"part": "scope", "record_type": sc.record_type, "action": sc.action}, e)
        fields = await self._fields("role", role, data.fields, refuse)
        if changes_zone or changes_default:
            missing = await not_held(self.uow, await live_role_keys(self.s, role.id)) if manage else []
        if changes_zone:
            if not manage:
                refuse({"part": "zone"}, denied)
            elif data.zone is not None and data.zone not in self.zone_names:
                refuse({"part": "zone"}, BusinessError("role.zone_unknown",
                                                       f"not a configured network zone: {data.zone}",
                                                       {"zone": data.zone}, status_code=422))
            elif missing:
                refuse({"part": "zone"}, BusinessError(
                    "role.zone_escalation", f"you do not hold every permission of this role: {', '.join(missing)}",
                    {"keys": missing}, status_code=403))
            else:
                role.zone = data.zone
        if changes_default:
            if not manage:
                refuse({"part": "default"}, denied)
            elif data.is_default and missing:
                refuse({"part": "default"}, BusinessError(
                    "role.default_escalation", f"you do not hold every permission of this role: {', '.join(missing)}",
                    {"keys": missing}, status_code=403))
            else:
                role.is_default = data.is_default
        if refusals:
            status = 403 if any(r["status"] == 403 for r in refusals) else 422
            n = len(refusals)
            raise BusinessError("role_access.refused", f"nothing was saved: {n} change{'s' if n != 1 else ''} refused "
                                f"— {refusals[0]['message']}", {"cells": refusals}, status_code=status)
        self.audit_reason(reason)
        touch(self.uow, role)  # the role's version moves with any part of the change
        await still_managed(self.s, before)  # nobody left who can manage roles or give them: refused (lockout.py)
        from uniops_base.identity.services import role_named, told
        if added or removed:  # #14: as GrantService.change_role_permissions says it
            await told(self, "role_permissions_changed", **role_named(role), added=added, removed=removed)
        await self._tell("role", role, data.scopes, fields)
        if changes_zone:
            await told(self, "role_zone_changed", **role_named(role), zone_from=zone_from, zone_to=role.zone)
        if changes_default:
            await told(self, "role_default_changed", **role_named(role), is_default=role.is_default)
        return await self.role_access(role.id)

    @requires(ORG_UNITS_READ)
    async def change_unit_access(self, unit_id: int, data: Any) -> dict[str, Any]:
        """A unit's scopes, as one change with one reason and the unit's version."""
        reason = require_reason(data.reason)
        unit = (await self.s.execute(select(OrgUnit).where(OrgUnit.id == unit_id).with_for_update()
                                     .execution_options(populate_existing=True))).scalar_one_or_none()
        if unit is None:
            raise NotFound("OrgUnit", unit_id)
        check_version(unit, data.base_version, "this unit")
        if not (data.scopes or data.fields):
            raise BusinessError("role_access.nothing", "nothing to change", status_code=422)
        refusals: list[dict[str, Any]] = []
        manage = await may(self.uow, DATA_RULES_MANAGE)

        def refuse(where: dict[str, Any], e: BusinessError) -> None:
            refusals.append({**where, "code": e.code, "message": str(e), "details": e.details or {},
                             "status": e.status_code})
        fields = await self._fields("org_unit", unit, data.fields, refuse)
        for sc in data.scopes:
            where = {"part": "scope", "record_type": sc.record_type, "action": sc.action}
            try:
                if not manage:
                    raise BusinessError("auth.forbidden", f"you may not do this (needs {DATA_RULES_MANAGE})",
                                        {"permission": DATA_RULES_MANAGE}, status_code=403)
                await self.rules.apply_cell("org_unit", unit, sc.record_type, sc.action, sc.mode, sc.condition,
                                            sc.blocks)
            except BusinessError as e:
                refusals.append({**where, "code": e.code, "message": str(e), "details": e.details or {},
                                 "status": e.status_code})
        if refusals:
            status = 403 if any(r["status"] == 403 for r in refusals) else 422
            raise BusinessError("role_access.refused", f"nothing was saved: {refusals[0]['message']}",
                                {"cells": refusals}, status_code=status)
        self.audit_reason(reason)
        touch(self.uow, unit)
        await self.s.flush()
        await self._tell("org_unit", unit, data.scopes, fields)
        return await self.unit_access(unit.id)

    @requires(ROLES_MANAGE)
    async def clone_role(self, role_id: int, data: Any) -> dict[str, Any]:
        """A new role with the source's keys, zone and data rules; never Default. Each key must be held (R3), the zone
        needs them all (R14, the same), each rule must be one you could set (§8), judged with its limits.

        A rule is copied whole, its window, zones and cap with it: also one that has expired or not begun, so the copy
        gives exactly what the source gives, now and later. An expired rule is not left out: it gives no rows but still
        narrows its cell (Edit with only an expired rule gives none; with no rule it is Same as View)."""
        reason = require_reason(data.reason)
        src = await self._role(role_id)
        if await self.s.scalar(select(func.count()).select_from(Role).where(Role.key == data.key)):
            raise BusinessError("role.key_taken", "a role with this key exists", {"field": "key"})
        keys = sorted(set(await live_role_keys(self.s, src.id)))
        refusals: list[dict[str, Any]] = []
        for k in await not_held(self.uow, keys):
            refusals.append({"part": "key", "key": k, "code": "role.permission_escalation",
                             "message": f"you cannot give a permission you do not hold: {k}", "details": {"keys": [k]},
                             "status": 403})
        rules = list((await self.s.execute(select(DataRule).where(
            DataRule.role_ref == src.id, DataRule.revoked_at.is_(None)).order_by(DataRule.id))).scalars().all())
        manage_rules = await may(self.uow, DATA_RULES_MANAGE) if rules else True
        for b in rules:
            if not manage_rules:
                code, msg = "auth.forbidden", f"you may not do this (needs {DATA_RULES_MANAGE})"
            elif not self.rules._admissible(b.record_type, b.mode, b.condition, b.action, limits_of(b)):
                code, msg = "data_rule.escalation", "you see only part of these rows: you cannot copy this rule"
            else:
                continue
            refusals.append({"part": "scope", "record_type": b.record_type, "action": b.action, "code": code,
                             "message": msg, "details": {}, "status": 403})
        if refusals:
            raise BusinessError("role_access.refused", f"nothing was saved: {refusals[0]['message']}",
                                {"cells": refusals}, status_code=403)
        self.audit_reason(reason)
        role = Role(key=data.key, label=data.label, description=src.description, zone=src.zone, is_default=False)
        self.s.add(role)
        await self.s.flush()
        self.s.add_all(RolePermission(role_ref=role.id, permission_key=k) for k in keys)
        self.s.add_all(DataRule(role_ref=role.id, **rule_content(b)) for b in rules)
        await self.s.flush()
        for t, fields in (await owner_fields(self.s, "role", src.id)).items():  # P1.4: its field levels, each checked
            for n, lv in fields.items():
                try:
                    await set_level(self.s, self.actor, "role", role.id, t, n, lv)
                except BusinessError as e:
                    raise BusinessError("role_access.refused", f"nothing was saved: {e}",
                                        {"cells": [{"part": "field", "record_type": t, "field": n, "code": e.code,
                                                    "message": str(e), "details": e.details or {},
                                                    "status": e.status_code}]}, status_code=e.status_code) from e
        return {"id": role.id, "key": role.key, "label": role.label, "version": role.version}
