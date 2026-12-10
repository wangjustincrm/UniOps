"""CategoryNote: at most one note per category. ``category_id`` is catalog's key without an FK (D0-1); catalog
deactivates categories and never deletes them, so the key stays valid."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Mapped

from modules.catalog.contracts import CATEGORY
from platform_core.data import AuditedAggregateRoot, external_ref_column, live_unique, make_base, text_column
from platform_core.records import RecordKind

from .. import SCHEMA
from ..contracts.permissions import MANAGE, READ

Base = make_base(SCHEMA)


class CategoryNote(AuditedAggregateRoot[UUID], Base,
                   record_type="notes.category_note", kind=RecordKind.MASTER, read=READ, write=MANAGE):
    __tablename__ = "notes_category_note"
    __table_args__ = (live_unique("category_id", name="uq_notes_category_note_category_id"),)
    category_id: Mapped[UUID] = external_ref_column(CATEGORY, UUID, index=False)  # the unique index serves it
    text: Mapped[str | None] = text_column(500)
