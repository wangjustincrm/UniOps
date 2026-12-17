"""Amazon's settlement report, the flat file V2 (GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2; the same file Seller Central
gives under Payments → All statements → Download flat file V2). Pure: bytes in, the settlement and its transactions out.

The file is tab-separated with a header row. Its first data row is the settlement's summary (settlement-id, start and
end, deposit-date, total-amount, currency); every other row is one amount: transaction-type (Order, Refund, ServiceFee,
FBAFees, other-transaction …), amount-type (ItemPrice, Promotion, ItemFees …), amount-description (Principal,
Commission …), amount (signed), order-id, shipment-id / adjustment-id, posted-date-time, sku, quantity-purchased.
The lines add up to total-amount exactly; a file where they do not is refused (`SettlementFileError`).

Into the shape every gateway shares (models/gateways.py):
- one transaction per order and event — an Order's shipment (kind sale) or a Refund's adjustment (kind refund): amount
  = its ItemPrice + Promotion lines (positive; the kind says the direction), fee_amount = what Amazon kept on it (its
  other lines, Commission, FBA fees, withheld tax …) so that amount − fee is the money it brought, to the cent;
- one `other` transaction per line of no order (a service fee, storage, a reimbursement, the subscription): shown,
  never in the sales or refunds;
- the settlement: Sales and Refunds as the transactions count them, Fees everything else Amazon took or gave (fees,
  service fees, reimbursements …) as one signed figure, Net the deposit (total-amount), and the lines added up by type
  (`breakdown`) for the record's By type tab.
"""
from __future__ import annotations

import csv
import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

PRINCIPAL = ("ItemPrice", "Promotion")
KINDS = {"Order": "sale", "Refund": "refund"}


class SettlementFileError(ValueError):
    """Not an Amazon settlement flat file Sales can take, or its lines do not add up to its total."""


def amazon_time(v: Any) -> datetime | None:
    """"26.11.2026 15:39:41 UTC" (the V2 file), "2026-11-26 15:39:41 UTC" or ISO; always UTC."""
    s = str(v or "").strip().replace(" UTC", "").replace("T", " ").replace("Z", "")
    if not s:
        return None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S%z"):
        try:
            t = datetime.strptime(s, fmt)
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise SettlementFileError(f"not a time: {v!r}")


def _money(v: Any) -> Decimal:
    s = str(v or "").strip().replace(",", ".") or "0"
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation as e:
        raise SettlementFileError(f"not an amount: {v!r}") from e


