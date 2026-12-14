"""The demo's tables: one MetaData, the audit trail every module's changes go to."""
from __future__ import annotations

import uuid

from sqlalchemy import Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.audit import AuditRecordMixin


class DemoBase(DeclarativeBase):
    pass


class AuditRecord(AuditRecordMixin, DemoBase):
    __tablename__ = "demo_audit"
    __table_args__ = (Index("ix_demo_audit_entity", "entity", "entity_id", "at"),)
    audit_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
