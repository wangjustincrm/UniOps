"""The identity tables (phase 1, ported from platform_core identity/access onto the base's own mixins).

- `User`: a person who signs in. `user_id` (uuid) is who the person is everywhere else (`Actor.user_id`, `created_by`);
  `id` is the row's. `login` names the person to the identity provider's adapter (the demo's picker today, OIDC's
  issuer + subject in P1.3) and is never changed. `email` is one person's, whatever its case (none or blank: no
  one's). Deactivated (`active = false`): refused on the next request, and holds nothing.
- `Role`: a named set of permission keys. Its `key` is never changed; its label is. Retired (`active = false`): grants
  nothing, and a retired role is never brought back (create a new one) — so what a role granted on a day stays true.
- `UserRole` / `RolePermission` / `UserPermission`: who holds a role, which keys a role grants, which keys a person
  holds directly (P1.1b; the gate counts direct ∪ role). Retire-only: a grant is never updated
  or deleted, only revoked (`revoked_at / revoked_by / revoked_by_name`); granting again makes a new row. The rows
  are the history: who granted (`created_by*`), when (`created_at`), who revoked, when. One live row per pair
  (a partial unique index).
- `OrgUnit` (P1.1b slice 3): an organization unit, a tree (`Hierarchical`: parent, path, depth). Its `code` is unique
  and never changed; archived only when nothing active is below it. `OrgUnitMember` / `OrgUnitRole` (retire-only, as
  the grants above): who is in a unit, which roles a unit gives. A member holds the roles of the unit AND of every
  unit above it (Q2) — through the same one statement (access.KEY_SOURCES). `OrgUnitManager` (P1.2 §5.4): a member
  who manages the unit; `OrgUnitAttribute` (N1): a unit's value of a declared attribute (its region).
- `DataRule` (P1.2): one condition block of one cell of a role's or a unit's Data access table — which rows of an
  opted-in record type the owner gives, for an action. Retire-only, as the grants: an edit retires the live blocks and
  adds the new one. `DataRuleOptIn`: when a record type opted in (its roles' Read was seeded All, once).
- `Impersonation` (P1.1b slice 4): a Login-as session — who, as whom, why, until when, and how it ended. One insert at
  start, one update at the end; never deleted. Not an audited entity: it is itself the log.

The permission keys themselves are not a table: they are the modules' definitions in code (permissions.py). A
`RolePermission` whose key no module defines any more grants nothing (an unknown key is denied), and the screens show
it as unknown.

Its own declarative base and MetaData (`IdentityBase`): an application creates these tables beside its own (one
database, one session; the identity tables point at no business table).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.entities import Audited, Deactivatable, Versioned
from uniops_base.identity.permissions import (
    ORG_UNITS_MANAGE,
    ORG_UNITS_READ,
    ROLES_MANAGE,
    ROLES_READ,
    USERS_MANAGE,
    USERS_READ,
)
from uniops_base.records import Record
from uniops_base.tree import Hierarchical


class IdentityBase(DeclarativeBase):
    pass


class User(Record, Audited, Versioned, Deactivatable, IdentityBase, record_type="identity.user", label="User",
           read=USERS_READ, write=USERS_MANAGE):
    __tablename__ = "identity_users"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4)
    login: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Asked for the e-mailed sign-in code when the company's mode is "per user" (base05_sign_in_code,
    # identity/provider/sign_in_code.py); set by an administrator with a reason
    ask_sign_in_code: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    # #12: one person per address, whatever its case; no address (NULL or blank) is no one's (base03_user_email)
    __table_args__ = (Index("uq_identity_users_email", func.lower(email), unique=True,
                            postgresql_where=text("email IS NOT NULL AND email <> ''")),)


SIGN_IN_CODE_MODES = ("off", "per_user", "everyone")


class SignInCodeSetting(Audited, IdentityBase):
    """Who is asked for the e-mailed sign-in code (identity/provider/sign_in_code.py): one row (id 1). No row, or a
    mode this code does not know, reads as "everyone". The server's IDENTITY_EMAIL_CODE stays the ceiling."""
    __tablename__ = "identity_sign_in_code"
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    __table_args__ = (CheckConstraint("id = 1", name="ck_identity_sign_in_code_one_row"),
                      CheckConstraint("mode IN ('off', 'per_user', 'everyone')", name="ck_identity_sign_in_code_mode"))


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


