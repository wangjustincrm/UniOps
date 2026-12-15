from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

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
    kind: str                   # "direct" | "role"
    role_id: int | None = None
    role_label: str | None = None
    role_zone: str | None = None  # the role counts only from this network zone (None: anywhere)


class NetworkInfo(BaseModel):
    zones: list[str]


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


class PermissionNode(BaseModel):
    key: str
    label: str
    parent: str | None
    requires_feature: str | None
    zones: list[str] | None = None  # the key counts only from these network zones (its definition's floor)
    held: bool = False          # whether the person asking holds it (the real gate): what they may give
    children: list[PermissionNode] = []


class PermissionGroupOut(BaseModel):
    name: str
    label: str
    permissions: list[PermissionNode]
