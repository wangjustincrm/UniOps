"""Invitations and the public registration form (VMS phase 1, slice A)

  - vms_invitations: the Host's visit details, the link's token and expiry;
  - vms_invitation_entries: one row per visitor, entered on the public form,
    with the sha256 of its own edit key (only that browser sees or changes it);
  - vms_visits.invitation_id: the invitation a visit was made from (later slices);
  - vms_zones.invitation_approval_required: per-zone switch, off by default and
    not read by anything yet (phase 1 decided no approval for invitations).

Revision ID: 20261230_0016
Revises: 20261021_0015
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261230_0016"
down_revision = "20261021_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    purpose = postgresql.ENUM(name="vms_visit_purpose", create_type=False)
    visitor_type = postgresql.ENUM(name="vms_visitor_type", create_type=False)

    op.create_table(
        "vms_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("host_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("company_or_event", sa.String(200), nullable=False),
        sa.Column("visit_purpose", purpose, nullable=False),
        sa.Column("access_area", sa.String(40),
                  sa.ForeignKey("vms_zones.code", ondelete="RESTRICT", onupdate="CASCADE"),
                  nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("arrival_time", sa.Time, nullable=False),
        sa.Column("departure_time", sa.Time, nullable=True),
        sa.Column("contact_name", sa.String(200), nullable=False),
        sa.Column("contact_email", sa.String(200), nullable=False),
        sa.Column("message", sa.Text, nullable=True),
        sa.Column("expected_visitors", sa.Integer, nullable=False),
        sa.Column("ppe_needed", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("ppe_notes", sa.String(500), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("list_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token", sa.String(64), nullable=False),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("link_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('open', 'closed', 'cancelled')",
                           name="ck_vms_invitations_status"),
        sa.CheckConstraint("end_date >= start_date", name="ck_vms_invitations_dates"),
        sa.UniqueConstraint("token", name="uq_vms_invitations_token"),
    )
    op.create_index("ix_vms_invitations_host_id", "vms_invitations", ["host_id"])
    op.create_index("ix_vms_invitations_start_date", "vms_invitations", ["start_date"])
    op.create_index("ix_vms_invitations_status", "vms_invitations", ["status"])

    op.create_table(
        "vms_invitation_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("invitation_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("vms_invitations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("first_name", sa.String(100), nullable=False),
        sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("job_title", sa.String(200), nullable=True),
        sa.Column("phone", sa.String(20), nullable=True),
        sa.Column("email", sa.String(200), nullable=True),
        sa.Column("visitor_type", visitor_type, nullable=False),
        sa.Column("visit_date", sa.Date, nullable=False),
        sa.Column("health_answers", postgresql.JSONB, nullable=True),
        sa.Column("edit_key_hash", sa.String(64), nullable=False),
        sa.Column("is_late", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="submitted"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("edit_key_hash", name="uq_vms_invitation_entries_edit_key_hash"),
        sa.CheckConstraint("status IN ('submitted', 'removed')",
                           name="ck_vms_invitation_entries_status"),
    )
    op.create_index("ix_vms_invitation_entries_invitation_id",
                    "vms_invitation_entries", ["invitation_id"])

    op.add_column("vms_visits", sa.Column(
        "invitation_id", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("vms_invitations.id", ondelete="SET NULL",
                      name="fk_vms_visits_invitation_id"),
        nullable=True,
    ))
    op.add_column("vms_zones", sa.Column(
        "invitation_approval_required", sa.Boolean, nullable=False, server_default=sa.false(),
    ))


def downgrade() -> None:
    op.drop_column("vms_zones", "invitation_approval_required")
    op.drop_column("vms_visits", "invitation_id")
    op.drop_index("ix_vms_invitation_entries_invitation_id", table_name="vms_invitation_entries")
    op.drop_table("vms_invitation_entries")
    op.drop_index("ix_vms_invitations_status", table_name="vms_invitations")
    op.drop_index("ix_vms_invitations_start_date", table_name="vms_invitations")
    op.drop_index("ix_vms_invitations_host_id", table_name="vms_invitations")
    op.drop_table("vms_invitations")
