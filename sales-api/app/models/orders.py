"""Orders and their lines (design §3.3; migration sales05_orders, P3).

An order comes from a Shopify store, a retailer 850 or a person (manual).
(partner_code, source_order_id) is unique: the same order arriving again
updates it (AC-OB-16). partner_code has no foreign key on purpose — an 850
naming an unknown partner is still created, and goes to Review (FR-OB-15).
Fulfillment and invoice statuses change only through their machines
(app/domain/status.py); the order state is derived (D17). Quantities sent to
the warehouse are EA (FR-OB-14): qty_ea = ordered_qty × factor_ea, never
rounded.
"""
from __future__ import annotations

import uuid

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, Sequence, String, Text,
    UniqueConstraint, and_, case, cast, distinct, false, func, select, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, aliased, column_property, mapped_column, undefer_group

from app.db.base import Base
from app.domain.orders import FULFILLED_BY, HOLD_REASONS, LINE_STATUSES, SOURCE_TYPES
from app.domain.status import FULFILLMENT, INVOICE, Fulfillment, Invoice
from app.models.config import Connection, Partner, one_of
from app.platform.clock import business_time_sql
from app.platform.entities import Audited, Versioned
from app.platform.parts import PartOf
from app.platform.records import Record
from app.platform.sensitive import declare as declare_sensitive
from app.platform.tree import Classified, path_text

ORDER_NUMBER_SEQ = Sequence("sales_order_number_seq", start=1)  # P9 sets it above Zoho's highest