@dataclass
class Tx:
    external_id: str
    kind: str                     # sale | refund | other
    amount: Decimal               # positive
    fee_amount: Decimal | None
    order_id: str | None
    submitted_at: datetime | None
    description: str
    lines: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SettlementFile:
    settlement_id: str
    start: datetime | None
    end: datetime | None
    deposit: datetime | None
    total: Decimal
    currency: str
    lines: list[dict[str, Any]]

    def transactions(self) -> list[Tx]:
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        out: list[Tx] = []
        for i, ln in enumerate(self.lines, start=1):
            kind = KINDS.get(ln.get("transaction-type") or "")
            oid = (ln.get("order-id") or "").strip()
            if kind and oid:
                event = (ln.get("shipment-id") if kind == "sale" else ln.get("adjustment-id")) or ln.get("posted-date") or ""
                groups[(oid, kind, event.strip())].append(ln)
            else:
                amount = _money(ln.get("amount"))
                out.append(Tx(_ext(f"{self.settlement_id}:L{i}"), "other", abs(amount), None, oid or None,
                              amazon_time(ln.get("posted-date-time") or ln.get("posted-date")), _words(ln), [ln]))
        for (oid, kind, event), lns in groups.items():
            principal = sum((_money(x.get("amount")) for x in lns if x.get("amount-type") in PRINCIPAL), Decimal("0.00"))
            rest = sum((_money(x.get("amount")) for x in lns if x.get("amount-type") not in PRINCIPAL), Decimal("0.00"))
            amount = principal if kind == "sale" else -principal
            out.append(Tx(_ext(f"{self.settlement_id}:{oid}:{'S' if kind == 'sale' else 'R'}:{event}"), kind, amount, -rest,
                          oid, min((t for t in (amazon_time(x.get("posted-date-time") or x.get("posted-date")) for x in lns)
                                    if t), default=None), f"{'Order' if kind == 'sale' else 'Refund'} {oid}", lns))
        return out

    def figures(self) -> dict[str, Any]:
        """The settlement's columns: sales, refunds, fees (every other line, signed: what Amazon kept is negative), net."""
        txs = self.transactions()
        sales = [t for t in txs if t.kind == "sale"]
        refunds = [t for t in txs if t.kind == "refund"]
        s_amt = sum((t.amount for t in sales), Decimal("0.00"))
        r_amt = sum((t.amount for t in refunds), Decimal("0.00"))
        return {"sales_amount": s_amt, "sales_count": len(sales), "refund_amount": r_amt, "refund_count": len(refunds),
                # Fees as the base shows them (Net after fees = Sales − Refunds − Fees = the deposit).
                "fee_amount": s_amt - r_amt - self.total, "net_amount": self.total}

    def breakdown(self) -> list[dict[str, Any]]:
        sums: dict[tuple[str, str, str], list] = {}
        for ln in self.lines:
            key = (ln.get("transaction-type") or "", ln.get("amount-type") or "", ln.get("amount-description") or "")
            acc = sums.setdefault(key, [Decimal("0.00"), 0])
            acc[0] += _money(ln.get("amount"))
            acc[1] += 1
        return [{"transaction_type": k[0], "amount_type": k[1], "amount_description": k[2], "amount": str(v[0]), "count": v[1]}
                for k, v in sorted(sums.items(), key=lambda kv: (kv[0][0] not in KINDS, kv[0]))]

    def notes(self) -> str | None:
        """The lines of no order (fees, storage, reimbursements …), in words — the record's "Other events"."""
        rows = [b for b in self.breakdown() if b["transaction_type"] not in KINDS]
        return "\n".join(f"{b['transaction_type']} · {b['amount_type']} · {b['amount_description']}: {b['amount']} "
                         f"({b['count']})" for b in rows) or None


def _ext(key: str) -> str:
    """A transaction's id (at most 64): the key itself, or — a refund's long adjustment id — its start and a hash of all."""
    return key if len(key) <= 64 else f"{key[:47]}:{hashlib.sha256(key.encode()).hexdigest()[:16]}"


def _words(ln: dict[str, Any]) -> str:
    return " · ".join(x for x in (ln.get("transaction-type"), ln.get("amount-type"), ln.get("amount-description")) if x)


def parse_settlement(data: bytes) -> SettlementFile:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    if not rows or "settlement-id" not in (rows[0].keys() if rows else ()):
        raise SettlementFileError("not an Amazon settlement flat file (V2): no settlement-id column")
    head = rows[0]
    sid = (head.get("settlement-id") or "").strip()
    if not sid or not (head.get("total-amount") or "").strip():
        raise SettlementFileError("the first row is not the settlement's summary (settlement-id, total-amount)")
    lines = [{k: (v or "").strip() for k, v in r.items() if k} for r in rows[1:]]
    if any((ln.get("settlement-id") or sid) != sid for ln in lines):
        raise SettlementFileError("the file holds lines of more than one settlement")
    total = _money(head.get("total-amount"))
    added = sum((_money(ln.get("amount")) for ln in lines), Decimal("0.00"))
    if added != total:
        raise SettlementFileError(f"settlement {sid}: its lines add up to {added}, not its total {total}")
    return SettlementFile(sid, amazon_time(head.get("settlement-start-date")), amazon_time(head.get("settlement-end-date")),
                          amazon_time(head.get("deposit-date")), total, (head.get("currency") or "CAD").strip() or "CAD",
                          lines)
