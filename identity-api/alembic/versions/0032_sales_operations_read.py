"""The Sales operations key: sales.operations.read (user 2026-12-23).

* key  sales.operations.read — "View Sales operations": the technical pages, read only — Documents, Runs and log,
                               Health, Notification history, Audit log, and the Items, Partner codes and Partner
                               locations lists. A child of sales.read in sales-api (app/core/permissions.py): it counts
                               only with sales.read.
* role sales_operator        — gains it. Nobody else is granted it: Sales Viewer and Sales Finance stop seeing those
                               pages (the user's matrix, 2026-12-23). system_admin passes every check anyway
                               (packages/authz has_permission), and is granted it explicitly like every Sales key
                               (effective_permissions() does not short-circuit it, see 0013).

Order matters on an empty database: the key is written before its grants, and each grant only where its role and
the key exist (as 0030). Idempotent (ON CONFLICT DO NOTHING). The downgrade removes the grants and the key.

Parent: 0031_sales_roles_trim (the single head). Revision id "0032_sales_operations_read" is 26 characters (limit 32).
"""
from alembic import op

revision = "0032_sales_operations_read"
down_revision = "0031_sales_roles_trim"
branch_labels = None
depends_on = None

_KEYS = (
    ("sales.operations.read", "View Sales operations", 161),
)
_KEY = _KEYS[0][0]
_ROLES = ("sales_operator", "system_admin")


def upgrade() -> None:
    for key, label, sort in _KEYS:
        op.execute("INSERT INTO permission_defs(key,module,label,sort) "
                   f"VALUES ('{key}','sales','{label}',{sort}) ON CONFLICT (key) DO NOTHING")
    for role in _ROLES:
        op.execute("INSERT INTO role_permissions(role_code,permission_key) "
                   f"SELECT r.code, p.key FROM role_defs r JOIN permission_defs p ON p.key = '{_KEY}' "
                   f"WHERE r.code = '{role}' ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute(f"DELETE FROM role_permissions WHERE permission_key = '{_KEY}'")
    op.execute(f"DELETE FROM permission_defs WHERE key = '{_KEY}'")