class Order(Record, Classified, Audited, Versioned, Base, record_type="sales.order", label="Order",
            read="sales.read", write="sales.order.operate",
            classified={"customer": "customer_node_id", "place": "place_id"}):
    __tablename__ = "sales_orders"
    __table_args__ = (
        UniqueConstraint("partner_code", "source_order_id", name="uq_sales_orders_source"),
        one_of("source_type", SOURCE_TYPES, "ck_sales_orders_source_type"),
        one_of("fulfillment_status", tuple(s.value for s in Fulfillment), "ck_sales_orders_fulfillment_status"),
        one_of("invoice_status", tuple(s.value for s in Invoice), "ck_sales_orders_invoice_status"),
        one_of("hold_reason", HOLD_REASONS, "ck_sales_orders_hold_reason"),
        one_of("fulfilled_by", FULFILLED_BY, "ck_sales_orders_fulfilled_by"),
        Index("ix_sales_orders_fulfillment_status", "fulfillment_status"),
        # The Order ref (A.3 source reference), unique (sales15).
        Index("uq_sales_orders_source_reference", "source_reference", unique=True,
              postgresql_where=text("source_reference IS NOT NULL")),
    )

    order_number: Mapped[int] = mapped_column(BigInteger, ORDER_NUMBER_SEQ, nullable=False, unique=True,
                                              server_default=ORDER_NUMBER_SEQ.next_value())
    partner_code: Mapped[str] = mapped_column(String(50), nullable=False)
    connection_id: Mapped[int | None] = mapped_column(ForeignKey("sales_connections.id"), nullable=True)
    source_type: Mapped[str] = mapped_column(String(10), nullable=False)
    source_order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_order_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # The Order ref — the order's visible identifier (A.3 source reference, user 2026-11-03):
    # partner abbreviation, "-", the source order number (a manual order: its internal
    # number). Set once at creation and never changed (a later abbreviation change leaves it).
    source_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    order_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    department: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # TrueCommerce's mailbox of the buyer (850 EDIMailbox; Sobeys: one per division): its 810 goes back to it.
    edi_mailbox: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # sales29 (user 2026-11-13): the 850's "Agreement ID", sent back in the 810 when the 850 named one.
    agreement_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    order_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    requested_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    do_not_deliver_after: Mapped[date | None] = mapped_column(Date, nullable=True)
    cancel_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ship_to: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)   # snapshot
    bill_to: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    contact: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # sales34 (user 2026-11-19): why a manual order was made (a configurable list; required to submit), and the order
    # it repeats ("Reorder for this customer").
    manual_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    parent_order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id", name="fk_sales_orders_parent_order"),
                                                        nullable=True, index=True)
    shipping_method: Mapped[str | None] = mapped_column(String(255), nullable=True)  # sales08: W66 GND / EXP
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="CAD")
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    tax: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    shipping: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    discount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    fulfillment_status: Mapped[str] = mapped_column(String(20), nullable=False)
    fulfillment_status_before_hold: Mapped[str | None] = mapped_column(String(20), nullable=True)
    invoice_status: Mapped[str] = mapped_column(String(40), nullable=False)
    invoice_status_before_hold: Mapped[str | None] = mapped_column(String(40), nullable=True)
    hold_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # why it is in Review (FR-OB-15)
    historical: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())  # FR-OB-17
    # sales09: received during the shadow run — Zoho handles it; never sent a 940 by itself (§5.4).
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    first_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # D20 delay start
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_in_shopify_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_suppressed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    shopify_financial_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Shopify finance (sales17; read-only, app/services/shopify_finance.py): the sales
    # channel, tags, gateways, discount codes and tax lines; the original total, the
    # successful refunds and the net (original − refunded); the source update they are from.
    source_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_gateways: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    discount_codes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    tax_lines: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    original_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total_refunded: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    net_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    finance_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shopify_fulfillment_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    shopify_fulfillment_id: Mapped[str | None] = mapped_column(String(40), nullable=True)  # AC-OB-72
    # sales40: who ships it (app/domain/orders.FULFILLED_BY). NULL: our warehouse through the 940; AMAZON: Amazon (FBA).
    fulfilled_by: Mapped[str | None] = mapped_column(String(20), nullable=True)
    warehouse_order_number_received: Mapped[str | None] = mapped_column(String(40), nullable=True)  # FR-OB-28
    zoho_order_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # sales35 (user 2026-11-19 / 11-23): Payment — Settled by hand by a finance user (sales.settle): the date the money
    # came, a reference (bank / cheque / remittance no.), an optional amount and note, who marked it and when. A derived
    # source (Shopify from the gateway settlements) comes later beside these; the manual mark wins (order_payment.py).
    settled_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    settled_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    settled_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    settled_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    settled_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # sales37 (user 2026-12-01): who the customer is and where — filed under the customer tree and the geography tree,
    # and the online buyer. Derived from the order (app/services/customer_tree.py) unless a person set them
    # (classified_by "person": a re-derive leaves them).
    customer_node_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_customer_nodes.id", ondelete="SET NULL", name="fk_sales_orders_customer_node"), nullable=True,
        index=True)
    place_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_places.id", ondelete="SET NULL", name="fk_sales_orders_place"), nullable=True, index=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_customers.id", ondelete="SET NULL", name="fk_sales_orders_customer"), nullable=True, index=True)
    classified_by: Mapped[str | None] = mapped_column(String(10), nullable=True)  # auto | person

    @property
    def ref(self) -> str:
        """The Order ref; the internal number for an order created before it existed."""
        return self.source_reference or str(self.order_number)

    @property
    def label(self) -> str:
        """Both identifiers, for task, notification and log text (user 2026-11-03):
        "LCL-4887314746 (internal no. 7)"; the internal number alone before refs."""
        n = f"internal no. {self.order_number}"
        return f"{self.source_reference} ({n})" if self.source_reference else n

    @property
    def partner_name(self) -> str | None:
        """The partner's name as loaded with the row (`partner_name_sql`); never a lazy load."""
        return self.__dict__.get("partner_name_sql")

    @property
    def customer_group(self) -> str | None:
        """The customer group the order is filed under, as a path ("Retail EDI › Loblaws › Ontario › …")."""
        return self.__dict__.get("customer_group_sql")

    @property
    def place(self) -> str | None:
        """The place the order is filed under, as a path ("Canada › Ontario › Toronto")."""
        return self.__dict__.get("place_sql")

    @property
    def connection_name(self) -> str | None:
        """The connection's name as loaded with the row (`connection_name_sql`); never a lazy load."""
        return self.__dict__.get("connection_name_sql")

    @property
    def total_amount(self) -> Decimal | None:
        """The order's amount as loaded with the row (`total_amount_sql`); never a lazy load."""
        return self.__dict__.get("total_amount_sql")

    @property
    def delivery_due_date(self) -> date | None:
        """When the delivery is due (`delivery_due_sql`); never a lazy load."""
        return self.__dict__.get("delivery_due_sql")

    def fact(self, name: str, default=None):
        """A value loaded with the row (`*_sql`); never a lazy load."""
        return self.__dict__.get(name, default)

    @property
    def backordered_ea(self) -> int | None:
        """What the 945 left unshipped, in EA (`backordered_ea_sql`); never a lazy load. Not shown any
        more (user 2026-11-12): only the Short shipped mark reads it."""
        v = self.__dict__.get("backordered_ea_sql")
        if v is None:
            v = self.__dict__.get("shadow_backordered_sql")  # the shadow run's 945: the same figure
        return None if v is None else int(v)


    @property
    def received_month(self) -> date | None:
        """The month it came in, Toronto (`received_month_sql`): manual orders by month."""
        return self.__dict__.get("received_month_sql")

    @property
    def ordered_ea(self) -> int | None:
        """The order's EA over its lines (`ordered_ea_sql`)."""
        v = self.__dict__.get("ordered_ea_sql")
        return None if v is None else int(v)

    @property
    def auto_settlement_id(self) -> int | None:
        """The gateway settlement that settled this Shopify order (derived; `auto_settlement_id_sql`)."""
        return self.__dict__.get("auto_settlement_id_sql")

    @property
    def auto_settlement_label(self) -> str | None:
        return self.__dict__.get("auto_settlement_label_sql")

    @property
    def auto_settled_on(self) -> date | None:
        return self.__dict__.get("auto_settled_on_sql")

    @property
    def payment_status(self) -> str | None:
        """Settled / Not settled / Due / Overdue / Not needed (`payment_status_sql`, app/domain/order_payment.py)."""
        return self.__dict__.get("payment_status_sql")

    @property
    def parent_reference(self) -> str | None:
        """The Order ref of the order this one repeats (`parent_reference_sql`)."""
        return self.__dict__.get("parent_reference_sql")

    @property
    def applied_945s(self) -> int:
        """How many 945s of it count (`applied_945s_sql`): the "n shipments" mark, from 2."""
        return int(self.__dict__.get("applied_945s_sql") or 0)

    @property
    def over_shipped_ea(self) -> int:
        """EA shipped above what its 940 carried, over the lines (`over_shipped_ea_sql`): the Over shipped mark; 0 when none."""
        return int(self.__dict__.get("over_shipped_ea_sql") or 0)

    @property
    def returned_ea(self) -> int | None:
        """What the customer returned of what shipped, over the lines (`returned_ea_sql`); None when nothing."""
        v = self.__dict__.get("returned_ea_sql")
        return None if v is None else int(v)


