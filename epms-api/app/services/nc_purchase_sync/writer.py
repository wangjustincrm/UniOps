"""psycopg2 idempotent writer for mirrored NC orders/arrivals.

Resolves po_id / po_line_id / gr_id via each row's nc_source_pk (natural key),
so a re-run updates in place instead of duplicating. Refuses destructive updates
to a PO once it has been CONSUMED downstream (referenced by ANY invoice — the
same broad exclusion service._full_reload_delete uses) so the sync can never
rewrite a document a human/payment has already acted on, even after the invoice
has advanced matched -> partially_paid -> paid.

What the lock covers is the header, the lines' price and quantity, and the
receipts already mirrored. An arrival NC books AFTER the invoice is still
mirrored as a new GR and the lines' received quantity follows it — see
``_sync_locked_po_receipts``.

System-user ensure mirrors scripts/import_pms/load.py (find-by-email, else
insert a locked system_admin using app.core.security.hash_password).
"""
from decimal import Decimal
import json
import secrets
import uuid

#: GR statuses whose quantities count as received on the PO line. A literal copy
#: of crud.gr.COUNTED_GR_STATUSES: this module is psycopg2-only and importing the
#: ORM crud layer here would drag the async stack into the sync worker.
#: tests/test_nc_purchase_writer.py asserts the two stay equal.
_COUNTED_GR_STATUSES = ("collected", "confirmed", "discrepancy")

#: GR statuses that never stand for received goods (schemas.gr.DEAD_GR_STATUSES).
_DEAD_GR_STATUSES = ("cancelled", "rejected")

#: Invoice statuses a new receipt is linked to — the set
#: crud.gr._autofill_gr_to_matched_invoices uses for a hand-made GR.
_LINKABLE_INVOICE_STATUSES = ("matched", "match_review", "exception")

_GR_NUMBER_MAX = 30        # goods_receipts.number is varchar(30)
_INVOICE_GR_NUMBER_MAX = 255   # invoices.gr_number is varchar(255)


def load_vendor_map(cur) -> dict:
    """erp_id -> (id, name) for every supplier business_partner."""
    cur.execute("select erp_id, id, name from business_partners "
                "where erp_id is not null and is_supplier is true")
    return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


def ensure_system_user_sync(cur) -> uuid.UUID:
    cur.execute("select id from users where email=%s", ("nc-sync@epms.local",))
    row = cur.fetchone()
    if row:
        return row[0]
    from app.core.security import hash_password   # same helper the importer uses
    uid = uuid.uuid4()
    # mfa_enabled / notification_channel / erp_imported are NOT NULL with only a
    # Python-side default on the ORM (no server_default), so a raw INSERT must
    # supply them explicitly.
    cur.execute(
        "insert into users (id, email, hashed_password, full_name, role, is_active, "
        "must_change_password, mfa_enabled, notification_channel, erp_imported, "
        "created_at, updated_at) "
        "values (%s,%s,%s,%s,'system_admin',true,true,false,'email_only',false,now(),now())",
        (uid, "nc-sync@epms.local", hash_password(secrets.token_urlsafe(24)), "NC Sync"))
    return uid


def _po_consumed(cur, po_id) -> bool:
    """A PO is consumed once ANY invoice references it — the same broad exclusion
    the full-reload delete-guard uses (service._full_reload_delete). Once a NC PO
    has entered the invoice/payment flow it must be frozen against re-sync
    overwrite: the invoice moves matched -> partially_paid -> paid as payment
    executes, so a matched-only guard would let an incremental upsert rewrite the
    header/lines of a PAID PO if NC bumped its modifiedtime — corrupting data a
    payment was built on. This is the safe superset (matched, partially_paid,
    paid, and even draft/unmatched — all frozen)."""
    cur.execute("select 1 from invoices where po_id=%s limit 1", (po_id,))
    return cur.fetchone() is not None


def _park_withdrawn(cur, po_id, number) -> bool:
    """Move a WITHDRAWN NC mirror off ``number`` so a live order can have it back.

    ``reconcile_pending`` cancels a mirrored order NC no longer lists, but it
    leaves the row — and therefore its document number — in place. That is a
    tombstone: ``purchase_orders.number`` is UNIQUE, so when the buyer DELETES an
    order in NC and immediately re-creates it under the same ``vbillcode`` (a
    normal correction — PO-058-2607-02 was rebuilt twice), the replacement finds
    its own ERP number taken by the corpse of its predecessor and is mirrored as
    ``…-2``, then ``…-3``. Three documents on screen, only one of them real, and
    the number a human reads off the ERP matches the cancelled one.

    The tombstone keeps its ``place_order_reference`` (the ERP ``vbillcode``), so
    parking it renames only the UniOps-side document number — the ERP number it
    was mirrored from stays on the row and stays searchable.

    Refuses to move a row anything downstream points at. A withdrawn
    ``nc_pending`` order has no invoice and no GR by construction (that status is
    in no matchable or receivable allow-list), so this should never fire; it is
    here because "should never" is not "cannot", and renaming a document a
    payment was built on would be far worse than leaving a suffix on a new one.
    """
    cur.execute("select 1 from invoices where po_id=%s limit 1", (po_id,))
    if cur.fetchone():
        return False
    cur.execute("select 1 from goods_receipts where po_id=%s limit 1", (po_id,))
    if cur.fetchone():
        return False
    for n in range(1, _MAX_NUMBER_SUFFIX + 1):
        parked = f"{number}-{_VOID_SUFFIX}{n}"
        cur.execute("select 1 from purchase_orders where number=%s limit 1", (parked,))
        if cur.fetchone():
            continue
        cur.execute("update purchase_orders set number=%s, updated_at=now() where id=%s",
                    (parked, po_id))
        print(f"[nc_purchase_sync] parked withdrawn PO {number} as {parked} so the "
              f"number returns to the pool", flush=True)
        return True
    return False


