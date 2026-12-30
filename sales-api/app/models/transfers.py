"""Stock transfers and their receipts (design §3.2; migration sales12_transfers;
FR-OB-80 … 84). The transfer's status is the TRANSFER state machine (9.1, with
the On Hold of a second, different 944)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, false
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.status import TRANSFER, Transfer as T
from app.models.config import one_of
from app.platform.entities import Audited, CreationAudited, Versioned
from app.platform.parts import PartOf
from app.platform.records import Record

LINE_STATUSES = ("Open", "Partially Received", "Received", "Discrepancy")


class Transfer(Record, Audited, Versioned, Base, record_type="sales.transfer", label="Transfer",
               read="sales.read", write="sales.transfer.manage"):
    __tablename__ = "sales_transfers"
    __table_args__ = (
        UniqueConstraint("transfer_number", name="uq_sales_transfers_number"),
        one_of("status", tuple(s.value for s in T), "ck_sales_transfers_status"),
        one_of("resolution", ("corrected", "accepted"), "ck_sales_transfers_resolution"),
    )

    transfer_number: Mapped[str] = mapped_column(String(10), nullable=False)  # 5 digits: 00104
    from_warehouse_id: Mapped[int] = mapped_column(ForeignKey("sales_warehouses.id"), nullable=False)
    to_warehouse_id: Mapped[int] = mapped_column(ForeignKey("sales_warehouses.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    status_before_hold: Mapped[str | None] = mapped_column(String(30), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("sales_documents.id"), nullable=True)  # the live 943
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # sales28 (user 2026-11-13): how a person settled a receipt difference — "corrected" (the transfer
    # becomes what arrived: our 943 was wrong) or "accepted" (the difference is real) — with why.
    resolution: Mapped[str | None] = mapped_column(String(20), nullable=True)
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)


TRANSFER.bind(Transfer)


class TransferLine(Record, Base, record_type="sales.transfer_line", label="Transfer line",
                   read="sales.read", write="sales.transfer.manage", parent="sales.transfer"):
    __tablename__ = "sales_transfer_lines"
    __part_of__ = PartOf(Transfer, "transfer_id")
    __audited_rows__ = frozenset({"create", "update", "delete"})  # as an order's lines
    __table_args__ = (
        UniqueConstraint("transfer_id", "line_no", name="uq_sales_transfer_lines_line"),
        one_of("line_status", LINE_STATUSES, "ck_sales_transfer_lines_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("sales_transfers.id"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_code: Mapped[str] = mapped_column(String(50), ForeignKey("sales_items.item_code"), nullable=False)
    qty_ea: Mapped[int] = mapped_column(Integer, nullable=False)
    received_ea: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    line_status: Mapped[str] = mapped_column(String(20), nullable=False, default="Open", server_default="Open")


class Receipt(Record, CreationAudited, Base, record_type="sales.receipt", label="Receipt", read="sales.read",
              write=None):
    __tablename__ = "sales_receipts"
    __table_args__ = (UniqueConstraint("document_id", name="uq_sales_receipts_document"),)

    document_id: Mapped[int] = mapped_column(ForeignKey("sales_documents.id"), nullable=False)
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("sales_transfers.id"), nullable=True)
    transfer_key_received: Mapped[str | None] = mapped_column(String(20), nullable=True)
    receipt_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_ea: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied: Mapped[bool] = mapped_column(Boolean, nullable=False)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    outcome: Mapped[str | None] = mapped_column(String(30), nullable=True)
    discrepancies: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)


class ReceiptRow(Record, Base, record_type="sales.receipt_row", label="Receipt row", read="sales.read", write=None,
                 parent="sales.receipt", parent_key="receipt_id"):
    __tablename__ = "sales_receipt_rows"
    __table_args__ = (UniqueConstraint("receipt_id", "position", name="uq_sales_receipt_rows_position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("sales_receipts.id"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)   # the W07's place in the file (1-based)
    lx_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    item_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    upc: Mapped[str | None] = mapped_column(String(20), nullable=True)
    lot: Mapped[str | None] = mapped_column(String(50), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    qty_ea: Mapped[int] = mapped_column(Integer, nullable=False)
    transfer_line_no: Mapped[int | None] = mapped_column(Integer, nullable=True)



# The facts a transfer list shows and sums (user 2026-11-13: as the orders' list): read with the row.
from sqlalchemy import func, literal, select  # noqa: E402
from sqlalchemy.dialects.postgresql import aggregate_order_by  # noqa: E402
from sqlalchemy.orm import column_property  # noqa: E402

from app.models.config import Warehouse  # noqa: E402
from app.models.documents import Document, DocumentLink  # noqa: E402

# From and To: the warehouses' codes (the list sorts, searches and filters by them; the row's from_warehouse /
# to_warehouse are the same codes).
Transfer.from_warehouse_sql = column_property(
    select(Warehouse.code).where(Warehouse.id == Transfer.from_warehouse_id).correlate_except(Warehouse).scalar_subquery())
Transfer.to_warehouse_sql = column_property(
    select(Warehouse.code).where(Warehouse.id == Transfer.to_warehouse_id).correlate_except(Warehouse).scalar_subquery())
Transfer.sent_ea = column_property(select(func.coalesce(func.sum(TransferLine.qty_ea), 0)).where(
    TransferLine.transfer_id == Transfer.id).correlate_except(TransferLine).scalar_subquery())
Transfer.received_ea = column_property(select(func.coalesce(func.sum(TransferLine.received_ea), 0)).where(
    TransferLine.transfer_id == Transfer.id).correlate_except(TransferLine).scalar_subquery())
Transfer.items = column_property(select(func.string_agg(TransferLine.item_code, aggregate_order_by(literal(", "), TransferLine.line_no))).where(
    TransferLine.transfer_id == Transfer.id).correlate_except(TransferLine).scalar_subquery())
Transfer.receipt_date = column_property(select(func.max(Receipt.receipt_date)).where(
    Receipt.transfer_id == Transfer.id, Receipt.applied.is_(True)).correlate_except(Receipt).scalar_subquery())
Transfer.attachments = column_property(select(func.count(DocumentLink.id)).join(Document, Document.id == DocumentLink.document_id).where(
    DocumentLink.entity_type == "transfer", DocumentLink.entity_id == Transfer.id, Document.kind == "ATTACHMENT")
    .correlate_except(DocumentLink, Document).scalar_subquery())
