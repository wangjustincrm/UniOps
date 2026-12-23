"""Sales' record types (design F0.1): each entity declares itself once in its class line
(app/platform/records.py). These guard the declarations: the exact list, the permissions being Sales'
own keys, the parents, and every state machine sitting on a registered record."""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

import app.models  # noqa: F401 — every model module, so every class line has run
from app.core.permissions import SALES_PERMISSIONS
from app.domain import status
from app.db.base import Base as SalesBase
from app.models.config import (
    Carrier, Connection, DcRouting, Item, ItemPartnerCode, ItemUnit, NotificationRule, Partner, Setting, Warehouse,
)
from app.models.customers import Customer, CustomerNode, Place
from app.models.documents import Document, DocumentLink, LogEntry, Run
from app.models.gateways import GatewaySettlement, GatewayTransaction
from app.models.invoices import DeliveryConfirmation, Invoice, InvoiceLine, OrderReturn
from app.models.lots import LotRow, ShippedRow
from app.models.orders import Order, OrderLine
from app.models.payment_list import PaymentRow
from app.models.payments import OrderPayment, OrderRefund, OrderRefundAdjustment, OrderRefundLine
from app.models.records import AuditLog, AuditLogAction, AuditRecord, NotificationRecord, OutboxRecord, TableSetting, UserView
from app.models.settlement_list import SettlementRow
from app.models.shadow import ShadowMatch
from app.models.shipments import Shipment, ShipmentRow
from app.models.stock import StockCount, StockCountLine, StockItem, StockLot, StockMove
from app.models.transfers import Receipt, ReceiptRow, Transfer, TransferLine
from app.platform.records import (RECORD_TYPES, finalize_record_types, pending_finalize, record_type_of, record_types_of,
                                  validate_record_types)
from app.platform.state import StateMachine

# key: (model, label, read, write, parent, key_field, id_type)
EXPECTED = {
    "sales.order": (Order, "Order", "sales.read", "sales.order.operate", None, "id", "int"),
    "sales.order_line": (OrderLine, "Order line", "sales.read", "sales.order.operate", "sales.order", "id", "int"),
    "sales.invoice": (Invoice, "Invoice", "sales.read", "sales.invoice.manage", None, "id", "int"),
    "sales.invoice_line": (InvoiceLine, "Invoice line", "sales.read", "sales.invoice.manage", "sales.invoice", "id", "int"),
    "sales.transfer": (Transfer, "Transfer", "sales.read", "sales.transfer.manage", None, "id", "int"),
    "sales.transfer_line": (TransferLine, "Transfer line", "sales.read", "sales.transfer.manage", "sales.transfer", "id", "int"),
    "sales.shipment": (Shipment, "Shipment", "sales.read", "sales.order.operate", None, "id", "int"),
    "sales.document": (Document, "Document", "sales.read", "sales.file.retry", None, "id", "int"),
    "sales.partner": (Partner, "Partner", "sales.read", "sales.config", None, "code", "str"),
    "sales.item": (Item, "Item", "sales.read", "sales.config", None, "item_code", "str"),
    "sales.stock_count": (StockCount, "Stock count", "sales.read", "sales.inventory.adjust", None, "id", "int"),
    "sales.lot": (LotRow, "Lot", "sales.read", None, None, "lot", "str"),  # the lot, named by its number
    # F0.1c (user 2026-11-30): every other business model. write=None: nobody edits it (imported, or append-only).
    "sales.connection": (Connection, "Connection", "sales.read", "sales.config", None, "id", "int"),
    "sales.warehouse": (Warehouse, "Warehouse", "sales.read", "sales.config", None, "code", "str"),
    "sales.carrier": (Carrier, "Carrier", "sales.read", "sales.config", None, "scac", "str"),
    "sales.notification_rule": (NotificationRule, "Notification rule", "sales.read", "sales.config", None, "id", "int"),
    # Not tied to one order: each will need its own access rule in F5.2.
    "sales.receipt": (Receipt, "Receipt", "sales.read", None, None, "id", "int"),
    "sales.stock_move": (StockMove, "Stock move", "sales.read", None, None, "id", "int"),
    "sales.gateway_transaction": (GatewayTransaction, "Gateway transaction", "sales.read", None, None, "id", "int"),
    # Finance's (user 2026-12-23): Sales Finance and System Admin open a settlement; the others see its text.
    "sales.gateway_settlement": (GatewaySettlement, "Gateway settlement", "sales.settle", None, None, "id", "int"),
    # Children: access follows the parent's (fail closed: whoever cannot see an order sees none of these).
    "sales.payment": (OrderPayment, "Payment", "sales.read", None, "sales.order", "id", "int"),
    "sales.refund": (OrderRefund, "Refund", "sales.read", None, "sales.order", "id", "int"),
    "sales.refund_line": (OrderRefundLine, "Refund line", "sales.read", None, "sales.refund", "id", "int"),
    "sales.refund_adjustment": (OrderRefundAdjustment, "Refund adjustment", "sales.read", None, "sales.refund", "id", "int"),
    "sales.delivery_confirmation": (DeliveryConfirmation, "Delivery confirmation", "sales.read", "sales.order.operate",
                                    "sales.order", "id", "int"),  # confirming delivery is order work (invoice_views.py)
    "sales.order_return": (OrderReturn, "Order return", "sales.read", "sales.order.operate", "sales.order", "id", "int"),
    "sales.item_unit": (ItemUnit, "Item unit", "sales.read", "sales.config", "sales.item", "id", "int"),
    "sales.item_partner_code": (ItemPartnerCode, "Item partner code", "sales.read", "sales.config", "sales.item", "id", "int"),
    # The technical pages' (user 2026-12-23), as its list (services/inventory/items.py DcRoutingService).
    "sales.dc_routing": (DcRouting, "Partner location", "sales.operations.read", "sales.config", "sales.partner", "id", "int"),
    "sales.stock_count_line": (StockCountLine, "Stock count line", "sales.read", "sales.inventory.adjust",
                               "sales.stock_count", "id", "int"),
    "sales.shipment_row": (ShipmentRow, "Shipment row", "sales.read", None, "sales.shipment", "id", "int"),
    "sales.receipt_row": (ReceiptRow, "Receipt row", "sales.read", None, "sales.receipt", "id", "int"),
    # sales37 (user 2026-12-01): the two trees (Hierarchical: a tree of one type, no parent=) and the online buyer.
    "sales.customer_node": (CustomerNode, "Customer group", "sales.read", "sales.config", None, "id", "int"),
    "sales.place": (Place, "Place", "sales.read", "sales.config", None, "id", "int"),
    "sales.customer": (Customer, "Customer", "sales.customer.read", None, None, "id", "int"),
}

