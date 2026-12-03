"""Round 21: a rescuer replaced while the permit runs; contractors on the roster.

★ HSE, round 20 c20-roles: "there can be more than 3 rescuers, and one who is
on the permit may leave when another one comes and takes his place.
Contractors can be added as workers and rescuers."

On a confined space permit's signatures:
* replaced_at — when this person left the permit (a rescuer who was replaced);
* replaces_id — on the newcomer's line, the line of the one they replaced;
* contractor_training — a contractor has no training record here, so the
  Confined Space Supervisor attests to having seen it (who, when, what, note).

Revision ID: 20261202_0118
Revises: 20261202_0117
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261202_0118"
down_revision = "20261202_0117"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_permit_signatures",
                  sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ehs_permit_signatures",
                  sa.Column("replaces_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_ehs_permit_signatures_replaces_id", "ehs_permit_signatures",
                          "ehs_permit_signatures", ["replaces_id"], ["id"], ondelete="SET NULL")
    op.add_column("ehs_permit_signatures",
                  sa.Column("contractor_training", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("ehs_permit_signatures", "contractor_training")
    op.drop_constraint("fk_ehs_permit_signatures_replaces_id", "ehs_permit_signatures",
                       type_="foreignkey")
    op.drop_column("ehs_permit_signatures", "replaces_id")
    op.drop_column("ehs_permit_signatures", "replaced_at")
