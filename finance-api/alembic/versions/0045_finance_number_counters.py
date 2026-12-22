"""finance_number_counters: the highest number ever issued per prefix.

ISS-0334, Cassie 2026-12-07: a document number, once issued, is never issued
again, not even after the document is deleted. uniops_numbering.next_number
keeps the highest sequence per prefix here (AP / AR / RCP / BP / VC / JV).
Empty on purpose: no seeding (her decision), so only numbers issued after
this table exists are protected after a delete.

Revision ID: 0045_finance_number_counters
Revises: 0044_payment_invoice_scope
"""
import sqlalchemy as sa
from alembic import op

revision = "0045_finance_number_counters"
down_revision = "0044_payment_invoice_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "finance_number_counters",
        sa.Column("prefix", sa.String(60), primary_key=True),
        sa.Column("last_value", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("finance_number_counters")
