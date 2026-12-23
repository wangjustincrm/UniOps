"""Sales' permissions, declared in code (design F0.2, platform/permissions.py): the keys identity seeds for Sales
(identity-api migrations 0023_sales_perms, 0027_sales_settle, 0028_sales_customer_read,
0030_sales_roles, 0032_sales_operations_read), with the same labels and order. Grants live in identity;
Sales never writes them — a new key ships as an identity migration, and tests/test_permission_definitions.py holds this
list equal to the migrations (drift, both ways).

Every other key is a child of sales.read: it counts only for whom holds sales.read too (check_permission). Every role
that holds a Sales key holds sales.read (identity 0023 / 0027), so this denies nobody who could act today.
"""
from __future__ import annotations

from app.platform.permissions import PermissionDefinitionContext, PermissionDefinitionProvider, PermissionDefinitions


class SalesPermissions(PermissionDefinitionProvider):
    def define(self, ctx: PermissionDefinitionContext) -> None:
        sales = ctx.group("sales", "Sales")
        read = sales.add("sales.read", "View Sales", sort=150)
        read.child("sales.order.operate", "Operate Sales Orders", sort=151)
        read.child("sales.file.retry", "Retry Sales Files", sort=152)
        read.child("sales.transfer.manage", "Manage Sales Transfers", sort=153)
        read.child("sales.inventory.adjust", "Adjust Sales Inventory (reserved)", sort=154)
        read.child("sales.invoice.manage", "Manage Sales Invoices", sort=155)
        read.child("sales.config", "Sales Configuration", sort=156)
        read.child("sales.settle", "Settle Sales Orders (Finance)", sort=157)
        read.child("sales.customer.read", "View Sales Customers", sort=158)  # personal data (user 2026-12-01)
        # The Sales Clerk's part of the operator's work (user 2026-12-14, identity 0030_sales_roles): included in the broad
        # key, so an operator passes wherever these are asked, granted or not.
        read.child("sales.order.create", "Create Manual Orders", sort=159, included_in=("sales.order.operate",))
        read.child("sales.transfer.create", "Create and Send Transfers", sort=160, included_in=("sales.transfer.manage",))
        # The technical pages, read only (user 2026-12-23, identity 0032_sales_operations_read; Sales Operator's): the
        # Documents, Runs and log, Health, Notification history and Audit log pages, and the Items, Partner codes and
        # Partner locations lists.
        read.child("sales.operations.read", "View Sales operations", sort=161)


# The tree is checked when this module loads; the feature names a key requires are checked against the Sales
# feature switches by tests/test_permission_definitions.py (importing them here would tie core to services).
SALES_PERMISSION_DEFINITIONS = PermissionDefinitions([SalesPermissions()])

# The keys (record types' read / write must be among them: tests/test_record_types.py).
SALES_PERMISSIONS: frozenset[str] = SALES_PERMISSION_DEFINITIONS.keys()
