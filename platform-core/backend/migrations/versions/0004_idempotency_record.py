"""platform.idempotency_record (contract §7.9, §8.1): one row per successful keyed write, kept 24 h

Revision ID: 0004_idempotency_record
Revises: 0003_identity_access
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_idempotency_record"
down_revision = "0003_identity_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_record",
        sa.Column("id_hash", sa.String(64, collation="C"), nullable=False),
        sa.Column("request_hash", sa.String(64, collation="C"), nullable=False),
        sa.Column("operation_id", sa.String(200, collation="C"), nullable=False),
        sa.Column("status", sa.SmallInteger(), nullable=False),
        sa.Column("result_ref", sa.String(200, collation="C"), nullable=True),
        sa.Column("outcomes", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id_hash", name=op.f("pk_idempotency_record")),
        schema="platform",
    )
    op.create_index(op.f("ix_idempotency_record_created_at"), "idempotency_record", ["created_at"], schema="platform")


def downgrade() -> None:
    op.drop_index(op.f("ix_idempotency_record_created_at"), table_name="idempotency_record", schema="platform")
    op.drop_table("idempotency_record", schema="platform")
