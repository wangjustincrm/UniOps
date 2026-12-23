"""A person's files on a record: the columns, for the application's own declarative base (docs/design/record-files.md
§4):

    class ContactFile(RecordFileMixin, Base):
        __tablename__ = "<prefix>_record_files"

One table serves every record type of the module: `record_type` and `record_key` name the record, as tasks, file links
and the audit log do (no foreign key). The bytes are kept as received, deferred (a list never loads them). A file is
never deleted here: a remove sets the four removed columns together (a replace also names the newer file); the bytes
stay until a later Erase (§12.5). Audited: an upload, a remove and a replace are each one audit row, and the record's
own History shows them."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from uniops_base.entities import Audited

NAME_MAX, NOTE_MAX, REASON_MAX = 200, 500, 300


class RecordFileMixin(Audited):
    record_type: Mapped[str] = mapped_column(String(80), nullable=False)
    record_key: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(NAME_MAX), nullable=False)
    note: Mapped[str | None] = mapped_column(String(NOTE_MAX), nullable=True)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)  # the type found from the bytes
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    removed_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remove_reason: Mapped[str | None] = mapped_column(String(REASON_MAX + 100), nullable=True)

    @declared_attr
    def replaced_by_id(cls) -> Mapped[int | None]:  # noqa: N805 — the newer file that replaced this one (Q4)
        return mapped_column(ForeignKey(f"{cls.__tablename__}.id"), nullable=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        t = cls.__tablename__
        return (
            Index(f"ix_{t}_record", "record_type", "record_key"),
            # the same bytes are on one record once (another record keeps its own copy, Q2)
            Index(f"uq_{t}_same_file", "record_type", "record_key", "sha256", unique=True,
                  postgresql_where=text("removed_at IS NULL")),
            CheckConstraint("(removed_at IS NULL AND removed_by_name IS NULL AND remove_reason IS NULL) OR "
                            "(removed_at IS NOT NULL AND removed_by_name IS NOT NULL AND remove_reason IS NOT NULL)",
                            name=f"ck_{t}_removed"),
            CheckConstraint("size > 0", name=f"ck_{t}_size"),
        )


__all__ = ["NAME_MAX", "NOTE_MAX", "REASON_MAX", "RecordFileMixin"]
