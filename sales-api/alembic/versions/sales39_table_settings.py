"""sales39_table_settings — a list's table settings for everyone (docs/sales/table-settings-design.md §4.3).

One row per list an administrator changed: the resource key (as the views name it, e.g. "invoices"), the checked
JSON document, the optimistic version and who saved it (Audited). A list without a row uses its code default. A new
empty table: no row changes. dev2 order: the user's OK → a backup → this migration → the merge.

Revision id "sales39_table_settings" is 22 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "sales39_table_settings"
down_revision = "sales38_partner_locations"
branch_labels = None
depends_on = None

TABLE = "sales_table_settings"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("resource", sa.String(length=100), nullable=False),
        sa.Column("doc", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_name", sa.String(length=255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_name", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_sales_table_settings_resource", TABLE, ["resource"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_sales_table_settings_resource", table_name=TABLE)
    op.drop_table(TABLE)
