"""Round 20: a form schedule can be retired.

★ HSE, round 19 TC-10: "can not retire a scheduled task on a form. i can
archive the entire form but not a schedule related to it." A schedule's rounds
are deleted with it (ON DELETE CASCADE), so a schedule with rounds on the
record cannot simply be deleted; retired, it is off for good and leaves the
list, and its past rounds and filled-in forms stay.

Revision ID: 20261130_0115
Revises: 20261130_0114
"""
import sqlalchemy as sa
from alembic import op

revision = "20261130_0115"
down_revision = "20261130_0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_form_schedules",
                  sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("ehs_form_schedules", "retired_at")
