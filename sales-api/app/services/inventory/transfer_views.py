"""The transfer endpoints' service: sales.read to look; sales.transfer.create to make a transfer, edit its draft and
send it (Ready to send: the Sales Clerk's part, user 2026-12-14; included in sales.transfer.manage); sales.transfer.manage
for every other change (amend, resolve, cancel, resend, release). The work is in app/services/transfers.py."""
from __future__ import annotations

from sqlalchemy import exists, select

from app.domain.status import TRANSFER
from app.domain.status import Transfer as T
from app.models.config import Warehouse
from app.models.documents import Document
from app.models.transfers import Receipt, ReceiptRow, Transfer, TransferLine
from app.platform.query import FilterRule
from app.platform.uow import Savepoint
from app.platform.authorization import requires
from app.platform.errors import BusinessError
from app.platform.repository import Repository
from app.platform.resource import RecordFile, Resource
from app.platform.services import ReadOnlyService
from app.platform.views import Preset
from app.services.system import oplog
from app.services.invoicing import print_docs
from app.services.outbound.generated import FileRefused, came_to, keep_attempt
from app.services.system.record_files import RECORDS, TIMELINES, documents_of, timeline_of
from app.schemas.transfers import ReceiptRead, ReceiptRowRead, TransferDetail, TransferLineRead, TransferRead

READ = "sales.read"
MANAGE = "sales.transfer.manage"
CREATE = "sales.transfer.create"


class TransferRepository(Repository[Transfer]):
    model = Transfer
    # Shown, never sorted or filtered by, and why (the list guard: tests/test_list_display_only.py).
    display_only = {"resolution": "the resolution's text", "resolution_reason": "free text",
                    "resolved_at": "read in the transfer"}
    search_fields = ("transfer_number", "notes", "from_warehouse_sql", "to_warehouse_sql")
    list_fields = ("id", "transfer_number", "from_warehouse_id", "to_warehouse_id", "status", "items", "sent_ea", "received_ea",
                   "receipt_date", "attachments", "notes", "error", "created_at", "updated_at")
    labels = {"item_code": "Has a line with item", "transfer_number": "Transfer", "from_warehouse": "From", "to_warehouse": "To", "from_warehouse_id": "From (ID)", "to_warehouse_id": "To (ID)", "sent_ea": "Sent EA",
              "received_ea": "Received EA", "receipt_date": "Received on", "items": "Items", "attachments": "Attachments"}
    enums = {"status": tuple(s.value for s in T)}
    # "Has a line with item X" (an item's Transfers).
    # From and To by their codes (the user, 2026-12-01).
    sortable = {"from_warehouse": Transfer.from_warehouse_sql, "to_warehouse": Transfer.to_warehouse_sql}
    filterable = {"from_warehouse": FilterRule(Transfer.from_warehouse_sql, kind="text"),
                  "to_warehouse": FilterRule(Transfer.to_warehouse_sql, kind="text"),
                  "item_code": FilterRule(TransferLine.item_code, kind="text", ops=frozenset({"eq", "in"}),
                                          through=lambda c: exists().where(TransferLine.transfer_id == Transfer.id, c))}
    default_sort = ("-created_at", "-transfer_number")
    groupable = ("status", "from_warehouse_id", "to_warehouse_id", "receipt_date")
    summable = ("sent_ea", "received_ea")
    suggestable = ("transfer_number", "from_warehouse", "to_warehouse")
    # Followed on screen while its 943 is on its way (platform/table_settings.py); Ready To Send is moved by the system
    # job within a minute, which the quiet rule covers.
    table_settings = {"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": [T.GENERATED_943.value]}]}}
    presets = (
        Preset("all", "All"),
        Preset("open", "Open", {"filters": [{"field": "status", "op": "in", "value": [
            "Draft", "Ready To Send", "943 Generated", "Waiting for 997", "Waiting for 944"]}]}),
        Preset("attention", "Needs attention", {"filters": [{"field": "status", "op": "in", "value": [
            "Failed", "Discrepancy", "Partially Received", "On Hold"]}]}),
    )


def not_on_hold(t: Transfer) -> BusinessError | None:
    return None if t.status == T.ON_HOLD.value and t.status_before_hold else BusinessError(
        "transfer.not_on_hold", f"transfer {t.transfer_number} is not On Hold")


def _actions():
    from app.services.inventory.transfer_actions import TRANSFER_ACTIONS  # it imports this module
    return TRANSFER_ACTIONS


