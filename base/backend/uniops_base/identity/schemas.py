from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from uniops_base.data_rules import ACTION_MAX

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
# the patterns are checked before `to_lower`: upper case is accepted and stored lower
Login = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z][A-Za-z0-9._-]{1,99}$")]
RoleKey = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{1,99}$")]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=255,
                                         pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: Login
    display_name: Name
    email: Email | None = None


class UserUpdate(BaseModel):
    """`login` is never changed (the sign-in names the person by it)."""
    model_config = ConfigDict(extra="forbid")
    display_name: Name = None  # type: ignore[assignment]
    email: Email | None = None
    active: bool = None  # type: ignore[assignment]


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: uuid.UUID
    login: str
    display_name: str
    email: str | None
    active: bool
    ask_sign_in_code: bool = False  # set on its own route, with a reason (identity/provider/sign_in_code.py)
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None


class RoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: RoleKey
    label: Name
    description: Text | None = None
    is_default: bool = False


class RoleUpdate(BaseModel):
    """`key` is never changed; a retired role is never brought back (no `active`: retire is its own route)."""
    model_config = ConfigDict(extra="forbid")
    label: Name = None  # type: ignore[assignment]
    description: Text | None = None
    is_default: bool = None  # type: ignore[assignment]


class RoleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    key: str
    label: str
    description: str | None
    system: bool
    is_default: bool
    zone: str | None = None   # the network zone its keys count from (None: anywhere)
    active: bool
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None


class GrantRow(BaseModel):
    """One grant, live or revoked: who granted it and when, who revoked it and when."""
    id: int
    granted_at: datetime
    granted_by_name: str
    revoked_at: datetime | None
    revoked_by_name: str | None


class PermissionGrant(GrantRow):
    key: str
    label: str | None  # None: no module defines this key any more (it grants nothing)


class RolePermissions(BaseModel):
    role_id: int
    role_active: bool
    role_zone: str | None = None    # the network zone the role's keys count from (None: anywhere; P1.1b §10)
    keys: list[str]                 # the live grants
    history: list[PermissionGrant]  # every grant, newest first


PermissionKey = Annotated[str, StringConstraints(max_length=150)]


class ChangePermissions(BaseModel):
    """A delta: keys to grant and keys to revoke. A key not named is untouched (so a key the screen does not show —
    its feature is off — is never dropped by a save). Adding a live key or removing one that is not live does
    nothing."""
    model_config = ConfigDict(extra="forbid")
    add: list[PermissionKey] = []
    remove: list[PermissionKey] = []


class KeySource(BaseModel):
    kind: str                   # "direct" | "role" | "org_unit"
    role_id: int | None = None
    role_label: str | None = None
    role_zone: str | None = None  # the role counts only from this network zone (None: anywhere)
    org_unit_id: int | None = None    # kind "org_unit": the unit that carries the role (theirs or one above it)
    org_unit_name: str | None = None


class NetworkInfo(BaseModel):
    zones: list[str]


class OfferedRole(BaseModel):
    id: int
    key: str
    label: str


class UnheldKey(BaseModel):
    """A declared key no active person holds (identity/upgrade.py)."""
    key: str
    label: str
    group: str
    group_label: str
    parent: str | None = None
    parent_label: str | None = None
    # the active roles whose declared starting set has it and that lack it: "Give to a role…" applies it there
    # (identity/starting_set.py); empty: only a release can give it
    offer: list[OfferedRole] = []


class StartingKey(BaseModel):
    key: str
    label: str


class StartingSet(BaseModel):
    """A role's declared starting set, as far as the role lacks it (identity/starting_set.py)."""
    role_id: int
    role_key: str
    version: int
    declared: bool                # the code declares a starting set for this role
    missing: list[StartingKey]    # its keys the role does not have (a feature that is off: not listed)


class ApplyStartingSet(BaseModel):
    """Give the role its missing starting keys: all of them (`keys` absent) or the ones named."""
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=1000)
    base_version: int | None = None
    keys: list[PermissionKey] | None = Field(default=None, max_length=500)


class RoleNobodyHas(BaseModel):
    id: int
    key: str
    label: str
    system: bool
    is_default: bool


class Unheld(BaseModel):
    """What an upgrade left without holders: keys nobody holds and roles nobody has (worked out, never stored)."""
    keys: list[UnheldKey]
    roles: list[RoleNobodyHas]


class RoleZone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone: Annotated[str, StringConstraints(max_length=50)] | None


class UserKey(BaseModel):
    key: str
    label: str | None           # None: no module defines it any more
    direct_grant_id: int | None  # the live direct grant, if any
    sources: list[KeySource]


