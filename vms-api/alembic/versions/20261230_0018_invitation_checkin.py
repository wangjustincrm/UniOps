"""Invitations: personal QR code, check-in confirm, failed-declaration email (VMS phase 1, slice C)

  - vms_visits.checkin_token: the visit's personal check-in token (visits
    made from an invitation only). The visitor's page /my-visit/<token> shows
    it as a QR code that opens /check-in/<token> in VMS (login needed);
  - vms_health_declarations.visitor_confirmed_at / visitor_confirmed_by: when
    the visitor confirmed, on arrival, the answers the invitation's contact
    gave for them, and the logged-in user whose phone they confirmed on;
  - vms_health_declarations.failed_notified_at: when the Host and Quality were
    emailed that the declaration failed (once per visitor's declaration).

Revision ID: 20261230_0018
Revises: 20261230_0017
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261230_0018"
down_revision = "20261230_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vms_visits", sa.Column("checkin_token", sa.String(64), nullable=True))
    op.create_index("uq_vms_visits_checkin_token", "vms_visits", ["checkin_token"], unique=True)
    op.add_column("vms_health_declarations", sa.Column(
        "visitor_confirmed_at", sa.DateTime(timezone=True), nullable=True,
    ))
    op.add_column("vms_health_declarations", sa.Column(
        "visitor_confirmed_by", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL",
                      name="fk_vms_health_declarations_visitor_confirmed_by"),
        nullable=True,
    ))
    op.add_column("vms_health_declarations", sa.Column(
        "failed_notified_at", sa.DateTime(timezone=True), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("vms_health_declarations", "failed_notified_at")
    op.drop_column("vms_health_declarations", "visitor_confirmed_by")
    op.drop_column("vms_health_declarations", "visitor_confirmed_at")
    op.drop_index("uq_vms_visits_checkin_token", table_name="vms_visits")
    op.drop_column("vms_visits", "checkin_token")
