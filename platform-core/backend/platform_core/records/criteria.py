"""Condition and Criteria (CORE_DESIGN §4.1): structured, storable conditions; no SQL, no code.

Pure data: compiled to SQL and evaluated in Python by data (L2), see ``platform_core.data``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Op = Literal["=", "!=", "in", "not_in", "<", "<=", ">", ">=", "between", "empty", "child_of"]
OPS: frozenset[str] = frozenset({"=", "!=", "in", "not_in", "<", "<=", ">", ">=", "between", "empty", "child_of"})
MAX_CONDITIONS = 50  # bounded size


def is_placeholder(value: Any) -> bool:
    return isinstance(value, str) and len(value) > 2 and value.startswith("{") and value.endswith("}")


@dataclass(frozen=True)
class Condition:
    field: str
    op: Op
    value: Any = None  # a literal or a placeholder key such as "{today}"

    def __post_init__(self) -> None:
        if self.op not in OPS:
            raise ValueError(f"unknown operator {self.op!r}")
        if self.op in ("in", "not_in"):
            if isinstance(self.value, (str, bytes)) or not hasattr(self.value, "__iter__"):
                if not is_placeholder(self.value):
                    raise ValueError(f"{self.op} takes a collection")
            else:
                object.__setattr__(self, "value", tuple(self.value))
        if self.op == "between" and not is_placeholder(self.value):
            if not isinstance(self.value, (tuple, list)) or len(self.value) != 2:
                raise ValueError("between takes (low, high)")
            object.__setattr__(self, "value", tuple(self.value))
        if self.op == "empty" and not isinstance(self.value, bool):
            raise ValueError("empty takes True (is empty) or False (is not empty)")


@dataclass(frozen=True)
class Criteria:
    """all_of: every condition holds; any_of: at least one nested Criteria holds (when given)."""

    all_of: tuple[Condition, ...] = ()
    any_of: tuple["Criteria", ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "all_of", tuple(self.all_of))
        object.__setattr__(self, "any_of", tuple(self.any_of))
        if self.size() > MAX_CONDITIONS:
            raise ValueError(f"criteria larger than {MAX_CONDITIONS} conditions")

    def size(self) -> int:
        return len(self.all_of) + sum(c.size() for c in self.any_of)

    def conditions(self) -> tuple[Condition, ...]:
        out = list(self.all_of)
        for sub in self.any_of:
            out.extend(sub.conditions())
        return tuple(out)
