"""Round 22: who completed and who verified each LOTO isolation point.

★ HSE, round 21 c21-verifier: "a person who completes the isolation can not
be the same person that verifies it for safety purposes."

The points kept the initials and the name of whoever pressed the button, not
the account. The rule compares accounts, so each step keeps its user:
* completed_by_id — the account that initialled Completed;
* verified_by_id — the account that initialled Verification.
Points completed before this revision have no account; the rule falls back to
the name kept on them.

Revision ID: 20261204_0119c
Revises: 20261204_0119b
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261204_0119c"
down_revision = "20261204_0119b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_permit_loto_points",
                  sa.Column("completed_by_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ehs_permit_loto_points",
                  sa.Column("verified_by_id", postgresql.UUID(as_uuid=True), nullable=True))


def downgrade() -> None:
    op.drop_column("ehs_permit_loto_points", "verified_by_id")
    op.drop_column("ehs_permit_loto_points", "completed_by_id")