def _number_conflict(cur, number, nc_source_pk) -> bool:
    """True if purchase_orders already holds this document number on a row that is
    NOT this NC order — e.g. a PMS-imported PO, or another NC order that genuinely
    carries the same ``vbillcode``. purchase_orders.number is UNIQUE, so inserting
    a colliding order would abort the whole run.

    NOT a pure predicate: a holder that is a WITHDRAWN NC mirror is parked out of
    the way (see ``_park_withdrawn``) and reported as no conflict, so an order NC
    deleted and rebuilt gets its real ERP number rather than a ``-2`` suffix. The
    side effect lives here rather than in ``_free_number`` because every caller
    that asks "is this number taken?" wants the same answer, including the UPDATE
    branch — an already-mirrored order stuck on a suffix reclaims its ERP number
    on the next run once the tombstone in front of it moves.
    """
    cur.execute(
        "select id, status, source from purchase_orders where number=%s "
        "and (source is distinct from 'nc' or nc_source_pk is distinct from %s) limit 1",
        (number, nc_source_pk),
    )
    row = cur.fetchone()
    if row is None:
        return False
    holder_id, status, source = row
    if source == "nc" and status == "cancelled" and _park_withdrawn(cur, holder_id, number):
        return False
    return True


#: How far the suffix search will walk before giving up. The worst real group is
#: five orders on one number (PO-022-2507-01); 50 is far past anything the ERP
#: has produced while still bounding the loop, so a pathological input degrades
#: to the old skip-and-log instead of hanging the run.
_MAX_NUMBER_SUFFIX = 50

#: Marks the parking slot a withdrawn NC mirror is renamed into. Deliberately not
#: a bare ``-N``: that shape is a real NC ``vbillcode`` (PO-022-2302-01-2) and is
#: also what ``_free_number`` hands out, so a tombstone must never land on one.
_VOID_SUFFIX = "VOID"


def _erp_number_held_by_another(cur, number, nc_source_pk) -> bool:
    """True if ``number`` is some OTHER NC order's genuine ERP number.

    A mirrored order keeps its ``vbillcode`` in ``place_order_reference`` even
    when ``number`` had to be suffixed, so this is where the ERP's own numbering
    survives. A suffix must not land on one: NC really issues numbers ending in
    ``-2`` (PO-022-2302-01-2), and handing that string to a DIFFERENT order would
    make the mirror disagree with the ERP about which document is which.
    """
    cur.execute(
        "select 1 from purchase_orders where source='nc' and place_order_reference=%s "
        "and nc_source_pk is distinct from %s limit 1",
        (number, nc_source_pk),
    )
    return cur.fetchone() is not None


def _free_number(cur, number, nc_source_pk, reserved=frozenset()) -> str | None:
    """A document number this NC order can own: ``number``, else ``number-2``,
    ``number-3``… — the first one nobody holds.

    NC's ``vbillcode`` is NOT unique (1,682 approved orders, 1,645 distinct
    numbers) and the duplicates are separate live orders, not versions: different
    suppliers, different materials, in one case five delivery days. UniOps needs
    a unique number, so the later arrivals get a suffix and are MIRRORED. The
    previous behaviour — drop the order and everything under it — cost 15 orders
    and 16 goods receipts inside the cutover, and left the surviving PO reading
    as never received.

    ``-N`` matches the suffix the split-GR numbering already uses, so there is
    one convention rather than two. NC itself has numbers that end that way
    (PO-022-2302-01-2), which is exactly why each candidate is CHECKED rather
    than assumed free.

    ``reserved`` holds every ERP number in this batch. A suffix is never allowed
    to land on one, because that string may be another order's real ``vbillcode``
    rather than a free slot — the base number is exempt, since that one IS this
    order's own ERP number.

    Returns None if nothing is free within ``_MAX_NUMBER_SUFFIX`` — the caller
    then skips, as before, rather than looping.

    Stability: an order that already exists keeps the number it was given (the
    UPDATE branch never renames), and the insert order is sorted, so repeated
    runs reproduce the same assignment. The one case that can move a suffix is a
    FULL reload after NC has added a new order whose pk sorts ahead of an
    existing duplicate — the reload discards the old assignment along with the
    rows. Rare, visible in the run's rename count, and the alternative (carrying
    assignments across a reload that exists precisely to rebuild from scratch)
    buys less than it costs.
    """
    if not _number_conflict(cur, number, nc_source_pk):
        return number
    for n in range(2, _MAX_NUMBER_SUFFIX + 1):
        candidate = f"{number}-{n}"
        if candidate in reserved:
            continue
        if _number_conflict(cur, candidate, nc_source_pk):
            continue
        if _erp_number_held_by_another(cur, candidate, nc_source_pk):
            continue
        return candidate
    return None


def _free_gr_number(cur, number) -> str | None:
    """A goods_receipts.number nobody holds: ``number``, else ``number-2``…

    The column is UNIQUE and the caller has already established that THIS
    arrival is not mirrored yet, so any row holding the number is some other
    document: a hand-made GR, or another NC arrival. That second case is real —
    an arrival spanning two orders is numbered ``<vbillcode>-1`` / ``-2`` only
    when both orders are in the batch (transform), so two incremental runs that
    each bring one of them both ask for the bare ``vbillcode``. An INSERT that
    collides aborts the transaction and with it the whole run, for every order
    in it; a suffix costs nothing, and ``title`` keeps the ERP number.

    None when nothing is free within ``_MAX_NUMBER_SUFFIX`` or the suffixed
    number would not fit the column — the caller skips that one arrival.
    """
    candidates = [number] + [f"{number}-{n}" for n in range(2, _MAX_NUMBER_SUFFIX + 1)]
    for candidate in candidates:
        if len(candidate) > _GR_NUMBER_MAX:
            return None
        cur.execute("select 1 from goods_receipts where number=%s limit 1", (candidate,))
        if cur.fetchone() is None:
            return candidate
    return None


