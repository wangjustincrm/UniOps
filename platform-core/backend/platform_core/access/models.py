"""Access tables in schema `platform` (CORE §4.4 access; DSC §3): permission definitions, roles, and retire-only
grants (``revoked_*``; a partial unique index on the live pair)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, false, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.auditing import PlatformBase
from platform_core.data import (AuditedAggregateRoot, AuditedEntity, Deactivatable, Entity, HasCreationTime,
                                actor_id_column, actor_kind_column, code_column, live_unique, ref_column, text_column)
from platform_core.identity import User  # noqa: F401  (the target of user_role.user_id must be mapped first)
from platform_core.records import RecordKind

PERMISSION_KEY = String(100, collation="C")


class Permission(HasCreationTime, Entity[str], PlatformBase):
    """Synced from every module's PermissionDefs (``manage.py seed``). Keys are never deleted."""

    __tablename__ = "permission"
    key: Mapped[str] = mapped_column(PERMISSION_KEY, primary_key=True)
    label_key: Mapped[str] = mapped_column(String(200, collation="C"), nullable=False)
    group_key: Mapped[str] = mapped_column(String(100, collation="C"), nullable=False)
    parent_key: Mapped[str | None] = mapped_column(PERMISSION_KEY, nullable=True)
    privileged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())


class Revocable:
    """Retire-only grant: who held what stays visible; live rows have ``revoked_at IS NULL``."""

    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = actor_id_column()
    revoked_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="revoked_by_kind")


class Role(AuditedAggregateRoot[UUID], Deactivatable, PlatformBase, record_type="platform.role",
           kind=RecordKind.MASTER, read="platform.role.read", write="platform.role.manage", title_field="label"):
    __tablename__ = "role"
    __table_args__ = (live_unique("key", name="uq_role_key"),)
    key: Mapped[str] = code_column(64, nullable=False)
    label: Mapped[str] = text_column(200, nullable=False)
    system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())


class UserRole(AuditedEntity[UUID], Revocable, PlatformBase):
    __tablename__ = "user_role"
    __table_args__ = (Index("uq_user_role_live", "user_id", "role_id", unique=True,
                            postgresql_where=text("revoked_at IS NULL")),)
    user_id: Mapped[UUID] = ref_column("platform.user")
    role_id: Mapped[UUID] = ref_column("platform.role")


class RolePermission(AuditedEntity[UUID], Revocable, PlatformBase):
    __tablename__ = "role_permission"
    __table_args__ = (Index("uq_role_permission_live", "role_id", "permission_key", unique=True,
                            postgresql_where=text("revoked_at IS NULL")),)
    role_id: Mapped[UUID] = ref_column("platform.role")
    permission_key: Mapped[str] = mapped_column(PERMISSION_KEY, ForeignKey("platform.permission.key",
                                                                             ondelete="RESTRICT"),
                                                nullable=False, index=True)
