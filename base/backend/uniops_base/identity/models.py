"""The identity tables (phase 1, ported from platform_core identity/access onto the base's own mixins).

- `User`: a person who signs in. `user_id` (uuid) is who the person is everywhere else (`Actor.user_id`, `created_by`);
  `id` is the row's. `login` names the person to the identity provider's adapter (the demo's picker today, OIDC's
  issuer + subject in P1.3) and is never changed. Deactivated (`active = false`): refused on the next request, and
  holds nothing.
- `Role`: a named set of permission keys. Its `key` is never changed; its label is. Retired (`active = false`): grants
  nothing, and a retired role is never brought back (create a new one) — so what a role granted on a day stays true.
- `UserRole` / `RolePermission` / `UserPermission`: who holds a role, which keys a role grants, which keys a person
  holds directly (P1.1b; the gate counts direct ∪ role). Retire-only: a grant is never updated
  or deleted, only revoked (`revoked_at / revoked_by / revoked_by_name`); granting again makes a new row. The rows
  are the history: who granted (`created_by*`), when (`created_at`), who revoked, when. One live row per pair
  (a partial unique index).

The permission keys themselves are not a table: they are the modules' definitions in code (permissions.py). A
`RolePermission` whose key no module defines any more grants nothing (an unknown key is denied), and the screens show
it as unknown.

Its own declarative base and MetaData (`IdentityBase`): an application creates these tables beside its own (one
database, one session; the identity tables point at no business table).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.entities import Audited, Deactivatable, Versioned
from uniops_base.identity.permissions import ROLES_MANAGE, ROLES_READ, USERS_MANAGE, USERS_READ
from uniops_base.records import Record


class IdentityBase(DeclarativeBase):
    pass


class User(Record, Audited, Versioned, Deactivatable, IdentityBase, record_type="identity.user", label="User",
           read=USERS_READ, write=USERS_MANAGE):
    __tablename__ = "identity_users"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4)
    login: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)


class Role(Record, Audited, Versioned, Deactivatable, IdentityBase, record_type="identity.role", label="Role",
           read=ROLES_READ, write=ROLES_MANAGE):
    __tablename__ = "identity_roles"

    key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # seeded by the application: never retired (the role that manages roles stays reachable)
    system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    # given to every new user when the user is created (P1.1b R5/R6); a retired role is never default
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    # the network zone its keys count from (P1.1b §10; None: anywhere); changed only by GrantService (R14)
    zone: Mapped[str | None] = mapped_column(String(50), nullable=True)


class Revocable:
    """A grant row: never updated but to revoke it, never deleted."""
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    revoked_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def live(self) -> bool:
        return self.revoked_at is None


def _live_unique(name: str, *columns: str) -> Index:
    return Index(name, *columns, unique=True, postgresql_where=text("revoked_at IS NULL"))


class UserRole(Revocable, Audited, IdentityBase):
    __tablename__ = "identity_user_roles"
    __table_args__ = (_live_unique("uq_identity_user_roles_live", "user_ref", "role_ref"),)

    user_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_users.id"), nullable=False, index=True)
    role_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_roles.id"), nullable=False, index=True)


class UserPermission(Revocable, Audited, IdentityBase):
    """A key granted to one person directly (beside their roles): the gate counts direct ∪ role grants."""
    __tablename__ = "identity_user_permissions"
    __table_args__ = (_live_unique("uq_identity_user_permissions_live", "user_ref", "permission_key"),)

    user_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_users.id"), nullable=False, index=True)
    permission_key: Mapped[str] = mapped_column(String(150), nullable=False)


class RolePermission(Revocable, Audited, IdentityBase):
    __tablename__ = "identity_role_permissions"
    __table_args__ = (_live_unique("uq_identity_role_permissions_live", "role_ref", "permission_key"),)

    role_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_roles.id"), nullable=False, index=True)
    permission_key: Mapped[str] = mapped_column(String(150), nullable=False)
