"""Closed value sets of orders (design §3.3, PRD 9.1, FR-OB-08)."""
FROM_945 = "FROM_945"  # created by a person from a 945 that had no order (FR-OB-25c)
SOURCE_TYPES = ("SHOPIFY", "EDI_850", "MANUAL", FROM_945, "AMAZON")
# Who ships an order (sales40): NULL = our warehouse, through the 940; AMAZON = Amazon ships it from its own stock (FBA).
# Such an order never gets a 940, never moves Radiant's stock and needs no full ship-to address.
FULFILLED_BY = ("AMAZON",)
# Shopify's own order statuses (its Admin API: financial_status, fulfillment_status), the values Sales keeps as received.
# Not fulfilled at all is no value (null): "unfulfilled" is Shopify's name for it in a query, kept for a filter's words.
SHOPIFY_FINANCIAL_STATUSES = ("paid", "pending", "authorized", "partially_paid", "refunded", "partially_refunded", "voided", "expired")
SHOPIFY_FULFILLMENT_STATUSES = ("fulfilled", "partial", "unfulfilled", "restocked")
ORDER_STATES = ("Draft", "Active", "On Hold", "Completed", "Cancelled")  # derived (D17): order_rules.order_state
LINE_STATUSES = ("Active", "Shipped", "Short Shipped", "Cancelled", "Error")
HOLD_REASONS = ("Payment Required",)
# FR-OB-03d / FR-OB-12: the Shopify financial statuses that satisfy payment.
PAYMENT_SATISFIED = ("paid", "partially_refunded")
