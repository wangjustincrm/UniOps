"""Closed value sets of the configuration tables (design §3.1, FR-OB-08).

One source for the database CHECK constraints (app/models/config.py) and the
API's DTOs (app/schemas/), so the two can never disagree; a test pins the
DTOs' Literal types to these tuples.
"""
CHANNELS = ("SHOPIFY", "TRUECOMMERCE", "MANUAL", "AMAZON")
# MARKETPLACE (Amazon, 2026-12-17): the marketplace collects the money and pays it out in settlements.
SETTLEMENT_MODES = ("PREPAID", "INVOICE", "MARKETPLACE")
SENDING_MODES = ("AUTOMATIC", "MANUAL")
INVOICE_METHODS = ("810_JSON", "EMAIL", "NONE")
WAREHOUSE_ROLES = ("SHIPPER", "WAREHOUSE", "TRANSFER_SOURCE")
CONNECTION_KINDS = ("SFTP", "SHOPIFY", "AUTHORIZE_NET", "PAYPAL", "AMAZON", "AMAZON_SETTLEMENT")
# A connection whose orders are one partner's (the store / marketplace names it): its partner_code is required.
STORE_KINDS = ("SHOPIFY", "AMAZON")
AFTER_READ = ("LEAVE", "MOVE", "DELETE")
NOTIFICATION_CHANNELS = ("TASK", "EMAIL", "BOTH")
# What an item is (sales41, user 2026-12-29): a PRODUCT is counted as units, cases and products in the reports; a
# MARKETING item (a bib, a postcard) is sent with orders but is no unit sold; OTHER (a pallet, a test item) never counts.
ITEM_KINDS = ("PRODUCT", "MARKETING", "OTHER")
