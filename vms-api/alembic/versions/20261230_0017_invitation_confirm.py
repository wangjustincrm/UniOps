"""Invitations: the Host confirms rows into visits (VMS phase 1, slice B)

  - vms_invitation_entries.status may now be 'confirmed';
  - vms_invitation_entries.visit_id: the visit a confirmed row became (one
    visit per row, so the link is unique);
  - vms_invitation_entries.removed_reason: the Host's optional reason;
  - vms_invitations.rows_notified_at: when the Host was last emailed that rows
    were added (the email is throttled per invitation).

Revision ID: 20261230_0017
Revises: 20261230_0016
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261230_0017"
down_revision = "20261230_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_vms_invitation_entries_status", "vms_invitation_entries", type_="check")
    op.create_check_constraint(
        "ck_vms_invitation_entries_status", "vms_invitation_entries",
        "status IN ('submitted', 'confirmed', 'removed')",
    )
    op.add_column("vms_invitation_entries", sa.Column(
        "visit_id", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("vms_visits.id", ondelete="SET NULL",
                      name="fk_vms_invitation_entries_visit_id"),
        nullable=True,
    ))
    op.create_index("uq_vms_invitation_entries_visit_id", "vms_invitation_entries",
                    ["visit_id"], unique=True)
    op.add_column("vms_invitation_entries", sa.Column("removed_reason", sa.String(500), nullable=True))
    op.add_column("vms_invitations", sa.Column(
        "rows_notified_at", sa.DateTime(timezone=True), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("vms_invitations", "rows_notified_at")
    op.drop_column("vms_invitation_entries", "removed_reason")
    op.drop_index("uq_vms_invitation_entries_visit_id", table_name="vms_invitation_entries")
    op.drop_column("vms_invitation_entries", "visit_id")
    # A confirmed row has no place in the old states; it is still a live row.
    op.execute("UPDATE vms_invitation_entries SET status = 'submitted' WHERE status = 'confirmed'")
    op.drop_constraint("ck_vms_invitation_entries_status", "vms_invitation_entries", type_="check")
    op.create_check_constraint(
        "ck_vms_invitation_entries_status", "vms_invitation_entries",
        "status IN ('submitted', 'removed')",
    )
