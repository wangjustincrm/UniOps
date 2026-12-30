"""Join HR Performance Review (0032_merge_sales_hr_perf) and the Sales operations key (0032_sales_operations_read).

Both grew from 0031_sales_roles_trim; this revision only joins them.

Revision ID: 0033_merge_hr_sales_ops
Revises: 0032_merge_sales_hr_perf, 0032_sales_operations_read
"""
revision = "0033_merge_hr_sales_ops"
down_revision = ("0032_merge_sales_hr_perf", "0032_sales_operations_read")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