class UserPermissions(BaseModel):
    user_id: int
    user_active: bool
    keys: list[UserKey]               # every key a live source gives (before the definitions apply)
    history: list[PermissionGrant]    # the direct grants, live or revoked, newest first


class UserRoleGrant(GrantRow):
    role_id: int
    role_key: str
    role_label: str
    role_active: bool


class UserRoles(BaseModel):
    user_id: int
    live: list[UserRoleGrant]
    history: list[UserRoleGrant]


class GrantRole(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_id: int


class KeyRef(BaseModel):
    key: str
    label: str


class PermissionNode(BaseModel):
    key: str
    label: str
    parent: str | None
    requires_feature: str | None
    zones: list[str] | None = None  # the key counts only from these network zones (its definition's floor)
    included_in: list[KeyRef] = []  # broader keys that include it: who holds one of them holds this one too
    held: bool = False          # whether the person asking holds it (the real gate): what they may give
    children: list[PermissionNode] = []


class PermissionGroupOut(BaseModel):
    name: str
    label: str
    permissions: list[PermissionNode]


# ── organization units (P1.1b slice 3) ───────────────────────────────────────
class OrgUnitMemberGrant(GrantRow):
    """A person in a unit (seen from the unit, or from the person)."""
    org_unit_id: int
    org_unit_code: str | None
    org_unit_name: str
    org_unit_path: str              # "North › Toronto": the unit and the units above it
    org_unit_active: bool
    user_id: int
    user_login: str
    user_name: str
    user_active: bool
    manager: bool = False           # P1.2 §5.4: this member manages the unit (a live Manager grant)


class OrgUnitRoleGrant(GrantRow):
    role_id: int
    role_key: str
    role_label: str
    role_active: bool
    role_zone: str | None


class InheritedRole(BaseModel):
    """A role a unit above gives to this unit's members (Q2)."""
    org_unit_id: int
    org_unit_name: str
    role_id: int
    role_label: str
    role_zone: str | None


class OrgUnitMembers(BaseModel):
    org_unit_id: int
    org_unit_active: bool
    live: list[OrgUnitMemberGrant]
    history: list[OrgUnitMemberGrant]


class OrgUnitRoles(BaseModel):
    org_unit_id: int
    org_unit_active: bool
    live: list[OrgUnitRoleGrant]
    history: list[OrgUnitRoleGrant]
    inherited: list[InheritedRole]  # what its members also hold through the units above


class UserOrgUnits(BaseModel):
    user_id: int
    live: list[OrgUnitMemberGrant]
    history: list[OrgUnitMemberGrant]


class AddMember(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int


class SetManager(BaseModel):
    """A member made the unit's manager, or no longer (P1.2 §5.4)."""
    model_config = ConfigDict(extra="forbid")
    manager: bool


class UnitAttributeValue(BaseModel):
    """A unit's value of a declared attribute (P1.2 N1): a tree node's id, a text or a choice; null clears it."""
    model_config = ConfigDict(extra="forbid")
    value: int | str | None


class JoinOrgUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org_unit_id: int


class Impersonate(BaseModel):
    """Login-as: why (required; kept on the session row and in the security log)."""
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class ImpersonationStarted(BaseModel):
    session_id: uuid.UUID
    expires_at: datetime
    target_name: str
    target_id: int  # the person's record (Users), where "Back to my account" returns (ux §7 M3)


class ImpersonationMine(BaseModel):
    """The caller's own live Login-as session, wherever it runs (another browser tab: ux §7 H5). No session id: a tab
    that does not hold the session may end it, not take it over."""
    target_id: int
    target_name: str
    started_at: datetime
    expires_at: datetime


class ImpersonationEnded(BaseModel):
    ended: int


class ImpersonationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    actor_user_id: uuid.UUID
    actor_name: str
    target_user_id: uuid.UUID
    target_name: str
    reason: str
    started_at: datetime
    expires_at: datetime
    ended_at: datetime | None
    end_cause: str | None


class RuleBlockIn(BaseModel):
    """One block of a cell (P1.2 slice 3): its condition (none for All) and its limits — the window in business days
    (`valid_until` inclusive), the network zones it counts from, the export cap."""
    model_config = ConfigDict(extra="forbid")
    condition: dict[str, Any] | None = None
    label: str | None = Field(default=None, max_length=255)
    zones: list[Annotated[str, StringConstraints(max_length=50)]] | None = Field(default=None, max_length=20)
    valid_from: date | None = None
    valid_until: date | None = None
    max_rows: int | None = None


class DataCell(BaseModel):
    """A Data access cell's new state (P1.2): `none` retires its blocks; a reason is kept with the change. `blocks`:
    several blocks, each with its limits (instead of the one `condition`)."""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["all", "conditions", "none", "same"]
    condition: dict[str, Any] | None = None
    blocks: list[RuleBlockIn] | None = Field(default=None, max_length=20)
    reason: str = Field(min_length=1, max_length=1000)


# One of the four, or a transition's `move:<workflow>.<transition>`: the service refuses any other, in words
RuleAction = Annotated[str, Field(max_length=ACTION_MAX)]


class DataPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: Literal["role", "org_unit"]
    owner_id: int
    record_type: str = Field(max_length=100)
    mode: Literal["all", "conditions", "none"]
    condition: dict[str, Any] | None = None
    for_user: int | None = None  # a person's id: "for" them, not "as you"
    # Edit / Delete / Export: counted inside the View rows (the holder's, or this owner's for you): UX round 2 H2
    action: RuleAction = "read"


class DataExplain(BaseModel):
    """Why a person sees a row, or not (P1.2 §10)."""
    model_config = ConfigDict(extra="forbid")
    user_id: int
    record_type: str = Field(max_length=100)
    record_id: int
    action: RuleAction = "read"
    field: str | None = Field(default=None, max_length=100)  # P1.4: also why they see this field as they do
    # Where the person connects from (UX round 4 M6): these zones ([] = outside every zone); None = your network now
    zones: list[str] | None = Field(default=None, max_length=20)


# ── the role screen's one matrix (role-management-ux.md) ──
class ScopeChange(BaseModel):
    """One scope cell's new state (P1.2): which rows the owner gives for the action."""
    model_config = ConfigDict(extra="forbid")
    record_type: str = Field(max_length=100)
    action: RuleAction = "read"
    mode: Literal["all", "conditions", "none", "same"]
    condition: dict[str, Any] | None = None
    blocks: list[RuleBlockIn] | None = Field(default=None, max_length=20)


class FieldChange(BaseModel):
    """One field's new level on the owner (P1.4): hidden / masked / read_only / editable, or null for Default."""
    model_config = ConfigDict(extra="forbid")
    record_type: str = Field(max_length=100)
    field: str = Field(max_length=100)
    level: Literal["hidden", "masked", "read_only", "editable"] | None = None


class RoleAccessChange(BaseModel):
    """A role's whole change, saved as one with one reason: keys (a delta), scopes, the zone (sent: changed; null:
    anywhere) and Default. `base_version`: the role's version the screen started from."""
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=1000)
    base_version: int
    keys: ChangePermissions = ChangePermissions()
    scopes: list[ScopeChange] = Field(default_factory=list, max_length=200)
    fields: list[FieldChange] = Field(default_factory=list, max_length=200)
    zone: Annotated[str, StringConstraints(max_length=50)] | None = None
    is_default: bool | None = None


class UnitAccessChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=1000)
    base_version: int
    scopes: list[ScopeChange] = Field(default_factory=list, max_length=200)
    fields: list[FieldChange] = Field(default_factory=list, max_length=200)