def _hand_made_receipts_on(cur, po_id, po_line_ids) -> list:
    """Numbers of the live receipts a PERSON recorded on this PO that cover any
    of ``po_line_ids`` (or carry a line routed to no PO line, which could be any
    of them).

    The arrival about to be mirrored may be the same delivery: somebody who
    could not see it here — the lock used to keep it out — had every reason to
    record the goods by hand. Both receipts would then count toward the line's
    received quantity. The sync cannot tell a duplicate from a second delivery,
    so it does not guess; the caller holds the arrival and reports it.
    """
    cur.execute(
        "select distinct g.number from goods_receipts g "
        "join gr_line_items l on l.gr_id = g.id "
        "where g.po_id = %s and g.source is distinct from 'nc' "
        "and not (g.status = any(%s)) "
        "and (l.po_line_id is null or l.po_line_id = any(%s)) "
        "order by g.number",
        (po_id, list(_DEAD_GR_STATUSES), list(po_line_ids)))
    return [r[0] for r in cur.fetchall()]


def _recount_received_qty(cur, po_id) -> None:
    """Set every line's received_qty on ``po_id`` from the receipts that count.

    The same sum as crud.gr.resync_po_received_qty — GR lines of this PO's
    receipts in a counted status, ``actual_qty`` before ``qty_received`` — so the
    figure this writes is the one any later GR action on the PO would arrive at.
    NC's own received figure is not used: on an invoiced PO the mirrored
    receipts are frozen, and the quantity has to agree with them.

    The PO status is deliberately left alone (resync also moves it to
    partially / fully received): a mirrored PO's status is NC's, and the header
    of an invoiced PO is locked.
    """
    cur.execute(
        "update po_line_items pl set received_qty = coalesce(("
        "  select sum(coalesce(l.actual_qty, l.qty_received)) "
        "  from gr_line_items l join goods_receipts g on g.id = l.gr_id "
        "  where l.po_line_id = pl.id and g.po_id = pl.po_id "
        "  and g.status = any(%s)), 0) "
        "where pl.po_id = %s",
        (list(_COUNTED_GR_STATUSES), po_id))


def _link_receipt_to_invoices(cur, po_id, gr_id, po_line_ids) -> int:
    """Attach a newly mirrored receipt to the invoices already matched against
    what it received. Returns the number of invoices touched.

    The psycopg2 twin of crud.gr._autofill_gr_to_matched_invoices, which a
    hand-made GR gets on creation and a mirrored one never did. It matters only
    now that a receipt can arrive on a PO that HAS an invoice:

    * the read-side create_pa backfill (crud.task._backfill_create_pa_tasks)
      admits a header-linked invoice only with ``gr_id`` set, so without the
      link an invoice matched before its goods arrived never produces a Create
      PA task — the PA gate itself would pass (core.po_facts.three_way_matched
      accepts any live GR on the PO), but nothing would ask anyone to pay;
    * the invoice's 3-Way Match tab reads gr_ids / gr_number / gr_value.

    Same routing as the original: invoices allocating to the PO lines this
    receipt covers; invoices whose allocations on this PO are all header-level;
    and invoices linked on the header with no allocation rows at all. Only
    invoices still in matching (``_LINKABLE_INVOICE_STATUSES``) — a paid one is
    settled history. Idempotent per receipt.
    """
    cur.execute(
        "select i.id, i.gr_id, i.gr_ids from invoices i "
        "where i.status = any(%(st)s) and ("
        "  i.id in (select a.invoice_id from invoice_po_allocations a "
        "           where a.po_line_id = any(%(lines)s)) "
        "  or i.id in (select a.invoice_id from invoice_po_allocations a "
        "              where a.po_id = %(po)s group by a.invoice_id "
        "              having count(a.po_line_id) = 0) "
        "  or (i.po_id = %(po)s and not exists ("
        "        select 1 from invoice_po_allocations a where a.invoice_id = i.id)))",
        {"st": list(_LINKABLE_INVOICE_STATUSES), "lines": list(po_line_ids), "po": po_id})
    touched = 0
    for inv_id, first_gr, gr_ids in cur.fetchall():
        linked = [str(g) for g in (gr_ids or ([first_gr] if first_gr else []))]
        if str(gr_id) in linked:
            continue
        linked.append(str(gr_id))
        _set_invoice_receipts(cur, inv_id, linked)
        touched += 1
    return touched


def _sync_locked_po_receipts(cur, po_id, new_receipts) -> None:
    """Everything a new arrival changes on an invoiced PO, after its GR rows are
    in: the received quantity, the invoice links, and the "please confirm
    receipt" task the invoice match raised while there was nothing received.

    ``new_receipts`` is [(gr_id, {po_line_id, ...}), ...] for the receipts this
    run inserted on the PO. Create PA is not raised here: with the invoice link
    in place the Task Inbox's own backfill raises it for the ERP PA Officers, on
    the same conditions as for any other PO (no live PA, not dismissed).
    """
    _recount_received_qty(cur, po_id)
    for gr_id, po_line_ids in new_receipts:
        _link_receipt_to_invoices(cur, po_id, gr_id, po_line_ids)
    cur.execute(
        "update tasks set is_completed=true, completed_at=now() "
        "where type='confirm_receipt' and document_type='po' and document_id=%s "
        "and is_completed = false", (po_id,))


#: Appended to the notes of a mirrored pending PO that NC stopped listing, so
#: the cancellation carries its own reason on the document.
_WITHDRAWN_TAG = "[NC Pending Withdrawn]"


