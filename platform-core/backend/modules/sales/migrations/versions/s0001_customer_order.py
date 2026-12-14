"""sales.sales_customer and sales.sales_order (first slice: what the customer list reads)

Revision ID: s0001_customer_order
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "s0001_customer_order"
down_revision = None
branch_labels = ("sales",)
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"
CODE = "'^[A-Za-z0-9_.:-]+$'"


def _audited(t: str) -> list:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("created_by_kind", sa.String(16, collation="C"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("updated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
        sa.CheckConstraint(f"created_by_kind IN {KINDS}", name=op.f(f"ck_{t}_created_by_kind")),
        sa.CheckConstraint(f"updated_by_kind IS NULL OR updated_by_kind IN {KINDS}", name=op.f(f"ck_{t}_updated_by_kind")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{t}_version_positive")),
    ]


def _code(t: str, c: str) -> list:
    return [sa.CheckConstraint(f"{c} ~ {CODE}", name=op.f(f"ck_{t}_{c}_pattern")),
            sa.CheckConstraint(f"{c} IS NFC NORMALIZED", name=op.f(f"ck_{t}_{c}_nfc"))]


def upgrade() -> None:
    t = "sales_customer"
    op.create_table(
        t,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("phone", sa.String(60), nullable=True),
        sa.Column("shopify_customer_id", sa.String(40, collation="C"), nullable=True),
        *_audited(t), *_code(t, "shopify_customer_id"),
        schema="sales",
    )
    t = "sales_order"
    op.create_table(
        t,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(40, collation="C"), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("net", sa.Numeric(), nullable=False),
        sa.Column("currency", sa.String(3, collation="C"), nullable=False),
        sa.Column("ship_city", sa.String(120), nullable=True),
        *_audited(t), *_code(t, "number"), *_code(t, "currency"),
        sa.ForeignKeyConstraint(["customer_id"], ["sales.sales_customer.id"], ondelete="RESTRICT",
                                name=op.f(f"fk_{t}_customer_id_sales_customer")),
        sa.CheckConstraint("net = round(net, 2)", name=op.f(f"ck_{t}_net_scale")),
        sa.CheckConstraint("net <> 'NaN'::numeric AND abs(net) < 10000000000::numeric", name=op.f(f"ck_{t}_net_range")),
        sa.CheckConstraint("scale(net) = scale(trim_scale(net))", name=op.f(f"ck_{t}_net_canonical")),
        schema="sales",
    )
    op.create_index(op.f("ix_sales_order_customer_id"), "sales_order", ["customer_id"], schema="sales")


def downgrade() -> None:
    op.drop_index(op.f("ix_sales_order_customer_id"), table_name="sales_order", schema="sales")
    op.drop_table("sales_order", schema="sales")
    op.drop_table("sales_customer", schema="sales")
