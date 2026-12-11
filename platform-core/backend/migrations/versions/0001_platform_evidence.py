"""schema `platform`; evidence tables audit_log and security_event, partitioned by month, append-only trigger

Revision ID: 0001_platform_evidence
Revises:

Rewritten in PR 3a (synthetic data only before stage 4, DELIVERY_PLAN decision 2): every object is created in
schema `platform`, which is created first. manage.py also creates it before the chain runs, because alembic
writes the version table (platform.alembic_version) before any migration; IF NOT EXISTS keeps both orders safe.
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from platform_core.auditing import (CREATE_FUNCTION, DROP_FUNCTION, create_trigger, create_truncate_trigger,
                                    ensure_partitions)

revision = "0001_platform_evidence"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "platform"
# frozen: the tables THIS revision creates (change_set comes in 0005 and is in auditing.EVIDENCE_TABLES too)
EVIDENCE_TABLES = ("audit_log", "security_event")
PARTITION_BY = "RANGE (created_at)"
KINDS = "('user', 'service', 'system', 'anonymous')"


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
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    op.execute(CREATE_FUNCTION)
    op.create_table(
        "audit_log",
        *_evidence_columns("audit_log"),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("on_behalf_of", sa.String(64), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("causation_id", sa.String(64), nullable=True),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("ref_type", sa.String(100), nullable=True),
        sa.Column("ref_id", sa.String(100), nullable=True),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("safe_meta", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint("result IN ('success', 'failed', 'denied')", name=op.f("ck_audit_log_result")),
        sa.CheckConstraint("origin IN ('request', 'job', 'outbox', 'cli', 'test')", name=op.f("ck_audit_log_origin")),
        sa.CheckConstraint(f"actor_kind IN {KINDS}", name=op.f("ck_audit_log_actor_kind")),
        sa.CheckConstraint("octet_length(safe_meta::text) <= 4096", name=op.f("ck_audit_log_safe_meta_size")),
        postgresql_partition_by=PARTITION_BY,
        schema=SCHEMA,
    )
    op.create_index("ix_audit_log_action_actor", "audit_log", ["action", "actor_id", "created_at"], schema=SCHEMA)
    op.create_table(
        "security_event",
        *_evidence_columns("security_event"),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("safe_meta", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.CheckConstraint(f"actor_kind IN {KINDS}", name=op.f("ck_security_event_actor_kind")),
        sa.CheckConstraint("octet_length(safe_meta::text) <= 4096", name=op.f("ck_security_event_safe_meta_size")),
        postgresql_partition_by=PARTITION_BY,
        schema=SCHEMA,
    )
    op.create_index("ix_security_event_kind_ip", "security_event", ["kind", "ip", "created_at"], schema=SCHEMA)
    op.create_index("ix_security_event_kind_prefix", "security_event",
                    ["kind", sa.text("(safe_meta ->> 'prefix')"), "created_at"], schema=SCHEMA)
    for table in EVIDENCE_TABLES:
        op.execute(create_trigger(table))
        op.execute(create_truncate_trigger(table))
    ensure_partitions(op.get_bind(), EVIDENCE_TABLES, _partitions_ahead())


def downgrade() -> None:
    op.drop_table("security_event", schema=SCHEMA)  # drops its partitions, indexes and trigger
    op.drop_table("audit_log", schema=SCHEMA)
    op.execute(DROP_FUNCTION)
    # schema `platform` stays: it holds this chain's version table