def reconcile_pending(cur, in_scope_pks) -> int:
    """Cancel mirrored in-approval POs that NC no longer lists. Returns the count.

    An order the buyer ABANDONS is soft-deleted in NC (dr=1), which drops it out
    of the sync's scope, so no incremental payload ever mentions it again and its
    ``nc_pending`` mirror row would sit there forever looking like live work.
    Absence from an incremental payload proves nothing (that is just
    "unchanged"), which is why the reader hands over the FULL in-scope pk set
    rather than the batch.

    This carries more weight now that free state is mirrored: 146 of NC's 168
    free-state orders are soft-deleted, because throwing a draft away is a normal
    thing for a buyer to do. Dropping back to forderstatus=0 is no longer an exit
    from scope — free state IS in scope — so deletion is what this pass reacts
    to.

    An order that got APPROVED keeps its pk in that set, so it is deliberately
    NOT cancelled here: the upsert in the same transaction moves it to its real
    status, and on the run where the watermark misses it the row stays a
    harmless ``nc_pending`` instead of a wrongly-cancelled live order.

    POs any invoice points at are excluded belt-and-braces. Nothing should ever
    reach one — ``nc_pending`` is in no matchable allow-list — and if something
    did, that is a human's work and not the sync's to undo.
    """
    cur.execute(
        "update purchase_orders set status='cancelled', "
        "notes = case when notes is null or notes = '' then %s "
        "             when position(%s in notes) > 0 then notes "
        "             else notes || ' ' || %s end, "
        "updated_at = now() "
        "where source='nc' and status='nc_pending' "
        "and not (nc_source_pk = any(%s)) "
        "and not exists (select 1 from invoices i where i.po_id = purchase_orders.id) "
        "returning id",
        (_WITHDRAWN_TAG, _WITHDRAWN_TAG, _WITHDRAWN_TAG, list(in_scope_pks)))
    cancelled = [row[0] for row in cur.fetchall()]

    # A withdrawn order takes its sign-off down with it. The two are otherwise
    # independent on purpose — this sync rewrites `status` on every run and must
    # never touch signoff_status — but an order NC has retracted is not
    # something anyone should still be asked to sign, and the task would
    # otherwise sit open in the Purchasing Manager's inbox forever.
    if cancelled:
        cur.execute(
            "update purchase_orders set signoff_status='cancelled', updated_at=now() "
            "where id = any(%s) "
            "and signoff_status in ('submitted','in_review','returned')",
            (cancelled,))
        cur.execute(
            "update tasks set is_completed=true, completed_at=now() "
            "where document_type='posign' and document_id = any(%s) "
            "and is_completed = false",
            (cancelled,))
    return len(cancelled)


#: Appended to the notes of a mirrored PO whose order NC has deleted.
_DELETED_TAG = "[NC Deleted]"

#: A PA in one of these pays nothing (crud.pa_links.RELEASED_PA_STATUSES).
_RELEASED_PA_STATUSES = ("cancelled", "rejected")


def reconcile_deleted(cur, live_pks) -> dict:
    """Mark mirrored POs whose order NC has deleted, and cancel them.

    ``live_pks`` is every PO_ORDER pk NC still holds undeleted
    (reader._LIVE_PKS_SQL) — not the sync's scope set: being out of scope is not
    being deleted. ``reconcile_pending`` already retires an ``nc_pending`` mirror
    NC stopped listing; this covers the order that was APPROVED first and
    deleted afterwards, whose mirror used to stay 'issued' indefinitely
    (PO-034-2612-01, PO-022-2612-02).

    Every such PO gets ``_DELETED_TAG`` on its notes. It is cancelled too —
    unless an invoice or a live payment application points at it. That is money
    a person has recorded here against the order: the tag says what happened in
    NC, and what to do about the invoice or the payment is theirs to decide,
    not something a status flip should bury. Those are returned under ``kept``.

    Cancelling closes the PO's open tasks and its sign-off, as
    ``reconcile_pending`` does. Mirrored receipts are left as they are.

    Returns {"cancelled": [numbers], "kept": [numbers]}.
    """
    blocked = (
        "(exists (select 1 from invoices i where i.po_id = po.id) "
        " or exists (select 1 from invoice_po_allocations a where a.po_id = po.id) "
        " or exists (select 1 from payment_applications pa "
        "            where not (pa.status = any(%(released)s)) "
        "            and (pa.po_id = po.id or exists ("
        "                 select 1 from pa_po_links l "
        "                 where l.pa_id = pa.id and l.po_id = po.id))))")
    params = {"live": list(live_pks), "tag": _DELETED_TAG,
              "released": list(_RELEASED_PA_STATUSES)}
    cur.execute(
        "select po.id, po.number, " + blocked + " from purchase_orders po "
        "where po.source='nc' and po.nc_source_pk is not null "
        "and po.status <> 'cancelled' "
        "and not (po.nc_source_pk = any(%(live)s)) "
        "order by po.number", params)
    rows = cur.fetchall()
    if not rows:
        return {"cancelled": [], "kept": []}
    everyone = [r[0] for r in rows]
    to_cancel = [r[0] for r in rows if not r[2]]
    cur.execute(
        "update purchase_orders set "
        "notes = case when notes is null or notes = '' then %(tag)s "
        "             when position(%(tag)s in notes) > 0 then notes "
        "             else notes || ' ' || %(tag)s end, "
        "updated_at = now() where id = any(%(ids)s)",
        {"tag": _DELETED_TAG, "ids": everyone})
    if to_cancel:
        cur.execute("update purchase_orders set status='cancelled', updated_at=now() "
                    "where id = any(%s)", (to_cancel,))
        cur.execute(
            "update purchase_orders set signoff_status='cancelled', updated_at=now() "
            "where id = any(%s) "
            "and signoff_status in ('submitted','in_review','returned')",
            (to_cancel,))
        cur.execute(
            "update tasks set is_completed=true, completed_at=now() "
            "where document_type in ('po','posign') and document_id = any(%s) "
            "and is_completed = false",
            (to_cancel,))
    result = {"cancelled": [r[1] for r in rows if not r[2]],
              "kept": [r[1] for r in rows if r[2]]}
    if result["cancelled"]:
        print(f"[nc_purchase_sync] cancelled {len(result['cancelled'])} PO(s) NC has "
              f"deleted: {result['cancelled'][:20]}", flush=True)
    if result["kept"]:
        print(f"[nc_purchase_sync] {len(result['kept'])} PO(s) NC has deleted carry an "
              f"invoice or a live PA — tagged, NOT cancelled: {result['kept'][:20]}",
              flush=True)
    return result


