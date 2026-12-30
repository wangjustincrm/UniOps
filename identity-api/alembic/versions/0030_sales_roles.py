"""The Sales roles (user 2026-12-14): Sales Viewer, Sales Clerk and Sales Admin; two narrow keys for the clerk; and
sales.config moved from Sales Operator to Sales Admin.

* key  sales.order.create    — "Create Manual Orders": create a manual order, edit and submit its own draft, cancel its
                               own draft, and cancel its own manual order while no 940 has reached the warehouse
* key  sales.transfer.create — "Create and Send Transfers": create a transfer, edit its draft, Ready to send
  Both are included in the broad key (sales-api app/core/permissions.py `included_in`): whoever holds
  sales.order.operate / sales.transfer.manage passes where these are asked, so this denies no operator anything.
* role sales_viewer  — "Sales Viewer": sales.read + sales.customer.read (read only; sees customer contact data)
* role sales_clerk   — "Sales Clerk":  sales.read + sales.customer.read + the two keys above
* role sales_admin   — "Sales Admin":  sales.config, with sales.read (every Sales key is a child of sales.read and counts
                       only with it: without it the role would open nothing)
* sales_operator     — gains the two keys; LOSES sales.config. So that nobody loses access, every user who holds
                       sales_operator now (an additional role, user_roles; never a primary one: it is additional-only)
                       is also given sales_admin. People are adjusted later in Access Control.
* system_admin       — gains the two keys explicitly (effective_permissions() does not short-circuit it, see 0013).
sales_finance is unchanged.

The three roles are ADDITIONAL-ONLY (assignable_as_primary = false), like sales_operator (0023) and sales_finance (0027).

Order matters on an empty database: permission_defs and role_defs are written before role_permissions, whose FKs
point at both; every grant is written only when its role and its key exist. Idempotent (ON CONFLICT DO NOTHING): safe
where some of these rows already exist. The downgrade removes what this added and gives sales_operator
sales.config back.

Parent: 0029_sales_customer_grants (the single head). Revision id "0030_sales_roles" is 16 characters (limit 32).
"""
from alembic import op

revision = "0030_sales_roles"
down_revision = "0029_sales_customer_grants"
branch_labels = None
depends_on = None

_KEYS = (
    ("sales.order.create", "Create Manual Orders", 159),
    ("sales.transfer.create", "Create and Send Transfers", 160),
)
_ROLES = (("sales_viewer", "Sales Viewer", 862), ("sales_clerk", "Sales Clerk", 863), ("sales_admin", "Sales Admin", 864))
_GRANTS = {
    "sales_viewer": ("sales.read", "sales.customer.read"),
    "sales_clerk": ("sales.read", "sales.customer.read", "sales.order.create", "sales.transfer.create"),
    "sales_admin": ("sales.read", "sales.config"),
    "sales_operator": ("sales.order.create", "sales.transfer.create"),
    "system_admin": ("sales.order.create", "sales.transfer.create"),
}
_OPERATOR, _ADMIN, _MOVED = "sales_operator", "sales_admin", "sales.config"


def _grant(role: str, key: str) -> None:
    """Only where the role and the key both exist: a DB without an earlier migration's rows is left without that grant,
    never stopped by a foreign key."""
    op.execute("INSERT INTO role_permissions(role_code,permission_key) "
               f"SELECT r.code, p.key FROM role_defs r JOIN permission_defs p ON p.key = '{key}' WHERE r.code = '{role}' "
               "ON CONFLICT DO NOTHING")


def upgrade() -> None:
    for key, label, sort in _KEYS:
        op.execute("INSERT INTO permission_defs(key,module,label,sort) "
                   f"VALUES ('{key}','sales','{label}',{sort}) ON CONFLICT (key) DO NOTHING")
    for code, label, sort in _ROLES:
        op.execute("INSERT INTO role_defs(code,label,sort,is_active,assignable_as_primary) "
                   f"VALUES ('{code}','{label}',{sort},true,false) ON CONFLICT (code) DO NOTHING")
    for role, keys in _GRANTS.items():
        for key in keys:
            _grant(role, key)
    # Whoever operates today keeps the configuration screens: Sales Admin beside Sales Operator, before config moves.
    op.execute("INSERT INTO user_roles(user_id,role_code) "
               f"SELECT user_id, '{_ADMIN}' FROM user_roles WHERE role_code = '{_OPERATOR}' ON CONFLICT DO NOTHING")
    op.execute(f"DELETE FROM role_permissions WHERE role_code = '{_OPERATOR}' AND permission_key = '{_MOVED}'")


def downgrade() -> None:
    _grant(_OPERATOR, _MOVED)
    roles = ",".join(f"'{c}'" for c, _l, _s in _ROLES)
    keys = ",".join(f"'{k}'" for k, _l, _s in _KEYS)
    op.execute(f"DELETE FROM user_roles WHERE role_code IN ({roles})")
    op.execute(f"DELETE FROM role_permissions WHERE role_code IN ({roles})")
    op.execute(f"DELETE FROM role_defs WHERE code IN ({roles})")
    op.execute(f"DELETE FROM role_permissions WHERE permission_key IN ({keys})")
    op.execute(f"DELETE FROM permission_defs WHERE key IN ({keys})")
