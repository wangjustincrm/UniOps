"""Invitation email templates, logo, area supervisor, privacy notice (VMS phase 1, slice D)

  - vms_config.email_templates: the admin's overrides of the invitation email
    templates (empty = the code defaults);
  - vms_config.email_logo / email_logo_type: the logo of the HTML emails
    (PNG or JPEG bytes, at most 200 KB), sent as an inline image;
  - vms_config.privacy_notice: {text, version, updated_at, updated_by} of the
    notice on the public forms (empty = the default line, version 0);
  - vms_zones.supervisor_email: the area supervisor, copied on the templates
    that opt in;
  - vms_invitation_entries.privacy_notice_version: the notice version shown
    when the row was submitted.

Revision ID: 20261230_0019
Revises: 20261230_0018
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261230_0019"
down_revision = "20261230_0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vms_config", sa.Column(
        "email_templates", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))
    op.add_column("vms_config", sa.Column("email_logo", sa.LargeBinary(), nullable=True))
    op.add_column("vms_config", sa.Column("email_logo_type", sa.String(20), nullable=True))
    op.add_column("vms_config", sa.Column(
        "privacy_notice", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))
    op.add_column("vms_zones", sa.Column("supervisor_email", sa.String(200), nullable=True))
    op.add_column("vms_invitation_entries", sa.Column(
        "privacy_notice_version", sa.Integer(), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("vms_invitation_entries", "privacy_notice_version")
    op.drop_column("vms_zones", "supervisor_email")
    op.drop_column("vms_config", "privacy_notice")
    op.drop_column("vms_config", "email_logo_type")
    op.drop_column("vms_config", "email_logo")
    op.drop_column("vms_config", "email_templates")
