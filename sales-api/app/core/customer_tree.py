"""Sales' two trees, as data (design step 3, user 2026-12-01): who a customer is (channel → account → banner → province
→ city → location → store) and where (Canada → province → city). The platform's `tree.py` keeps them; this module says
what may sit where, which channel a partner belongs to, and which provinces exist. Orders are filed under both by
app/services/customer_tree.py.

Levels are not fixed: `UNDER` says which kinds a node of each kind may have as parent (a banner is optional, so a
province sits under an account or a banner). New provinces are never made by classification: only the 13 below.
"""
from __future__ import annotations

# The customer tree's kinds, and the kinds each may sit under (None: a root).
CUSTOMER_KINDS = ("channel", "account", "banner", "province", "city", "location", "store")
UNDER: dict[str, frozenset[str | None]] = {
    "channel": frozenset({None}),
    "account": frozenset({"channel"}),
    "banner": frozenset({"account"}),
    "province": frozenset({"account", "banner"}),
    "city": frozenset({"province"}),
    "location": frozenset({"city"}),
    "store": frozenset({"location"}),
}

# The geography tree's kinds.
PLACE_KINDS = ("country", "province", "city")
PLACE_UNDER: dict[str, frozenset[str | None]] = {
    "country": frozenset({None}),
    "province": frozenset({"country"}),
    "city": frozenset({"province"}),
}

# A partner's channel (sales_partners.channel) → the customer tree's channel node (match_key, name).
CHANNELS: dict[str, tuple[str, str]] = {
    "TRUECOMMERCE": ("retail-edi", "Retail EDI"),
    "SHOPIFY": ("online-d2c", "Online D2C"),
    "AMAZON": ("online-d2c", "Online D2C"),
    "MANUAL": ("direct-manual", "Direct / Manual"),
}

COUNTRY = ("CA", "Canada")
# Canada's 13 provinces and territories: code → name. Classification files an order only under these.
PROVINCES: dict[str, str] = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories", "NU": "Nunavut",
    "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec", "SK": "Saskatchewan", "YT": "Yukon",
}


def may_sit_under(kinds: dict[str, frozenset[str | None]], kind: str, parent_kind: str | None) -> bool:
    return parent_kind in kinds.get(kind, frozenset())