class TransferService(ReadOnlyService[Transfer, TransferRead]):
    repo_cls = TransferRepository
    read_schema = TransferRead
    read_permission = READ
    record_type = "sales.transfer"  # a page of its own (platform/record_types.py; the client declares it once)
    resource = Resource(path="/transfers", detail=TransferDetail, actions=lambda: _actions(), timeline=TIMELINES["transfer"],
                        files=(RecordFile("print.pdf", "pdf"),), attachments=RECORDS["transfer"], export_headers="labels",
                        export_fields=("id", "transfer_number", "from_warehouse", "from_warehouse_id", "to_warehouse", "to_warehouse_id",
                                       *(f for f in TransferRepository.list_fields if f not in ("id", "transfer_number", "from_warehouse_id", "to_warehouse_id"))))

    @requires(READ)
    async def pdf(self, transfer_id: int) -> tuple[str, bytes]:
        t = await self.repo.get(transfer_id)
        return f"TO-{t.transfer_number}.pdf", await print_docs.transfer_pdf(self.uow.session, t)

    async def enrich(self, items: list[TransferRead], entities) -> None:
        """The warehouses' codes."""
        ids = {i.from_warehouse_id for i in items} | {i.to_warehouse_id for i in items}
        codes = dict((await self.uow.session.execute(select(Warehouse.id, Warehouse.code).where(Warehouse.id.in_(ids)))).all()) if ids else {}
        for i in items:
            i.from_warehouse, i.to_warehouse = codes.get(i.from_warehouse_id), codes.get(i.to_warehouse_id)

    async def _detail(self, id: int) -> TransferDetail:
        s = self.uow.session
        t = await self.repo.get(id)
        base = await self._read_one(t)
        lines = (await s.execute(select(TransferLine).where(TransferLine.transfer_id == id).order_by(TransferLine.line_no))).scalars()
        receipts = list((await s.execute(select(Receipt).where(Receipt.transfer_id == id).order_by(Receipt.id))).scalars())
        rows = list((await s.execute(select(ReceiptRow).where(ReceiptRow.receipt_id.in_([r.id for r in receipts]))
                                     .order_by(ReceiptRow.receipt_id, ReceiptRow.position))).scalars()) if receipts else []
        names = dict((await s.execute(select(Document.id, Document.remote_name).where(
            Document.id.in_([r.document_id for r in receipts])))).all()) if receipts else {}
        doc = await s.get(Document, t.document_id) if t.document_id else None
        return TransferDetail(
            **base.model_dump(), lines=[TransferLineRead.model_validate(x) for x in lines],
            receipts=[ReceiptRead.model_validate(r).model_copy(update={
                "document_name": names.get(r.document_id),
                "rows": [ReceiptRowRead.model_validate(x) for x in rows if x.receipt_id == r.id]}) for r in receipts],
            ack_status=doc.ack_status if doc else None, file_status=doc.file_status if doc else None,
            control=doc.st02 if doc else None, status_before_hold=t.status_before_hold,
            documents=await documents_of(s, "transfer", id), timeline=await timeline_of(s, "transfer", id))

    @requires(CREATE)
    async def create(self, transfers, body) -> TransferDetail:
        t = await transfers.create(self.uow, from_id=body.from_warehouse_id, to_id=body.to_warehouse_id,
                                   lines=[x.model_dump() for x in body.lines], notes=body.notes)
        return await self._detail_after(t.id)

    @requires(CREATE)
    async def update(self, transfers, id: int, body, version: int | None) -> TransferDetail:
        await transfers.update(self.uow, id, version=version, from_id=body.from_warehouse_id, to_id=body.to_warehouse_id,
                               lines=[x.model_dump() for x in body.lines], notes=body.notes)
        return await self._detail_after(id)

    @requires(MANAGE)
    async def amend(self, transfers, id: int, body, version: int | None) -> TransferDetail:
        try:
            async with Savepoint.of(self.uow):  # its 943 refused: not a line of it stays, whoever catches it
                doc = await transfers.amend(self.uow, id, version=version, lines=[x.model_dump() for x in body.lines], notes=body.notes,
                                            reason=body.reason)
        except FileRefused as e:
            t = await self.uow.session.get(Transfer, id, populate_existing=True)
            await keep_attempt(transfers.uow_factory, self.uow, (Transfer, id), "amend_refused", body.reason, e, step="transfer",
                               label=f"transfer {t.transfer_number}", context={"asked": body.model_dump(mode="json")}, transfer_id=id)
            raise
        out = await self._detail_after(id)
        out.problem = came_to(doc)[1]
        return out

    @requires(MANAGE)
    async def resolve(self, transfers, id: int, body, version: int | None) -> TransferDetail:
        await transfers.resolve(self.uow, id, version=version, how=body.how, reason=body.reason)
        return await self._detail_after(id)

    async def _run_release(self, t: Transfer, reason: str) -> None:
        back = T(t.status_before_hold)
        self.uow.set_reason(f"hold released to {back.value}: {reason}")
        TRANSFER.transition(t, back, actor=self.uow.actor, events=self.uow.events, reason=reason)
        await oplog.write(self.uow.session, "INFO", "transfer", f"transfer {t.transfer_number} released to {back.value}: {reason}",
                          transfer_id=t.id)
