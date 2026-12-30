"""Join HR Performance Review (0026_hr_performance) and the Sales roles (0031_sales_roles_trim).

Both branches grew from 0025_hr_role; this revision only joins them.

Revision ID: 0032_merge_sales_hr_perf
Revises: 0026_hr_performance, 0031_sales_roles_trim
"""
revision = "0032_merge_sales_hr_perf"
down_revision = ("0026_hr_performance", "0031_sales_roles_trim")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
