"""requests.requests_request: returned for edit (who, when, why)

Revision ID: r0003_request_return
Revises: r0002_request_line
"""
from alembic import op
import sqlalchemy as sa

revision = "r0003_request_return"
down_revision = "r0002_request_line"
branch_labels = None
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"
T = "requests_request"


def upgrade() -> None:
    op.add_column(T, sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True), schema="requests")
    op.add_column(T, sa.Column("returned_by", sa.String(64, collation="C"), nullable=True), schema="requests")
    op.add_column(T, sa.Column("returned_by_kind", sa.String(16, collation="C"), nullable=True), schema="requests")
    op.add_column(T, sa.Column("return_note", sa.String(2000), nullable=True), schema="requests")
    op.create_check_constraint(op.f("ck_requests_request_returned_by_kind"), T,
                               f"returned_by_kind IS NULL OR returned_by_kind IN {KINDS}", schema="requests")
    op.create_check_constraint(op.f("ck_requests_request_returned_by_other"), T,
                               "returned_by IS NULL OR created_by IS NULL OR returned_by <> created_by", schema="requests")
    op.create_check_constraint(op.f("ck_requests_request_returned"), T,
                               "(returned_at IS NULL) = (return_note IS NULL)", schema="requests")


def downgrade() -> None:
    for name in ("returned", "returned_by_other", "returned_by_kind"):
        op.drop_constraint(op.f(f"ck_requests_request_{name}"), T, schema="requests")
    for column in ("return_note", "returned_by_kind", "returned_by", "returned_at"):
        op.drop_column(T, column, schema="requests")
