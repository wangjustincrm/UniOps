"""sales40_amazon_channel — Amazon as a channel (user 2026-12-17; docs/sales/amazon-channel-plan.md).

Amazon.ca orders come in like Shopify's and its settlements like Authorize.Net's and PayPal's, through the same tables:

- closed sets learn the new values: a partner's channel AMAZON and settlement mode MARKETPLACE (the marketplace
  collects the money and pays it out); the connection kinds AMAZON (orders) and AMAZON_SETTLEMENT (its settlement
  reports); the order source AMAZON; the document system AMAZON and the kinds AMAZON_ORDER_JSON and GATEWAY_REPORT; the
  gateway AMAZON and the match method ORDER_ID;
- a store connection names its partner: SHOPIFY or AMAZON (the check is renamed partner_store_only);
- three nullable columns, no backfill (existing rows mean what they meant):
  `sales_orders.fulfilled_by` (who ships it: NULL our warehouse through the 940, AMAZON for FBA),
  `sales_item_partner_codes.unit` (the unit the partner's code is sold in, e.g. a case of 6),
  `sales_gateway_transactions.order_id` (a gateway that names the order itself).

No data: partners, buyer parts and connections are configuration (app/scripts/setup_amazon.py). The downgrade refuses,
changing nothing, while any Amazon row exists.

Revision id "sales40_amazon_channel" is 22 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

revision = "sales40_amazon_channel"
down_revision = "sales39_table_settings"
branch_labels = None
depends_on = None

CHANNELS = ("SHOPIFY", "TRUECOMMERCE", "MANUAL")
SETTLEMENT_MODES = ("PREPAID", "INVOICE")
CONN_KINDS = ("SFTP", "SHOPIFY", "AUTHORIZE_NET", "PAYPAL")
SOURCE_TYPES = ("SHOPIFY", "EDI_850", "MANUAL", "FROM_945")
SYSTEMS = ("RADIANT", "TRUECOMMERCE", "SHOPIFY", "EMAIL", "AUTHORIZE_NET", "PAYPAL")
KINDS = ("850_JSON", "940_EDI", "943_EDI", "944_EDI", "945_EDI", "997_EDI", "810_JSON",
         "INVOICE_EMAIL", "SHOPIFY_ORDER_JSON", "OTHER", "ATTACHMENT", "GATEWAY_JSON")
GATEWAYS = ("AUTHORIZE_NET", "PAYPAL")
MATCH_METHODS = ("TRANSACTION_ID", "SHOPIFY_PAYMENT_ID", "ORDER_NUMBER", "AMOUNT_TIME")


def _ck(table: str, name: str, column: str, values, *, nullable: bool = False) -> None:
    op.drop_constraint(name, table, type_="check")
    allowed = f"{column} IN ({', '.join(repr(v) for v in values)})"
    op.create_check_constraint(name, table, f"{column} IS NULL OR {allowed}" if nullable else allowed)


def upgrade() -> None:
    _ck("sales_partners", "ck_sales_partners_channel", "channel", CHANNELS + ("AMAZON",))
    _ck("sales_partners", "ck_sales_partners_settlement_mode", "settlement_mode", SETTLEMENT_MODES + ("MARKETPLACE",))
    _ck("sales_connections", "ck_sales_connections_kind", "kind", CONN_KINDS + ("AMAZON", "AMAZON_SETTLEMENT"))
    op.drop_constraint("ck_sales_connections_partner_shopify_only", "sales_connections", type_="check")
    op.create_check_constraint("ck_sales_connections_partner_store_only", "sales_connections",
                               "kind IN ('SHOPIFY', 'AMAZON') OR partner_code IS NULL")
    _ck("sales_orders", "ck_sales_orders_source_type", "source_type", SOURCE_TYPES + ("AMAZON",))
    _ck("sales_documents", "ck_sales_documents_system", "system", SYSTEMS + ("AMAZON",))
    _ck("sales_documents", "ck_sales_documents_kind", "kind", KINDS + ("AMAZON_ORDER_JSON", "GATEWAY_REPORT"))
    _ck("sales_gateway_settlements", "ck_sales_gateway_settlements_gateway", "gateway", GATEWAYS + ("AMAZON",))
    _ck("sales_gateway_transactions", "ck_sales_gateway_transactions_gateway", "gateway", GATEWAYS + ("AMAZON",))
    _ck("sales_gateway_transactions", "ck_sales_gateway_transactions_match_method", "match_method",
        MATCH_METHODS + ("ORDER_ID",), nullable=True)

    op.add_column("sales_orders", sa.Column("fulfilled_by", sa.String(length=20), nullable=True))
    op.create_check_constraint("ck_sales_orders_fulfilled_by", "sales_orders", "fulfilled_by IN ('AMAZON')")
    op.add_column("sales_item_partner_codes", sa.Column("unit", sa.String(length=20), nullable=True))
    op.add_column("sales_gateway_transactions", sa.Column("order_id", sa.Integer(), nullable=True))
    op.create_foreign_key("sales_gateway_transactions_order_id_fkey", "sales_gateway_transactions", "sales_orders",
                          ["order_id"], ["id"])
    op.create_index("ix_sales_gateway_transactions_order", "sales_gateway_transactions", ["order_id"])


def downgrade() -> None:
    bind = op.get_bind()
    found = {
        "partner(s)": "SELECT count(*) FROM sales_partners WHERE channel = 'AMAZON' OR settlement_mode = 'MARKETPLACE'",
        "connection(s)": "SELECT count(*) FROM sales_connections WHERE kind IN ('AMAZON', 'AMAZON_SETTLEMENT')",
        "order(s)": "SELECT count(*) FROM sales_orders WHERE source_type = 'AMAZON' OR fulfilled_by IS NOT NULL",
        "document(s)": "SELECT count(*) FROM sales_documents WHERE system = 'AMAZON' "
                       "OR kind IN ('AMAZON_ORDER_JSON', 'GATEWAY_REPORT')",
        "settlement(s)": "SELECT count(*) FROM sales_gateway_settlements WHERE gateway = 'AMAZON'",
        "transaction(s)": "SELECT count(*) FROM sales_gateway_transactions WHERE gateway = 'AMAZON' "
                          "OR order_id IS NOT NULL OR match_method = 'ORDER_ID'",
        "item partner code unit(s)": "SELECT count(*) FROM sales_item_partner_codes WHERE unit IS NOT NULL",
    }
    there = {what: bind.execute(sa.text(q)).scalar() for what, q in found.items()}
    if any(there.values()):
        raise RuntimeError("sales40 downgrade refused: Amazon rows exist ("
                           + ", ".join(f"{n} {what}" for what, n in there.items() if n)
                           + "). Delete them first; nothing was changed.")
    op.drop_index("ix_sales_gateway_transactions_order", table_name="sales_gateway_transactions")
    op.drop_constraint("sales_gateway_transactions_order_id_fkey", "sales_gateway_transactions", type_="foreignkey")
    op.drop_column("sales_gateway_transactions", "order_id")
    op.drop_column("sales_item_partner_codes", "unit")
    op.drop_constraint("ck_sales_orders_fulfilled_by", "sales_orders", type_="check")
    op.drop_column("sales_orders", "fulfilled_by")

    _ck("sales_gateway_transactions", "ck_sales_gateway_transactions_match_method", "match_method", MATCH_METHODS,
        nullable=True)
    _ck("sales_gateway_transactions", "ck_sales_gateway_transactions_gateway", "gateway", GATEWAYS)
    _ck("sales_gateway_settlements", "ck_sales_gateway_settlements_gateway", "gateway", GATEWAYS)
    _ck("sales_documents", "ck_sales_documents_kind", "kind", KINDS)
    _ck("sales_documents", "ck_sales_documents_system", "system", SYSTEMS)
    _ck("sales_orders", "ck_sales_orders_source_type", "source_type", SOURCE_TYPES)
    op.drop_constraint("ck_sales_connections_partner_store_only", "sales_connections", type_="check")
    op.create_check_constraint("ck_sales_connections_partner_shopify_only", "sales_connections",
                               "kind = 'SHOPIFY' OR partner_code IS NULL")
    _ck("sales_connections", "ck_sales_connections_kind", "kind", CONN_KINDS)
    _ck("sales_partners", "ck_sales_partners_settlement_mode", "settlement_mode", SETTLEMENT_MODES)
    _ck("sales_partners", "ck_sales_partners_channel", "channel", CHANNELS)
