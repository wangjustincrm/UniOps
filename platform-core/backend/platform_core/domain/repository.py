"""ReadOnlyRepository and Repository (M1 §2.7; CORE §4.4a), stage-1 subset.

Load and save aggregates through the UoW's guarded session; never commit; no business rules.
Built: ``query``, ``find``, ``get``, ``get_page``, ``get_count``, ``get_for`` (lock, scope, version),
``insert``, ``update``, ``delete``. Every read goes through the unit of work's filters (soft delete, row scope),
so a row the actor may not see is "not found" (404) exactly like a missing one. ``get_for`` adds the 403 for a row
the actor may read but not change (``scope.action_denied``).
"""

from __future__ import annotations

import types
from collections.abc import Sequence
from typing import Any, ClassVar, Generic, TypeVar, final

from sqlalchemy import Select, func, select
from sqlalchemy.orm import selectinload

from platform_core.data import AppendOnly, Entity, Scoped, SoftDelete, UnitOfWork, Versioned, in_scope
from platform_core.kernel import BusinessError, NotFound, PermissionDenied, PlatformError, bound_args

TEntity = TypeVar("TEntity")
TKey = TypeVar("TKey")

MAX_PAGE = 1000


class ReadOnlyRepository(Generic[TEntity, TKey]):
    entity: ClassVar[type]
    key_type: ClassVar[type]
    _bound: ClassVar[dict[tuple[Any, ...], type]] = {}

    def __class_getitem__(cls, params: Any) -> Any:
        """``Repository[Category, UUID]`` → one cached bound subclass (same params, same class object)."""
        alias = super().__class_getitem__(params)  # type: ignore[misc]
        params = params if isinstance(params, tuple) else (params,)
        if any(isinstance(p, TypeVar) for p in params):
            return alias  # used as a generic base
        key = (cls, *params)
        if key not in ReadOnlyRepository._bound:
            ReadOnlyRepository._bound[key] = types.new_class(f"{cls.__name__}[{params[0].__name__}]", (alias,))
        return ReadOnlyRepository._bound[key]

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        args = bound_args(cls, ReadOnlyRepository)
        if any(isinstance(a, TypeVar) for a in args):
            return  # still generic
        entity, key_type = args
        if not (isinstance(entity, type) and issubclass(entity, Entity) and hasattr(entity, "__table__")):
            raise TypeError(f"{cls.__name__}: repository.not_entity ({entity!r})")
        cls.entity, cls.key_type = entity, key_type
        for name in ("get_for", "insert", "update", "delete"):
            if name in cls.__dict__ and cls is not Repository:
                raise TypeError(f"{cls.__name__}: repository.final_override ({name})")

    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    @property
    def session(self) -> Any:
        return self.uow.session

    def query(self) -> Select:
        return select(self.entity)

    def _key_clause(self, key: Any) -> Any:
        fields = self.entity.__key_fields__
        values = key if isinstance(key, tuple) else (key,)
        if len(values) != len(fields):
            raise PlatformError("repository.key_type_mismatch")
        return [getattr(self.entity, f) == v for f, v in zip(fields, values)]

    async def find(self, key: TKey) -> TEntity | None:
        """None for a missing record (and, once scope exists, for a concealed one alike)."""
        return (await self.session.scalars(self.query().where(*self._key_clause(key)))).one_or_none()

    async def get(self, key: TKey) -> TEntity:
        found = await self.find(key)
        if found is None:
            raise NotFound("record.not_found")
        return found

    async def load(self, entity: TEntity, *relations: str) -> None:
        """Loads the named relationships of an entity this session holds (details are never loaded by themselves)."""
        stmt = self.query().where(*self._key_clause(entity.get_keys()))  # type: ignore[attr-defined]
        (await self.session.scalars(stmt.options(*(selectinload(getattr(self.entity, r)) for r in relations)))).one()

    async def get_page(self, stmt: Select, *, offset: int, limit: int) -> list[TEntity]:
        """Rows of an already filtered and sorted statement; the key columns are the last tie-breaker."""
        if offset < 0 or not 1 <= limit <= MAX_PAGE:
            raise BusinessError("repository.page_invalid")
        stmt = stmt.order_by(*(getattr(self.entity, f).asc() for f in self.entity.__key_fields__))
        return list((await self.session.scalars(stmt.offset(offset).limit(limit))).all())

    async def get_count(self, stmt: Select, *, cap: int | None = None) -> int:
        """Rows of ``stmt`` (ordering removed), counted up to ``cap`` + 1 when a cap is given."""
        inner = stmt.order_by(None)
        if cap is not None:
            inner = inner.limit(cap + 1)
        return int((await self.session.execute(select(func.count()).select_from(inner.subquery()))).scalar_one())


class Repository(ReadOnlyRepository[TEntity, TKey]):
    @final
    async def get_for(self, key: TKey, action: str = "write", *, version: int | None, lock: bool = True) -> TEntity:
        """The row to change: ``SELECT … FOR UPDATE``; 404 ``record.not_found`` (missing or not visible); 403
        ``scope.action_denied`` when visible but outside the scope of ``action``; Versioned: 422
        ``record.version_required`` without a version, 409 ``record.stale_version`` on a different one."""
        stmt = self.query().where(*self._key_clause(key))
        if lock:
            stmt = stmt.with_for_update()
        entity = (await self.session.scalars(stmt)).one_or_none()
        if entity is None:
            raise NotFound("record.not_found")
        if action != "read" and isinstance(entity, Scoped):
            if not await in_scope(self.uow, entity, action):
                raise PermissionDenied("scope.action_denied")
            self.uow.items["scope_checked"].append((type(entity), entity.get_keys(), action))
        if isinstance(entity, Versioned):
            if version is None:
                raise BusinessError("record.version_required", field="version")
            entity.check_version(version)
        return entity

    @final
    async def insert(self, entity: TEntity, *, auto_save: bool = False) -> TEntity:
        self.session.add(entity)
        if auto_save:
            await self.uow.flush()
        return entity

    @final
    async def update(self, entity: TEntity, *, auto_save: bool = False) -> TEntity:
        if auto_save:
            await self.uow.flush()
        return entity

    @final
    async def delete(self, entity: TEntity, *, auto_save: bool = False) -> None:
        """Removes a row loaded by ``get_for(..., "delete")``: a SoftDelete row gets ``deleted_at`` (who and when are
        stamped by the unit of work), any other is deleted; an append-only row never (``record.append_only``)."""
        if isinstance(entity, AppendOnly):
            raise BusinessError("record.append_only", {"table": entity.__tablename__, "op": "delete"})
        if isinstance(entity, SoftDelete):
            entity.deleted_at = self.uow.now
        else:
            await self.session.delete(entity)
        if auto_save:
            await self.uow.flush()


def sort_columns(entity: type, fields: Sequence[tuple[str, bool]]) -> list[Any]:
    """ORDER BY terms, NULLS LAST, for (python field, desc) pairs already allowlisted by the caller."""
    terms = []
    for name, desc in fields:
        col = getattr(entity, name)
        terms.append((col.desc() if desc else col.asc()).nulls_last())
    return terms
