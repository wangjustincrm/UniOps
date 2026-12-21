"""demo02_contact_status: a contact's status, Lead → Active → Archived (components.md §5, slice 7).

Every contact there is becomes Active; a new one starts as Lead (the workflow's first state, the model's default: the
column has none, so a row that does not say is refused). Nothing else is changed. The downgrade refuses, changing
nothing, while any contact is not Active: which are leads and which are archived would be lost.

Revision id "demo02_contact_status" is 21 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

from uniops_base.migrations.ops import DowngradeRefused

revision = 'demo02_contact_status'
down_revision = 'demo01_tables'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('contacts', sa.Column('status', sa.String(length=20), nullable=False, server_default='active'))
    op.alter_column('contacts', 'status', server_default=None)
    op.create_index('ix_contacts_status', 'contacts', ['status'], unique=False)


def downgrade() -> None:
    n = op.get_bind().execute(sa.text("SELECT count(*) FROM contacts WHERE status <> 'active'")).scalar()
    if n:
        raise DowngradeRefused(f"downgrade refused, nothing was changed: {n} contacts are not Active")
    op.drop_index('ix_contacts_status', table_name='contacts')
    op.drop_column('contacts', 'status')
