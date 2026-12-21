"""base02_transition_rules: a data rule may be a workflow transition's criteria (components.md §4, slice 5b).

`identity_data_rules.action` is one of the four actions or `move:<workflow>.<transition>`: the check is relaxed, and the
column widened for the longer name (10 → 100). Rows are kept as they are. The downgrade refuses, changing nothing, while
any `move:` rule exists (retired ones too: they would not fit).

Revision id "base02_transition_rules" is 23 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

from uniops_base.migrations.ops import DowngradeRefused

revision = 'base02_transition_rules'
down_revision = 'base01_identity'
branch_labels = None
depends_on = None

TABLE, CHECK = 'identity_data_rules', 'ck_identity_data_rules_action'
FOUR = "action IN ('read', 'write', 'delete', 'export')"


def upgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_='check')
    op.alter_column(TABLE, 'action', existing_type=sa.String(10), type_=sa.String(100), existing_nullable=False)
    op.create_check_constraint(CHECK, TABLE, f"{FOUR} OR action LIKE 'move:%'")


def downgrade() -> None:
    n = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE action LIKE 'move:%'")).scalar()
    if n:
        raise DowngradeRefused(f"downgrade refused, nothing was changed: {n} transition rules in {TABLE}")
    op.drop_constraint(CHECK, TABLE, type_='check')
    op.alter_column(TABLE, 'action', existing_type=sa.String(100), type_=sa.String(10), existing_nullable=False)
    op.create_check_constraint(CHECK, TABLE, FOUR)