class RoleClone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: RoleKey
    label: Name
    reason: str = Field(max_length=1000)


# ── P1.3 slice 4: a person's sign-in accounts and sessions ─────────────────────────────────
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class SignInAccount(GrantRow):
    """A provider account (issuer, subject) linked to a person, live or unlinked; `reason`: why linked (None: the
    seed), `revoke_reason`: why unlinked."""
    issuer: str
    subject: str
    reason: str | None
    revoke_reason: str | None


class SignInAccounts(BaseModel):
    user_id: int
    live: list[SignInAccount]
    history: list[SignInAccount]


class LinkAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    reason: Reason = ""


class WithReason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason = ""


class UnlinkAccount(WithReason):
    """`sign_out`: also sign the person out everywhere, with the same reason (the screen ticks it by default: a session
    does not record which account opened it)."""
    sign_out: bool = False


class LiveSignInSession(BaseModel):
    """A live session, as an administrator sees it: never its cookie or hash."""
    started_at: datetime
    last_seen_at: datetime
    ends_at: datetime  # the sooner of the idle and the absolute end
    ip: str | None
    browser: str | None
    login_as: bool  # it carries a Login-as


class SessionRevocationRead(BaseModel):
    at: datetime
    by_name: str
    reason: str
    sessions: int


class SignInSessions(BaseModel):
    user_id: int
    live: list[LiveSignInSession]
    signed_out: list[SessionRevocationRead]  # every "Sign out everywhere", newest first
