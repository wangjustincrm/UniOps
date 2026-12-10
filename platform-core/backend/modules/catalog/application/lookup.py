"""CategoryLookupService: the only way other modules reach categories. This file lists who they are."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from platform_core.domain import ReadOnlyRepository
from platform_core.kernel import BusinessError
from platform_core.services import IntegrationService, internal_only

from ..contracts import CategoryRefDto
from ..domain.entities import Category


class CategoryLookupService(IntegrationService):
    @internal_only(callers=("notes", "requests"), reason="check that a category exists; show it by name")
    async def get_many(self, ids: Sequence[UUID]) -> Mapping[UUID, CategoryRefDto]:
        return {c.id: CategoryRefDto(id=c.id, code=c.code, name=c.name, active=c.active) for c in await self._read(ids)}

    @internal_only(callers=("requests",), reason="a request may use only an active category")
    async def require_active(self, ids: Sequence[UUID], *, field: str) -> None:
        active = {c.id for c in await self._read(ids) if c.active}
        if set(ids) - active:
            raise BusinessError("catalog.category.inactive", field=field)

    async def _read(self, ids: Sequence[UUID]) -> Sequence[Category]:
        repo = ReadOnlyRepository[Category, UUID](self.uow)
        return (await repo.session.scalars(repo.query().where(Category.id.in_(set(ids))))).all()
