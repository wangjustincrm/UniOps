"""Performance Review slice 2: semi-annual / annual / ad hoc cycles.

docs/prd/PERFORMANCE-REVIEW.md §4; docs/design/HR-MODULE-DESIGN.md §9.
Additive: a review gets an optional cycle and review period end.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0002_review_cycles"
down_revision = "0001_performance_probation"
branch_labels = None
depends_on = None

_NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "hr_cycles",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("type", sa.String(15), nullable=False),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("assessment_due", sa.Date, nullable=False),
        sa.Column("share_due", sa.Date, nullable=False),
        sa.Column("ack_due", sa.Date, nullable=False),
        sa.Column("status", sa.String(15), nullable=False, server_default="draft", index=True),
        sa.Column("population", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("form_overrides", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("copied_from", UUID(as_uuid=True)),
        sa.Column("created_by", UUID(as_uuid=True)),
        sa.Column("launched_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("status_reason", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
    )
    op.add_column("hr_reviews", sa.Column("cycle_id", UUID(as_uuid=True), sa.ForeignKey("hr_cycles.id"), nullable=True))
    op.create_index("ix_hr_reviews_cycle_id", "hr_reviews", ["cycle_id"])
    op.add_column("hr_reviews", sa.Column("period_end", sa.Date, nullable=True))


def downgrade() -> None:
    op.drop_column("hr_reviews", "period_end")
    op.drop_index("ix_hr_reviews_cycle_id", table_name="hr_reviews")
    op.drop_column("hr_reviews", "cycle_id")
    op.drop_table("hr_cycles")