#: Invoice statuses whose receipt links are settled history: money has moved, so
#: the link stays as the record of what the payment was based on.
_SETTLED_INVOICE_STATUSES = ("approved", "partially_paid", "paid")

#: PAs raised without a receipt by design (schemas.pa.pa_type).
_RECEIPTLESS_PA_TYPES = ("prepayment",)


def _set_invoice_receipts(cur, inv_id, linked) -> None:
    """Point an invoice at exactly ``linked`` (GR ids as strings, in order) and
    re-derive the number / value shown beside them. An empty list clears all
    four columns, as crud.invoice._apply_gr_selection does."""
    if not linked:
        cur.execute("update invoices set gr_ids=null, gr_id=null, gr_number=null, "
                    "gr_value=null, updated_at=now() where id=%s", (inv_id,))
        return
    cur.execute("select id::text, number from goods_receipts where id::text = any(%s)",
                (linked,))
    number_by_id = dict(cur.fetchall())
    cur.execute("select coalesce(sum(line_total), 0) from gr_line_items "
                "where gr_id::text = any(%s)", (linked,))
    value = cur.fetchone()[0]
    numbers = ", ".join(number_by_id.get(g, "") for g in linked)
    cur.execute(
        "update invoices set gr_ids=%s::jsonb, gr_id=%s, gr_number=%s, gr_value=%s, "
        "updated_at=now() where id=%s",
        (json.dumps(linked), uuid.UUID(linked[0]),
         numbers[:_INVOICE_GR_NUMBER_MAX], value, inv_id))


def reconcile_deleted_arrivals(cur, live_arrival_pks) -> list:
    """Cancel mirrored receipts whose arrival NC has deleted.

    ``live_arrival_pks`` is every PO_ARRIVEORDER pk NC still holds undeleted
    (reader._LIVE_ARRIVAL_PKS_SQL). Mirroring only ever added receipts, so an
    arrival entered twice and then deleted in NC stayed 'collected' here and
    kept counting: PO-057-2610-01 / DH2026121600024442.

    Applies to invoiced POs as well. The lock protects what a person matched
    against; goods that never came are not that. For each such receipt:

    * status ``cancelled`` and ``_DELETED_TAG`` on its notes — the row stays;
    * its open tasks are closed;
    * it is taken off the invoices that list it, except one already in payment
      (``_SETTLED_INVOICE_STATUSES``). The invoice's match, status and amounts,
      and any PA, are not touched;
    * the PO lines' received quantity is recounted. When nothing received is
      left on the PO its open create_pa task closes too — the PA receipt gate
      would refuse it. The Task Inbox raises it again if goods arrive.

    Must run before ``upsert``: an arrival NC books between the reader's two
    queries is then mirrored after this pass, not cancelled by it.

    Returns one dict per receipt: {gr_number, po_number, paid_invoices,
    unreceived_pas}. Either list being non-empty means a person has to look:
    money rests on the deleted receipt.
    """
    cur.execute(
        "select g.id, g.number, g.po_id, po.number from goods_receipts g "
        "join purchase_orders po on po.id = g.po_id "
        "where g.source='nc' and g.nc_source_pk is not null "
        "and not (g.status = any(%s)) "
        # '<arrival pk>:<order pk>' — an arrival spanning two orders has two GRs.
        "and not (split_part(g.nc_source_pk, ':', 1) = any(%s)) "
        "order by g.number",
        (list(_DEAD_GR_STATUSES), list(live_arrival_pks)))
    rows = cur.fetchall()
    if not rows:
        return []
    gone = {str(r[0]) for r in rows}
    gone_ids = [r[0] for r in rows]
    cur.execute(
        "update goods_receipts set status='cancelled', "
        "notes = case when notes is null or notes = '' then %(tag)s "
        "             when position(%(tag)s in notes) > 0 then notes "
        "             else notes || ' ' || %(tag)s end, "
        "updated_at = now() where id = any(%(ids)s)",
        {"tag": _DELETED_TAG, "ids": gone_ids})
    cur.execute("update tasks set is_completed=true, completed_at=now() "
                "where document_type='gr' and document_id = any(%s) "
                "and is_completed = false", (gone_ids,))

    paid_by_gr: dict = {}
    cur.execute(
        "select id, internal_ref, status, gr_id, gr_ids from invoices "
        "where gr_id = any(%s) or gr_ids ?| %s "
        "order by internal_ref", (gone_ids, list(gone)))
    for inv_id, ref, status, first_gr, gr_ids in cur.fetchall():
        linked = [str(g) for g in (gr_ids or ([first_gr] if first_gr else []))]
        if status in _SETTLED_INVOICE_STATUSES:
            for g in gone.intersection(linked + [str(first_gr)]):
                paid_by_gr.setdefault(g, []).append(ref)
            continue
        _set_invoice_receipts(cur, inv_id, [g for g in linked if g not in gone])

    pas_by_po: dict = {}
    for po_id in {r[2] for r in rows}:
        _recount_received_qty(cur, po_id)
        # core.receipt_evidence.receipt_evidence, in psycopg2.
        cur.execute(
            "select exists (select 1 from goods_receipts where po_id=%s "
            "               and not (status = any(%s))) "
            "or exists (select 1 from po_line_items where po_id=%s and received_qty > 0)",
            (po_id, list(_DEAD_GR_STATUSES), po_id))
        if cur.fetchone()[0]:
            continue
        cur.execute("update tasks set is_completed=true, completed_at=now() "
                    "where type='create_pa' and document_type='po' and document_id=%s "
                    "and is_completed = false", (po_id,))
        cur.execute(
            "select pa.pa_number from payment_applications pa "
            "where not (pa.status = any(%(released)s)) "
            "and not (pa.pa_type = any(%(receiptless)s)) "
            "and (pa.po_id = %(po)s or exists (select 1 from pa_po_links l "
            "     where l.pa_id = pa.id and l.po_id = %(po)s)) order by pa.pa_number",
            {"released": list(_RELEASED_PA_STATUSES),
             "receiptless": list(_RECEIPTLESS_PA_TYPES), "po": po_id})
        pas_by_po[po_id] = [r[0] for r in cur.fetchall()]

    print(f"[nc_purchase_sync] cancelled {len(rows)} receipt(s) whose arrival NC has "
          f"deleted: {[(r[3], r[1]) for r in rows[:20]]}", flush=True)
    return [{"gr_number": number, "po_number": po_number,
             "paid_invoices": paid_by_gr.get(str(gid), []),
             "unreceived_pas": pas_by_po.get(po_id, [])}
            for gid, number, po_id, po_number in rows]


