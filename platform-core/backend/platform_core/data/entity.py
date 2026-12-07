"""Entity and the Audited family (CORE_DESIGN §4.2)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column


class Entity:
    """Provenance without a key. created_at is uow.now, stamped by the rank-10 provenance hook."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CreationAudited(Entity):
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_name: Mapped[str] = mapped_column(String(200), nullable=False)


class Audited(CreationAudited):
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
