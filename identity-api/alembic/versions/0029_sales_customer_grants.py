"""Who holds sales.customer.read (user 2026-12-02): the roles Sales Operator and Sales Finance.

The key (0028) shows a buyer's personal data whole: the Customers page, the eye beside a masked email / phone / bill-to,
an order's bill-to and contact, a stored Shopify page, a 940's and the PDFs' buyer details (sales-api
app/platform/sensitive.py). Everyone else with sales.read sees them masked. system_admin passes the check anyway
(sales-api app/core/deps.py: the same admission as packages/authz require_permission).

Grants only, as 0027 does: role_permissions(role_code, permission_key), each written only when the role exists.
Idempotent (ON CONFLICT DO NOTHING); the downgrade removes these two grants and nothing else.

Parent: 0028_sales_customer_read (this lineage's head). Revision id "0029_sales_customer_grants" is 26 characters
(limit 32).
"""
from alembic import op

revision = "0029_sales_customer_grants"
down_revision = "0028_sales_customer_read"
branch_labels = None
depends_on = None

_KEY = "sales.customer.read"
_ROLES = ("sales_operator", "sales_finance")


def upgrade() -> None:
    for role in _ROLES:
        op.execute("INSERT INTO role_permissions(role_code,permission_key) "
                   f"SELECT code, '{_KEY}' FROM role_defs WHERE code = '{role}' ON CONFLICT DO NOTHING")


def downgrade() -> None:
    for role in _ROLES:
        op.execute(f"DELETE FROM role_permissions WHERE role_code = '{role}' AND permission_key = '{_KEY}'")
