"""Round 21: the investigation's time, measured and confirmed by HSE.

★ HSE, round 20 (c20-cost): "the investigation cost count on every incident
that were investigated. can you measure the time from when a worker clicks on
the 'start the investigation button' to when they sign and click on the 'save
and sign' button as a starting point for cost estimates.. then place that total
time as an editable field for the HSE role to confirm it on the incident form?"

When the investigation was started and first signed, HSE's hours and who
confirmed them, on the incident. Signed investigations already on the record
take their signature time; no start was ever recorded for them, so none is
made up — they have no measured time, and are costed with the Rules figure
until HSE enters theirs.

Revision ID: 20261202_0117
Revises: 20261202_0116
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20261202_0117"
down_revision = "20261202_0116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_incidents", sa.Column(
        "investigation_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_started_by", UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_signed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_hours", sa.Numeric(7, 2), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_hours_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_hours_confirmed_by", UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.add_column("ehs_incidents", sa.Column(
        "investigation_hours_confirmed_by_name", sa.String(255), nullable=True))
    op.execute("""
        update ehs_incidents i set investigation_signed_at = v.completed_at
          from ehs_incident_investigations v
         where v.incident_id = i.id and v.completed_at is not null
    """)


def downgrade() -> None:
    for col in ("investigation_hours_confirmed_by_name", "investigation_hours_confirmed_by",
                "investigation_hours_confirmed_at", "investigation_hours",
                "investigation_signed_at", "investigation_started_by",
                "investigation_started_at"):
        op.drop_column("ehs_incidents", col)
