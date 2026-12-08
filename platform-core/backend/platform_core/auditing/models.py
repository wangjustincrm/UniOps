"""AuditLog and SecurityEvent (CORE_DESIGN §4.3): append-only, month-partitioned evidence tables.

M0 holds only the tables; AuditScope, AuditWriter, AuditSink and the middleware come in M2.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import CheckConstraint, Index, String, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import AppendOnly, PartitionedEntity, make_library_base
from platform_core.records import Record, RecordKind

# The platform's own tables. The M0 evidence tables stay outside schema `platform` until PR 3a moves them
# (synthetic data only before stage 4, so the move rewrites 0001; DELIVERY_PLAN decision 2).
PlatformBase = make_library_base(None)

PARTITION_BY = "RANGE (created_at)"
EVIDENCE_TABLES = ("platform_audit_log", "platform_security_event")
SAFE_META_MAX_BYTES = 4096


def _partitioned(*args: Any) -> tuple[Any, ...]:
    return (*args, {"postgresql_partition_by": PARTITION_BY})


class AuditLog(Record, AppendOnly, PartitionedEntity, PlatformBase, kind=RecordKind.LOG, read="platform.audit.read",
               retention="keep_forever"):
    __tablename__ = "platform_audit_log"
    __table_args__ = _partitioned(
        CheckConstraint("result IN ('success', 'failed', 'denied')", name="result"),
        CheckConstraint("origin IN ('request', 'job', 'outbox', 'cli', 'test')", name="origin"),
        CheckConstraint("actor_kind IN ('user', 'service', 'system', 'anonymous')", name="actor_kind"),
        CheckConstraint(f"octet_length(safe_meta::text) <= {SAFE_META_MAX_BYTES}", name="safe_meta_size"),
        Index("ix_platform_audit_log_action_actor", "action", "actor_id", "created_at"),
    )

    actor_id: Mapped[str | None] = mapped_column(String(64))
    actor_kind: Mapped[str] = mapped_column(String(16))
    actor_name: Mapped[str] = mapped_column(String(200))
    on_behalf_of: Mapped[str | None] = mapped_column(String(64))
    on_behalf_of_name: Mapped[str | None] = mapped_column(String(200))
    correlation_id: Mapped[str] = mapped_column(String(64))
    causation_id: Mapped[str | None] = mapped_column(String(64))
    origin: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(100))
    ref_type: Mapped[str | None] = mapped_column(String(100))
    ref_id: Mapped[str | None] = mapped_column(String(100))
    result: Mapped[str] = mapped_column(String(16))
    safe_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))


class SecurityEvent(Record, AppendOnly, PartitionedEntity, PlatformBase, kind=RecordKind.LOG,
                    read="platform.security.read", retention="platform.security"):
    __tablename__ = "platform_security_event"
    __table_args__ = _partitioned(
        CheckConstraint("actor_kind IN ('user', 'service', 'system', 'anonymous')", name="actor_kind"),
        CheckConstraint(f"octet_length(safe_meta::text) <= {SAFE_META_MAX_BYTES}", name="safe_meta_size"),
        Index("ix_platform_security_event_kind_ip", "kind", "ip", "created_at"),
        Index("ix_platform_security_event_kind_prefix", "kind", text("(safe_meta ->> 'prefix')"), "created_at"),
    )

    actor_id: Mapped[str | None] = mapped_column(String(64))
    actor_kind: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(64))
    safe_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    ip: Mapped[str | None] = mapped_column(INET)  # PERSONAL
    user_agent: Mapped[str | None] = mapped_column(String(512))  # PERSONAL
