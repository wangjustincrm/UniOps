"""PermissionDef (CORE §4.4 access): declared by a module in code, synced into ``platform.permission``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


@dataclass(frozen=True)
class PermissionDef:
    key: str
    label_key: str
    group: str
    parent: str | None = None
    privileged: bool = False
    definition_kind: ClassVar[str] = "permission"

    def __post_init__(self) -> None:
        if not KEY_RE.match(self.key) or len(self.key) > 100:
            raise ValueError(f"permission.key_invalid: {self.key!r}")
        if self.parent is not None and not KEY_RE.match(self.parent):
            raise ValueError(f"permission.parent_invalid: {self.parent!r}")


def permission_defs(*keys: str, group: str, privileged: frozenset[str] = frozenset()) -> tuple[PermissionDef, ...]:
    """The common case: label key = "<key>.label"."""
    return tuple(PermissionDef(k, f"{k}.label", group, privileged=k in privileged) for k in keys)


# The platform's own permission keys and the one role every deployment starts with.
PLATFORM_PERMISSIONS = permission_defs(
    "platform.audit.read", "platform.security.read", "platform.user.read", "platform.user.manage",
    "platform.role.read", "platform.role.manage", group="platform",
    privileged=frozenset({"platform.user.manage", "platform.role.manage"}))
PLATFORM_ROLES = {"platform.admin": tuple(d.key for d in PLATFORM_PERMISSIONS)}
