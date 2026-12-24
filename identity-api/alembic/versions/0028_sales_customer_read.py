"""The Sales customers key: sales.customer.read (user 2026-12-01).

Online buyers are personal data: their list, their page and what an order shows of them beyond its ship-to sit behind
this key (sales-api app/models/customers.py). The key only — granted to NO role here: who holds it is the user's
decision, made as an Access Control assignment when the Customers page is ready.

Idempotent (ON CONFLICT DO NOTHING). Parent: 0027_sales_settle (this lineage's head). Revision id
"0028_sales_customer_read" is 24 characters (limit 32). Another branch (feature/ehs-safety) has a 0028 of its own on
another parent: different ids, so when both reach one branch a merge migration joins the heads, as 0024 / 0026 did.
"""
from alembic import op

revision = "0028_sales_customer_read"
down_revision = "0027_sales_settle"
branch_labels = None
depends_on = None

_KEY, _KEY_LABEL, _SORT = "sales.customer.read", "View Sales Customers", 158


def upgrade() -> None:
    op.execute("INSERT INTO permission_defs(key,module,label,sort) "
               f"VALUES ('{_KEY}','sales','{_KEY_LABEL}',{_SORT}) ON CONFLICT (key) DO NOTHING")


def downgrade() -> None:
    op.execute(f"DELETE FROM role_permissions WHERE permission_key = '{_KEY}'")
    op.execute(f"DELETE FROM permission_defs WHERE key = '{_KEY}'")
