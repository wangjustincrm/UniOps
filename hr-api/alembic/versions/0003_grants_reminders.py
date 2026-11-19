"""Performance Review slice 3: viewer grants and reminder bookkeeping.

docs/prd/PERFORMANCE-REVIEW.md PR-ROL-03, PR-CFG-09, §12. Additive.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0003_grants_reminders"
down_revision = "0002_review_cycles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hr_viewer_grants",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("grantee_user_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("grantee_name", sa.String(255), nullable=False),
        sa.Column("department_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("employee_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("include_pips", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("ends_on", sa.Date),
        sa.Column("note", sa.Text),
        sa.Column("granted_by", UUID(as_uuid=True), nullable=False),
        sa.Column("granted_by_name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by_name", sa.String(255)),
    )
    op.create_table(
        "hr_reminders",
        sa.Column("task_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("hr_reminders")
    op.drop_table("hr_viewer_grants")
