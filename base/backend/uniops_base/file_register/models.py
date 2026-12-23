"""The file register's columns, for the application's own declarative base (docs/design/file-register.md §3):

    class StoredFile(Record, FileRecordMixin, Base, record_type="app.file", label="File", read=FILES_READ,
                     write=FILES_RETRY, title="remote_name"):
        __tablename__ = "<prefix>_files"
    class FileLink(FileLinkMixin, Base):
        __tablename__ = "<prefix>_file_links"
        files_table = "<prefix>_files"
    class LogEntry(RunLogMixin, Base):
        __tablename__ = "<prefix>_run_log"
        files_table = "<prefix>_files"

A file is kept once: its bytes are never changed, and a row is never deleted. A copy of bytes already stored, a file
that is not the module's, and a file over the size cap are identity rows with no bytes (DUPLICATE, SKIPPED, FAILED
"too large"), so the next pass recognises them and downloads nothing. Its status goes through IN_FILE / OUT_FILE: a
change after the row exists is audited (state.py's bind); the outcome a pass gives a new row is set on the insert (the
run log says it)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, false,
    func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from uniops_base.entities import CreationAudited
from uniops_base.state import StateMachine

IN, OUT = "IN", "OUT"
DIRECTIONS = (IN, OUT)
CONNECTION, APP, PERSON = "CONNECTION", "APP", "PERSON"
ORIGINS = (CONNECTION, APP, PERSON)
UNKNOWN = "UNKNOWN"

# received
PENDING, PROCESSING, PROCESSED, FAILED, SKIPPED, DUPLICATE = (
    "PENDING", "PROCESSING", "PROCESSED", "FAILED", "SKIPPED", "DUPLICATE")
# sent
READY, SENDING, SENT, SUPPRESSED, REPLACED, CANCELLED = "READY", "SENDING", "SENT", "SUPPRESSED", "REPLACED", "CANCELLED"
IN_STATUSES = (PENDING, PROCESSING, PROCESSED, FAILED, SKIPPED, DUPLICATE)
OUT_STATUSES = (READY, SENDING, SENT, FAILED, SUPPRESSED, REPLACED, CANCELLED)
NO_CONTENT = (DUPLICATE, SKIPPED, FAILED)  # FAILED without bytes: over the size cap only

IN_FILE = StateMachine({
    PENDING: {PROCESSING, PROCESSED, FAILED, SKIPPED},
    PROCESSING: {PROCESSED, FAILED, SKIPPED},
    FAILED: {PENDING, SKIPPED},          # Read again, Ignore
    PROCESSED: set(), SKIPPED: set(), DUPLICATE: set(),
}, name="received file", initial=(PENDING, FAILED, SKIPPED, DUPLICATE))
OUT_FILE = StateMachine({
    READY: {SENDING, SUPPRESSED, CANCELLED},
    SENDING: {SENT, FAILED, SUPPRESSED},
    FAILED: {READY, CANCELLED}, SUPPRESSED: {READY, CANCELLED},
    SENT: {REPLACED}, REPLACED: set(), CANCELLED: set(),
}, name="sent file", initial=(READY,))

LEVELS = ("ERROR", "WARNING", "INFO")
ERROR, WARNING, INFO = LEVELS
MESSAGE_MAX = 2000


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class FileRecordMixin(CreationAudited):
    direction: Mapped[str] = mapped_column(String(3), nullable=False)
    origin: Mapped[str] = mapped_column(String(20), nullable=False)
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default=UNKNOWN)
    remote_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remote_mtime: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)  # None: never downloaded (too large)
    # The original bytes. Deferred: a list never loads them; has_content says whether there are any.
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    has_content: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    replaced_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        t = cls.__tablename__
        return (
            CheckConstraint(_one_of("direction", DIRECTIONS), name=f"ck_{t}_direction"),
            CheckConstraint(f"(direction = 'IN' AND {_one_of('status', IN_STATUSES)}) OR "
                            f"(direction = 'OUT' AND {_one_of('status', OUT_STATUSES)})", name=f"ck_{t}_status"),
            CheckConstraint(f"(content IS NOT NULL) = has_content AND (has_content OR {_one_of('status', NO_CONTENT)})",
                            name=f"ck_{t}_content"),
            # identical bytes are stored once; identity rows carry none
            Index(f"uq_{t}_sha256", "sha256", unique=True, postgresql_where=text("content IS NOT NULL")),
            # a received remote file is read once
            Index(f"uq_{t}_remote_file", "connection_id", "remote_name", "size", "remote_mtime", unique=True,
                  postgresql_where=text("direction = 'IN'")),
            Index(f"ix_{t}_created_at", "created_at"),
        )


class FileLinkMixin:
    """A file belongs to a record once (a file read again links nothing twice)."""
    files_table: str  # the module's file table

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_type: Mapped[str] = mapped_column(String(80), nullable=False)
    record_key: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    @declared_attr
    def file_id(cls) -> Mapped[int]:  # noqa: N805
        return mapped_column(ForeignKey(f"{cls.files_table}.id"), nullable=False, index=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        return (UniqueConstraint("file_id", "record_type", "record_key", name=f"uq_{cls.__tablename__}"),)


class RunLogMixin:
    """What happened, in words, enough to find the cause: never an exception's own text, a remote reply or a secret.
    Append-only (its module installs the triggers in its migration)."""
    files_table: str

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    step: Mapped[str] = mapped_column(String(40), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    audit_log_id: Mapped[Any | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    record_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    record_key: Mapped[str | None] = mapped_column(String(80), nullable=True)

    @declared_attr
    def file_id(cls) -> Mapped[int | None]:  # noqa: N805
        return mapped_column(ForeignKey(f"{cls.files_table}.id"), nullable=True, index=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        return (CheckConstraint(_one_of("level", LEVELS), name=f"ck_{cls.__tablename__}_level"),)


def bind(file_model: type) -> type:
    """The file model's status machines (every later change of status audited)."""
    IN_FILE.bind(file_model)
    OUT_FILE.bind(file_model)
    file_model.__audited_fields__ = frozenset(set(file_model.__audited_fields__) | {"kind", "error"})
    return file_model