def upsert(cur, payload: dict, system_user_id, heartbeat=None) -> dict:
    """Idempotent mirror write. ``heartbeat`` (optional) is a zero-arg callable
    invoked every ~500 processed rows so a long-running full load can refresh its
    run row's updated_at and not be swept as stale mid-flight."""
    counts = dict(pos_upserted=0, po_lines_upserted=0, grs_upserted=0,
                  gr_lines_upserted=0, skipped_consumed=0, skipped_number_collision=0,
                  renamed_number_collision=0, skipped_gr_number_collision=0)
    collisions: list = []
    renames: list = []
    po_id_by_ncpk, po_line_id_by_ncpk, gr_id_by_ncpk = {}, {}, {}
    consumed_pks: set = set()
    # Invoiced POs in this batch: nc pk -> (po id, number). Header and line
    # money stay locked; their NEW arrivals are still mirrored below.
    locked_po_by_ncpk: dict = {}
    # po id -> [(gr id, {po line ids})] for the receipts this run adds to them.
    new_receipts_by_locked_po: dict = {}
    held_arrivals: list = []
    held_po_pks: set = set()
    gr_renames: list = []
    gr_collisions: list = []

    _processed = 0

    def _beat():
        nonlocal _processed
        _processed += 1
        if heartbeat is not None and _processed % 500 == 0:
            heartbeat()

    # Every ERP number in this batch, so a suffix can never be handed to one
    # order while it is another order's genuine vbillcode.
    erp_numbers = frozenset(o["number"] for o in payload["orders"])

    # What each mirrored PO carries in BUYER-ADDED lines (nc_source_pk IS NULL).
    # NC has no way to hold a one-off mould/tooling charge, so the buyer adds it
    # on this side — and this write rebuilds the header money from NC, which
    # would erase that charge from the total while leaving the line itself on
    # screen. Adding the term back keeps the header and its own lines in
    # agreement. Loaded once rather than per PO: a full reload walks ~1,700
    # orders, and this is one grouped read against a table it already touches.
    cur.execute("select po_id, coalesce(sum(line_total), 0) from po_line_items "
                "where nc_source_pk is null group by po_id")
    manual_by_po = dict(cur.fetchall())

    # Sorted, not fetch-ordered. When several orders share a number the suffix
    # goes to whoever is processed second, and Oracle promises no ordering — so
    # an unsorted loop could hand PO-005-2402-01 to a different one of the two
    # orders on every run, renaming documents under the people reading them.
    # (number, nc_source_pk) is stable for as long as NC keeps the rows.
    for po in sorted(payload["orders"], key=lambda o: (o["number"], o["nc_source_pk"])):
        _beat()
        cur.execute("select id, number from purchase_orders "
                    "where nc_source_pk=%s and source='nc'",
                    (po["nc_source_pk"],))
        row = cur.fetchone()
        if row and _po_consumed(cur, row[0]):
            # A consumed PO's header, lines and existing receipts are left
            # untouched: record its nc_source_pk but DON'T put it in
            # po_id_by_ncpk — the line loop below then writes nothing for it, so
            # the data the 3-way match relied on is never rewritten. It goes in
            # locked_po_by_ncpk instead, which only the GR loop reads, and only
            # to ADD an arrival that is not mirrored yet.
            consumed_pks.add(po["nc_source_pk"])
            locked_po_by_ncpk[po["nc_source_pk"]] = (row[0], row[1])
            counts["skipped_consumed"] += 1
            continue
        if row:
            pid, current_number = row
            # Keep whatever number this row already owns when the ERP number is
            # held by somebody else: the row may BE a renamed duplicate, and
            # putting the ERP number back would rename a document under its
            # readers and violate UNIQUE(number) against the order that holds it.
            number = (po["number"] if not _number_conflict(cur, po["number"], po["nc_source_pk"])
                      else current_number)
            # buyer_notes / incoterms / buyer_edited_at here, and sample /
            # supplier_item_id on the line UPDATE below, are human-owned: NC has
            # no source for them, so they are deliberately absent from these
            # column lists. Never add them — a sync would silently erase work a
            # buyer did by hand.
            # NC's own subtotal plus whatever the buyer added. Note this is
            # NC's FRESH figure, never the stored one — adding the manual term
            # to a subtotal that already contained it would compound the charge
            # on every single sync.
            subtotal = Decimal(po["subtotal"]) + Decimal(manual_by_po.get(pid, 0))
            cur.execute("select tax_rate from purchase_orders "
                        "where id=%s and buyer_edited_at is not null", (pid,))
            edited = cur.fetchone()
            if edited is None:
                tax_rate = po["tax_rate"]
                tax_amount = (subtotal * Decimal(po["tax_rate"])).quantize(Decimal("0.01"))
                total = subtotal + tax_amount
            else:
                # A buyer set this rate by hand (PATCH /po/{id}/imported-details).
                # Keep it, but re-derive the money from NC's fresh subtotal —
                # simply skipping the columns would leave subtotal + tax != total
                # whenever NC changed the line amounts.
                tax_rate = edited[0]
                tax_amount = (subtotal * Decimal(tax_rate)).quantize(
                    Decimal("0.01"))
                total = subtotal + tax_amount
            cur.execute("update purchase_orders set number=%s,title=%s,status=%s,currency=%s,"
                        "subtotal=%s,tax_rate=%s,tax_amount=%s,total=%s,"
                        "vendor_id=%s,vendor_name=%s,notes=%s,updated_at=now() where id=%s",
                        (number, po["title"], po["status"], po["currency"],
                         subtotal, tax_rate, tax_amount, total,
                         po["vendor_id"], po["vendor_name"], po["notes"], pid))
        else:
            number = _free_number(cur, po["number"], po["nc_source_pk"], erp_numbers)
            if number is None:
                # Nothing free within the bound — fall back to the old behaviour
                # rather than loop. Skipping the order and ALL its children keeps
                # the run from aborting on UNIQUE(number); it is reported, not
                # swallowed.
                consumed_pks.add(po["nc_source_pk"])
                counts["skipped_number_collision"] += 1
                collisions.append(po["number"])
                continue
            if number != po["number"]:
                # Somebody else holds the ERP number: another NC order that
                # genuinely carries the same vbillcode, or a PMS-imported PO.
                # Either way this order is mirrored under a name of its own — the
                # holder is never rewritten.
                counts["renamed_number_collision"] += 1
                renames.append(f"{po['number']} -> {number}")
            pid = uuid.uuid4()
            cur.execute(
                "insert into purchase_orders (id,number,title,type,status,currency,subtotal,"
                "tax_rate,tax_amount,total,vendor_id,vendor_name,is_prepaid,approval_step_idx,"
                "pr_id,created_by,place_order_method,place_order_reference,source,nc_source_pk,"
                "notes,created_at,updated_at) values (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,false,0,"
                "NULL,%s,'nc',%s,'nc',%s,%s,coalesce(%s::timestamptz, now()),now())",
                (pid, number, po["title"], po["status"], po["currency"],
                 po["subtotal"], po["tax_rate"], po["tax_amount"], po["total"],
                 po["vendor_id"], po["vendor_name"], system_user_id,
                 po["place_order_reference"], po["nc_source_pk"], po["notes"],
                 po.get("created_at")))
        po_id_by_ncpk[po["nc_source_pk"]] = pid
        counts["pos_upserted"] += 1

    for ln in payload["order_lines"]:
        _beat()
        if ln["po_nc_pk"] in consumed_pks:   # consumed parent — never touch its lines
            locked = locked_po_by_ncpk.get(ln["po_nc_pk"])
            if locked is not None:
                # Read-only: a new arrival's lines need the PO line they belong
                # to. A line NC added after the invoice is not mirrored (the
                # lines are locked), so its arrival lines carry no po_line_id.
                cur.execute("select id from po_line_items where nc_source_pk=%s "
                            "and po_id=%s", (ln["nc_source_pk"], locked[0]))
                found = cur.fetchone()
                if found:
                    po_line_id_by_ncpk[ln["nc_source_pk"]] = found[0]
            continue
        pid = po_id_by_ncpk.get(ln["po_nc_pk"])
        if pid is None:      # parent skipped (no-vendor / not in this batch)
            continue
        cur.execute("select id from po_line_items where nc_source_pk=%s", (ln["nc_source_pk"],))
        row = cur.fetchone()
        if row:
            lid = row[0]
            # supplier_item_id and sample are omitted on purpose — see the note
            # on the PO UPDATE above.
            # planned_arrival_date is on the UPDATE too, not just the INSERT:
            # every NC line already exists, so an insert-only column would stay
            # null forever on exactly the rows the feature is for.
            cur.execute("update po_line_items set description=%s,material_id=%s,qty=%s,unit=%s,"
                        "unit_price=%s,line_total=%s,received_qty=%s,"
                        "planned_arrival_date=%s,sort_order=%s where id=%s",
                        (ln["description"], ln["material_id"], ln["qty"], ln["unit"],
                         ln["unit_price"], ln["line_total"], ln["received_qty"],
                         ln["planned_arrival_date"], ln["sort_order"], lid))
        else:
            lid = uuid.uuid4()
            cur.execute(
                "insert into po_line_items (id,po_id,description,material_id,qty,unit,unit_price,"
                "line_total,received_qty,planned_arrival_date,sort_order,nc_source_pk) "
                "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (lid, pid, ln["description"], ln["material_id"], ln["qty"], ln["unit"],
                 ln["unit_price"], ln["line_total"], ln["received_qty"],
                 ln["planned_arrival_date"], ln["sort_order"], ln["nc_source_pk"]))
        po_line_id_by_ncpk[ln["nc_source_pk"]] = lid
        counts["po_lines_upserted"] += 1

    # The PO lines each arrival covers, for the hand-made-receipt check and the
    # invoice link on an invoiced PO.
    po_line_pks_by_gr: dict = {}
    for gl in payload["gr_lines"]:
        po_line_pks_by_gr.setdefault(gl["gr_nc_pk"], set()).add(gl["po_line_nc_pk"])

    for gr in payload["grs"]:
        _beat()
        locked = locked_po_by_ncpk.get(gr["po_nc_pk"])
        if locked is None and gr["po_nc_pk"] in consumed_pks:
            continue        # parent skipped for want of a free document number
        pid = locked[0] if locked is not None else po_id_by_ncpk.get(gr["po_nc_pk"])
        if pid is None:
            continue
        cur.execute("select id from goods_receipts where nc_source_pk=%s and source='nc'",
                    (gr["nc_source_pk"],))
        row = cur.fetchone()
        if row:
            if locked is not None:
                # Already mirrored on an invoiced PO: the receipt stays exactly
                # as it is. Not mapped, so the line loop adds nothing to it.
                continue
            gid = row[0]
        else:
            covered = {po_line_id_by_ncpk[pk]
                       for pk in po_line_pks_by_gr.get(gr["nc_source_pk"], ())
                       if pk in po_line_id_by_ncpk}
            if locked is not None:
                hand_made = _hand_made_receipts_on(cur, pid, covered)
                if hand_made:
                    held_arrivals.append({
                        "po_number": locked[1], "po_nc_pk": gr["po_nc_pk"],
                        "arrival": gr["title"], "hand_made": hand_made})
                    held_po_pks.add(gr["po_nc_pk"])
                    continue
            gr_number = _free_gr_number(cur, gr["number"])
            if gr_number is None:
                counts["skipped_gr_number_collision"] += 1
                gr_collisions.append(gr["number"])
                continue
            if gr_number != gr["number"]:
                gr_renames.append(f"{gr['number']} -> {gr_number}")
            gid = uuid.uuid4()
            cur.execute("select number, vendor_id, vendor_name, currency from purchase_orders where id=%s", (pid,))
            _num, vid, vname, ccy = cur.fetchone()
            # NC arrivals are already-received goods: mirror as a fully collected
            # GR with the whole receipt lifecycle timestamped from the NC arrival
            # date (avoids null acknowledged/collected fields in the UI).
            rat = gr.get("received_at")
            cur.execute(
                "insert into goods_receipts (id,number,title,po_id,po_number,pr_id,vendor_id,"
                "vendor_name,gr_type,procurement_type,currency,status,notes,"
                "received_at,received_by,acknowledged_at,acknowledged_by,collected_at,collected_by,"
                "created_by,source,nc_source_pk,created_at,updated_at) "
                "values (%s,%s,%s,%s,%s,NULL,%s,%s,'physical',1,%s,%s,%s,"
                "%s,'NC ERP',%s,'NC ERP',%s,'NC ERP',%s,'nc',%s,coalesce(%s::timestamptz, now()),now())",
                (gid, gr_number, gr["title"], pid, _num, vid, vname, ccy, gr["status"],
                 gr.get("notes"), rat, rat, rat, system_user_id, gr["nc_source_pk"], rat))
            counts["grs_upserted"] += 1
            if locked is not None:
                new_receipts_by_locked_po.setdefault(pid, []).append((gid, covered))
        gr_id_by_ncpk[gr["nc_source_pk"]] = gid

    for gl in payload["gr_lines"]:
        _beat()
        gid = gr_id_by_ncpk.get(gl["gr_nc_pk"])
        if gid is None:
            continue
        cur.execute("select id from gr_line_items where nc_source_pk=%s", (gl["nc_source_pk"],))
        if cur.fetchone():
            continue
        plid = po_line_id_by_ncpk.get(gl["po_line_nc_pk"])
        cur.execute(
            "insert into gr_line_items (id,gr_id,po_line_id,description,material_id,qty_ordered,"
            "qty_received,unit,unit_price,line_total,condition,sort_order,nc_source_pk) "
            "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'good',%s,%s)",
            (uuid.uuid4(), gid, plid, gl["description"], gl["material_id"], gl["qty_ordered"],
             gl["qty_received"], gl.get("unit") or "EA", gl["unit_price"],
             gl["line_total"], gl["sort_order"],
             gl["nc_source_pk"]))
        counts["gr_lines_upserted"] += 1

    # After the lines are in: the recount and the invoice value both read them.
    for locked_po_id, new_receipts in new_receipts_by_locked_po.items():
        _sync_locked_po_receipts(cur, locked_po_id, new_receipts)

    if gr_renames:
        print(f"[nc_purchase_sync] mirrored {len(gr_renames)} arrival(s) under a "
              f"suffixed GR number (the number was already held): {gr_renames[:20]}",
              flush=True)
    if gr_collisions:
        print(f"[nc_purchase_sync] skipped {len(gr_collisions)} arrival(s): no free "
              f"GR number: {gr_collisions[:20]}", flush=True)
    if held_arrivals:
        print(f"[nc_purchase_sync] held {len(held_arrivals)} arrival(s) on invoiced "
              f"PO(s) that already carry a hand-made receipt for the same line: "
              f"{[(h['po_number'], h['arrival']) for h in held_arrivals[:20]]}", flush=True)
    if renames:
        print(f"[nc_purchase_sync] mirrored {len(renames)} PO(s) under a suffixed "
              f"number (the ERP number was already held): {renames[:20]}", flush=True)
    if collisions:
        print(f"[nc_purchase_sync] skipped {len(collisions)} PO(s): no free document "
              f"number within {_MAX_NUMBER_SUFFIX} suffixes: {collisions[:20]}", flush=True)
    # The document numbers behind skipped_number_collision, so the run can raise
    # an Admin task naming them instead of leaving a bare count in a log line.
    counts["collision_numbers"] = collisions
    # Which NC orders this run actually WROTE. A standing re-fetch request is
    # only settled by one of these: an order that reached the batch but was
    # dropped on the way in (no vendor, no free number) has not come back, and
    # its request has to survive to the next run.
    counts["upserted_po_pks"] = list(po_id_by_ncpk)
    # Arrivals this run would not mirror onto an invoiced PO because a hand-made
    # receipt already covers the same line — for the Admin task and the standing
    # re-fetch request that keeps the order in front of the sync until then.
    counts["held_arrivals"] = held_arrivals
    # The invoiced POs whose arrivals this run has brought fully up to date.
    # They are never in upserted_po_pks (nothing on the PO itself is written),
    # so a re-fetch request naming one needs this to be settled.
    counts["arrivals_synced_po_pks"] = sorted(
        pk for pk in locked_po_by_ncpk if pk not in held_po_pks)
    return counts
