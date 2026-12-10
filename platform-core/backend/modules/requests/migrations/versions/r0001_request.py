"""requests.requests_request

Revision ID: r0001_request
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "r0001_request"
down_revision = None
branch_labels = ("requests",)
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"


def upgrade() -> None:
    op.create_table(
        "requests_request",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("details", sa.String(1000), nullable=True),
        sa.Column("status", sa.String(32, collation="C"), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("decided_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.Column("decision_note", sa.String(2000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("created_by_kind", sa.String(16, collation="C"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("updated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requests_request")),
        sa.CheckConstraint("status IN ('draft', 'submitted', 'approved', 'rejected')",
                           name=op.f("ck_requests_request_status_value")),
        sa.CheckConstraint("status = 'draft' OR submitted_at IS NOT NULL", name=op.f("ck_requests_request_submitted")),
        sa.CheckConstraint("(status IN ('approved', 'rejected')) = (decided_at IS NOT NULL)",
                           name=op.f("ck_requests_request_decided")),
        sa.CheckConstraint("decided_by IS NULL OR created_by IS NULL OR decided_by <> created_by",
                           name=op.f("ck_requests_request_decided_by_other")),
        sa.CheckConstraint(f"decided_by_kind IS NULL OR decided_by_kind IN {KINDS}",
                           name=op.f("ck_requests_request_decided_by_kind")),
        sa.CheckConstraint(f"created_by_kind IN {KINDS}", name=op.f("ck_requests_request_created_by_kind")),
        sa.CheckConstraint(f"updated_by_kind IS NULL OR updated_by_kind IN {KINDS}",
                           name=op.f("ck_requests_request_updated_by_kind")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_requests_request_version_positive")),
        schema="requests",
    )
    op.create_index(op.f("ix_requests_request_category_id"), "requests_request", ["category_id"], schema="requests")


def downgrade() -> None:
    op.drop_index(op.f("ix_requests_request_category_id"), table_name="requests_request", schema="requests")
    op.drop_table("requests_request", schema="requests")
