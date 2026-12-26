"""base03_user_email: one person per e-mail address, whatever its case (review #12).

A unique index on `lower(email)` over the rows that have one (`email IS NOT NULL AND email <> ''`): no address, or a
blank one, is no one's and may repeat. The upgrade refuses, changing nothing, while two people share an address (any
case): it says how many addresses, so someone can fix them on the Users screen first. The downgrade drops the index.

Revision id "base03_user_email" is 17 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

revision = 'base03_user_email'
down_revision = 'base02_transition_rules'
branch_labels = None
depends_on = None

TABLE, INDEX = 'identity_users', 'uq_identity_users_email'
HAS_ONE = "email IS NOT NULL AND email <> ''"


class UpgradeRefused(RuntimeError):
    """Nothing was changed: the whole run is one transaction, and it is rolled back."""


def upgrade() -> None:
    n = op.get_bind().execute(sa.text(
        f"SELECT count(*) FROM (SELECT lower(email) FROM {TABLE} WHERE {HAS_ONE} GROUP BY lower(email) "
        "HAVING count(*) > 1) d")).scalar()
    if n:
        raise UpgradeRefused(f"upgrade refused, nothing was changed: {n} e-mail addresses are shared by more than one "
                             f"person in {TABLE} (any case); give each person their own first")
    op.create_index(INDEX, TABLE, [sa.text('lower(email)')], unique=True, postgresql_where=sa.text(HAS_ONE))


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
