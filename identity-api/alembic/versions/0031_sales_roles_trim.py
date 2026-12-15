"""Fewer Sales roles (user 2026-12-14, the same day as 0030): Sales Admin and Sales Clerk are removed.

* Configuration (sales.config) is System Admin's alone: sales_admin goes, and sales.config does not go back to
  sales_operator (0030 took it off). Whoever held sales_admin keeps it only through system_admin.
* sales_clerk goes: who makes manual orders and transfers is a Sales Operator. The keys sales.order.create and
  sales.transfer.create stay (sales_operator and system_admin hold them; sales-api asks for them, included in the
  operator's broad keys), ready for a narrower role later.
* Left: Sales Viewer (read, customer data), Sales Operator (the work, without configuration and settle), Sales
  Finance (settle), and System Admin.

Removes the two roles' user assignments, grants and definitions. The downgrade puts back the two roles with their 0030
grants; their user assignments are not restored (re-assign them in Access Control).

Parent: 0030_sales_roles (the single head). Revision id "0031_sales_roles_trim" is 21 characters (limit 32).
"""
from alembic import op

revision = "0031_sales_roles_trim"
down_revision = "0030_sales_roles"
branch_labels = None
depends_on = None

_ROLES = (("sales_clerk", "Sales Clerk", 863), ("sales_admin", "Sales Admin", 864))
_GRANTS = {
    "sales_clerk": ("sales.read", "sales.customer.read", "sales.order.create", "sales.transfer.create"),
    "sales_admin": ("sales.read", "sales.config"),
}


def upgrade() -> None:
    roles = ",".join(f"'{c}'" for c, _l, _s in _ROLES)
    op.execute(f"DELETE FROM user_roles WHERE role_code IN ({roles})")
    op.execute(f"DELETE FROM role_permissions WHERE role_code IN ({roles})")
    op.execute(f"DELETE FROM role_defs WHERE code IN ({roles})")


def downgrade() -> None:
    for code, label, sort in _ROLES:
        op.execute("INSERT INTO role_defs(code,label,sort,is_active,assignable_as_primary) "
                   f"VALUES ('{code}','{label}',{sort},true,false) ON CONFLICT (code) DO NOTHING")
    for role, keys in _GRANTS.items():
        for key in keys:
            op.execute("INSERT INTO role_permissions(role_code,permission_key) "
                       f"SELECT r.code, p.key FROM role_defs r JOIN permission_defs p ON p.key = '{key}' "
                       f"WHERE r.code = '{role}' ON CONFLICT DO NOTHING")
