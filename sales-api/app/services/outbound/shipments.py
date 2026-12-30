"""945s → shipments (FR-OB-25 … 25d, FR-OB-28; P5) and the Shopify
write-back (FR-OB-11 / 11a).

A 945 is first *planned* — its order (FR-OB-28), each W12's order line
(FR-OB-25a), the totals per line, the FR-OB-25d checks — and then either
*applied* (shipment + rows, the order Shipped, tasks, the Shopify outbox row)
or, during the shadow run, only recorded as what Sales would have done
(`sales_shadow_matches`, app/services/shadow.py). Never both.

- Idempotent: a shipment is (document, set index); rows are (shipment, LX
  position, W12 position) — never the tracking number (FR-OB-25). Identical
  bytes under another name never get here (intake: Duplicate, FR-OB-71).
- The first 945 closes the fulfilment (Shipped); a short shipment raises a task, no
  second 940. A later, different 945 that brings what the first left of the 940 is added
  (user 2026-11-25; app/services/later_part.py): the quantities add up, the tasks close,
  nothing goes to Shopify. Any other later, different one is stored with
  `applied = false` and the order goes On Hold with a task that says why.
- The checks (FR-OB-25d) only notify: recorded on the shipment and logged as
  "945 validation" (P8 routes them). The exceptions the requirements name are
  tasks: an unmatched line (review, FR-OB-25a), no order (FR-OB-25c).
- Shopify (FR-OB-11 / 11a): a shipment of a Shopify order queues ONE outbox
  row: read the order's fulfillments first (a retry never duplicates); add the
  tracking to an open fulfillment created by Zoho (AC-OB-72), else fulfill the
  open fulfillment orders with the shipped quantities and the tracking; then a
  second row closes (archives) the order. Each is made once; a failure raises
  a task and is retried only by a person. Never during the shadow run, never
  for a shadow shipment (pre_check — the second barrier).
- At the 997 (user 2026-11-16, as Zoho did): when Radiant accepts a Shopify
  order's 940, the order is fulfilled in Shopify in full, without tracking and
  without telling the customer, then archived, so the customer cannot change
  it. Its 945 then only adds the tracking to that fulfillment (the customer
  gets the tracking email) — never a second fulfillment; a short 945 raises the
  short-shipment task saying the Shopify order was fulfilled in full. Write off
  at the 997: skipped, and "Fulfil in Shopify now" (fulfil_at_997) does it later.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import func, select

from app.domain.edi.edi945 import OrderKey, Shipment945, order_key, parse_945
from app.domain.later_part import JOB, PART
from app.domain.order_status import FULFILLED_BY_WORDS
from app.domain.orders import FROM_945
from app.domain.row_matching import Group, Row, line_identifiers, match_rows
from app.domain.shadow import TEST_RUN_REFUSAL
from app.domain.status import FULFILLMENT, INBOUND_FILE, SHIPPED_WITHOUT_OUR_940, Ack, InboundFile
from app.domain.status import Fulfillment as F
from app.domain.edi.x12 import X12Error
from app.integrations.shopify import ShopifyError, ShopifyForbidden, readable as shopify_readable
from app.models.config import Connection, Item, Partner
from app.models.documents import Document
from app.models.orders import Order, OrderLine
from app.models.records import OutboxRecord
from app.models.shipments import Shipment, ShipmentRow
from app.platform.actors import SYSTEM_ACTOR
from app.platform.audit import audit_act
from app.platform.clock import clock, utc_now
from app.platform.commands import VersionArg, check_version, lock, touch
from app.platform.errors import BusinessError, NotFound
from app.platform.outbox import ONCE, Outbox, OutboxKind
from app.platform.pipeline import isolated
from app.services.orders import later_part
from app.services.system import oplog
from app.services.system.doc_links import link
from app.services.intake.intake import ConnectionSnapshot
from app.services.orders.later_part import Judged, shipment_content, stored_content
from app.services.orders.order_from_945 import SYNTHETIC_PREFIX, attach, warehouse_number_is
from app.services.outbound.outbound import FULFILL_AT_997, latest_940
from app.services.system.problems import (
    CANCELLED_AFTER_940, EDI_945_LINE_UNMATCHED, EDI_945_NO_ORDER, EDI_945_VALIDATION, ORDER_FILE_UNREADABLE, SECOND_945,
    SETTLED_BY_SHIPMENT,
    SHOPIFY_WRITE_FAILED, SHORT_SHIPMENT, problem, send_refused,
)
from app.services.outbound.queued import refuse_queued
from app.services.config.settings import SETTINGS, SHADOW_MODE

logger = logging.getLogger(__name__)

SKIPPED_NO_WRITE = "Not needed"  # the store connection's Write tick is off: the write is not made, and that is not a failure
STEP = "945"
FULFILL, CLOSE = "shopify_fulfill", "shopify_close"
CLOSE_AT_997 = "shopify_close_997"  # after FULFILL_AT_997 (outbound.py): archive the order
OPEN_FULFILLMENT = ("success", "open", "pending")  # a fulfillment that stands (not cancelled / failed)
OUTBOX = Outbox(OutboxRecord)
SHIPPABLE = (F.SENT_940, F.ACCEPTED_940, F.TIMEOUT_940)
STOPPED = (F.ON_HOLD, F.CANCELLED)  # nothing is written to Shopify for these
TRACKING_COMPANY = "Purolator"  # FR-OB-11: Shopify orders ship with Purolator


@dataclass
class RowPlan:
    lx_index: int
    w12_index: int
    order_line_id: int | None


@dataclass
class Plan:
    """What applying one 945 set does — computed, not yet written."""
    key: OrderKey
    order_id: int | None = None
    order_number: int | None = None
    match_note: str | None = None          # why no order (none / several / two letters)
    second_of: list[str] = field(default_factory=list)   # the earlier 945s' file names: stored, not applied
    part_of: list[str] = field(default_factory=list)     # the earlier 945s' file names: it brings what they left
    later: Judged | None = None                          # the rule's answer for either
    repeat_of: str | None = None           # an earlier 945 of the order with the same content (a resend)
    rows: list[RowPlan] = field(default_factory=list)
    lines: dict[str, dict[str, Any]] = field(default_factory=dict)  # line id → {item, ordered, shipped}
    short: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    status_to: str | None = None           # the fulfillment status it moves to
    accept_940: bool = False               # Accepted by 945 (no 997 yet)

    def summary(self) -> dict[str, Any]:
        return {"order_id": self.order_id, "order_number": self.order_number, "match": self.match_note,
                "second_945_of": self.second_of, "repeat_of": self.repeat_of, "status_to": self.status_to, "accepted_by_945": self.accept_940,
                "short": self.short, "unmatched": self.unmatched, "checks": self.checks, "lines": self.lines}


@dataclass
class ShipmentReport:
    files: int = 0
    shipments: int = 0
    no_order: int = 0
    second: int = 0
    parts: int = 0  # a later 945 that brought what the first left
    repeats: int = 0  # the same shipment sent again: stored, nothing changed
    shadow: int = 0
    failed: int = 0
    detail: list[str] = field(default_factory=list)


def _check(kind: str, message: str, **values: Any) -> dict[str, Any]:
    return {"check": kind, "message": message, **{k: (str(v) if isinstance(v, (date, datetime)) else v) for k, v in values.items()}}


def _row_fits_no_line(g: Group) -> dict[str, Any]:
    return _check("row fits no line", f"{g.lines[0].item_code}: a 945 row is larger than any line has room for; "
                  "it is linked to the largest line, the quantities are right by item",
                  found=[r.qty for r in g.rows], expected=g.room)


def queue_stopped(s, order: Order, applied: list[Shipment]) -> None:
    """What a hold stopped, when the order goes back to Shipped: the Shopify write of its 945 goes now, once. Never for a later
    945: nothing is written there for one."""
    if order.source_type != "SHOPIFY":
        return
    later = {x.id for x in later_part.later_ones(applied)}
    for sh in applied:
        if sh.id not in later and sh.shopify_status in ("Not needed", "Suppressed"):
            sh.shopify_status = "Pending"
            OUTBOX.add(s, CLOSE if sh.shopify_fulfillment_id else FULFILL, {"shipment_id": sh.id}, entity=sh)


class Shipments:
    def __init__(self, *, uow_factory, tasks, shopify, outbound, shadow=None,
                 clock: Callable[[], datetime] = utc_now) -> None:
        self.uow_factory = uow_factory
        self.tasks = tasks
        self.shopify = shopify
        self.outbound = outbound
        self.shadow = shadow  # app.services.outbound.shadow.ShadowRun — the shadow-run matcher
        self.clock = clock

    # ── the pass ─────────────────────────────────────────────────────────────
    async def process_945s(self, *, run_id: int | None = None, connection_id: int | None = None) -> ShipmentReport:
        report = ShipmentReport()
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            ids = list((await uow.session.execute(select(Document.id).where(
                Document.kind == "945_EDI", Document.direction == "IN",
                Document.processing_status == InboundFile.PENDING.value,
                *([Document.connection_id == connection_id] if connection_id is not None else []))
                .order_by(Document.id))).scalars())
        for did in ids:
            report.files += 1
            outcome = await isolated(f"945 document {did}", lambda uow, did=did: self._one(uow, did, report, run_id),
                                     uow_factory=self.uow_factory, log=self._failed(did, run_id))
            if not outcome.ok:
                report.failed += 1
                report.detail.append(f"document {did}: {outcome.message}")
        return report

    def _failed(self, did: int, run_id):
        async def log(o) -> None:
            await oplog.write_alone(self.uow_factory, "ERROR", STEP, f"945 document {did}: {o.error_type}: {o.message}",
                                    run_id=run_id, document_id=did)
        return log

    async def _one(self, uow, did: int, report: ShipmentReport, run_id) -> str:
        s = uow.session
        doc = await s.get(Document, did, with_for_update=True)
        INBOUND_FILE.transition(doc, InboundFile.PROCESSING, actor=uow.actor, events=uow.events, reason="reading the 945")
        content = (await s.execute(select(Document.content).where(Document.id == did))).scalar_one()
        try:
            sets = parse_945(content)
        except X12Error as e:
            doc.error = str(e)
            INBOUND_FILE.transition(doc, InboundFile.FAILED, actor=uow.actor, events=uow.events, reason=str(e))
            await self.tasks.raise_problem(s, ORDER_FILE_UNREADABLE, doc.id, problem(  # raised in the shadow run too
                ORDER_FILE_UNREADABLE, f"945 could not be read: {doc.remote_name}"[:255],
                f"945 file {doc.remote_name} (document {doc.id}) was stored but cannot be read: {e}."))
            return "failed"
        if doc.shadow or await SETTINGS.get(s, SHADOW_MODE):
            # §5.4: it answers a Zoho 940. Kept and compared, never applied.
            doc.shadow = True
            plans = [await self.plan(s, doc, sh) for sh in sets]
            for i, (sh, p) in enumerate(zip(sets, plans), start=1):
                shipment = await self._store(s, doc, i, sh, p, applied=False, shadow=True)
                order = await s.get(Order, p.order_id) if p.order_id else None
                if order is not None and order.source_type == FROM_945:  # a later part of its warehouse order
                    order = await lock(s, Order, order.id)  # before its lines, as apply() takes it
                    await attach(s, order, shipment)
            if self.shadow is not None:
                await self.shadow.match_945(uow, doc, sets, plans)
            doc.error = "shadow run: stored and compared, not applied"
            INBOUND_FILE.transition(doc, InboundFile.SKIPPED, actor=uow.actor, events=uow.events, reason="shadow run")
            await oplog.write(s, "INFO", STEP, f"shadow run: 945 {doc.remote_name} compared, not applied",
                              run_id=run_id, document_id=doc.id)
            report.shadow += 1
            return "shadow"
        for i, sh in enumerate(sets, start=1):
            await self.apply(uow, doc, i, sh, report, run_id=run_id)
        INBOUND_FILE.transition(doc, InboundFile.PROCESSED, actor=uow.actor, events=uow.events, reason="945 applied")
        return "applied"

    # ── planning (no writes) ─────────────────────────────────────────────────
    async def find_orders(self, s, key: OrderKey) -> list[Order]:
        """FR-OB-28: Shopify order id, then internal number, then source number;
        the first that finds any decides (one = the order, several = review)."""
        if key.base is None:
            return []
        tiers = []
        if key.numeric:
            tiers.append(select(Order).where(Order.source_type == "SHOPIFY", Order.source_order_id == key.base))
            tiers.append(select(Order).where(Order.order_number == int(key.base)))
            tiers.append(select(Order).where(
                func.nullif(func.ltrim(func.ltrim(Order.source_order_number, "#"), "0"), "") == key.base))
        else:
            tiers.append(select(Order).where(Order.source_order_number == key.base))
        # An order made from an earlier part of this warehouse order (FR-OB-25c).
        tiers.append(select(Order).where(Order.source_type == FROM_945, warehouse_number_is(key)))
        for q in tiers:
            found = list((await s.execute(q.order_by(Order.id))).scalars())
            if found:
                return found
        return []

    async def plan(self, s, doc: Document, sh: Shipment945) -> Plan:
        key = order_key(sh.order_key_raw or "")
        p = Plan(key=key)
        orders = await self.find_orders(s, key)
        if not orders and doc.shadow and sh.po:
            # The shadow run: W06-02 is Zoho's own order number (e.g. "001008597"), which Sales
            # does not know. The PO (W06-06 / N9*PO) is then tried as the order's source number
            # (real files, 2026-11-03). A key with neither (a Zoho manual order, "C0031") stays
            # unmatched until Zoho's reference 940 maps it (its W05-02 / W05-03).
            by_po = list((await s.execute(select(Order).where(
                func.nullif(func.ltrim(Order.source_order_number, "0"), "") == sh.po.strip().lstrip("0")).order_by(Order.id))).scalars())
            if len(by_po) == 1:
                orders = by_po
                p.match_note = f"matched by its PO {sh.po} (shadow run: {sh.order_key_raw} is Zoho's number)"
        if len(orders) != 1:
            p.match_note = ("two trailing letters or no number" if key.base is None
                            else f"{len(orders)} orders match {key.base}" if orders else f"no order matches {key.base}")
            p.rows = [RowPlan(r.lx_index, r.w12_index, None) for r in sh.rows]
            return p
        order = orders[0]
        p.order_id, p.order_number = order.id, order.order_number
        stored = (await s.execute(select(Document.remote_name, Shipment.id, Shipment.ship_date, Shipment.applied)
                                   .join(Shipment, Shipment.document_id == Document.id).where(
            Shipment.order_id == order.id, Shipment.document_id != doc.id,
            Shipment.applied.is_(True) if doc.shadow else Shipment.shadow.is_(False)).order_by(Shipment.id))).all()
        mine = shipment_content(sh.ship_date, [(r.item_code, r.qty_shipped, r.lot, r.expiry, r.tracking) for r in sh.rows])
        for name, sid, ship_date, _ in stored:
            if await stored_content(s, sid, ship_date) == mine:
                # The warehouse sent the same shipment again (2026-11-10: 55 of Zoho's archive, all
                # identical): kept with the order, nothing changes, nobody is asked. Also one that was kept
                # and not applied (user 2026-11-25): a person decides, or decided, about the first.
                p.repeat_of = name or "?"
                p.rows = [RowPlan(r.lx_index, r.w12_index, None) for r in sh.rows]
                return p
        if earlier := [n or "?" for n, _, _, applied in stored if applied]:
            p.second_of = earlier
            p.status_to = F.ON_HOLD.value if FULFILLMENT.can(F(order.fulfillment_status), F.ON_HOLD) else None
            p.checks.append(_check("order state", "a later, different 945 of an order already shipped: not added",
                                   found=sh.order_key_raw, expected="a Shopify order's part that its 940 still carried (D24)"))
            p.rows = [RowPlan(r.lx_index, r.w12_index, None) for r in sh.rows]
            return p
        lines = list((await s.execute(select(OrderLine).where(OrderLine.order_id == order.id,
                                                              OrderLine.removed.is_(False)).order_by(OrderLine.line_no))).scalars())
        items = {i.item_code: i for i in (await s.execute(select(Item).where(
            Item.item_code.in_([ln.item_code for ln in lines if ln.item_code])))).scalars()}
        sent = await latest_940(s, order.id)
        locked = ((sent.body_json or {}).get("locked") or {}) if sent is not None else {}
        ordered = {ln.id: int((locked.get("lines") or {}).get(str(ln.line_no), {}).get("qty_ea") or ln.qty_ea or 0) for ln in lines}

        def ids_of(ln: OrderLine) -> set[str]:
            item = items.get(ln.item_code)
            return line_identifiers(ln.item_code, ln.source, item.upc if item else None, item.gtin if item else None)

        # app/domain/row_matching.py says which line each row belongs to and what each line got. A
        # shadow-run 945 may be one part of a split shipment (Radiant / Zoho: "9451a", "9451b"): what
        # the earlier parts shipped counts first, so the parts add up.
        shipped: dict[int, int] = await self._shadow_shipped(s, order.id, doc.id) if doc.shadow else {}
        groups, unmatched = match_rows([Row((r.lx_index, r.w12_index), r.item_code, r.upc, r.qty_shipped) for r in sh.rows], lines,
                                       ids_of, lambda ln: max(ordered.get(ln.id, 0) - shipped.get(ln.id, 0), 0))
        lx = {(r.lx_index, r.w12_index): r.lx_number or r.lx_index for r in sh.rows}
        for r in unmatched:
            p.rows.append(RowPlan(*r.at, None))
            p.unmatched.append(f"LX {lx[r.at]} W12 {r.item_code or r.upc}: {r.qty} EA")
            p.checks.append(_check("extra or substituted item", f"{r.item_code or r.upc} was not on the 940",
                                   found=r.item_code or r.upc, expected=None))
        for g in groups:
            p.rows += [RowPlan(*r.at, g.links[r.at]) for r in g.rows]
            for lid, n in g.shipped.items():
                shipped[lid] = shipped.get(lid, 0) + n
            if not g.fits and g.total <= sum(g.room):  # beyond that it is an over-shipment (AC-OB-56)
                p.checks.append(_row_fits_no_line(g))
        for ln in lines:
            if not ln.item_code or not (items.get(ln.item_code) and items[ln.item_code].warehouse_held):
                continue
            want, got = ordered.get(ln.id, 0), shipped.get(ln.id, 0)
            p.lines[str(ln.id)] = {"line_no": ln.line_no, "item_code": ln.item_code, "ordered_ea": want, "shipped_ea": got}
            if got < want:
                p.short.append(f"{ln.item_code}: {want - got} EA not shipped ({got} of {want})")
            elif got > want:
                p.checks.append(_check("over-shipment", f"{ln.item_code}: shipped {got} EA against {want} on the 940",
                                       line=ln.line_no, found=got, expected=want))
        await self._checks(s, order, sh, sent, locked, p, shadow=doc.shadow)
        status = F(order.fulfillment_status)
        if status in SHIPPABLE or status in SHIPPED_WITHOUT_OUR_940:
            p.status_to = F.SHIPPED.value
        if sent is not None and sent.ack_status in (Ack.WAITING.value, Ack.TIMEOUT.value):
            p.accept_940 = True
        return p

    async def _checks(self, s, order: Order, sh: Shipment945, sent: Document | None, locked: dict, p: Plan, *,
                      shadow: bool = False) -> None:
        """FR-OB-25d (3) – (6); (1) and (2) are found with the lines."""
        partner = (await s.execute(select(Partner).where(Partner.code == order.partner_code))).scalar_one_or_none()
        ship = sh.ship_date
        for item, lot, exp in ((r.item_code, r.lot, r.expiry) for r in sh.rows):
            if ship is None or exp is None:
                continue
            if exp <= ship:
                p.checks.append(_check("expiry", f"lot {lot} of {item} expired on {exp} (ship date {ship})",
                                       found=exp, expected=f"after {ship}"))
            elif partner is not None and partner.min_shelf_life_days and (exp - ship).days < partner.min_shelf_life_days:
                p.checks.append(_check("expiry", f"lot {lot} of {item}: {(exp - ship).days} days left at shipping, "
                                       f"the partner wants {partner.min_shelf_life_days}",
                                       found=(exp - ship).days, expected=partner.min_shelf_life_days))
        status = F(order.fulfillment_status)
        if status == F.CANCELLED:
            p.checks.append(_check("order state", "the order is cancelled", found=status.value, expected="not cancelled"))
        if order.fulfilled_by:  # Amazon (FBA) ships it from its own stock: a warehouse 945 for it is a mistake to look at
            p.checks.append(_check("order state", f"the order is shipped by {FULFILLED_BY_WORDS.get(order.fulfilled_by, order.fulfilled_by)}, not by our warehouse",
                                   found=order.fulfilled_by, expected="our warehouse"))
        if sent is None:
            if not shadow:  # the shadow run: Zoho sent the 940 — compared on Shadow compare instead
                p.checks.append(_check("order state", "no 940 was sent by Sales for this order", found=None,
                                       expected="a sent 940"))
        elif sent.ack_status not in (Ack.ACCEPTED.value, Ack.ACCEPTED_BY_945.value):
            p.checks.append(_check("order state", "no 997 has accepted the 940 yet", found=sent.ack_status,
                                   expected="Accepted"))
        st = sh.parties.get("ST")
        want = locked.get("ship_to") or {}
        if st is not None and want:
            def norm(v: Any) -> str:
                return "".join(ch for ch in str(v or "").upper() if ch.isalnum())
            found_zip, want_zip = norm(st.zip), norm(want.get("zip"))
            if found_zip and want_zip and found_zip != want_zip:
                p.checks.append(_check("mismatch with the 940", "the ship-to differs from the 940",
                                       found=f"{st.name} {st.zip}", expected=f"{want.get('name')} {want.get('zip')}"))
        today = clock().to_business(self.clock()).date()
        if ship is not None and ship > today:
            p.checks.append(_check("ship date", f"the ship date {ship} is in the future", found=ship, expected=f"≤ {today}"))
        if ship is not None and sent is not None and sent.sent_at is not None and ship < clock().to_business(sent.sent_at).date():
            p.checks.append(_check("ship date", f"the ship date {ship} is before the 940 was sent",
                                   found=ship, expected=f"≥ {clock().to_business(sent.sent_at).date()}"))

    # ── applying ─────────────────────────────────────────────────────────────
    async def apply(self, uow, doc: Document, set_index: int, sh: Shipment945, report: ShipmentReport,
                    *, run_id: int | None = None) -> Shipment | None:
        s = uow.session
        if (await s.execute(select(Shipment.id).where(Shipment.document_id == doc.id,
                                                      Shipment.set_index == set_index))).scalar_one_or_none() is not None:
            return None  # applied before: nothing changes (AC-OB-36)
        p = await self.plan(s, doc, sh)
        await s.flush()  # what an earlier set of the same file changed of it
        order = await lock(s, Order, p.order_id) if p.order_id else None
        if order is not None and order.source_type == FROM_945:
            # Made from a shadow-run 945: Zoho's, also after the switch-off. A later part only joins it.
            shipment = await self._store(s, doc, set_index, sh, p, applied=False, shadow=True)
            await attach(s, order, shipment)
            await oplog.write(s, "INFO", STEP, f"945 {doc.remote_name}: joined order {order.label}, made from a 945; not applied",
                              run_id=run_id, document_id=doc.id, order_id=order.id)
            return shipment
        if p.repeat_of:
            shipment = await self._store(s, doc, set_index, sh, p, applied=False, shadow=False)
            report.repeats += 1
            await oplog.write(s, "INFO", STEP, f"945 {doc.remote_name}: the same shipment as {p.repeat_of} for order "
                              f"{order.label}; stored with the order, nothing changed", run_id=run_id, document_id=doc.id,
                              order_id=order.id)
            return shipment
        if p.second_of:
            await self._later(s, doc, order, sh, p)
        shipment = await self._store(s, doc, set_index, sh, p, applied=order is not None and not p.second_of, shadow=False)
        report.shipments += 1
        for c in p.checks:
            await oplog.write(s, "WARNING", "945 validation", f"945 {doc.remote_name}: {c['check']}: {c['message']}",
                              run_id=run_id, document_id=doc.id, order_id=p.order_id, context=c)
        if p.checks:  # FR-OB-25d: only notifies — one notification per shipment, every check in it
            await self.tasks.raise_problem(s, EDI_945_VALIDATION, shipment.id, problem(
                EDI_945_VALIDATION, f"945 checks: {len(p.checks)} on shipment {shipment.id} ({doc.remote_name})"[:255],
                f"945 file {doc.remote_name}, shipment {shipment.id}"
                + (f", order {order.label}" if order else "")
                + ". Applied as received; these checks only notify (FR-OB-25d):\n"
                + "\n".join(f"- {c['check']}: {c['message']}" for c in p.checks)))
        if order is None:
            report.no_order += 1
            await self.tasks.raise_problem(s, EDI_945_NO_ORDER, shipment.id, problem(
                EDI_945_NO_ORDER, f"945 matches no order: {sh.order_key_raw}"[:255],
                f"945 file {doc.remote_name}: order key {sh.order_key_raw!r} — {p.match_note}. The shipment is stored "
                f"with its {len(sh.rows)} row(s) (shipment {shipment.id}). Create the order it belongs to (a reship or a "
                "customer-service send), or tell the warehouse."))
            return shipment
        order.warehouse_order_number_received = (sh.order_key_raw or "")[:40]
        if p.second_of:
            report.second += 1
            if p.status_to:
                FULFILLMENT.transition(order, F.ON_HOLD, actor=uow.actor, events=uow.events,
                                       reason="a second, different 945 (FR-OB-25)")
            await self.tasks.raise_problem(s, SECOND_945, order.id, problem(
                SECOND_945, f"Second 945 for order {order.label}",
                f"Order {order.label} already shipped by "
                f"{', '.join(p.second_of)}; {doc.remote_name} differs and was stored without changing any quantity"
                + (f": {p.later.answer.refused}. " if p.later and p.later.answer.refused else ". ")
                + "The order is On Hold: compare both 945s and decide.", urgent=True))
            return shipment
        if p.part_of:
            report.parts += 1
            uow.set_reason(f"945 {doc.remote_name}: the part {', '.join(p.part_of)} left")
            await later_part.book(uow, self.tasks, order, p.later, shipment, await later_part.stored_rows(s, shipment.id),
                                  f"945 {doc.remote_name}")
            await s.flush()
            return shipment
        for lid, info in p.lines.items():
            line = await s.get(OrderLine, int(lid))
            line.shipped_ea = info["shipped_ea"]
        if p.accept_940:
            sent = await latest_940(s, order.id, for_update=True)
            await self.outbound.accept_by_945(uow, sent, f"945 {doc.remote_name} arrived before any 997")
        if p.status_to == F.SHIPPED.value:
            FULFILLMENT.transition(order, F.SHIPPED, actor=uow.actor, events=uow.events,
                                   reason=f"945 {doc.remote_name}" + (" (short)" if p.short else ""))
            for event in SETTLED_BY_SHIPMENT:  # the goods left: no question about sending them stays open
                await self.tasks.resolve_problem(s, event, order.id)
        if p.short:
            await self.tasks.raise_problem(s, SHORT_SHIPMENT, order.id, problem(
                SHORT_SHIPMENT, f"Short shipment: order {order.label}",
                f"Order {order.label}: " + "; ".join(p.short)
                + f". 945 {doc.remote_name} closed the fulfilment; no second 940 is sent. Decide whether to send the rest."
                + (" In Shopify the order was fulfilled in full when Radiant accepted the 940: refund or adjust the short "
                   "lines there." if order.source_type == "SHOPIFY" and order.shopify_fulfillment_id else "")))
        if p.unmatched:
            await self.tasks.raise_problem(s, EDI_945_LINE_UNMATCHED, shipment.id, problem(
                EDI_945_LINE_UNMATCHED, f"945 line matches no order line: order {order.label}",
                f"945 {doc.remote_name} for order {order.label}: " + "; ".join(p.unmatched)
                + ". It was stored but cannot be invoiced until someone decides."))
        if F(order.fulfillment_status) in STOPPED:
            # FR-OB-18: the goods left an order cancelled at source. Recorded, and nothing goes to
            # Shopify unless a person chooses Shipped in Release hold.
            what = ", ".join(f"{i['item_code']} {i['shipped_ea']}" for i in p.lines.values()) or "nothing on the order's lines"
            await self.tasks.raise_problem(s, CANCELLED_AFTER_940, order.id, problem(
                CANCELLED_AFTER_940, f"Cancelled after the 940, but shipped: order {order.label}",
                f"Order {order.label} was cancelled, and 945 {doc.remote_name} says it shipped: {what} (EA). "
                "Nothing was written to Shopify. Decide with Release hold: Shipped sends the fulfillment to Shopify.", urgent=True))
        elif order.source_type == "SHOPIFY":
            shipment.shopify_status = "Pending"
            OUTBOX.add(s, FULFILL, {"shipment_id": shipment.id}, entity=shipment)
        await s.flush()
        return shipment

    async def _later(self, s, doc: Document, order: Order, sh: Shipment945, p: Plan) -> None:
        """A later, different 945 (its order locked): the plan it gets from the rule — a part that counts, or stored with why."""
        rows = [Row((r.lx_index, r.w12_index), r.item_code, r.upc, r.qty_shipped) for r in sh.rows]
        p.later = await later_part.judge(s, order, rows, by=JOB, for_update=True)
        if p.later.answer.kind != PART:
            if why := p.later.answer.refused:
                p.checks[-1]["message"] += f" — {why}"
            return
        p.part_of, p.second_of, p.status_to, p.checks = p.second_of, [], None, []
        p.rows = [RowPlan(*at, lid) for at, lid in p.later.links.items()]
        p.short = p.later.short
        p.lines = {str(ln.id): {"line_no": ln.line_no, "item_code": ln.item_code, "ordered_ea": p.later.carried[ln.id],
                                "shipped_ea": p.later.now(ln)} for ln in p.later.lines}
        p.checks += [_row_fits_no_line(g) for g in p.later.groups if not g.fits]
        sent = await latest_940(s, order.id)
        await self._checks(s, order, sh, sent, (sent.body_json or {}).get("locked") or {}, p)

    async def _store(self, s, doc: Document, set_index: int, sh: Shipment945, p: Plan, *, applied: bool,
                     shadow: bool) -> Shipment:
        """The shipment and every row as received. A shadow shipment is never
        applied (no quantity, no status, no Shopify write — ever)."""
        shipment = Shipment(
            document_id=doc.id, set_index=set_index, set_control=sh.control[:9] or None, order_id=p.order_id,
            order_key_received=(sh.order_key_raw or "")[:40] or None, ship_date=sh.ship_date,
            ship_date_source=sh.ship_date_source, carrier=sh.carrier, mode=sh.mode, tracking=sh.tracking or None,
            bol=sh.bol, carrier_ref=sh.carrier_ref, our_reference=(sh.reference or "")[:80] or None,
            ship_to=asdict(sh.parties["ST"]) if "ST" in sh.parties else None, applied=applied, shadow=shadow,
            checks=p.checks or None, shopify_status="Not needed", version=1)
        s.add(shipment)
        await s.flush()
        by_pos = {(r.lx_index, r.w12_index): r for r in p.rows}
        for r in sh.rows:
            rp = by_pos.get((r.lx_index, r.w12_index))
            s.add(ShipmentRow(
                shipment_id=shipment.id, lx_index=r.lx_index, w12_index=r.w12_index, lx_number=r.lx_number, sscc=r.sscc,
                item_code=r.item_code, upc=r.upc, lot=r.lot, expiry=r.expiry, qty_ordered_ea=r.qty_ordered,
                qty_shipped_ea=r.qty_shipped, weight=r.weight, tracking=r.tracking,
                # A shadow-run 945's rows are linked to the lines too (user 2026-11-03): its quantities show,
                # marked as the shadow run's, without applying anything (applied stays false).
                order_line_id=rp.order_line_id if rp else None,
                needs_review=bool(applied and rp is not None and rp.order_line_id is None)))
        if p.order_id is not None:
            await link(s, doc.id, "order", p.order_id)
        await s.flush()
        return shipment

    async def _shadow_shipped(self, s, order_id: int, doc_id: int) -> dict[int, int]:
        """EA per order line that the order's other shadow-run 945s (earlier parts) shipped."""
        rows = (await s.execute(select(ShipmentRow.order_line_id, func.sum(ShipmentRow.qty_shipped_ea))
                                .join(Shipment, Shipment.id == ShipmentRow.shipment_id)
                                .where(Shipment.order_id == order_id, Shipment.shadow.is_(True), Shipment.document_id != doc_id,
                                       ShipmentRow.order_line_id.is_not(None))
                                .group_by(ShipmentRow.order_line_id))).all()
        return {lid: int(n) for lid, n in rows}

    async def link_shadow_rows(self, uow, *, dry_run: bool) -> dict[str, int]:
        """Once, for the shadow-run 945s stored before their rows were linked: each
        shipment with an order and unlinked rows is planned again from its stored
        945 (the same matching, earlier parts first) and its rows get their order
        line. Nothing else is written: no status, no quantity, no task, no Shopify
        write, no check. Idempotent: a shipment whose rows are linked is skipped.
        A synthetic test 945 (its file named SYNTHETIC-…) is left alone. With
        `dry_run` the links are made and rolled back, and the counts reported."""
        s = uow.session
        counts = {"shipments": 0, "skipped_linked": 0, "skipped_synthetic": 0, "no_order": 0, "rows_linked": 0, "rows_unmatched": 0}
        ships = list((await s.execute(select(Shipment).where(Shipment.shadow.is_(True))
                                      .order_by(Shipment.document_id, Shipment.set_index))).scalars())
        for shp in ships:
            doc = await s.get(Document, shp.document_id)
            if (doc.remote_name or "").startswith(SYNTHETIC_PREFIX):  # a made-up test 945: no figures on a real order
                counts["skipped_synthetic"] += 1
                continue
            if shp.order_id is None:
                counts["no_order"] += 1
                continue
            await lock(s, Shipment, shp.id)  # before its rows
            rows = list((await s.execute(select(ShipmentRow).where(ShipmentRow.shipment_id == shp.id))).scalars())
            if all(r.order_line_id is not None for r in rows):
                counts["skipped_linked"] += 1
                continue
            content = (await s.execute(select(Document.content).where(Document.id == doc.id))).scalar_one()
            sh = parse_945(content)[shp.set_index - 1]
            p = await self.plan(s, doc, sh)
            by_pos = {(r.lx_index, r.w12_index): r.order_line_id for r in p.rows}
            counts["shipments"] += 1
            for r in rows:
                lid = by_pos.get((r.lx_index, r.w12_index))
                if lid is None:
                    counts["rows_unmatched"] += 1
                elif r.order_line_id is None:
                    r.order_line_id = lid
                    counts["rows_linked"] += 1
            await s.flush()  # the next part of the same order counts these
        if dry_run:
            await s.rollback()
        else:
            await oplog.write(s, "INFO", STEP, "shadow-run 945 rows linked to their order lines: " + ", ".join(
                f"{k} {v}" for k, v in counts.items()), context=counts)
        return counts

    async def relink_shadow_rows(self, uow, *, dry_run: bool) -> dict[str, Any]:
        """Once, for the shadow-run 945s linked before the mapping rule: each is planned again
        from its stored 945 and its rows move to the line the rule gives. Nothing else is
        written. Idempotent. With `dry_run` nothing is written: the counts and the moves."""
        s = uow.session
        out: dict[str, Any] = {"shipments": 0, "unchanged": 0, "skipped_synthetic": 0, "skipped_other_order": 0, "rows_moved": 0,
                               "checks": 0, "moves": []}
        ships = list((await s.execute(select(Shipment).where(Shipment.shadow.is_(True), Shipment.order_id.is_not(None))
                                      .order_by(Shipment.document_id, Shipment.set_index))).scalars())
        for shp in ships:
            doc = await s.get(Document, shp.document_id)
            if (doc.remote_name or "").startswith(SYNTHETIC_PREFIX):
                out["skipped_synthetic"] += 1
                continue
            content = (await s.execute(select(Document.content).where(Document.id == doc.id))).scalar_one()
            sh = parse_945(content)[shp.set_index - 1]
            p = await self.plan(s, doc, sh)
            if p.order_id != shp.order_id:
                out["skipped_other_order"] += 1
                continue
            out["shipments"] += 1
            out["checks"] += sum(1 for c in p.checks if c["check"] == "row fits no line")
            by_pos = {(r.lx_index, r.w12_index): r.order_line_id for r in p.rows}
            if not dry_run:
                await lock(s, Shipment, shp.id)  # before its rows
            moved = 0
            for r in (await s.execute(select(ShipmentRow).where(ShipmentRow.shipment_id == shp.id))).scalars():
                new = by_pos.get((r.lx_index, r.w12_index))
                if new is not None and new != r.order_line_id:
                    moved += 1
                    out["moves"].append({"order_number": p.order_number, "shipment": shp.id, "lx": r.lx_index, "ea": r.qty_shipped_ea,
                                         "from_line": r.order_line_id, "to_line": new})
                    if not dry_run:
                        r.order_line_id = new
            out["rows_moved"] += moved
            out["unchanged"] += 0 if moved else 1
            if not dry_run:
                await s.flush()
        if not dry_run:
            await oplog.write(s, "INFO", STEP, f"shadow-run 945 rows relinked by the mapping rule: {out['rows_moved']} row(s)",
                              context={k: v for k, v in out.items() if k != "moves"})
        return out

    # ── Shopify write-back (outbox) ──────────────────────────────────────────
    def fulfill_kind(self) -> OutboxKind:
        return OutboxKind(effect=self._fulfill, policy=ONCE, pre_check=self._pre_check, on_done=self._fulfilled,
                          on_failed=self._write_failed, on_suppressed=self._suppressed)

    def close_kind(self) -> OutboxKind:
        return OutboxKind(effect=self._close, policy=ONCE, pre_check=self._pre_check, on_done=self._closed,
                          on_failed=self._write_failed, on_suppressed=self._suppressed)

    @staticmethod
    async def _lock(s, shipment_id: int) -> tuple[Order | None, Shipment | None]:
        """The order, then its shipment (releasing a hold and a 945 row's decision take the order first): one order of locks,
        so no two of them wait for each other. The shipment's order is read without a lock: the caller looks whether it is
        still that one (a 945's order may be made for it meanwhile)."""
        order_id = (await s.execute(select(Shipment.order_id).where(Shipment.id == shipment_id))).scalar_one_or_none()
        order = await s.get(Order, order_id, with_for_update=True) if order_id is not None else None
        return order, await s.get(Shipment, shipment_id, with_for_update=True)

    async def _pre_check(self, payload: dict[str, Any], uow) -> str | None:
        """The second barrier: nothing is written during the shadow run or for
        a shadow shipment (also after the switch-off)."""
        s = uow.session
        order, sh = await self._lock(s, payload["shipment_id"])
        if sh is None or sh.order_id is None or order is None or order.id != sh.order_id:
            return "the shipment or its order is gone"
        if await SETTINGS.get(s, SHADOW_MODE) or sh.shadow:
            await oplog.write(s, "WARNING", STEP, f"shadow run: no Shopify write for shipment {sh.id}", order_id=sh.order_id)
            sh.shopify_status = "Suppressed"
            return "the shadow run: nothing is written to Shopify"
        if not sh.applied:
            return "the shipment was not applied"
        conn = await s.get(Connection, order.connection_id) if order.connection_id else None
        if conn is not None and conn.kind == "SHOPIFY" and not conn.can_write:
            # Writing is off for the store: the write is skipped on purpose. Not a failure: the order goes on
            # exactly as in production (no hold, no task); the shipment says it was skipped.
            await oplog.write(s, "INFO", STEP, f"Shopify write for shipment {sh.id} skipped: writing is off for the store connection",
                              order_id=order.id)
            sh.shopify_status = SKIPPED_NO_WRITE
            return "writing is off for the store connection: nothing is written to Shopify"
        if F(order.fulfillment_status) in STOPPED:  # a row queued before the hold or the cancellation
            await oplog.write(s, "WARNING", STEP, f"no Shopify write for shipment {sh.id}: the order is {order.fulfillment_status}",
                              order_id=order.id)
            sh.shopify_status = "Suppressed"
            return f"the order is {order.fulfillment_status}: nothing is written to Shopify"
        return None

    async def _context(self, shipment_id: int):
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            s = uow.session
            sh = await s.get(Shipment, shipment_id)
            order = await s.get(Order, sh.order_id)
            conn = await s.get(Connection, order.connection_id) if order.connection_id else None
            if conn is None or conn.kind != "SHOPIFY":
                raise BusinessError("shopify.no_connection", f"order {order.label} has no Shopify connection")
            lines = list((await s.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars())
            return sh, order, ConnectionSnapshot.of(conn), lines

    async def _later_ea(self, sh: Shipment) -> dict[int, int]:
        """EA per order line that later 945s of the order brought: nothing is written to Shopify for them, so a first 945's
        fulfillment that runs (or is retried) after them carries only its own."""
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            s = uow.session
            later = [x.id for x in later_part.later_ones(await later_part.applied_945s(s, sh.order_id)) if x.id != sh.id]
            return {lid: int(n) for lid, n in (await s.execute(select(ShipmentRow.order_line_id, func.sum(ShipmentRow.qty_shipped_ea)).where(
                ShipmentRow.shipment_id.in_(later), ShipmentRow.order_line_id.is_not(None)).group_by(ShipmentRow.order_line_id))).all()} if later else {}

    @staticmethod
    def _tracking(sh: Shipment) -> dict[str, Any] | None:
        """Every distinct number of the 945 (one per parcel): one as `number`, several as `numbers`."""
        numbers = list(dict.fromkeys(sh.tracking or []))
        if len(numbers) > 1:
            return {"numbers": numbers, "company": TRACKING_COMPANY}
        return {"number": numbers[0], "company": TRACKING_COMPANY} if numbers else None

    async def _fulfill(self, payload: dict[str, Any], ctx) -> None:
        sh, order, conn, lines = await self._context(payload["shipment_id"])
        oid = order.source_order_id
        tracking = self._tracking(sh)
        existing = await self.shopify.fulfillments(conn, oid)  # always first: a retry never duplicates
        numbers = (tracking or {}).get("numbers") or [n for n in [(tracking or {}).get("number")] if n]
        mine = next((f for f in existing if f.get("tracking_number") in numbers), None)
        if mine is not None:
            await self._record(sh.id, str(mine["id"]), "already in Shopify")
            return
        zoho = next((f for f in existing if f.get("status") in ("success", "open", "pending") and not f.get("tracking_number")
                     and (order.shopify_fulfillment_id is None or str(f["id"]) == str(order.shopify_fulfillment_id))), None)
        if zoho is not None:  # AC-OB-72: Zoho fulfilled it at the 997, without tracking
            if tracking:
                f = await self.shopify.update_tracking(conn, str(zoho["id"]), tracking, True)
                await self._record(sh.id, str(f["id"]), "tracking added to the existing fulfillment")
            else:
                await self._record(sh.id, str(zoho["id"]), "already fulfilled; no tracking to add")
            return
        shipped_units, elsewhere = {}, await self._later_ea(sh)
        for ln in lines:  # EA back to Shopify units (the line's factor); a part unit is not fulfilled
            if ln.shipped_ea and ln.factor_ea:
                shipped_units[str(ln.line_no)] = int(max(ln.shipped_ea - elsewhere.get(ln.id, 0), 0) // int(ln.factor_ea))
        items = []
        for fo in await self.shopify.fulfillment_orders(conn, oid):
            if fo.get("status") not in ("open", "in_progress"):
                continue
            fo_lines = []
            for li in fo.get("line_items", []):
                want = shipped_units.get(str(li.get("line_item_id")), 0)
                qty = min(want, int(li.get("fulfillable_quantity") or 0))
                if qty > 0:
                    fo_lines.append({"id": li["id"], "quantity": qty})
                    shipped_units[str(li.get("line_item_id"))] = want - qty
            if fo_lines:
                items.append({"fulfillment_order_id": fo["id"], "fulfillment_order_line_items": fo_lines})
        if not items:
            raise RuntimeError("no open fulfillment order line to fulfil in Shopify")
        f = await self.shopify.create_fulfillment(conn, items, tracking, True)
        await self._record(sh.id, str(f["id"]), "fulfillment created")

    async def _record(self, shipment_id: int, fulfillment_id: str, how: str) -> None:
        """After Shopify's answer: the fulfilment exists, so its id is never lost — a shipment given another order meanwhile is
        locked again, by the order it has now."""
        while True:
            async with self.uow_factory(SYSTEM_ACTOR) as uow:
                order, sh = await self._lock(uow.session, shipment_id)
                if sh.order_id != (order.id if order is not None else None):
                    continue  # this unit lets go of both
                sh.shopify_fulfillment_id = fulfillment_id
                if order is not None:
                    order.shopify_fulfillment_id = fulfillment_id
                await oplog.write(uow.session, "INFO", STEP, f"Shopify: {how} ({fulfillment_id})", order_id=sh.order_id)
                await uow.commit()
                return

    async def _fulfilled(self, row, exc, uow) -> None:
        sh = await uow.session.get(Shipment, row.payload["shipment_id"], with_for_update=True)
        sh.shopify_status, sh.shopify_error = "Pending", None
        OUTBOX.add(uow.session, CLOSE, {"shipment_id": sh.id}, entity=sh)  # FR-OB-11a: then archive
        await self.tasks.resolve_problem(uow.session, SHOPIFY_WRITE_FAILED, sh.id)

    async def _close(self, payload: dict[str, Any], ctx) -> None:
        sh, order, conn, _ = await self._context(payload["shipment_id"])
        if (await self.shopify.order(conn, order.source_order_id)).get("closed_at"):
            return  # archived already (at the 997): nothing to do
        await self.shopify.close_order(conn, order.source_order_id)

    async def _closed(self, row, exc, uow) -> None:
        sh = await uow.session.get(Shipment, row.payload["shipment_id"], with_for_update=True)
        sh.shopify_status, sh.shopify_error = "Done", None
        await self.tasks.resolve_problem(uow.session, SHOPIFY_WRITE_FAILED, sh.id)

    async def _write_failed(self, row, exc, uow) -> None:
        s = uow.session
        sh = await s.get(Shipment, row.payload["shipment_id"], with_for_update=True)
        order = await s.get(Order, sh.order_id)
        what = "archiving the order" if row.kind == CLOSE else "the fulfillment"
        why = shopify_readable(exc) if exc is not None else "unknown"
        hint = (" The app lacks a Shopify permission (scope) — e.g. write_orders for archiving; grant it, then Retry."
                if isinstance(exc, ShopifyForbidden) else " Check the order in Shopify, then Retry.")
        sh.shopify_status, sh.shopify_error = "Failed", f"{what}: {why}"
        await self.tasks.raise_problem(s, SHOPIFY_WRITE_FAILED, sh.id, problem(
            SHOPIFY_WRITE_FAILED, f"Shopify {what} failed: order {order.label}"[:255],
            f"Order {order.label}: {what} failed: {why}.{hint} "
            "It is not retried automatically."))

    async def _suppressed(self, row, exc, uow) -> None:
        sh = await uow.session.get(Shipment, row.payload["shipment_id"], with_for_update=True)
        sh.shopify_status, sh.shopify_error = "Suppressed", str(exc) if exc else None
        await oplog.write(uow.session, "INFO", STEP, f"Shopify write for shipment {sh.id} refused by the guard: {exc}",
                          order_id=sh.order_id)
        await send_refused(self.tasks, uow.session, row, f"the Shopify write for shipment {sh.id}", exc)

    # ── At the 997: fulfil in full without tracking, then archive (user 2026-11-16) ──
    def fulfill_997_kind(self) -> OutboxKind:
        return OutboxKind(effect=self._fulfill_997, policy=ONCE, pre_check=self._pre_check_997, on_done=self._fulfilled_997,
                          on_failed=self._failed_997, on_suppressed=self._suppressed_997)

    def close_997_kind(self) -> OutboxKind:
        return OutboxKind(effect=self._close_997, policy=ONCE, pre_check=self._pre_check_997, on_done=self._closed_997,
                          on_failed=self._failed_997, on_suppressed=self._suppressed_997)

    async def _pre_check_997(self, payload: dict[str, Any], uow) -> str | None:
        """As the 945's: never during the shadow run or for a shadow order; skipped (no task) while the
        store's Write is off; nothing for an order no longer waiting for its 945."""
        s = uow.session
        order = await s.get(Order, payload["order_id"], with_for_update=True)
        if order is None:
            return "the order is gone"
        if await SETTINGS.get(s, SHADOW_MODE) or order.shadow:
            return "the shadow run: nothing is written to Shopify"
        conn = await s.get(Connection, order.connection_id) if order.connection_id else None
        if conn is None or conn.kind != "SHOPIFY":
            return "the order has no Shopify connection"
        if not conn.can_write:
            await oplog.write(s, "INFO", STEP, f"Shopify fulfillment at the 997 skipped for order {order.label}: writing is off "
                              "for the store connection (Fulfil in Shopify now does it later; else the 945 fulfils it)", order_id=order.id)
            return "writing is off for the store connection: nothing is written to Shopify"
        if order.fulfillment_status != F.ACCEPTED_940.value:
            return f"the order is {order.fulfillment_status}: not fulfilled at the 997"
        return None

    async def _order_context(self, order_id: int):
        """The order, its store and what its 940 carried, in Shopify units per Shopify line (the line's
        item held by the warehouse, AC-OB-28; EA ÷ the line's factor)."""
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            s = uow.session
            order = await s.get(Order, order_id)
            conn = await s.get(Connection, order.connection_id)
            lines = list((await s.execute(select(OrderLine).where(OrderLine.order_id == order.id, OrderLine.removed.is_(False)))).scalars())
            held = set((await s.execute(select(Item.item_code).where(
                Item.item_code.in_({ln.item_code for ln in lines if ln.item_code}), Item.warehouse_held.is_(True)))).scalars())
            on_940 = {str(ln.line_no): int(ln.qty_ea // int(ln.factor_ea)) for ln in lines
                      if ln.item_code in held and ln.qty_ea and ln.factor_ea}
            return order, ConnectionSnapshot.of(conn), {k: v for k, v in on_940.items() if v > 0}

    async def fulfil_payload_997(self, conn, oid: str, on_940: dict[str, int]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
        """(a fulfillment that already covers the 940's lines, else None; the open fulfillment-order lines
        of the 940's lines to fulfil, at the 940's quantities; why nothing can be fulfilled, else None)."""
        existing = [f for f in await self.shopify.fulfillments(conn, oid) if f.get("status") in OPEN_FULFILLMENT]  # always first
        fos = await self.shopify.fulfillment_orders(conn, oid)
        want, items = dict(on_940), []
        for fo in fos:
            if fo.get("status") not in ("open", "in_progress"):
                continue
            fo_lines = []
            for li in fo.get("line_items", []):
                key = str(li.get("line_item_id"))
                qty = min(want.get(key, 0), int(li.get("fulfillable_quantity") or 0))
                if qty > 0:
                    fo_lines.append({"id": li["id"], "quantity": qty})
                    want[key] -= qty
            if fo_lines:
                items.append({"fulfillment_order_id": fo["id"], "fulfillment_order_line_items": fo_lines})
        if existing:
            if not items:  # what the 940 carried is fulfilled already: never a second fulfillment
                return next((f for f in existing if not f.get("tracking_number")), existing[0]), [], None
            return None, [], (f"Shopify already has a fulfillment ({', '.join(str(f['id']) for f in existing)}) while lines of the "
                              "940 are still open there: nothing was written, so as not to make a second fulfillment")
        if not items:
            scheduled = [fo for fo in fos if fo.get("status") == "scheduled"]
            return None, [], ("its fulfillment order is scheduled in Shopify (a subscription delivery Shopify releases on "
                              "its date), so it cannot be fulfilled yet" if scheduled
                              else "Shopify has no open fulfillment-order line for the 940's lines")
        return None, items, None

    async def _fulfill_997(self, payload: dict[str, Any], ctx) -> None:
        order, conn, on_940 = await self._order_context(payload["order_id"])
        standing, items, why = await self.fulfil_payload_997(conn, order.source_order_id, on_940)
        if standing is not None:
            await self._record_997(order.id, str(standing["id"]), "already fulfilled in Shopify")
            return
        if why:
            raise ShopifyError(why)  # said in the task as it is
        f = await self.shopify.create_fulfillment(conn, items, None, False)  # no tracking yet: no email to the customer
        await self._record_997(order.id, str(f["id"]), "fulfilled at the 997 (the 940's lines), without tracking")

    async def _record_997(self, order_id: int, fulfillment_id: str, how: str) -> None:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            order = await uow.session.get(Order, order_id, with_for_update=True)
            order.shopify_fulfillment_id = fulfillment_id
            await oplog.write(uow.session, "INFO", STEP, f"Shopify: {how} ({fulfillment_id})", order_id=order.id)
            await uow.commit()

    async def _fulfilled_997(self, row, exc, uow) -> None:
        OUTBOX.add(uow.session, CLOSE_AT_997, {"order_id": row.payload["order_id"]}, entity=("sales_orders", row.payload["order_id"]))
        await self.tasks.resolve_problem(uow.session, SHOPIFY_WRITE_FAILED, f"order-{row.payload['order_id']}")

    async def _close_997(self, payload: dict[str, Any], ctx) -> None:
        order, conn, _ = await self._order_context(payload["order_id"])
        if (await self.shopify.order(conn, order.source_order_id)).get("closed_at"):
            return  # archived already
        await self.shopify.close_order(conn, order.source_order_id)

    async def _closed_997(self, row, exc, uow) -> None:
        await oplog.write(uow.session, "INFO", STEP, "Shopify: order archived at the 997", order_id=row.payload["order_id"])
        await self.tasks.resolve_problem(uow.session, SHOPIFY_WRITE_FAILED, f"order-{row.payload['order_id']}")

    async def _failed_997(self, row, exc, uow) -> None:
        s = uow.session
        order = await s.get(Order, row.payload["order_id"])
        what = "archiving the order" if row.kind == CLOSE_AT_997 else "the fulfillment at the 997"
        why = shopify_readable(exc) if exc is not None else "unknown"
        hint = (" The app lacks a Shopify permission (scope) — e.g. write_orders for archiving; grant it, then use "
                "Fulfil in Shopify now on the order." if isinstance(exc, ShopifyForbidden)
                else " Check the order in Shopify, then use Fulfil in Shopify now on the order.")
        await oplog.write(s, "ERROR", STEP, f"Shopify {what} failed for order {order.label}: {why}", order_id=order.id)
        await self.tasks.raise_problem(s, SHOPIFY_WRITE_FAILED, f"order-{order.id}", problem(
            SHOPIFY_WRITE_FAILED, f"Shopify {what} failed: order {order.label}"[:255],
            f"Order {order.label}: {what} failed: {why.rstrip('.')}.{hint} It is not retried automatically; "
            "its 945 still adds the tracking (or fulfils it)."))

    async def _suppressed_997(self, row, exc, uow) -> None:
        await oplog.write(uow.session, "INFO", STEP, f"Shopify write at the 997 refused by the guard: {exc}",
                          order_id=row.payload["order_id"])
        await send_refused(self.tasks, uow.session, row, f"the Shopify write at the 997 for order {row.payload['order_id']}", exc)

    async def refuse_fulfil(self, s, order: Order) -> None:
        """Why a person cannot have the 997 step again for this order (locked), raised; nothing: they can."""
        if order.source_type != "SHOPIFY" or not order.connection_id:
            raise BusinessError("order.not_shopify", "only a Shopify order is fulfilled in Shopify")
        if order.fulfillment_status != F.ACCEPTED_940.value:
            raise BusinessError("order.not_accepted", f"the order is {order.fulfillment_status}: only an order whose 940 "
                                "Radiant accepted is fulfilled before its 945")
        if order.shadow or await SETTINGS.get(s, SHADOW_MODE):
            raise BusinessError("order.shadow", TEST_RUN_REFUSAL)
        await refuse_queued(s, (FULFILL_AT_997, CLOSE_AT_997), order, f"the Shopify write of order {order.label}")

    async def fulfil_at_997(self, uow, order_id: int, *, version: VersionArg = None) -> Order:
        """A person's "Fulfil in Shopify now" (sales.order.operate): the 997 step again, e.g. after Write was
        off when the 997 came. One new row; the effect reads the order's fulfillments first."""
        s = uow.session
        order = await s.get(Order, order_id, with_for_update=True)
        if order is None:
            raise NotFound("Order", order_id)
        await self.refuse_fulfil(s, order)  # what is done or queued says so, whatever the version
        check_version(order, version, "this order")
        touch(uow, order)  # the same press from the same page is refused: the order has moved
        audit_act(s, "fulfil_in_shopify", order)  # no field of the order moves yet: who pressed it is kept here
        kind = CLOSE_AT_997 if order.shopify_fulfillment_id else FULFILL_AT_997
        OUTBOX.add(s, kind, {"order_id": order.id}, entity=order)
        await oplog.write(s, "INFO", STEP, f"Fulfil in Shopify now: {kind} queued for order {order.label}", order_id=order.id)
        await s.flush()
        return order

    async def retry_shopify(self, uow, shipment_id: int) -> Shipment:
        """A person's retry (sales.order.operate): one new row; the effect reads
        the order's fulfillments first, so nothing is created twice."""
        s = uow.session
        sh = await s.get(Shipment, shipment_id, with_for_update=True)
        if sh is None:
            raise NotFound("Shipment", shipment_id)
        await refuse_queued(s, (FULFILL, CLOSE), sh, "the Shopify write of this shipment")  # first: a stuck one says how it ends
        if sh.shopify_status not in ("Failed", "Suppressed"):
            raise BusinessError("shipment.not_failed", f"the Shopify write is {sh.shopify_status}")
        if sh.shadow or await SETTINGS.get(s, SHADOW_MODE):
            raise BusinessError("shipment.shadow", TEST_RUN_REFUSAL)
        kind = CLOSE if sh.shopify_fulfillment_id else FULFILL
        sh.shopify_status = "Pending"
        OUTBOX.add(s, kind, {"shipment_id": sh.id}, entity=sh)
        await s.flush()
        return sh

