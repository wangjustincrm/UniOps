"""Amazon settlements (Amazon channel, user 2026-12-17; plan §6): one pass over one AMAZON_SETTLEMENT connection,
read-only, into the tables every gateway shares (`GatewayIntake`).

Amazon makes a settlement report by itself every 14 days, when it pays out (nothing is ever requested). A pass lists
the reports created since the cursor less OVERLAP (Amazon lists about 90 days: older ones come from Seller Central's
files, app/scripts/import_amazon_settlements.py), oldest first; a report already applied is not fetched again. Each
report's file is stored as it came (GATEWAY_REPORT, identical bytes once), parsed (domain/amazon_settlement.py —
refused unless its lines add up to its total) and applied in one unit: the settlement, its transactions (one per
order and event, one per line of no order) and the breakdown by type. Each order's transactions name the order
itself (its amazon-order-id): linked to the Sales order (`order_id`, match ORDER_ID) — no Shopify payment is matched.
A transaction whose order is not in Sales yet is linked on a later pass.

The cursor moves to the creation time of the last report applied in a row (a failure stops it there).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.domain.amazon_settlement import SettlementFile, SettlementFileError, parse_settlement
from app.domain.status import InboundFile
from app.integrations.amazon import AmazonAuthFailed, AmazonThrottled, readable
from app.models.config import Connection
from app.models.documents import Document
from app.models.gateways import GatewaySettlement, GatewayTransaction
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.platform.pipeline import isolated
from app.services.config.settings import SETTINGS, SHADOW_MODE
from app.services.intake.gateway_base import GatewayIntake, GatewayReport, apply_changes, when
from app.services.intake.intake import ConnectionSnapshot

STEP = "amazon_settlements"
GATEWAY = "AMAZON"
STATE = "Deposited"           # an Amazon settlement report exists once the money was sent to the bank
HISTORY_DAYS = 89             # what the Reports API lists
MAX_REPORTS = 10              # per pass


async def store_report(uow_factory, conn_id: int, data: bytes, name: str) -> int:
    """The report file as it came (identical bytes once)."""
    sha = hashlib.sha256(data).hexdigest()
    async with uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        found = (await s.execute(select(Document.id).where(Document.sha256 == sha, Document.content.is_not(None))
                                 )).scalar_one_or_none()
        if found is not None:
            return found
        doc = Document(direction="IN", origin="PARTNER", system="AMAZON", connection_id=conn_id, kind="GATEWAY_REPORT",
                       remote_name=name, size=len(data), sha256=sha, content=data,
                       processing_status=InboundFile.PROCESSED.value, shadow=await SETTINGS.get(s, SHADOW_MODE))
        s.add(doc)
        await s.flush()
        await uow.commit()
        return doc.id


async def apply_settlement(uow, conn_id: int, sf: SettlementFile, *, document_id: int | None, report: dict[str, Any] | None,
                           now: datetime) -> tuple[bool, int]:
    """One settlement and its transactions, upserted (only what differs is written). Returns (whether the settlement's
    own data changed, how many transactions there are)."""
    s = uow.session
    uow.set_reason("Amazon settlement report")
    row = (await s.execute(select(GatewaySettlement).where(
        GatewaySettlement.gateway == GATEWAY, GatewaySettlement.external_id == sf.settlement_id))).scalar_one_or_none()
    if row is None:
        row = GatewaySettlement(connection_id=conn_id, gateway=GATEWAY, external_id=sf.settlement_id,
                                settled_at=sf.deposit or sf.end or now, currency=sf.currency, raw={})
        s.add(row)
    raw = {"settlement_id": sf.settlement_id, "start": sf.start.isoformat() if sf.start else None,
           "end": sf.end.isoformat() if sf.end else None, "deposit": sf.deposit.isoformat() if sf.deposit else None,
           "total_amount": str(sf.total), "lines": len(sf.lines), "breakdown": sf.breakdown(), "notes": sf.notes(),
           "document_id": document_id, **({"report_id": report.get("reportId")} if report else {})}
    changed = apply_changes(row, {"settled_at": sf.deposit or sf.end or now, "state": STATE, "currency": sf.currency,
                                  **sf.figures(), "raw": raw})
    if row.transactions_read_at is None:
        row.transactions_read_at = now
        changed = True
    await s.flush()
    txs = sf.transactions()
    orders = await _orders(s, conn_id, {t.order_id for t in txs if t.order_id and t.kind != "other"})
    existing = {t.external_id: t for t in (await s.execute(select(GatewayTransaction).where(
        GatewayTransaction.gateway == GATEWAY, GatewayTransaction.external_id.in_([t.external_id for t in txs])))).scalars()}
    for t in txs:
        tx = existing.get(t.external_id)
        if tx is None:
            tx = GatewayTransaction(connection_id=conn_id, gateway=GATEWAY, external_id=t.external_id, raw={})
            s.add(tx)
        order_id = orders.get(t.order_id) if t.kind != "other" else None
        values: dict[str, Any] = {
            "settlement_id": row.id, "kind": t.kind, "status": STATE, "settled": True, "amount": t.amount,
            "fee_amount": t.fee_amount, "currency": sf.currency, "submitted_at": t.submitted_at,
            "invoice_number": t.order_id, "description": t.description,
            "raw": {"lines": [{k: v for k, v in ln.items() if v} for ln in t.lines]},
            "details_read_at": tx.details_read_at or now}
        if order_id is not None and tx.order_id is None:
            values |= {"order_id": order_id, "match_method": "ORDER_ID", "matched_at": now}
        apply_changes(tx, values)
    await s.flush()
    return changed, len(txs)


async def _orders(s, conn_id: int, ids: set[str]) -> dict[str, int]:
    """amazon-order-id → the Sales order, among the orders of the partner(s) this settlement connection belongs to:
    the partners of the AMAZON connections of the same seller account (the same secret)."""
    if not ids:
        return {}
    account = select(Connection.secret_name).where(Connection.id == conn_id).scalar_subquery()
    partners = select(Connection.partner_code).where(Connection.kind == "AMAZON", Connection.secret_name == account,
                                                     Connection.partner_code.is_not(None))
    rows = (await s.execute(select(Order.source_order_id, Order.id).where(
        Order.source_type == "AMAZON", Order.partner_code.in_(partners), Order.source_order_id.in_(list(ids))))).all()
    return {sid: oid for sid, oid in rows}


class AmazonSettlements(GatewayIntake):
    GATEWAY, SYSTEM, STEP, LABEL = GATEWAY, "AMAZON", STEP, "Amazon"
    SHOPIFY_GATEWAYS = ()  # Amazon is no Shopify gateway: its transactions name their order themselves
    AUTH_FAILED = AmazonAuthFailed
    HISTORY = staticmethod(lambda now: (now - timedelta(days=HISTORY_DAYS)).replace(microsecond=0))
    readable = staticmethod(readable)

    async def read(self, conn: ConnectionSnapshot, report: GatewayReport, run_id) -> datetime:
        cursor = conn.cursor_updated_at
        since = await self.start(conn, run_id)
        listed: list[dict[str, Any]] = []
        token: str | None = None
        try:
            while True:
                page = await self.gateway.reports(conn, created_since=since, next_token=token)
                listed += page.reports
                token = page.next_token
                if not token:
                    break
        except AmazonAuthFailed as e:
            await self._latch(conn, str(e), run_id)
            report.status = "latched"
            return cursor
        except AmazonThrottled:
            report.status = "more_to_read"
            return cursor
        except Exception as e:  # noqa: BLE001 — one gateway never stops the cycle
            report.status, report.failed = "fetch_failed", report.failed + 1
            await self._log("ERROR", f"{conn.name}: listing the settlement reports failed: {readable(e)}", conn, run_id,
                            error_type=type(e).__name__)
            return cursor
        report.windows += 1
        await self._store(conn, {"reports": listed}, f"settlement reports since {since.date()}")
        for r in sorted((r for r in listed if r.get("processingStatus") == "DONE"), key=lambda r: r.get("createdTime") or ""):
            created = when(r.get("createdTime"))
            if report.batches_read >= MAX_REPORTS:
                report.status = "more_to_read"
                break
            report.batches += 1
            ok = await self._one(conn, r, report, run_id)
            if ok is None:
                break  # latched or throttled: what was applied so far counts
            if not ok:
                report.failed += 1
                report.status = "fetch_failed"
                break
            if created is not None and created > cursor:
                cursor = created
        return cursor

    async def _one(self, conn: ConnectionSnapshot, r: dict[str, Any], report: GatewayReport, run_id) -> bool | None:
        rid = str(r.get("reportId") or "")
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            done = (await uow.session.execute(select(GatewaySettlement.id).where(
                GatewaySettlement.gateway == GATEWAY, GatewaySettlement.raw["report_id"].astext == rid,
                GatewaySettlement.transactions_read_at.is_not(None)))).scalar_one_or_none()
        if done is not None:
            return True
        try:
            data = await self.gateway.report_document(conn, str(r.get("reportDocumentId") or ""))
        except AmazonAuthFailed as e:
            await self._latch(conn, str(e), run_id)
            report.status = "latched"
            return None
        except AmazonThrottled:
            report.status = "more_to_read"
            return None
        except Exception as e:  # noqa: BLE001
            await self._log("ERROR", f"{conn.name}: reading settlement report {rid} failed: {readable(e)}", conn, run_id,
                            error_type=type(e).__name__)
            return False
        doc_id = await store_report(self.uow_factory, conn.id, data, f"Amazon settlement report {rid}")
        try:
            sf = parse_settlement(data)
        except SettlementFileError as e:
            await self._log("ERROR", f"{conn.name}: settlement report {rid} not applied: {e}", conn, run_id, report_id=rid)
            return False
        outcome = await isolated(f"{conn.name}:settlement {sf.settlement_id}",
                                 lambda uow: apply_settlement(uow, conn.id, sf, document_id=doc_id, report=r, now=self.clock()),
                                 uow_factory=self.uow_factory, log=self._failed(conn, f"settlement {sf.settlement_id}", run_id))
        if not outcome.ok:
            return False
        changed, n = outcome.result
        report.batches_read += 1
        report.settlements_changed += int(changed)
        report.transactions += n
        return True

    async def match(self, connection_id: int) -> int:
        """Link the connection's transactions whose order came into Sales since (by amazon-order-id); no Shopify
        payment is involved."""
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            s = uow.session
            txs = (await s.execute(select(GatewayTransaction).where(
                GatewayTransaction.connection_id == connection_id, GatewayTransaction.kind.in_(("sale", "refund")),
                GatewayTransaction.order_id.is_(None), GatewayTransaction.invoice_number.is_not(None)))).scalars().all()
            if not txs:
                return 0
            orders = await _orders(s, connection_id, {t.invoice_number for t in txs})
            found = [t for t in txs if t.invoice_number in orders]
            if not found:
                return 0
            uow.set_reason("link Amazon transactions to their orders")
            now = self.clock()
            for t in found:
                t.order_id, t.match_method, t.matched_at = orders[t.invoice_number], "ORDER_ID", now
            await s.flush()
            await uow.commit()
            return len(found)
