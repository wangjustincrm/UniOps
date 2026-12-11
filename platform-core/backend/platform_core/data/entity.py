"""Entity[TKey] and the audited family (M1 §2.4; DSC §1.4–§1.7; MIXIN_SCHEMA version 1).

Column mixins first, ``Entity[TKey]`` last in each composite class. The key column is added by the data
``Base`` from TKey (keys.py) unless the class declares its own primary key. No ``*_by_name`` column exists:
``*_by`` holds the actor id for USER and SERVICE and NULL for SYSTEM and ANONYMOUS; ``*_by_kind`` always the kind.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar, Generic, TypeVar, final

from sqlalchemy import BigInteger, DateTime, Identity, String
from sqlalchemy.orm import Mapped, mapped_column

from .versioned import Versioned

TKey = TypeVar("TKey")

KIND_VALUES = "('user', 'service', 'system', 'anonymous')"


def actor_id_column(nullable: bool = True) -> Any:
    """A ``*_by`` stamp: always the actor of the change that sets it, which its history row already names."""
    return mapped_column(String(64, collation="C"), nullable=nullable, info={"history": False})


def actor_kind_column(*, nullable: bool, check: str) -> Any:
    sql = f"{{c}} IN {KIND_VALUES}" if not nullable else f"{{c}} IS NULL OR {{c}} IN {KIND_VALUES}"
    return mapped_column(String(16, collation="C"), nullable=nullable, info={"checks": ((check, sql),), "history": False})


def stamp_actor(actor: Any) -> tuple[str | None, str]:
    """(id, kind) for a ``*_by`` / ``*_by_kind`` pair: the id only for USER and SERVICE (DSC §1.4)."""
    kind = str(actor.kind.value)
    return (actor.id if kind in ("user", "service") else None), kind


class Composite:
    """TKey marker: a 2–4 part key declared by the class."""


class Entity(Generic[TKey]):
    """A row with an identity. ``get_keys()`` is final: the PK attributes in PK column order (DSC §1.3)."""

    __key_fields__: ClassVar[tuple[str, ...]] = ()

    @final
    def get_keys(self) -> tuple[Any, ...]:
        return tuple(getattr(self, name) for name in type(self).__key_fields__)


class HasCreationTime:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CreationAudited(HasCreationTime):
    created_by: Mapped[str | None] = actor_id_column()
    created_by_kind: Mapped[str] = actor_kind_column(nullable=False, check="created_by_kind")


class Audited(CreationAudited):
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str | None] = actor_id_column()
    updated_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="updated_by_kind")


class SoftDelete:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by: Mapped[str | None] = actor_id_column()
    deleted_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="deleted_by_kind")

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class FullAudited(SoftDelete, Audited):
    pass


class CreationAuditedEntity(CreationAudited, Entity[TKey]):
    pass


class AuditedEntity(Audited, Entity[TKey]):
    pass


class FullAuditedEntity(FullAudited, Entity[TKey]):
    pass


class AggregateRoot(Versioned, Entity[TKey]):
    """The consistency boundary: versioned. Local and distributed events arrive with their drain (stage 3/4)."""


class BasicAggregateRoot(Entity[TKey]):
    """An aggregate root without a version; it cannot own PARTs."""


class CreationAuditedAggregateRoot(CreationAudited, AggregateRoot[TKey]):
    pass


class AuditedAggregateRoot(Audited, AggregateRoot[TKey]):
    pass


class FullAuditedAggregateRoot(FullAudited, AggregateRoot[TKey]):
    pass


class PartitionedEntity(HasCreationTime, Entity[int]):
    """Month-partitioned ENTRY/LOG rows: PK (id, created_at), because PostgreSQL requires the partition key in
    every unique constraint. id stays unique through its identity; ``get_keys()`` = (id,). References to these
    rows carry (id, created_at) (DSC §1.18, option A)."""

    __partitioned__: ClassVar[bool] = True
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
