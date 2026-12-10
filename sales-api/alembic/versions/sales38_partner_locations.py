"""sales38_partner_locations — DC routing also holds a place's address (user 2026-12-10).

Federated Co-op's 850 carries the ship-to's and the bill-to's code and name, no address; the 940 needs one. The table
already has one row per (partner, code): it gains the address, and the DC number becomes optional (a place may hold its
address only). An order takes the address when the 850 has none (app/services/orders/orders.py complete_850).

Seven new empty columns and one NOT NULL taken off: no row changes. The downgrade drops the addresses, so it stops while a
place has no DC number. dev2 order: the user's OK → a backup → this migration → the merge (dev2 runs the live tree: code
that reads the columns must not land before them).

Revision id "sales38_partner_locations" is 25 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

revision = "sales38_partner_locations"
down_revision = "sales37_customer_trees"
branch_labels = None
depends_on = None

TABLE = "sales_dc_routing"
ADDRESS = (("name", 255), ("address1", 255), ("address2", 255), ("city", 100), ("province", 10), ("zip", 20), ("country", 2))


def upgrade() -> None:
    for name, length in ADDRESS:
        op.add_column(TABLE, sa.Column(name, sa.String(length), nullable=True))
    op.alter_column(TABLE, "dc_number", existing_type=sa.String(50), nullable=True)


def downgrade() -> None:
    op.alter_column(TABLE, "dc_number", existing_type=sa.String(50), nullable=False)  # fails, and changes nothing, on a place without one
    for name, _ in reversed(ADDRESS):
        op.drop_column(TABLE, name)
