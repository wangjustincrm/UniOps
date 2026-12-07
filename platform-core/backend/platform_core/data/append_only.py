"""AppendOnly capability (CORE_DESIGN §4.2): no UPDATE/DELETE outside the ``mutable`` allowlist."""

from __future__ import annotations

import weakref
from typing import Any, ClassVar

from platform_core.records import Capability, RecordKind


class AppendOnly(Capability):
    capability: ClassVar[str] = "append_only"
    kwargs: ClassVar[tuple[str, ...]] = ("mutable",)
    kinds: ClassVar[frozenset[RecordKind] | None] = frozenset({RecordKind.ENTRY, RecordKind.LOG})

    _mapped: ClassVar["weakref.WeakSet[type]"] = weakref.WeakSet()

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if getattr(cls, "__table__", None) is not None:  # mapped by the declarative base above
            AppendOnly._mapped.add(cls)

    @classmethod
    def mutable_columns(cls) -> frozenset[str]:
        spec: Any = getattr(cls, "__record_spec__", None) or {}
        return frozenset(spec.get("capabilities", {}).get("append_only", {}).get("mutable", ()))


def append_only_class(table_name: str | None) -> type[AppendOnly] | None:
    """The mapped AppendOnly class of a table name (used to refuse bulk DML)."""
    if not table_name:
        return None
    for cls in list(AppendOnly._mapped):
        if cls.__table__.name == table_name:
            return cls  # type: ignore[return-value]
    return None
