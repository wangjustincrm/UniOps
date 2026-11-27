"""Sales' permission keys: the ones identity seeds for Sales (identity-api migrations 0023_sales_perms,
0027_sales_settle). Grants live in identity; Sales only declares keys. The record types' read and write
permissions must be among these (tests/test_record_types.py).

F0.2 replaces this list with a permission definition provider (groups, children, requires_feature) and a
drift test against identity's seeded rows."""
from __future__ import annotations

SALES_PERMISSIONS: frozenset[str] = frozenset({
    "sales.read",
    "sales.order.operate",
    "sales.invoice.manage",
    "sales.transfer.manage",
    "sales.inventory.adjust",
    "sales.config",
    "sales.file.retry",
    "sales.settle",
})
