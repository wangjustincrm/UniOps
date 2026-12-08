"""catalog.catalog_category

Revision ID: c0001_catalog_category
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "c0001_catalog_category"
down_revision = None
branch_labels = ("catalog",)
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"


def upgrade() -> None:
    op.create_table(
        "catalog_category",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(64, collation="C"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("successor_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("created_by_kind", sa.String(16, collation="C"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("updated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("deactivated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_category")),
        sa.ForeignKeyConstraint(["successor_id"], ["catalog.catalog_category.id"], ondelete="RESTRICT",
                                name=op.f("fk_catalog_category_successor_id_catalog_category")),
        sa.CheckConstraint("code ~ '^[A-Za-z0-9_.:-]+$'", name=op.f("ck_catalog_category_code_pattern")),
        sa.CheckConstraint("code IS NFC NORMALIZED", name=op.f("ck_catalog_category_code_nfc")),
        sa.CheckConstraint(f"created_by_kind IN {KINDS}", name=op.f("ck_catalog_category_created_by_kind")),
        sa.CheckConstraint(f"updated_by_kind IS NULL OR updated_by_kind IN {KINDS}",
                           name=op.f("ck_catalog_category_updated_by_kind")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_catalog_category_version_positive")),
        sa.CheckConstraint("(active AND deactivated_at IS NULL) OR (NOT active AND deactivated_at IS NOT NULL)",
                           name=op.f("ck_catalog_category_deactivation")),
        sa.CheckConstraint(f"deactivated_by_kind IS NULL OR deactivated_by_kind IN {KINDS}",
                           name=op.f("ck_catalog_category_deactivated_by_kind")),
        schema="catalog",
    )
    op.create_index(op.f("ix_catalog_category_successor_id"), "catalog_category", ["successor_id"],
                    schema="catalog")
    op.create_index("uq_catalog_category_code", "catalog_category", ["code"], unique=True, schema="catalog",
                    postgresql_where=sa.text("active"))


def downgrade() -> None:
    op.drop_index("uq_catalog_category_code", table_name="catalog_category", schema="catalog")
    op.drop_index(op.f("ix_catalog_category_successor_id"), table_name="catalog_category", schema="catalog")
    op.drop_table("catalog_category", schema="catalog")
