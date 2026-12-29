"""sales41_item_kind_brand — what an item is and its brand (user 2026-12-29; Home's Retail and Online sections).

- `sales_items.kind` varchar(20) NOT NULL DEFAULT 'PRODUCT', CHECK in (PRODUCT, MARKETING, OTHER): a PRODUCT counts as
  units, cases and products in the reports; MARKETING (bibs, postcards) is sent with orders but is no unit sold; OTHER
  (a pallet, a test item) never counts. Every existing item becomes PRODUCT, so no number changes until the user sets
  the others on the Items page.
- `sales_items.brand` varchar(60) NULL: free text (NIURISS, Parent's Choice …); empty means none.

No data: the user sets each item's kind and brand (no SKU list in code). Downgrade drops both columns.

Revision id "sales41_item_kind_brand" is 23 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

revision = "sales41_item_kind_brand"
down_revision = "sales40_amazon_channel"
branch_labels = None
depends_on = None

KINDS = ("PRODUCT", "MARKETING", "OTHER")


def upgrade() -> None:
    op.add_column("sales_items", sa.Column("kind", sa.String(length=20), nullable=False, server_default="PRODUCT"))
    op.add_column("sales_items", sa.Column("brand", sa.String(length=60), nullable=True))
    op.create_check_constraint("ck_sales_items_kind", "sales_items", "kind IN (" + ", ".join(f"'{k}'" for k in KINDS) + ")")


def downgrade() -> None:
    op.drop_constraint("ck_sales_items_kind", "sales_items", type_="check")
    op.drop_column("sales_items", "brand")
    op.drop_column("sales_items", "kind")
