"""PermissionStore.sync, role seeding and user provisioning (CORE §4.4; ``manage.py seed`` / ``create-admin``).

All three are idempotent: running them twice changes nothing (no new rows, no version bump). None of them ever
revokes or deletes: a key no longer defined is kept and reported, a grant stays until an administrator revokes it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select

from platform_core.data import UnitOfWork
from platform_core.identity import ExternalIdentity, User
from platform_core.kernel import BusinessError

from .definitions import PermissionDef
from .models import Permission, Role, RolePermission, UserRole


@dataclass
class SyncReport:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    undefined: list[str] = field(default_factory=list)  # in the database, no longer defined by any module: kept
    roles_added: list[str] = field(default_factory=list)
    grants_added: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.roles_added or self.grants_added)


class PermissionStore:
    @staticmethod
    async def sync(uow: UnitOfWork, defs: Iterable[PermissionDef], report: SyncReport | None = None) -> SyncReport:
        report = report or SyncReport()
        wanted: dict[str, PermissionDef] = {}
        for d in defs:
            if d.key in wanted and wanted[d.key] != d:
                raise BusinessError("registry.duplicate", {"key": d.key})
            wanted[d.key] = d
        for d in wanted.values():
            if d.parent is not None and d.parent not in wanted:
                raise BusinessError("permission.parent_unknown", {"key": d.key})
        existing = {p.key: p for p in (await uow.session.scalars(select(Permission))).all()}
        for key, d in sorted(wanted.items()):
            row = existing.get(key)
            values = dict(label_key=d.label_key, group_key=d.group, parent_key=d.parent, privileged=d.privileged)
            if row is None:
                uow.session.add(Permission(key=key, **values))
                report.added.append(key)
            elif any(getattr(row, k) != v for k, v in values.items()):
                for k, v in values.items():
                    setattr(row, k, v)
                report.updated.append(key)
        report.undefined = sorted(set(existing) - set(wanted))
        return report

    @staticmethod
    async def seed_roles(uow: UnitOfWork, roles: Mapping[str, Sequence[str]], report: SyncReport) -> SyncReport:
        """Creates missing system roles and adds missing grants; never revokes."""
        for key, perms in sorted(roles.items()):
            role = (await uow.session.scalars(select(Role).where(Role.key == key, Role.active))).one_or_none()
            if role is None:
                role = Role(key=key, label=key, system=True)
                uow.session.add(role)
                await uow.session.flush()
                report.roles_added.append(key)
            held = set((await uow.session.scalars(select(RolePermission.permission_key).where(
                RolePermission.role_id == role.id, RolePermission.revoked_at.is_(None)))).all())
            for perm in sorted(set(perms) - held):
                uow.session.add(RolePermission(role_id=role.id, permission_key=perm))
                report.grants_added.append(f"{key}:{perm}")
        return report


async def provision_user(uow: UnitOfWork, *, issuer: str, subject: str, display_name: str, email: str | None,
                         roles: Sequence[str]) -> tuple[UUID, bool, list[str]]:
    """The user bound to (issuer, subject), created when missing, holding at least ``roles``.
    Returns (user id, created, roles added). Never matches by e-mail (CORE §4.4)."""
    ext = (await uow.session.scalars(select(ExternalIdentity).where(
        ExternalIdentity.issuer == issuer, ExternalIdentity.subject == subject))).one_or_none()
    created = ext is None
    if ext is None:
        user = User(display_name=display_name, email=email)
        uow.session.add(user)
        await uow.session.flush()
        uow.session.add(ExternalIdentity(user_id=user.id, issuer=issuer, subject=subject))
        user_id = user.id
    else:
        user_id = ext.user_id
    added = []
    for key in roles:
        role = (await uow.session.scalars(select(Role).where(Role.key == key, Role.active))).one_or_none()
        if role is None:
            raise BusinessError("access.role_unknown", {"role": key})
        live = (await uow.session.scalars(select(UserRole).where(
            UserRole.user_id == user_id, UserRole.role_id == role.id, UserRole.revoked_at.is_(None)))).one_or_none()
        if live is None:
            uow.session.add(UserRole(user_id=user_id, role_id=role.id))
            added.append(key)
    return user_id, created, added
