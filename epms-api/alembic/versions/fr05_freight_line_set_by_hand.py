"""fr05: freight invoice line "set by hand" mark

Revision ID: fr05_freight_line_set_by_hand
Revises: ag11_company_default_theme
Create Date: 2026-12-14

ISS-0420 A6. FRT-007: a change to a line (cost center, amount, tax, tracking
numbers, the shipment a pickup follows) marks the line as set by hand. The mark
used to be the line's match_status "manual", so a change could hide what the
matcher found (Billed before, project, Not registered) and let Finalize pass a
line billed twice. The mark is now its own column: match_status keeps the
matcher's finding, set_by_hand says a person changed the line.

Existing lines are not changed: a "manual" line still reads as set by hand.
"""
import sqlalchemy as sa
from alembic import op

revision = "fr05_freight_line_set_by_hand"
down_revision = "ag11_company_default_theme"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("freight_invoice_lines", sa.Column(
        "set_by_hand", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("freight_invoice_lines", "set_by_hand")