FULFILLMENT.bind(Order)
INVOICE.bind(Order)
# Personal data on the order (user 2026-12-01): masked in every answer, its trail too; whole only by a reveal (the
# "eye"), to whom may read customers. The 940, 810, labels and PDFs read the row: unchanged.
declare_sensitive(Order, {"ship_to.phone": "phone", "contact.email": "email", "contact.phone": "phone",
                          "bill_to": "address", "notes": "free_text"}, reveal="sales.customer.read")

def order_fact(expr):
    """A fact of the order computed in SQL (`*_sql`, 2026-11-10): loaded only by the reads that show
    an order (OrderRepository undefers the "facts" group). A job reading orders pays none of the
    subqueries; Order.fact() on a row read without them gives the default, so only the order's
    own reads (order_views) use them."""
    return column_property(expr, deferred=True, group="facts")


# The loader option that reads an order with its facts (OrderRepository, a test).
WITH_FACTS = undefer_group("facts")


# The partner's name on the order's row (lists sort, filter, group and search by it).
Order.partner_name_sql = order_fact(
    select(Partner.name).where(Partner.code == Order.partner_code).correlate_except(Partner).scalar_subquery())

# Where the order is filed (sales37), as a path of names: its list cells, sort and export (user 2026-12-01).
from app.models.customers import Customer, CustomerNode, Place  # noqa: E402 — the trees name sales_partners (config)

Order.customer_group_sql = order_fact(path_text(CustomerNode, Order.customer_node_id))
Order.place_sql = order_fact(path_text(Place, Order.place_id))

# The connection the order came by, by name (a list column, user 2026-11-18).
Order.connection_name_sql = order_fact(
    select(Connection.name).where(Connection.id == Order.connection_id).correlate_except(Connection).scalar_subquery())

# What the Status and its Detail read of the partner (app/domain/order_status.py).
def _partner_value(column):
    return order_fact(select(column).where(Partner.code == Order.partner_code).correlate_except(Partner).scalar_subquery())


Order.partner_invoice_method_sql = _partner_value(Partner.invoice_method)
Order.partner_sending_mode_sql = _partner_value(Partner.sending_mode)
Order.partner_settlement_mode_sql = _partner_value(Partner.settlement_mode)
Order.partner_delay_minutes_sql = _partner_value(Partner.delay_minutes)
# No carrier tells us a delivery date: it is due on the requested date (dc routing: do-not-deliver-after).
Order.delivery_due_sql = order_fact(case(
    (select(Partner.dc_routing_required).where(Partner.code == Order.partner_code).correlate_except(Partner).scalar_subquery(),
     Order.do_not_deliver_after), else_=Order.requested_delivery_date))