class OrgUnit(Record, Hierarchical, Audited, Versioned, Deactivatable, IdentityBase, record_type="identity.org_unit",
              label="Organization unit", read=ORG_UNITS_READ, write=ORG_UNITS_MANAGE):
    """A node of the organization (a company, a region, a team). `kind` is always "unit" (the base tree API's kinds);
    `code` names it everywhere else, so it never changes."""
    __tablename__ = "identity_org_units"
    __table_args__ = (UniqueConstraint("code", name="uq_identity_org_units_code"),)

    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="unit", server_default=text("'unit'"))
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class OrgUnitMember(Revocable, Audited, IdentityBase):
    """A person in a unit: they hold the roles of the unit and of every unit above it (Q2)."""
    __tablename__ = "identity_org_unit_members"
    __table_args__ = (_live_unique("uq_identity_org_unit_members_live", "org_unit_ref", "user_ref"),)

    org_unit_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=False, index=True)
    user_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_users.id"), nullable=False, index=True)


class OrgUnitManager(Revocable, Audited, IdentityBase):
    """A member who manages a unit (P1.2 §5.4): `me.managed_units` and `me.managed_people` in a data rule. A member
    of the unit only (leaving the unit ends it); it gives no keys, only what rules with those variables give."""
    __tablename__ = "identity_org_unit_managers"
    __table_args__ = (_live_unique("uq_identity_org_unit_managers_live", "org_unit_ref", "user_ref"),)

    org_unit_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=False, index=True)
    user_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_users.id"), nullable=False, index=True)


class OrgUnitAttribute(Revocable, Audited, IdentityBase):
    """A unit's value of a typed attribute the application declares (P1.2 N1, `data_rules.unit_attribute`): a tree
    node's id, a text, or a choice, as JSON. Retire-only: a change retires the live value and adds the new one."""
    __tablename__ = "identity_org_unit_attributes"
    __table_args__ = (_live_unique("uq_identity_org_unit_attributes_live", "org_unit_ref", "name"),)

    org_unit_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)


class OrgUnitRole(Revocable, Audited, IdentityBase):
    """A role a unit gives to its members and to the members of every unit below it."""
    __tablename__ = "identity_org_unit_roles"
    __table_args__ = (_live_unique("uq_identity_org_unit_roles_live", "org_unit_ref", "role_ref"),)

    org_unit_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=False, index=True)
    role_ref: Mapped[int] = mapped_column(Integer, ForeignKey("identity_roles.id"), nullable=False, index=True)


class Impersonation(IdentityBase):
    __tablename__ = "identity_impersonations"
    __table_args__ = (Index("ix_identity_impersonations_live", "actor_user_id",
                            postgresql_where=text("ended_at IS NULL")),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    target_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # back | expired | rights_changed | target_inactive | signed_out | user_deactivated
    end_cause: Mapped[str | None] = mapped_column(String(20), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ExternalIdentity(Revocable, Audited, IdentityBase):
    """P1.3: (issuer, subject) at an OpenID provider → a person. Never matched by e-mail. Linked by the seed or an
    administrator (slice 4), with a reason; unlinked by revoking (the rows are the history): one LIVE row per provider
    account, and only a live row signs anyone in."""
    __tablename__ = "identity_external_identities"
    __table_args__ = (_live_unique("uq_identity_external_identities_live", "issuer", "subject"),)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False,
                                               index=True)
    issuer: Mapped[str] = mapped_column(String(500), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)  # why linked (None: the seed)
    revoke_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)  # why unlinked


class SessionRevocation(Audited, IdentityBase):
    """P1.3 slice 4: "Sign out everywhere" on a person: who did it, when, why, and how many live sessions it ended.
    The sessions themselves are bookkeeping (not audited); this row is the audited fact."""
    __tablename__ = "identity_session_revocations"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False,
                                               index=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False)


