"""Invitations release switch: off / pilot / on (VMS phase 1)

  - vms_config.invitations_mode: 'off' (default: the feature is invisible and
    closed), 'pilot' (only the users in the pilot list can create and manage
    invitations), 'on' (everyone);
  - vms_config.invitations_pilot_user_ids: the pilot list (UniOps user ids).

Revision ID: 20261231_0020
Revises: 20261230_0019
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261231_0020"
down_revision = "20261230_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vms_config", sa.Column(
        "invitations_mode", sa.String(10), nullable=False, server_default=sa.text("'off'"),
    ))
    op.create_check_constraint(
        "ck_vms_config_invitations_mode", "vms_config",
        "invitations_mode IN ('off', 'pilot', 'on')",
    )
    op.add_column("vms_config", sa.Column(
        "invitations_pilot_user_ids", postgresql.JSONB(), nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ))


def downgrade() -> None:
    op.drop_column("vms_config", "invitations_pilot_user_ids")
    op.drop_constraint("ck_vms_config_invitations_mode", "vms_config", type_="check")
    op.drop_column("vms_config", "invitations_mode")