# Every Sales model that is not a record type, and why (F0.1c). A new model is a record type or is named here.
NOT_RECORDS: dict[type, str] = {
    AuditRecord: "infrastructure: the audit trail's own rows (append-only)",
    AuditLog: "infrastructure: the request audit log (append-only)",
    AuditLogAction: "infrastructure: the request audit log's actions (append-only)",
    OutboxRecord: "infrastructure: the outbox queue",
    Run: "infrastructure: job runs",
    LogEntry: "infrastructure: the log",
    Setting: "infrastructure: the settings store (SettingsGroup), not rows people name",
    UserView: "a person's saved view (a preference), not a business record",
    TableSetting: "a list's table settings (configuration of a screen), not a business record",
    NotificationRecord: "infrastructure: the sent-notification log",
    DocumentLink: "the link mechanism itself (F0.4 resolves links); a record of links would be circular",
    ShadowMatch: "shadow-mode bookkeeping (shadow closed 2026-11-06), not a business record",
    PaymentRow: "read model (a select), never written",
    SettlementRow: "read model (a select), never written",
    StockItem: "read model (a select over items), never written",
    StockLot: "read model (a select over lots), never written",
    ShippedRow: "read model (a select), never written",
}


def test_sales_declares_exactly_these_record_types():
    got = {t.key: (t.model, t.label, t.read, t.write, t.parent, t.key_field, t.id_type) for t in record_types_of()}
    assert got == EXPECTED


def unclassified(base: type, not_records: dict[type, str]) -> list[str]:
    """Each mapped class of `base` declared in `app` that is neither a record type nor named in `not_records`, in
    words; also one named there that is a record type after all, or has no reason. Tests' throwaway models are left out."""
    problems = []
    for mapper in sorted(base.registry.mappers, key=lambda m: m.class_.__name__):
        model = mapper.class_
        if model.__module__.startswith("app.") and record_type_of(model) is None and model not in not_records:
            problems.append(f"{model.__name__}: neither a record type nor in NOT_RECORDS")
    for model, reason in not_records.items():
        if record_type_of(model) is not None:
            problems.append(f"{model.__name__}: a record type, yet in NOT_RECORDS")
        if not reason.strip():
            problems.append(f"{model.__name__}: in NOT_RECORDS without a reason")
    return problems


def test_every_sales_model_is_classified():
    """F0.1c: a new model says what it is — a record type (its class line), or not one and why."""
    assert unclassified(SalesBase, NOT_RECORDS) == []
    app_models = {m.class_ for m in SalesBase.registry.mappers if m.class_.__module__.startswith("app.")}
    assert app_models == {t.model for t in record_types_of()} | set(NOT_RECORDS)


