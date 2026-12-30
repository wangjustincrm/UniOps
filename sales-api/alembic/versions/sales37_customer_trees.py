"""sales37_customer_trees — who a customer is and where (user 2026-12-01; app/models/customers.py).

Three tables and four order columns:
- sales_places: the geography tree (Canada → province → city), seeded with Canada and its 13 provinces/territories;
- sales_customer_nodes: the customer tree (channel → account → banner → province → city → location → store), seeded
  with the three channels; accounts, provinces, cities and DCs are made by the orders' filing (or by a person);
- sales_customers: the online buyers (personal data, sales.customer.read);
- sales_orders.customer_node_id / place_id / customer_id / classified_by: an order's filing (nullable; filled by the
  backfill, app/scripts/classify_orders.py, after this migration and only with the user's OK).

A tree's path is text ("/1/4/17/", app/platform/tree.py) with a text_pattern_ops index; one node per (parent, kind,
key), two roots too (UNIQUE NULLS NOT DISTINCT, PostgreSQL 15).

dev2 order (the user, 2026-12-01): the user's OK → a backup → this migration (and identity 0028) → the merge → the
backfill's dry run → the backfill, each with the user's OK. The code must not land before the columns: dev2 runs it.

Revision id "sales37_customer_trees" is 21 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "sales37_customer_trees"
down_revision = "sales36_audit_logs"
branch_labels = None
depends_on = None

PROVINCES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories", "NU": "Nunavut",
    "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec", "SK": "Saskatchewan", "YT": "Yukon",
}
CHANNELS = (("retail-edi", "Retail EDI"), ("online-d2c", "Online D2C"), ("direct-manual", "Direct / Manual"))


def _audited() -> list[sa.Column]:
    return [
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_name", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_name", sa.String(255), nullable=True),
    ]


def _tree(table: str, kinds: tuple[str, ...], *extra: sa.Column) -> None:
    allowed = ", ".join(f"'{k}'" for k in kinds)
    op.create_table(
        table,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("path", sa.String(1000), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("match_key", sa.String(120), nullable=False),
        sa.Column("auto_created", sa.Boolean(), nullable=False, server_default=sa.false()),
        *extra,
        *_audited(),
        sa.CheckConstraint(f"kind IN ({allowed})", name=f"ck_{table}_kind"),
        sa.UniqueConstraint("parent_id", "kind", "match_key", name=f"uq_{table}_key", postgresql_nulls_not_distinct=True),
    )
    op.create_index(f"ix_{table}_parent_id", table, ["parent_id"])
    op.create_index(f"ix_{table}_path", table, ["path"], postgresql_ops={"path": "text_pattern_ops"})


def _seed_root(table: str, kind: str, name: str, key: str, code: str | None = None) -> None:
    code_col, code_val = (", code", f", '{code}'") if code else ("", "")
    op.execute(f"INSERT INTO {table} (parent_id, path, depth, kind, name, match_key, version, created_by_name{code_col}) "
               f"VALUES (NULL, '', 1, '{kind}', '{name}', '{key}', 1, 'sales37'{code_val})")
    op.execute(f"UPDATE {table} SET path = '/' || id || '/' WHERE parent_id IS NULL AND kind = '{kind}' AND match_key = '{key}'")


def upgrade() -> None:
    _tree("sales_places", ("country", "province", "city"), sa.Column("code", sa.String(10), nullable=True))
    _tree("sales_customer_nodes", ("channel", "account", "banner", "province", "city", "location", "store"),
          sa.Column("code", sa.String(40), nullable=True),
          sa.Column("partner_code", sa.String(50), sa.ForeignKey("sales_partners.code"), nullable=True),
          sa.Column("gln", sa.String(20), nullable=True),
          sa.Column("place_id", sa.Integer(), sa.ForeignKey("sales_places.id", ondelete="RESTRICT"), nullable=True))
    op.create_index("uq_sales_customer_nodes_partner", "sales_customer_nodes", ["partner_code"], unique=True,
                    postgresql_where=sa.text("partner_code IS NOT NULL"))
    op.create_index("uq_sales_customer_nodes_gln", "sales_customer_nodes", ["gln"], unique=True,
                    postgresql_where=sa.text("gln IS NOT NULL"))
    op.create_table(
        "sales_customers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("phone", sa.String(60), nullable=True),
        sa.Column("shopify_customer_id", sa.String(40), nullable=True),
        sa.Column("first_order_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_order_at", sa.DateTime(timezone=True), nullable=True),
        *[c for c in _audited() if c.name != "active"],
    )
    op.create_index("uq_sales_customers_email", "sales_customers", [sa.text("lower(email)")], unique=True)
    op.create_index("uq_sales_customers_shopify", "sales_customers", ["shopify_customer_id"], unique=True,
                    postgresql_where=sa.text("shopify_customer_id IS NOT NULL"))

    op.add_column("sales_orders", sa.Column("customer_node_id", sa.Integer(), sa.ForeignKey(
        "sales_customer_nodes.id", ondelete="SET NULL", name="fk_sales_orders_customer_node"), nullable=True))
    op.add_column("sales_orders", sa.Column("place_id", sa.Integer(), sa.ForeignKey(
        "sales_places.id", ondelete="SET NULL", name="fk_sales_orders_place"), nullable=True))
    op.add_column("sales_orders", sa.Column("customer_id", sa.Integer(), sa.ForeignKey(
        "sales_customers.id", ondelete="SET NULL", name="fk_sales_orders_customer"), nullable=True))
    op.add_column("sales_orders", sa.Column("classified_by", sa.String(10), nullable=True))
    for col in ("customer_node_id", "place_id", "customer_id"):
        op.create_index(f"ix_sales_orders_{col}", "sales_orders", [col])

    _seed_root("sales_places", "country", "Canada", "ca", "CA")
    for code, name in PROVINCES.items():
        op.execute(
            "INSERT INTO sales_places (parent_id, path, depth, kind, name, code, match_key, version, created_by_name) "
            f"SELECT id, '', 2, 'province', '{name}', '{code}', '{code.lower()}', 1, 'sales37' FROM sales_places "
            "WHERE parent_id IS NULL AND kind = 'country' AND match_key = 'ca'")
    op.execute("UPDATE sales_places p SET path = c.path || p.id || '/' FROM sales_places c "
               "WHERE p.parent_id = c.id AND p.kind = 'province'")
    for key, name in CHANNELS:
        _seed_root("sales_customer_nodes", "channel", name, key)


def downgrade() -> None:
    for col in ("customer_node_id", "place_id", "customer_id"):
        op.drop_index(f"ix_sales_orders_{col}", table_name="sales_orders")
    for col in ("classified_by", "customer_id", "place_id", "customer_node_id"):
        op.drop_column("sales_orders", col)
    op.drop_table("sales_customers")
    op.drop_table("sales_customer_nodes")
    op.drop_table("sales_places")
