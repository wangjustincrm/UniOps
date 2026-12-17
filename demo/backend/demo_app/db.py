"""The demo's tables: one MetaData, the audit trail every module's changes go to."""
from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.audit import AuditRecordMixin
from uniops_base.auditing.models import AuditLogActionMixin, AuditLogMixin
from uniops_base.security_log import SecurityLogRecordMixin
from uniops_base.table_settings import TableSettingsMixin
from uniops_base.views import UserViewMixin


class DemoBase(DeclarativeBase):
    pass


class AuditRecord(AuditRecordMixin, DemoBase):
    __tablename__ = "demo_audit"
    __table_args__ = (Index("ix_demo_audit_entity", "entity", "entity_id", "at"),)
    audit_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)


# The request log (audit-log note §3.1): one row per saved request or background scope, and its actions. With
# demo_audit (the entity changes), append-only at the database level (seed.create_tables installs the triggers).
class DemoAuditLog(AuditLogMixin, DemoBase):
    __tablename__ = "demo_audit_logs"
    __table_args__ = (Index("ix_demo_audit_logs_time", "execution_time"),)


class DemoAuditLogAction(AuditLogActionMixin, DemoBase):
    __tablename__ = "demo_audit_log_actions"
    audit_log_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("demo_audit_logs.id"),
                                                    nullable=False, index=True)


# The security log (phase 2 gap 10): refusals, a data filter turned off, what the server started with.
class DemoSecurityLog(SecurityLogRecordMixin, DemoBase):
    __tablename__ = "demo_security_log"


class DemoUserView(UserViewMixin, DemoBase):
    """A person's own saved view of a list (the base's views.py)."""
    __tablename__ = "demo_user_views"
    __table_args__ = (
        # a name once per person and list, whatever its case; at most one default per person and list
        Index("uq_demo_user_views_name", "user_id", "resource", func.lower(text("name")), unique=True),
        Index("uq_demo_user_views_default", "user_id", "resource", unique=True, postgresql_where=text("is_default")),
    )


class DemoTableSetting(TableSettingsMixin, DemoBase):
    """A list's table settings for everyone (the base's table_settings.py): one override per list."""
    __tablename__ = "demo_table_settings"
    __table_args__ = (Index("uq_demo_table_settings_resource", "resource", unique=True),)


APPEND_ONLY = ("demo_audit", "demo_audit_logs", "demo_audit_log_actions", "demo_security_log")