def test_a_model_nobody_classified_is_caught_and_a_listed_one_passes():
    class Base(DeclarativeBase):
        pass

    class Listed(Base):
        __tablename__ = "pt_listed"
        id: Mapped[int] = mapped_column(primary_key=True)

    class Forgotten(Base):
        __tablename__ = "pt_forgotten"
        id: Mapped[int] = mapped_column(primary_key=True)

    Listed.__module__ = Forgotten.__module__ = "app.models.pt"  # as if declared in the app
    assert unclassified(Base, {Listed: "infrastructure"}) == ["Forgotten: neither a record type nor in NOT_RECORDS"]
    assert unclassified(Base, {Listed: "infrastructure", Forgotten: "a reason"}) == []
    assert unclassified(Base, {Listed: " ", Forgotten: "x"}) == ["Listed: in NOT_RECORDS without a reason"]
    assert unclassified(Base, {Listed: "x", Forgotten: "x", Order: "x"}) == ["Order: a record type, yet in NOT_RECORDS"]


def test_each_model_carries_its_own_record_type():
    for key, (model, *_rest) in EXPECTED.items():
        assert record_type_of(model) is RECORD_TYPES.get(key)


def test_every_record_type_names_known_sales_permissions_and_existing_parents():
    assert validate_record_types(record_types_of(), SALES_PERMISSIONS) == []


def test_a_permission_sales_does_not_know_is_caught():
    """The check above is not empty by accident: without one key, every type that uses it is named."""
    problems = validate_record_types(record_types_of(), SALES_PERMISSIONS - {"sales.transfer.manage"})
    assert problems == [
        "sales.transfer: write permission 'sales.transfer.manage' is not a known permission",
        "sales.transfer_line: write permission 'sales.transfer.manage' is not a known permission",
    ]


def test_sales_permissions_are_the_keys_identity_seeds():
    """The list the guard checks against (identity migrations 0023_sales_perms, 0027_sales_settle, 0028_sales_customer_read).
    F0.2 replaces this with the permission provider and its drift test."""
    assert SALES_PERMISSIONS == frozenset({
        "sales.read", "sales.order.operate", "sales.invoice.manage", "sales.transfer.manage",
        "sales.inventory.adjust", "sales.config", "sales.file.retry", "sales.settle", "sales.customer.read",
        "sales.order.create", "sales.transfer.create", "sales.operations.read"})


# Every state machine sits on a registered record (F4's Stateful will bind through the record type).

def machines_off_records(machines: list[StateMachine], base: type) -> list[str]:
    """Each machine bound to none of `base`'s models, or to one of them that is not a record type, in words.
    Models of other declarative bases are left out: tests bind the real machines to throwaway models
    (tests/domain/test_status_vs_prd.py does at import), and the machines' bindings are process-wide."""
    problems = []
    for m in machines:
        bound = {model for model in m._bound if issubclass(model, base)}
        if not bound:
            problems.append(f"{m.name}: bound to no model")
        for model in sorted(bound, key=lambda c: c.__name__):
            if record_type_of(model) is None:
                problems.append(f"{m.name}: bound to {model.__name__}, which is not a record type")
    return problems


def _sales_machines() -> list[StateMachine]:
    return [v for v in vars(status).values() if isinstance(v, StateMachine)]


def test_every_sales_state_machine_is_bound_to_a_record_type():
    machines = _sales_machines()
    assert {m.name for m in machines} >= {"fulfillment", "invoice", "transfer", "inbound_file", "outbound_file", "ack"}
    assert machines_off_records(machines, SalesBase) == []


def test_a_machine_on_a_model_that_is_not_a_record_type_is_caught():
    class Base(DeclarativeBase):
        pass

    class Loose(Base):
        __tablename__ = "pt_loose_status"
        id: Mapped[int] = mapped_column(primary_key=True)
        status: Mapped[str] = mapped_column()

    unbound = StateMachine({"A": {"B"}, "B": set()}, name="pt_unbound", field="status")
    bound = StateMachine({"A": {"B"}, "B": set()}, name="pt_loose", field="status")
    bound.bind(Loose)
    assert machines_off_records([unbound, bound], Base) == [
        "pt_unbound: bound to no model", "pt_loose: bound to Loose, which is not a record type"]
    # Bound only to another base's model: for this base, bound to nothing.
    assert machines_off_records([bound], SalesBase) == ["pt_loose: bound to no model"]


def test_nothing_of_sales_waits_for_finalize():
    finalize_record_types()
    assert pending_finalize() == []
