"""platform evidence tables: AuditLog and SecurityEvent, partitioned by month, append-only trigger

Revision ID: 0001_platform_evidence
Revises:
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from platform_core.auditing import (CREATE_FUNCTION, DROP_FUNCTION, EVIDENCE_TABLES, create_trigger,
                                    create_truncate_trigger, ensure_partitions)

revision = "0001_platform_evidence"
down_revision = None
branch_labels = None
depends_on = None

PARTITION_BY = "RANGE (created_at)"


def _partitions_ahead() -> int:
    value = context.config.attributes.get("partitions_ahead")
    return int(value) if value is not None else 3


def _evidence_columns(name: str) -> list:
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f(f"pk_{name}")),
    ]


def upgrade() -> None:
    op.execute(CREATE_FUNCTION)
    op.create_table(
        "platform_audit_log",
        *_evidence_columns("platform_audit_log"),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("actor_name", sa.String(200), nullable=False),
        sa.Column("on_behalf_of", sa.String(64), nullable=True),
        sa.Column("on_behalf_of_name", sa.String(200), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("causation_id", sa.String(64), nullable=True),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("ref_type", sa.String(100), nullable=True),
        sa.Column("ref_id", sa.String(100), nullable=True),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("safe_meta", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint("result IN ('success', 'failed', 'denied')", name=op.f("ck_platform_audit_log_result")),
        sa.CheckConstraint("origin IN ('request', 'job', 'outbox', 'cli', 'test')", name=op.f("ck_platform_audit_log_origin")),
        sa.CheckConstraint("actor_kind IN ('user', 'service', 'system', 'anonymous')",
                           name=op.f("ck_platform_audit_log_actor_kind")),
        sa.CheckConstraint("octet_length(safe_meta::text) <= 4096", name=op.f("ck_platform_audit_log_safe_meta_size")),
        postgresql_partition_by=PARTITION_BY,
    )
    op.create_index("ix_platform_audit_log_action_actor", "platform_audit_log", ["action", "actor_id", "created_at"])
    op.create_table(
        "platform_security_event",
        *_evidence_columns("platform_security_event"),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("safe_meta", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.CheckConstraint("actor_kind IN ('user', 'service', 'system', 'anonymous')",
                           name=op.f("ck_platform_security_event_actor_kind")),
        sa.CheckConstraint("octet_length(safe_meta::text) <= 4096", name=op.f("ck_platform_security_event_safe_meta_size")),
        postgresql_partition_by=PARTITION_BY,
    )
    op.create_index("ix_platform_security_event_kind_ip", "platform_security_event", ["kind", "ip", "created_at"])
    op.create_index("ix_platform_security_event_kind_prefix", "platform_security_event",
                    ["kind", sa.text("(safe_meta ->> 'prefix')"), "created_at"])
    for table in EVIDENCE_TABLES:
        op.execute(create_trigger(table))
        op.execute(create_truncate_trigger(table))
    ensure_partitions(op.get_bind(), EVIDENCE_TABLES, _partitions_ahead())


def downgrade() -> None:
    op.drop_table("platform_security_event")  # drops its partitions, indexes and trigger
    op.drop_table("platform_audit_log")
    op.execute(DROP_FUNCTION)
