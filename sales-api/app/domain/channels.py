"""How an order's source behaves, written once (Amazon, 2026-12-17): the questions the code asks of a source type, so a
new channel says what it is here instead of `or "AMAZON"` beside every `== "SHOPIFY"`. Shopify-only facts (its API, its
financial status, its archive, writing back to the store) stay Shopify's; who ships an order is the order's own
`fulfilled_by`, and how its money comes the partner's settlement mode (MARKETPLACE).
"""
from __future__ import annotations

# The source's lines name no unit: Sales finds it — Shopify from the variant title, Amazon from the item partner code. A
# re-check finds it again from today's Item Master; an 850's or a person's unit is kept as written.
UNIT_FOUND_BY_SALES = ("SHOPIFY", "AMAZON")
# The source gives the order's subtotal after discounts, before shipping and taxes: the goods value (sales_measures).
SUBTOTAL_SOURCES = ("SHOPIFY", "AMAZON")
# Our own online store: its buyers, new buyers and cities (Home's Online store section, the customers).
OWN_STORE_SOURCES = ("SHOPIFY",)
# Home's sections (user 2026-12-29): Retail = purchase orders from retailers (EDI 850); Online = the consumer stores.
# An order of any other source (a manual order: gifts, extra shipments) is not a sale.
RETAIL_SOURCES = ("EDI_850",)
ONLINE_SOURCES = SUBTOTAL_SOURCES
# A source whose orders are sales only in these statuses (user 2026-12-29): an Amazon order is priced and final once it
# ships; before that it is Pending (shown by itself), and about one in four is cancelled.
SALE_ONLY_IN = {"AMAZON": ("Shipped",)}
