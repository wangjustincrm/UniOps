"""The Settlements list (Finance, user 2026-11-17): one list of deposits, its uses as system views.
Read-only; sales.read to look."""
from __future__ import annotations

from sqlalchemy import select

from app.models.gateways import GatewaySettlement
from app.models.settlement_list import GATEWAY_NAMES, ISSUES, SettlementRow
from app.platform.authorization import requires
from app.platform.query import QuerySpec
from app.platform.repository import Repository
from app.platform.resource import RecordFile, Resource
from app.platform.services import ReadOnlyService
from app.platform.views import Preset
from app.schemas.settlement_list import SettlementDetail, SettlementRowRead

READ = "sales.settle"  # Finance's list (user 2026-12-23): Sales Finance and System Admin; equal to the record type's read (models/gateways.py)
_NEWEST = [{"field": "settled_at", "desc": True}]


def _gateway_by_month(gateway: str) -> Preset:
    return Preset(f"{gateway.lower().replace('.', '_')}_monthly", f"{gateway} — by month", {
        "filters": [{"field": "gateway", "op": "eq", "value": gateway}],
        "group": [{"field": "settled_month", "desc": True}], "sort": _NEWEST})


class SettlementRowRepository(Repository[SettlementRow]):
    model = SettlementRow
    record_model = GatewaySettlement  # each row is a gateway settlement, by its id
    # The gateway ("PayPal"), the batch / transfer id and the state ("In PayPal balance") by any part; the
    # settlement number exactly (user 2026-11-19: "I can not search for it").
    search_fields = ("batch_id", "gateway", "state")
    search_numbers = ("id",)
    suggestable = ("batch_id",)
    list_fields = ("id", "gateway", "batch_id", "settled_at", "settled_date", "settled_week", "settled_month", "state",
                   "payment_method", "currency", "sales_amount", "sales_count", "refund_amount", "refund_count", "fee_amount",
                   "net_amount", "declined_count", "voided_count", "chargeback_amount", "chargeback_count", "returned_amount",
                   "returned_count", "other_count", "pending_count", "transaction_count", "matched_net", "difference",
                   "unmatched_count", "probable_count", "transactions_read_at", "transfer_amount", "carried_amount", "notes",
                   "issue")
    labels = {"id": "Settlement no.", "batch_id": "Batch / transfer ID", "settled_at": "Settled", "settled_date": "Date", "settled_week": "Week",
              "settled_month": "Month", "state": "State", "payment_method": "Payment method", "sales_amount": "Sales",
              "sales_count": "Sales (count)", "refund_amount": "Refunds", "refund_count": "Refunds (count)",
              "fee_amount": "Fees", "net_amount": "Net", "declined_count": "Declined", "voided_count": "Voided",
              "transaction_count": "Transactions", "matched_net": "Matched in Sales", "difference": "Difference",
              "unmatched_count": "Unmatched", "probable_count": "Probable matches",
              "transactions_read_at": "Transactions read", "issue": "Issue", "chargeback_amount": "Chargebacks",
              "chargeback_count": "Chargebacks (count)", "returned_amount": "Returned items",
              "returned_count": "Returned items (count)", "other_count": "Other transactions",
              "pending_count": "Still matching", "transfer_amount": "Transferred to the bank",
              "carried_amount": "Carried balance", "notes": "Other events"}
    enums = {"gateway": GATEWAY_NAMES, "issue": ISSUES}
    default_sort = ("-settled_at", "-id")
    groupable = ("gateway", "settled_week", "settled_month", "state", "issue", "currency")
    summable = ("sales_amount", "refund_amount", "fee_amount", "net_amount", "matched_net", "difference", "transfer_amount",
                "carried_amount")
    sum_currency = "currency"
    money_fields = ("sales_amount", "refund_amount", "fee_amount", "net_amount", "chargeback_amount", "returned_amount", "matched_net", "difference",
                    "transfer_amount", "carried_amount")
    presets = (
        Preset("all", "All"),
        Preset("monthly", "By month", {"group": [{"field": "settled_month", "desc": True}], "sort": _NEWEST}),
        # One gateway's deposits by month (user 2026-11-19): PayPal's monthly transfers are not lost among
        # Authorize.Net's daily batches.
        *(_gateway_by_month(g) for g in GATEWAY_NAMES),
        Preset("issues", "Needs a look", {
            "filters": [{"field": "issue", "op": "not_null", "value": None}],
            "group": [{"field": "issue", "desc": False}], "sort": _NEWEST}),
    )


REPORT_MAX = 2000  # deposits in one report (about five years of daily batches)


class SettlementRowService(ReadOnlyService[SettlementRow, SettlementRowRead]):
    repo_cls = SettlementRowRepository
    read_schema = SettlementRowRead
    read_permission = READ
    record_type = "sales.gateway_settlement"  # a page of its own (platform/record_types.py; the client declares it once)
    resource = Resource(path="/settlements", tags=("settlements",),
                        files=(RecordFile("report/settlements.pdf", "report_pdf", over="list"), RecordFile("statement.pdf", "statement_pdf")),
                        detail=SettlementDetail)

    async def _detail(self, id: int) -> SettlementDetail:
        base = await self._read_one(await self.repo.get(id))
        raw = (await self.uow.session.execute(select(GatewaySettlement.raw).where(GatewaySettlement.id == id))).scalar_one()
        lines = [{**b, "currency": base.currency} for b in (raw or {}).get("breakdown") or []]
        return SettlementDetail(**base.model_dump(), breakdown=lines)

    @requires(READ)
    async def statement_pdf(self, id: int) -> tuple[str, bytes]:
        """One deposit's settlement statement (sales.read)."""
        from app.services.invoicing import print_docs
        row = await self.get(id)
        return f"settlement-{row.id}.pdf", await print_docs.settlement_pdf(self.uow.session, row)

    @requires(READ)
    async def report_pdf(self, spec: QuerySpec) -> tuple[str, bytes]:
        """The list as it is filtered and sorted now, as one report (sales.read)."""
        from app.services.invoicing import print_docs
        rows, page_no = [], 1
        while len(rows) < REPORT_MAX:
            page = await self.list(spec.model_copy(update={"page": page_no, "page_size": 200}))
            rows += page.items
            if page_no * 200 >= page.total:
                break
            page_no += 1
        truncated = len(rows) > REPORT_MAX or (rows and len(rows) < page.total)
        rows = rows[:REPORT_MAX]
        dates = [r.settled_date for r in rows]
        period = f"{min(dates):%b %d, %Y} – {max(dates):%b %d, %Y}" if dates else "No deposits"
        name = f"settlements-{min(dates)}-{max(dates)}.pdf" if dates else "settlements.pdf"
        return name, await print_docs.settlements_report_pdf(rows, period=period, truncated=bool(truncated))
