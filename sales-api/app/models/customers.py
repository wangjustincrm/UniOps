"""Who a customer is and where (design step 3, user 2026-12-01; app/core/customer_tree.py says what may sit where).

- `CustomerNode` — the customer tree: channel → account → (banner) → province → city → location (a DC) → store.
  An account names its partner; a location names its GLN and the city it is in (`place_id`).
- `Place` — the geography tree: Canada → province → city. An order's place is a city.
- `Customer` — an online buyer (personal data: read with sales.customer.read only). Their addresses stay on their
  orders; this row holds who they are.

Nodes are made and moved with app/platform/tree.py (`add`, `move`), never by writing `path`. A node made by an
order's classification says so (`auto_created`), for a person to review on the tree page.

Migration sales37_customer_trees.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.customer_tree import CUSTOMER_KINDS, PLACE_KINDS
from app.db.base import Base
from app.models.config import one_of
from app.platform.entities import Audited, Deactivatable, Versioned
from app.platform.records import Record
from app.platform.sensitive import declare as declare_sensitive
from app.platform.tree import Hierarchical


class Place(Record, Hierarchical, Audited, Versioned, Deactivatable, Base, record_type="sales.place", label="Place",
            read="sales.read", write="sales.config"):
    __tablename__ = "sales_places"
    __table_args__ = (
        one_of("kind", PLACE_KINDS, "ck_sales_places_kind"),
        # One node per name under one parent — two roots too (NULLS NOT DISTINCT).
        UniqueConstraint("parent_id", "kind", "match_key", name="uq_sales_places_key", postgresql_nulls_not_distinct=True),
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str | None] = mapped_column(String(10), nullable=True)  # CA, ON
    match_key: Mapped[str] = mapped_column(String(120), nullable=False)  # the name, normalised (customer_tree.key_of)
    auto_created: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class CustomerNode(Record, Hierarchical, Audited, Versioned, Deactivatable, Base, record_type="sales.customer_node",
                   label="Customer group", read="sales.read", write="sales.config"):
    __tablename__ = "sales_customer_nodes"
    __table_args__ = (
        one_of("kind", CUSTOMER_KINDS, "ck_sales_customer_nodes_kind"),
        UniqueConstraint("parent_id", "kind", "match_key", name="uq_sales_customer_nodes_key",
                         postgresql_nulls_not_distinct=True),
        Index("uq_sales_customer_nodes_partner", "partner_code", unique=True, postgresql_where=text("partner_code IS NOT NULL")),
        Index("uq_sales_customer_nodes_gln", "gln", unique=True, postgresql_where=text("gln IS NOT NULL")),
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    match_key: Mapped[str] = mapped_column(String(120), nullable=False)
    partner_code: Mapped[str | None] = mapped_column(String(50), ForeignKey("sales_partners.code"), nullable=True)
    gln: Mapped[str | None] = mapped_column(String(20), nullable=True)
    place_id: Mapped[int | None] = mapped_column(ForeignKey("sales_places.id", ondelete="RESTRICT"), nullable=True)
    auto_created: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class Customer(Record, Audited, Versioned, Base, record_type="sales.customer", label="Customer",
               read="sales.customer.read", write=None):
    __tablename__ = "sales_customers"
    __audit_redacted__ = ("email", "name", "phone")  # personal data: the audit trail names the field, never the value
    __table_args__ = (
        Index("uq_sales_customers_email", text("lower(email)"), unique=True),
        Index("uq_sales_customers_shopify", "shopify_customer_id", unique=True,
              postgresql_where=text("shopify_customer_id IS NOT NULL")),
    )

    email: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    shopify_customer_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    first_order_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_order_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# Their email and phone (user 2026-12-01): masked in every answer, whole only by a reveal (the "eye"); the name stays
# visible to the key's holders (the Customers page needs the key already).
declare_sensitive(Customer, {"email": "email", "phone": "phone"}, reveal="sales.customer.read")