class OrderLine(Record, Audited, Base, record_type="sales.order_line", label="Order line",
                read="sales.read", write="sales.order.operate", parent="sales.order"):
    __tablename__ = "sales_order_lines"
    __part_of__ = PartOf(Order, "order_id")
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_sales_order_lines_line"),
        one_of("line_status", LINE_STATUSES, "ck_sales_order_lines_status"),
    )

    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), nullable=False, index=True)
    line_no: Mapped[int] = mapped_column(BigInteger, nullable=False)  # Shopify: the line id; 850: Line
    item_code: Mapped[str | None] = mapped_column(String(50), ForeignKey("sales_items.item_code"), nullable=True)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)  # identifiers received (FR-OB-15)
    ordered_qty: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    order_unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    factor_ea: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    qty_ea: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 5), nullable=True)
    # sales18: the price the invoice will carry, per order unit; NULL = the PO price.
    # Set before an invoice exists; the draft copies it, then the invoice is edited.
    invoice_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 5), nullable=True)
    line_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="Active")
    shipped_ea: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delivered_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # sales25: what the customer returned (or refused) of what shipped, entered by a person before the
    # invoice goes (user 2026-11-12). Delivered = shipped − returned; the invoice bills the delivered.
    returned_ea: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    removed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    problem: Mapped[str | None] = mapped_column(Text, nullable=True)  # why this line holds the order in Review
    # Shopify (sales17): the line's taxes and discounts as the store gives them
    tax_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    tax_lines: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)


# The order's amount: the source's total (Shopify: current_total_price, after
# refunds), else its lines at the PO price (850 and manual orders carry no
# total) — what the Total column shows and the list sums.
Order.total_amount_sql = order_fact(func.coalesce(Order.total, select(
    func.round(func.sum(OrderLine.ordered_qty * OrderLine.unit_price), 2)).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False)).correlate_except(OrderLine).scalar_subquery()))


# The order's backordered EA: the sum over its lines with an applied 945 (NULL
# before any) — the list's Not shipped EA column and view (labelled Backordered EA before 2026-11-12: no second 940 asks for the rest).
# What the customer returned of what shipped, over the order's lines (the list's Returned EA).
Order.returned_ea_sql = order_fact(select(func.nullif(func.sum(OrderLine.returned_ea), 0)).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False)).correlate_except(OrderLine).scalar_subquery())

# Manual orders by reason (user 2026-11-19): the month an order came in (Toronto), its EA, and the order it repeats.
Order.received_month_sql = order_fact(cast(func.date_trunc("month", business_time_sql(Order.first_received_at)), Date))
Order.ordered_ea_sql = order_fact(select(func.sum(OrderLine.qty_ea)).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False)).correlate_except(OrderLine).scalar_subquery())
_Parent = aliased(Order)
Order.parent_reference_sql = order_fact(select(_Parent.source_reference).where(_Parent.id == Order.parent_order_id)
                                        .correlate_except(_Parent).scalar_subquery())

Order.backordered_ea_sql = order_fact(select(
    func.sum(func.greatest(OrderLine.qty_ea - OrderLine.shipped_ea, 0))).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False), OrderLine.shipped_ea.is_not(None),
    OrderLine.qty_ea.is_not(None)).correlate_except(OrderLine).scalar_subquery())


# A customer's facts, from their orders (sales.customer.read: the Customers page, user 2026-12-01): deferred like an
# order's, read by the customer's own reads only (CustomerRepository).
_theirs = Order.customer_id == Customer.id
# The orders a customer's facts count: as the sales roll-up counts them (neither Draft nor Cancelled), and an order the
# source cancelled is cancelled too.
_counted = and_(_theirs, Order.fulfillment_status.not_in((Fulfillment.DRAFT.value, Fulfillment.CANCELLED.value)),
                Order.source_cancelled_at.is_(None))
_currencies = select(func.count(distinct(Order.currency))).where(_counted).correlate_except(Order).scalar_subquery()
Customer.order_count_sql = order_fact(
    select(func.count(Order.id)).where(_counted).correlate_except(Order).scalar_subquery())
# What they spent: each order's net (its total less its refunds), its total while Shopify has sent no net. Never added
# across currencies: when their orders are in more than one, no amount (and mixed_currency says why).
Customer.net_spent_sql = order_fact(case((_currencies <= 1, select(func.sum(func.coalesce(Order.net_amount, Order.total)))
                                          .where(_counted).correlate_except(Order).scalar_subquery()), else_=None))
Customer.currency_sql = order_fact(case((_currencies == 1, select(func.min(Order.currency)).where(_counted)
                                         .correlate_except(Order).scalar_subquery()), else_=None))
Customer.mixed_currency_sql = order_fact(_currencies > 1)
# Where they last ordered to: the place of their latest order (the order last_order_at is: the latest received, any
# status) when it has one, as a path of names.
_last_place_id = (select(Order.place_id).where(_theirs)
                  .order_by(Order.first_received_at.desc().nulls_last(), Order.id.desc()).limit(1).correlate_except(Order).scalar_subquery())
Customer.last_place_sql = order_fact(path_text(Place, _last_place_id))
