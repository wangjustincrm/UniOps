"""945 shipments and their rows (design §3.2; migration sales10_shipments).

A shipment is one 945 transaction set (document, set index). Its rows are
every W12 under every LX, keyed by position — never by tracking number, which
an LTL pallet does not have (FR-OB-25). `applied` is false for a second,
different 945 for an order already shipped: stored, never counted. `shadow`:
read during the shadow run — never applied to an order and never written to
Shopify, also after the switch-off.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean, Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, and_, case, cast, exists, false, func, select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, aliased, column_property, mapped_column

from app.db.base import Base
from app.models.config import Item, one_of
from app.models.documents import Document, DocumentLink
from app.models.orders import Order, OrderLine, order_fact
from app.platform.entities import Audited, Versioned
from app.platform.parts import PartOf
from app.platform.records import Record

SHOPIFY_STATUSES = ("Not needed", "Pending", "Done", "Failed", "Suppressed")


class Shipment(Record, Audited, Versioned, Base, record_type="sales.shipment", label="Shipment",
               read="sales.read", write="sales.order.operate"):
    __tablename__ = "sales_shipments"
    __table_args__ = (
        UniqueConstraint("document_id", "set_index", name="uq_sales_shipments_document_set"),
        one_of("shopify_status", SHOPIFY_STATUSES, "ck_sales_shipments_shopify_status"),
    )

    document_id: Mapped[int] = mapped_column(ForeignKey("sales_documents.id"), nullable=False)
    set_index: Mapped[int] = mapped_column(Integer, nullable=False)
    set_control: Mapped[str | None] = mapped_column(String(9), nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id"), nullable=True, index=True)
    order_key_received: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ship_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ship_date_source: Mapped[str | None] = mapped_column(String(5), nullable=True)
    carrier: Mapped[str | None] = mapped_column(String(40), nullable=True)
    mode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    tracking: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    bol: Mapped[str | None] = mapped_column(String(80), nullable=True)
    our_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)  # header N9*E1: the 940's reference
    carrier_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ship_to: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    applied: Mapped[bool] = mapped_column(Boolean, nullable=False)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    checks: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)  # FR-OB-25d
    shopify_status: Mapped[str] = mapped_column(String(20), nullable=False)
    shopify_fulfillment_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    shopify_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShipmentRow(Record, Base, record_type="sales.shipment_row", label="Shipment row", read="sales.read", write=None,
                  parent="sales.shipment"):
    __tablename__ = "sales_shipment_rows"
    __part_of__ = PartOf(Shipment, "shipment_id")
    __audited_rows__ = frozenset({"update", "delete"})  # as the 945 gave it: the file is kept; what changes after, here
    __table_args__ = (UniqueConstraint("shipment_id", "lx_index", "w12_index", name="uq_sales_shipment_rows_position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("sales_shipments.id"), nullable=False)
    lx_index: Mapped[int] = mapped_column(Integer, nullable=False)
    w12_index: Mapped[int] = mapped_column(Integer, nullable=False)
    lx_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    sscc: Mapped[str | None] = mapped_column(String(20), nullable=True)  # a string: leading zeros kept
    item_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    upc: Mapped[str | None] = mapped_column(String(20), nullable=True)
    lot: Mapped[str | None] = mapped_column(String(50), nullable=True)
    expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    qty_ordered_ea: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qty_shipped_ea: Mapped[int] = mapped_column(Integer, nullable=False)
    weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    tracking: Mapped[str | None] = mapped_column(String(80), nullable=True)
    order_line_id: Mapped[int | None] = mapped_column(ForeignKey("sales_order_lines.id"), nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())


# How many of a document's 945 sets have no order (FR-OB-25c): Documents filters on it.
Document.shipments_without_order = column_property(
    select(func.count(Shipment.id)).where(Shipment.document_id == Document.id, Shipment.order_id.is_(None))
    .correlate_except(Shipment).scalar_subquery())

# The refs of the orders a document is linked to, as one text (Documents: search and filter by order,
# user 2026-11-09). Deferred: only a WHERE reads it; the rows get their orders from DocumentService.
Document.order_refs = column_property(
    select(func.string_agg(func.concat_ws(" ", Order.source_reference, Order.order_number, Order.source_order_number), " "))
    .select_from(DocumentLink).join(Order, Order.id == DocumentLink.entity_id)
    .where(DocumentLink.document_id == Document.id, DocumentLink.entity_type == "order")
    .correlate_except(DocumentLink, Order).scalar_subquery(), deferred=True)


# What the Order status reads of the order's 945s and 940 (app/domain/order_status.py).
def _any_shipment(*where):
    return order_fact(exists().where(Shipment.order_id == Order.id, *where).correlate_except(Shipment))


Order.has_945_sql = _any_shipment()
Order.last_ship_date_sql = order_fact(
    select(func.max(Shipment.ship_date)).where(Shipment.order_id == Order.id).correlate_except(Shipment).scalar_subquery())
Order.shopify_failed_sql = _any_shipment(Shipment.shopify_status.in_(("Failed", "Suppressed")))
Order.shopify_pending_sql = _any_shipment(Shipment.shopify_status == "Pending")
Order.shopify_error_sql = order_fact(
    select(Shipment.shopify_error).where(Shipment.order_id == Order.id, Shipment.shopify_error.is_not(None))
    .order_by(Shipment.id.desc()).limit(1).correlate_except(Shipment).scalar_subquery())
_order_940 = (DocumentLink.entity_type == "order", DocumentLink.entity_id == Order.id, Document.kind == "940_EDI",
              Document.direction == "OUT")
# The marks beside the Status (user 2026-11-25), derived: how many 945s of the order count (a resend, a kept one or the shadow
# run's does not), and the EA shipped above what its 940 carried — the newest that counts (services/outbound.latest_940), else
# the line's own quantity: what the 945's own check compares with.
Order.applied_945s_sql = order_fact(select(func.count(Shipment.id)).where(
    Shipment.order_id == Order.id, Shipment.applied.is_(True)).correlate_except(Shipment).scalar_subquery())
_carried = (select(Document.body_json["locked"]["lines"]).join(DocumentLink, DocumentLink.document_id == Document.id)
            .where(*_order_940, Document.file_status.not_in(("Cancelled", "Replaced")))
            .order_by(Document.id.desc()).limit(1).correlate(Order).scalar_subquery())
Order.over_shipped_ea_sql = order_fact(select(func.coalesce(func.sum(func.greatest(OrderLine.shipped_ea - func.coalesce(
    func.nullif(cast(_carried[cast(OrderLine.line_no, String)]["qty_ea"].astext, Integer), 0), OrderLine.qty_ea), 0)), 0)).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False), OrderLine.shipped_ea.is_not(None)).correlate(Order).scalar_subquery())
Order.file_note_sql = order_fact(  # the latest 940's rejection (the 997's codes) or failure
    select(func.coalesce(Document.ack_detail, Document.error)).join(DocumentLink, DocumentLink.document_id == Document.id)
    .where(*_order_940).order_by(Document.id.desc()).limit(1).correlate_except(Document, DocumentLink).scalar_subquery())
Order.sent_940_at_sql = order_fact(
    select(func.max(Document.sent_at)).join(DocumentLink, DocumentLink.document_id == Document.id).where(
        *_order_940).correlate_except(Document, DocumentLink).scalar_subquery())

# The shadow run's 945 left a warehouse item short (the Short shipped mark). By item, not by
# line: a row links to one line but fills every line of its item (app/domain/lifecycle.spread).
# Only a 945 whose rows are linked to the order counts: an unlinked one (a synthetic test file)
# says nothing.
_line = aliased(OrderLine)
_item_line = aliased(OrderLine)
_earlier = aliased(OrderLine)
_shadow_ea = (select(func.coalesce(func.sum(ShipmentRow.qty_shipped_ea), 0))
              .join(Shipment, Shipment.id == ShipmentRow.shipment_id)
              .join(_line, _line.id == ShipmentRow.order_line_id)
              .where(_line.order_id == Order.id, _line.item_code == OrderLine.item_code, Shipment.shadow.is_(True))
              .correlate(Order, OrderLine).scalar_subquery())
_shadow_linked = exists().where(ShipmentRow.shipment_id == Shipment.id, Shipment.order_id == Order.id, Shipment.shadow.is_(True),
                                ShipmentRow.order_line_id.is_not(None)).correlate(Order)
# What the shadow run's 945 left unshipped, the Not shipped EA of a shadow order: by item, once
# per item (on its first line), NULL before a linked 945.
_item_ea = (select(func.sum(_item_line.qty_ea)).where(_item_line.order_id == Order.id, _item_line.item_code == OrderLine.item_code,
                                                      _item_line.removed.is_(False)).correlate(Order, OrderLine).scalar_subquery())
Order.shadow_backordered_sql = order_fact(case((_shadow_linked, select(func.coalesce(func.sum(
    func.greatest(_item_ea - _shadow_ea, 0)), 0)).select_from(OrderLine).join(Item, Item.item_code == OrderLine.item_code).where(
    OrderLine.order_id == Order.id, OrderLine.removed.is_(False), Item.warehouse_held.is_(True),
    ~exists().where(_earlier.order_id == Order.id, _earlier.item_code == OrderLine.item_code, _earlier.removed.is_(False),
                    _earlier.id < OrderLine.id).correlate(Order, OrderLine)).correlate(Order).scalar_subquery()), else_=None))
Order.shadow_short_sql = order_fact(and_(
    _shadow_linked,
    select(OrderLine.item_code).join(Item, Item.item_code == OrderLine.item_code)
    .where(OrderLine.order_id == Order.id, OrderLine.removed.is_(False), Item.warehouse_held.is_(True))
    .group_by(OrderLine.item_code).having(func.sum(OrderLine.qty_ea) > _shadow_ea)
    .correlate(Order).exists()))
