"""HR module, Performance Review: the HR permission and the role that holds it.

docs/prd/PERFORMANCE-REVIEW.md §2 (PR-ROL-04); docs/design/HR-MODULE-DESIGN.md §3.

★ Unlike every other permission migration, this key is NOT granted to
system_admin: holding the admin role must not open performance reviews
(PR-ROL-04). hr-api reads it through effective_permissions(), which has no
system_admin shortcut, so a grant here would undo that. It goes to the new
additional-only role hr_performance (HR Generalist, HR Manager), given to people
in Access Control.

Idempotent (ON CONFLICT DO NOTHING).
"""
from alembic import op

revision = "0026_hr_performance"
down_revision = "0025_hr_role"
branch_labels = None
depends_on = None

_KEY = "hr.performance.admin"
_ROLE = "hr_performance"


def upgrade() -> None:
    op.execute(
        "INSERT INTO permission_defs(key,module,label,sort) "
        f"VALUES ('{_KEY}','hr','Performance Review: HR full access',160) ON CONFLICT (key) DO NOTHING")
    op.execute(
        "INSERT INTO role_defs(code,label,sort,is_active,assignable_as_primary) "
        f"VALUES ('{_ROLE}','HR — Performance',854,true,false) ON CONFLICT (code) DO NOTHING")
    op.execute(
        "INSERT INTO role_permissions(role_code,permission_key) "
        f"VALUES ('{_ROLE}','{_KEY}') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute(f"DELETE FROM user_roles WHERE role_code = '{_ROLE}'")
    op.execute(f"DELETE FROM role_permissions WHERE permission_key = '{_KEY}' OR role_code = '{_ROLE}'")
    op.execute(f"DELETE FROM role_defs WHERE code = '{_ROLE}'")
    op.execute(f"DELETE FROM permission_defs WHERE key = '{_KEY}'")
