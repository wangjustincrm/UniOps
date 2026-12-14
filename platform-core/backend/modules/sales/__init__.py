"""Business module `sales`, first slice (DELIVERY_PLAN §2 working order (4)): Sales is the first existing system moved
onto the core, read path first, on test data only. Today's Sales customers (an online buyer and the facts of their
orders) as a core list: personal fields masked with a reveal, and the order facts computed from the orders, so the list
sorts and filters by them.

Not in this slice: writing, the order form, Shopify, the customer tree. ``SalesOrder`` holds only what the customer
facts read; it has no routes yet.

Public surface for other modules: ``modules.sales.contracts`` only (D0-1).
"""

from pathlib import Path

SCHEMA = "sales"
MIGRATIONS = Path(__file__).resolve().parent / "migrations" / "versions"
