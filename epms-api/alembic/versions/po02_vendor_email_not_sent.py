"""po02: PO vendor email not sent mark

Revision ID: po02_vendor_email_not_sent
Revises: fr05_freight_line_set_by_hand
Create Date: 2026-12-15

ISS-0386 point 3. When Place Order by email cannot send the email (mail
server error, or the PO PDF cannot be attached) the order is still placed
(PT-005); the PO now keeps that the vendor did not get the email: when the
last try failed and why. Both NULL once an email goes out (Resend Email).

Existing POs are not changed (NULL = nothing known to be unsent).
"""
import sqlalchemy as sa
from alembic import op

revision = "po02_vendor_email_not_sent"
down_revision = "fr05_freight_line_set_by_hand"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("purchase_orders", sa.Column(
        "vendor_email_failed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("purchase_orders", sa.Column(
        "vendor_email_error", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("purchase_orders", "vendor_email_error")
    op.drop_column("purchase_orders", "vendor_email_failed_at")
