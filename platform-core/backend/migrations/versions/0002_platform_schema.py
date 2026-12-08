"""schema `platform` and platform.app_registry

Revision ID: 0002_platform_schema
Revises: 0001_platform_evidence
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_platform_schema"
down_revision = "0001_platform_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS platform")
    op.create_table(
        "app_registry",
        sa.Column("app_key", sa.String(31, collation="C"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("app_key", name=op.f("pk_app_registry")),
        sa.CheckConstraint("app_key ~ '^[a-z][a-z0-9_]{1,30}$'", name=op.f("ck_app_registry_app_key_format")),
        sa.CheckConstraint("app_key IS NFC NORMALIZED", name=op.f("ck_app_registry_app_key_nfc")),
        schema="platform",
    )


def downgrade() -> None:
    op.drop_table("app_registry", schema="platform")
    op.execute("DROP SCHEMA platform")
