"""platform.change_set: entity change history, partitioned by month, append-only (CORE §4.3, DSC §1.19)

Revision ID: 0005_change_set
Revises: 0004_idempotency_record
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from platform_core.auditing import create_trigger, create_truncate_trigger, ensure_partitions

revision = "0005_change_set"
down_revision = "0004_idempotency_record"
branch_labels = None
depends_on = None

S = "platform"
KINDS = "('user', 'service', 'system', 'anonymous')"


def _partitions_ahead() -> int:
    value = context.config.attributes.get("partitions_ahead")
    return int(value) if value is not None else 3


def upgrade() -> None:
    op.create_table(
        "change_set",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("schema_version", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("record_type", sa.String(100), nullable=False),
        sa.Column("record_id", sa.String(100), nullable=False),
        sa.Column("root_type", sa.String(100), nullable=False),
        sa.Column("root_id", sa.String(100), nullable=False),
        sa.Column("part_no", sa.BigInteger(), nullable=True),
        sa.Column("op", sa.String(16), nullable=False),
        sa.Column("action", sa.String(100), nullable=True),
        sa.Column("reason", sa.String(2000), nullable=True),
        sa.Column("changes", postgresql.JSONB(), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f("pk_change_set")),
        sa.CheckConstraint("op IN ('create', 'update', 'delete')", name=op.f("ck_change_set_op")),
        sa.CheckConstraint(f"actor_kind IN {KINDS}", name=op.f("ck_change_set_actor_kind")),
        sa.CheckConstraint("jsonb_typeof(changes) = 'array'", name=op.f("ck_change_set_changes_array")),
        postgresql_partition_by="RANGE (created_at)",
        schema=S,
    )
    op.create_index("ix_change_set_root", "change_set", ["root_type", "root_id", "created_at"], schema=S)
    op.execute(create_trigger("change_set"))
    op.execute(create_truncate_trigger("change_set"))
    ensure_partitions(op.get_bind(), ("change_set",), _partitions_ahead())


def downgrade() -> None:
    op.drop_table("change_set", schema=S)  # drops its partitions, indexes and triggers
