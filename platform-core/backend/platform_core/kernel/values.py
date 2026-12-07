"""Severity and Finding (CORE_DESIGN §4.0): the outcome of a domain check, pure data."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

Primitive = str | int | bool | None
_PRIMITIVES = (str, int, bool, type(None))


class Severity(StrEnum):
    BLOCK = "block"
    REASON = "reason_required"
    CONFIRM = "confirm"
    WARN = "warn"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    params: Mapping[str, Primitive] = field(default_factory=dict)
    field: str | None = None

    def __post_init__(self) -> None:
        for key, value in self.params.items():
            if not isinstance(value, _PRIMITIVES):
                raise TypeError(f"Finding param {key!r} must be a primitive")
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))  # immutable copy

    def __hash__(self) -> int:
        return hash((self.code, self.severity, tuple(sorted(self.params.items())), self.field))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Finding):
            return NotImplemented
        return (self.code, self.severity, dict(self.params), self.field) == \
            (other.code, other.severity, dict(other.params), other.field)

    @property
    def overridable(self) -> bool:
        """BLOCK is never overridable."""
        return self.severity is not Severity.BLOCK

    def digest(self) -> str:
        """sha256 over the code and the canonical params (sorted keys, compact JSON)."""
        canonical = json.dumps({"code": self.code, "params": dict(self.params)}, sort_keys=True,
                               separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
