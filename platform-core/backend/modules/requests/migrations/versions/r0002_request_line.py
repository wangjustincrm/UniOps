"""requests.requests_request_line

Revision ID: r0002_request_line
Revises: r0001_request
"""
from alembic import op
import sqlalchemy as sa

revision = "r0002_request_line"
down_revision = "r0001_request"
branch_labels = None
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"
T = "requests_request_line"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("created_by_kind", sa.String(16, collation="C"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("updated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{T}")),
        sa.ForeignKeyConstraint(["request_id"], ["requests.requests_request.id"], ondelete="CASCADE",
                                name=op.f(f"fk_{T}_request_id_requests_request")),
        sa.UniqueConstraint("request_id", "line_no", name="uq_requests_request_line_no"),
        sa.CheckConstraint("line_no >= 1", name=op.f(f"ck_{T}_line_no_positive")),
        sa.CheckConstraint("quantity = round(quantity, 3)", name=op.f(f"ck_{T}_quantity_scale")),
        sa.CheckConstraint("quantity <> 'NaN'::numeric AND abs(quantity) < 10000000000::numeric",
                           name=op.f(f"ck_{T}_quantity_range")),
        sa.CheckConstraint("scale(quantity) = scale(trim_scale(quantity))", name=op.f(f"ck_{T}_quantity_canonical")),
        sa.CheckConstraint("quantity > 0", name=op.f(f"ck_{T}_quantity_positive")),
        sa.CheckConstraint(f"created_by_kind IN {KINDS}", name=op.f(f"ck_{T}_created_by_kind")),
        sa.CheckConstraint(f"updated_by_kind IS NULL OR updated_by_kind IN {KINDS}", name=op.f(f"ck_{T}_updated_by_kind")),
        schema="requests",
    )


def downgrade() -> None:
    op.drop_table(T, schema="requests")
