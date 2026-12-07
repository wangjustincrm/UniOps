"""PlaceholderDef (CORE_DESIGN §4.2): values such as "{today}" inside stored criteria."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar

from platform_core.kernel import BusinessError
from platform_core.records import CatalogView, Criteria, FieldKind, UowView, is_placeholder


@dataclass(frozen=True)
class PlaceholderDef:
    key: str
    kind: FieldKind
    resolve: Callable[[UowView], Awaitable[Any]]
    definition_kind: ClassVar[str] = "placeholder"

    def validate(self, catalog: CatalogView) -> list[str]:
        return [] if is_placeholder(self.key) else [f"placeholder.key_invalid: {self.key}"]


async def _today(uow: UowView) -> date:
    """The business day of the UoW's one instant."""
    return uow.now.astimezone(uow.ctx.clock.zone).date()


TODAY = PlaceholderDef("{today}", FieldKind.DATE, _today)


async def resolve_placeholders(c: Criteria, uow: UowView,
                               defs: Mapping[str, PlaceholderDef] | CatalogView) -> dict[str, Any]:
    """Resolve every placeholder key the criteria use, once. compile_criteria/admits take the result."""
    table = defs.definitions("placeholder") if isinstance(defs, CatalogView) else defs
    keys: set[str] = set()
    for cond in c.conditions():
        values = cond.value if isinstance(cond.value, tuple) else (cond.value,)
        keys.update(v for v in values if is_placeholder(v))
    out = {}
    for key in sorted(keys):
        pdef = table.get(key)
        if pdef is None:
            raise BusinessError("criteria.placeholder_unknown", {"placeholder": key})
        out[key] = await pdef.resolve(uow)  # type: ignore[union-attr]
    return out