class LoginState(IdentityBase):
    """P1.3: one sign-in attempt, named by the `__Host-login` cookie (its SHA-256 only), 10 minutes, single use.
    `return_to` is kept here, never read from the callback's query (no open redirect)."""
    __tablename__ = "identity_login_states"
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(64), nullable=False)
    nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128), nullable=False)
    return_to: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LogoutTokenSeen(IdentityBase):
    """A back-channel logout token's jti (its SHA-256 with the issuer), kept until the token would be refused anyway:
    the same token again is refused (Back-Channel Logout 1.0 §2.6)."""
    __tablename__ = "identity_logout_tokens_seen"
    jti_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class SignInSession(IdentityBase):
    """P1.3: the server-side session behind `__Host-session`, keyed by the SHA-256 of the cookie value (the value is
    never stored). `impersonation_id`: a live Login-as of this browser session (every tab), cleared when it ends."""
    __tablename__ = "identity_sessions"
    __table_args__ = (Index("ix_identity_sessions_live", "user_id", postgresql_where=text("revoked_at IS NULL")),)
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # logout | rotated | user_deactivated | signed_out_everywhere | provider_signed_out | password_changed
    revoked_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    impersonation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                               ForeignKey("identity_impersonations.id"), nullable=True)
    # the provider session it came from (its back-channel logout names it), and the ID token kept only as the hint of
    # the provider's sign-out (#15): sealed with a key from this session's cookie, which only the browser holds, and
    # bound to this row (sign_in.seal_hint); never read by an API, an audit detail or an export
    idp_sid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    id_token_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class DataRule(Revocable, Audited, IdentityBase):
    """One block of a Data access cell (P1.2 §2): its owner (a role or a unit, exactly one), the record type and the
    action (or `move:<workflow>.<transition>`: a transition's own criteria, data_rules.Move), `all` / `conditions` / `none`, and the condition (JSON, uniops_base.data_rules). `zones`, the window and
    `max_rows` are kept for the later slices and unused until then."""
    __tablename__ = "identity_data_rules"
    __table_args__ = (
        CheckConstraint("(role_ref IS NULL) <> (org_unit_ref IS NULL)", name="ck_identity_data_rules_one_owner"),
        CheckConstraint("mode IN ('all', 'conditions', 'none')", name="ck_identity_data_rules_mode"),
        CheckConstraint("action IN ('read', 'write', 'delete', 'export') OR action LIKE 'move:%'",
                        name="ck_identity_data_rules_action"),
        CheckConstraint("(mode = 'conditions') = (condition IS NOT NULL)", name="ck_identity_data_rules_condition"),
        Index("ix_identity_data_rules_live_role", "role_ref", "record_type",
              postgresql_where=text("revoked_at IS NULL")),
        Index("ix_identity_data_rules_live_unit", "org_unit_ref", "record_type",
              postgresql_where=text("revoked_at IS NULL")),
    )

    role_ref: Mapped[int | None] = mapped_column(Integer, ForeignKey("identity_roles.id"), nullable=True)
    org_unit_ref: Mapped[int | None] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=True)
    record_type: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str] = mapped_column(String(12), nullable=False)
    condition: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    zones: Mapped[list[str] | None] = mapped_column(ARRAY(String(50)), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)


class FieldAccessLevel(Revocable, Audited, IdentityBase):
    """One field's level on a role or a unit (P1.4 §1.2): hidden / masked / read_only / editable, for the field of a
    record type that declares it (field_access.py). Retire-only: a change retires the live row and adds the new one;
    "Default" retires it and adds nothing."""
    __tablename__ = "identity_field_access"
    __table_args__ = (
        CheckConstraint("(role_ref IS NULL) <> (org_unit_ref IS NULL)", name="ck_identity_field_access_one_owner"),
        CheckConstraint("level IN ('hidden', 'masked', 'read_only', 'editable')",
                        name="ck_identity_field_access_level"),
        _live_unique("uq_identity_field_access_live_role", "role_ref", "record_type", "field"),
        _live_unique("uq_identity_field_access_live_unit", "org_unit_ref", "record_type", "field"),
    )

    role_ref: Mapped[int | None] = mapped_column(Integer, ForeignKey("identity_roles.id"), nullable=True)
    org_unit_ref: Mapped[int | None] = mapped_column(Integer, ForeignKey("identity_org_units.id"), nullable=True)
    record_type: Mapped[str] = mapped_column(String(100), nullable=False)
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    level: Mapped[str] = mapped_column(String(12), nullable=False)


class DataRuleOptIn(IdentityBase):
    """A record type that opted in to data rules: its roles' Read was seeded All then, once (§3.2)."""
    __tablename__ = "identity_data_rule_opt_ins"
    record_type: Mapped[str] = mapped_column(String(100), primary_key=True)
    opted_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    roles_seeded: Mapped[int] = mapped_column(Integer, nullable=False)
