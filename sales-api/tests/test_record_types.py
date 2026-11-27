"""Sales' record types (design F0.1): each entity declares itself once in its class line
(app/platform/records.py). These guard the declarations: the exact list, the permissions being Sales'
own keys, the parents, and every state machine sitting on a registered record."""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

import app.models  # noqa: F401 — every model module, so every class line has run
from app.core.permissions import SALES_PERMISSIONS
from app.domain import status
from app.models.config import Item, Partner
from app.models.documents import Document
from app.models.invoices import Invoice, InvoiceLine
from app.models.lots import LotRow
from app.models.orders import Order, OrderLine
from app.models.shipments import Shipment
from app.models.stock import StockCount
from app.models.transfers import Transfer, TransferLine
from app.db.base import Base as SalesBase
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
}


def test_sales_declares_exactly_these_record_types():
    got = {t.key: (t.model, t.label, t.read, t.write, t.parent, t.key_field, t.id_type) for t in record_types_of()}
    assert got == EXPECTED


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
    """The list the guard checks against (identity migrations 0023_sales_perms, 0027_sales_settle).
    F0.2 replaces this with the permission provider and its drift test."""
    assert SALES_PERMISSIONS == frozenset({
        "sales.read", "sales.order.operate", "sales.invoice.manage", "sales.transfer.manage",
        "sales.inventory.adjust", "sales.config", "sales.file.retry", "sales.settle"})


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
