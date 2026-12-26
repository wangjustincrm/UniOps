"""Tests for the NC purchase idempotent writer + sync orchestration (Task 4).

Schema-smoke test (`test_provenance_columns_exist`) is metadata-only. The rest
run against the real epms_test schema over psycopg2 (fixtures in conftest.py):
writer.upsert idempotency + consumed-doc guard, and service single-flight /
end-to-end / full-reload orchestration.
"""
import uuid
from datetime import date
from decimal import Decimal

import psycopg2
import pytest
from sqlalchemy import inspect  # noqa: F401 (kept: original smoke test import)

from app.db.base import Base


def test_provenance_columns_exist():
    po = Base.metadata.tables["purchase_orders"]
    assert "source" in po.c and "nc_source_pk" in po.c
    gr = Base.metadata.tables["goods_receipts"]
    assert "source" in gr.c and "nc_source_pk" in gr.c
    assert "nc_source_pk" in Base.metadata.tables["po_line_items"].c
    assert "nc_source_pk" in Base.metadata.tables["gr_line_items"].c
    assert "nc_purchase_sync_runs" in Base.metadata.tables


# ── transform-shaped helpers ─────────────────────────────────────────────────

def _mini_payload(seeded_vendor):
    """1 order (O1) + 1 line (OL1) + 1 GR (A1:O1) + 1 gr line (AL1). Mirrors the
    keys transform.transform() emits."""
    vid, vname = seeded_vendor
    return {
        "orders": [{
            "nc_source_pk": "O1", "number": "PO-NC-O1", "title": "PO-NC-O1",
            "type": 1, "status": "issued", "source": "nc", "currency": "CAD",
            "total": Decimal("100.00"), "subtotal": Decimal("0"),
            "tax_rate": Decimal("0"), "tax_amount": Decimal("0"),
            "vendor_id": vid, "vendor_name": vname, "pr_id": None,
            "place_order_method": "nc", "place_order_reference": "PO-NC-O1",
            "notes": "nc order",
        }],
        "order_lines": [{
            "nc_source_pk": "OL1", "po_nc_pk": "O1", "material_id": "MAT-1",
            "description": "Widget", "qty": Decimal("10"), "unit": "EA",
            "unit_price": Decimal("10.00"), "line_total": Decimal("100.00"),
            "received_qty": Decimal("10"),
            # Always present on a transformed line -- the writer indexes it
            # strictly on purpose, so a transform that ever stopped setting it
            # fails loudly instead of writing NULL on every row.
            "planned_arrival_date": date(2026, 5, 5),
            "sort_order": 1,
        }],
        "grs": [{
            "nc_source_pk": "A1:O1", "po_nc_pk": "O1", "number": "GR-NC-A1",
            "title": "GR-NC-A1", "gr_type": "physical", "procurement_type": 1,
            "status": "confirmed", "source": "nc",
        }],
        "gr_lines": [{
            "nc_source_pk": "AL1", "gr_nc_pk": "A1:O1", "po_line_nc_pk": "OL1",
            "material_id": "MAT-1", "description": "Widget",
            "qty_ordered": Decimal("0"), "qty_received": Decimal("10"),
            "unit_price": Decimal("10.00"), "line_total": Decimal("100.00"),
            "sort_order": 1,
        }],
        "skipped_no_vendor": [],
    }


def _attach_matched_invoice(cur, nc_pk):
    """Insert a matched invoice (status='matched', gr_id set) against the
    mirrored NC PO, making writer._po_consumed() return True."""
    cur.execute("select id, vendor_id, vendor_name from purchase_orders "
                "where nc_source_pk=%s and source='nc'", (nc_pk,))
    po_id, vid, vname = cur.fetchone()
    cur.execute("select id from goods_receipts where source='nc' and po_id=%s "
                "order by number limit 1", (po_id,))
    gr_id = cur.fetchone()[0]
    cur.execute("select id from users where email=%s", ("nc-sync@epms.local",))
    uid = cur.fetchone()[0]
    cur.execute(
        "insert into invoices (id, internal_ref, vendor_invoice_number, vendor_id, "
        " vendor_name, amount, tax_amount, total_amount, currency, invoice_date, "
        " due_date, status, line_items, uploaded_by, po_id, gr_id) "
        "values (%s,%s,%s,%s,%s,%s,0,%s,'CAD', current_date, current_date, "
        " 'matched', '[]'::jsonb, %s, %s, %s)",
        (uuid.uuid4(), f"INV-{nc_pk}", "VINV-1", vid, vname, Decimal("100"),
         Decimal("100"), uid, po_id, gr_id))


def _attach_invoice_with_status(cur, nc_pk, status):
    """Attach an invoice in a downstream payment-flow status (e.g. 'paid',
    'partially_paid') with a gr_id set — as it would look once payment executed.
    The old matched-only guard (status='matched' AND gr_id) would treat these as
    NOT consumed and let an incremental upsert overwrite a PO a payment was built
    on; the broadened ANY-invoice guard must freeze them."""
    cur.execute("select id, vendor_id, vendor_name from purchase_orders "
                "where nc_source_pk=%s and source='nc'", (nc_pk,))
    po_id, vid, vname = cur.fetchone()
    cur.execute("select id from goods_receipts where source='nc' and po_id=%s "
                "order by number limit 1", (po_id,))
    gr_id = cur.fetchone()[0]
    cur.execute("select id from users where email=%s", ("nc-sync@epms.local",))
    uid = cur.fetchone()[0]
    cur.execute(
        "insert into invoices (id, internal_ref, vendor_invoice_number, vendor_id, "
        " vendor_name, amount, tax_amount, total_amount, currency, invoice_date, "
        " due_date, status, line_items, uploaded_by, po_id, gr_id) "
        "values (%s,%s,%s,%s,%s,%s,0,%s,'CAD', current_date, current_date, "
        " %s, '[]'::jsonb, %s, %s, %s)",
        (uuid.uuid4(), f"INV-{status}-{nc_pk}", f"VINV-{status}", vid, vname,
         Decimal("100"), Decimal("100"), status, uid, po_id, gr_id))


def _attach_unmatched_invoice(cur, nc_pk):
    """An invoice that references the NC PO but is NOT consumed (unmatched, no
    gr_id) — invoices.po_id is ON DELETE RESTRICT, so a full reload must still
    preserve this PO or the DELETE would FK-fail."""
    cur.execute("select id, vendor_id, vendor_name from purchase_orders "
                "where nc_source_pk=%s and source='nc'", (nc_pk,))
    po_id, vid, vname = cur.fetchone()
    cur.execute("select id from users where email=%s", ("nc-sync@epms.local",))
    uid = cur.fetchone()[0]
    cur.execute(
        "insert into invoices (id, internal_ref, vendor_invoice_number, vendor_id, "
        " vendor_name, amount, tax_amount, total_amount, currency, invoice_date, "
        " due_date, status, line_items, uploaded_by, po_id) "
        "values (%s,%s,%s,%s,%s,%s,0,%s,'CAD', current_date, current_date, "
        " 'unmatched', '[]'::jsonb, %s, %s)",
        (uuid.uuid4(), f"INVU-{nc_pk}", "VINV-2", vid, vname, Decimal("50"),
         Decimal("50"), uid, po_id))


# ── writer.upsert ────────────────────────────────────────────────────────────

def test_upsert_inserts_po_and_gr(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    counts = writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    assert counts["pos_upserted"] == 1 and counts["grs_upserted"] == 1
    pg_cur.execute("select status, type, source from purchase_orders "
                   "where nc_source_pk='O1'")
    assert pg_cur.fetchone() == ("issued", 1, "nc")


def test_upsert_is_idempotent(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    pg_cur.execute("select count(*) from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone()[0] == 1
    pg_cur.execute("select count(*) from gr_line_items l join goods_receipts g "
                   "on g.id=l.gr_id where g.nc_source_pk='A1:O1'")
    assert pg_cur.fetchone()[0] == 1


def test_planned_arrival_date_lands_on_insert_and_is_refreshed_on_update(
    pg_cur, seeded_vendor, system_user_id,
):
    """The whole point of the column is the lines that ALREADY exist: every open
    raw-material PO line was synced before this column did, so an insert-only
    write would leave all 87 of them null forever. The second upsert here takes
    the UPDATE branch, with a different date, and must move the stored value.
    """
    from app.services.nc_purchase_sync import writer

    payload = _mini_payload(seeded_vendor)
    writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select planned_arrival_date from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone()[0] == date(2026, 5, 5), "insert path did not carry the date"

    moved = _mini_payload(seeded_vendor)
    moved["order_lines"][0]["planned_arrival_date"] = date(2026, 9, 30)
    writer.upsert(pg_cur, moved, system_user_id)
    pg_cur.execute("select planned_arrival_date from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone()[0] == date(2026, 9, 30), "update path did not refresh the date"


def test_planned_arrival_date_of_none_is_stored_as_null(pg_cur, seeded_vendor, system_user_id):
    """A UniOps-native line, or an NC line the ERP left blank, must store NULL
    rather than anything that reads as a real arrival date."""
    from app.services.nc_purchase_sync import writer

    payload = _mini_payload(seeded_vendor)
    payload["order_lines"][0]["planned_arrival_date"] = None
    writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select planned_arrival_date from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone()[0] is None


def test_gr_line_resolves_po_line_id(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    pg_cur.execute("select l.po_line_id from gr_line_items l "
                   "join goods_receipts g on g.id=l.gr_id where g.nc_source_pk='A1:O1'")
    assert pg_cur.fetchone()[0] is not None


def test_upsert_skips_consumed_po(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    # Second run tries to rewrite BOTH the header total AND the line qty/price —
    # a consumed PO must leave header and children untouched.
    payload = _mini_payload(seeded_vendor)
    payload["orders"][0]["total"] = Decimal("999")
    payload["order_lines"][0]["qty"] = Decimal("555")
    payload["order_lines"][0]["unit_price"] = Decimal("777")
    counts = writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select total from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone()[0] != Decimal("999")     # header not overwritten
    pg_cur.execute("select qty, unit_price from po_line_items where nc_source_pk='OL1'")
    qty, unit_price = pg_cur.fetchone()
    assert qty == Decimal("10.0000") and unit_price == Decimal("10.00")   # children untouched
    assert counts["skipped_consumed"] >= 1


@pytest.mark.parametrize("status", ["paid", "partially_paid"])
def test_upsert_skips_po_in_payment_flow(pg_cur, seeded_vendor, system_user_id, status):
    """Once payment executes, the invoice moves matched -> partially_paid -> paid.
    A PAID/PARTIALLY-PAID NC PO must stay frozen against re-sync overwrite — the
    old matched-only guard let an incremental upsert rewrite its header/lines,
    corrupting data a payment was built on."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_invoice_with_status(pg_cur, "O1", status)
    payload = _mini_payload(seeded_vendor)
    payload["orders"][0]["total"] = Decimal("999")
    payload["order_lines"][0]["qty"] = Decimal("555")
    payload["order_lines"][0]["unit_price"] = Decimal("777")
    counts = writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select total from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone()[0] != Decimal("999")     # header not overwritten
    pg_cur.execute("select qty, unit_price from po_line_items where nc_source_pk='OL1'")
    qty, unit_price = pg_cur.fetchone()
    assert qty == Decimal("10.0000") and unit_price == Decimal("10.00")   # children untouched
    assert counts["skipped_consumed"] >= 1


# ── new arrivals on an invoiced (locked) PO ──────────────────────────────────
#
# PO-057-2608-02: NC booked arrival DH2026121100024445 after the PO had an
# invoice, and the mirror never showed it. The lock used to cover the whole PO;
# it now covers the header, the lines' price / quantity and the receipts already
# mirrored — a NEW arrival still comes over and the received quantity follows.

def _payload_with_second_arrival(seeded_vendor, *, gr_number="GR-NC-A2"):
    """The mini payload as NC reports it AFTER a second arrival (A2, 5 units on
    OL1) — and with the header / line money changed, which must still not land."""
    payload = _mini_payload(seeded_vendor)
    payload["orders"][0]["total"] = Decimal("999")
    payload["order_lines"][0]["qty"] = Decimal("555")
    payload["order_lines"][0]["unit_price"] = Decimal("777")
    payload["order_lines"][0]["received_qty"] = Decimal("15")
    payload["grs"].append({
        "nc_source_pk": "A2:O1", "po_nc_pk": "O1", "number": gr_number,
        "title": "GR-NC-A2", "gr_type": "physical", "procurement_type": 1,
        "status": "collected", "source": "nc",
    })
    payload["gr_lines"].append({
        "nc_source_pk": "AL2", "gr_nc_pk": "A2:O1", "po_line_nc_pk": "OL1",
        "material_id": "MAT-1", "description": "Widget",
        "qty_ordered": Decimal("0"), "qty_received": Decimal("5"),
        "unit_price": Decimal("10.00"), "line_total": Decimal("50.00"),
        "sort_order": 1,
    })
    return payload


def _received_qty(cur, line_pk="OL1"):
    cur.execute("select received_qty from po_line_items where nc_source_pk=%s", (line_pk,))
    return cur.fetchone()[0]


def _hand_made_gr(cur, nc_po_pk, *, number="GR-20261201-0001", qty=Decimal("5"),
                  on_po_line=True, status="collected"):
    """A receipt somebody recorded in UniOps (source NULL) against the mirrored PO."""
    cur.execute("select id, number, vendor_id, vendor_name from purchase_orders "
                "where nc_source_pk=%s and source='nc'", (nc_po_pk,))
    po_id, po_number, vid, vname = cur.fetchone()
    cur.execute("select id from po_line_items where po_id=%s limit 1", (po_id,))
    line_id = cur.fetchone()[0]
    cur.execute("select id from users where email=%s", ("nc-sync@epms.local",))
    uid = cur.fetchone()[0]
    gid = uuid.uuid4()
    cur.execute(
        "insert into goods_receipts (id,number,title,po_id,po_number,vendor_id,"
        "vendor_name,gr_type,procurement_type,currency,status,created_by,"
        "created_at,updated_at) values (%s,%s,%s,%s,%s,%s,%s,'physical',1,'CAD',"
        "%s,%s,now(),now())",
        (gid, number, number, po_id, po_number, vid, vname, status, uid))
    cur.execute(
        "insert into gr_line_items (id,gr_id,po_line_id,description,qty_ordered,"
        "qty_received,unit,unit_price,line_total,condition,sort_order) "
        "values (%s,%s,%s,'Widget',0,%s,'EA',10,%s,'good',1)",
        (uuid.uuid4(), gid, line_id if on_po_line else None, qty, qty * 10))
    return gid


def test_new_arrival_reaches_an_invoiced_po(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    pg_cur.execute("select total from purchase_orders where nc_source_pk='O1' and source='nc'")
    total_before = pg_cur.fetchone()[0]

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)

    pg_cur.execute("select g.status, l.qty_received, l.po_line_id is not null "
                   "from goods_receipts g join gr_line_items l on l.gr_id=g.id "
                   "where g.nc_source_pk='A2:O1' and g.source='nc'")
    assert pg_cur.fetchall() == [("collected", Decimal("5.0000"), True)]
    assert _received_qty(pg_cur) == Decimal("15")
    assert counts["grs_upserted"] == 1 and counts["gr_lines_upserted"] == 1
    # ...and the lock itself has not moved: header and line money stay.
    pg_cur.execute("select total from purchase_orders where nc_source_pk='O1' and source='nc'")
    assert pg_cur.fetchone()[0] == total_before != Decimal("999")
    pg_cur.execute("select qty, unit_price from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone() == (Decimal("10.0000"), Decimal("10.00"))
    assert counts["skipped_consumed"] == 1 and counts["pos_upserted"] == 0


def test_new_arrival_on_an_invoiced_po_is_idempotent(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor), system_user_id)

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)

    assert counts["grs_upserted"] == 0 and counts["gr_lines_upserted"] == 0
    pg_cur.execute("select count(*) from goods_receipts where source='nc' "
                   "and nc_source_pk in ('A1:O1', 'A2:O1')")
    assert pg_cur.fetchone()[0] == 2
    assert _received_qty(pg_cur) == Decimal("15")


def test_received_qty_on_an_invoiced_po_counts_what_gr_resync_counts(
        pg_cur, seeded_vendor, system_user_id):
    """Same basis as crud.gr.resync_po_received_qty: the receipts on the PO in a
    counted status, actual_qty before qty_received — not the figure NC sends.
    A receipt somebody cancelled here stays out of the total."""
    from app.crud.gr import COUNTED_GR_STATUSES
    from app.services.nc_purchase_sync import writer
    assert tuple(writer._COUNTED_GR_STATUSES) == tuple(COUNTED_GR_STATUSES)
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    pg_cur.execute("update goods_receipts set status='cancelled' where nc_source_pk='A1:O1'")

    writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor), system_user_id)

    assert _received_qty(pg_cur) == Decimal("5")      # A2 only; NC said 15
    pg_cur.execute("update gr_line_items set actual_qty=4 where nc_source_pk='AL2'")
    payload = _payload_with_second_arrival(seeded_vendor)
    payload["grs"].append({**payload["grs"][1], "nc_source_pk": "A3:O1", "number": "GR-NC-A3"})
    payload["gr_lines"].append({**payload["gr_lines"][1], "nc_source_pk": "AL3",
                                "gr_nc_pk": "A3:O1", "qty_received": Decimal("2")})
    writer.upsert(pg_cur, payload, system_user_id)
    assert _received_qty(pg_cur) == Decimal("6")      # 4 (actual) + 2


def test_receipts_already_on_an_invoiced_po_are_left_alone(pg_cur, seeded_vendor, system_user_id):
    """No new arrival: nothing on the PO moves — not the receipt NC has since
    edited, and not the received quantity NC now reports."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    payload = _mini_payload(seeded_vendor)
    payload["order_lines"][0]["received_qty"] = Decimal("99")
    payload["grs"][0]["status"] = "collected"
    payload["gr_lines"].append({**payload["gr_lines"][0], "nc_source_pk": "AL1b",
                                "qty_received": Decimal("89")})

    counts = writer.upsert(pg_cur, payload, system_user_id)

    pg_cur.execute("select g.status, count(l.id) from goods_receipts g "
                   "join gr_line_items l on l.gr_id=g.id "
                   "where g.nc_source_pk='A1:O1' group by g.status")
    assert pg_cur.fetchall() == [("confirmed", 1)]
    assert _received_qty(pg_cur) == Decimal("10")
    assert counts["grs_upserted"] == 0 and counts["gr_lines_upserted"] == 0


def test_new_arrival_is_linked_to_the_matched_invoice(pg_cur, seeded_vendor, system_user_id):
    """What crud.gr._autofill_gr_to_matched_invoices does for a receipt made by
    hand: without the link the read-side create_pa backfill (which needs
    invoice.gr_id) never fires and the 3-Way Match tab shows no receipt."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")            # holds A1 in gr_id, gr_ids NULL
    _attach_invoice_with_status(pg_cur, "O1", "paid")
    pg_cur.execute("update invoices set gr_id=null where internal_ref='INV-paid-O1'")
    pg_cur.execute("select id from purchase_orders where nc_source_pk='O1'")
    po_id = pg_cur.fetchone()[0]
    pg_cur.execute(
        "insert into tasks (id,type,priority,document_type,document_id,document_number,"
        "assigned_role,title,is_completed,created_at,updated_at) values "
        "(%s,'confirm_receipt','normal','po',%s,'PO-NC-O1','warehouse_staff','t',false,now(),now())",
        (uuid.uuid4(), po_id))

    writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor), system_user_id)

    pg_cur.execute("select id from goods_receipts where source='nc' "
                   "and nc_source_pk in ('A1:O1', 'A2:O1') order by number")
    a1, a2 = [r[0] for r in pg_cur.fetchall()]
    pg_cur.execute("select gr_id, gr_ids, gr_number, gr_value from invoices "
                   "where internal_ref='INV-O1'")
    gr_id, gr_ids, gr_number, gr_value = pg_cur.fetchone()
    assert gr_id == a1                               # the first receipt keeps the scalar
    assert gr_ids == [str(a1), str(a2)]
    assert gr_number == "GR-NC-A1, GR-NC-A2"
    assert gr_value == Decimal("150.00")
    # A paid invoice is settled history, as in the hand-made path.
    pg_cur.execute("select gr_id, gr_ids from invoices where internal_ref='INV-paid-O1'")
    assert pg_cur.fetchone() == (None, None)
    pg_cur.execute("select is_completed from tasks where type='confirm_receipt' "
                   "and document_id=%s", (po_id,))
    assert pg_cur.fetchone()[0] is True


def test_gr_number_already_taken_does_not_abort_the_run(pg_cur, seeded_vendor, system_user_id):
    """goods_receipts.number is UNIQUE: one colliding arrival used to be able to
    fail the whole run. It is mirrored under the next free suffix instead."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    pg_cur.execute("update goods_receipts set number='GR-NC-A2' where nc_source_pk='A1:O1'")

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)

    pg_cur.execute("select number, title from goods_receipts where nc_source_pk='A2:O1'")
    assert pg_cur.fetchone() == ("GR-NC-A2-2", "GR-NC-A2")
    assert counts["grs_upserted"] == 1


def test_gr_number_collision_on_an_open_po_is_suffixed_too(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    pg_cur.execute("update goods_receipts set number='GR-NC-A2' where nc_source_pk='A1:O1'")

    writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor), system_user_id)

    pg_cur.execute("select number from goods_receipts where nc_source_pk='A2:O1'")
    assert pg_cur.fetchone()[0] == "GR-NC-A2-2"


def test_arrival_is_held_while_a_hand_made_receipt_covers_the_same_line(
        pg_cur, seeded_vendor, system_user_id):
    """Someone who could not see the NC arrival may have recorded the delivery
    by hand. Mirroring the arrival on top would count the goods twice, so it is
    held and reported until a person settles which receipt stands."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    _hand_made_gr(pg_cur, "O1")
    before = _received_qty(pg_cur)

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)

    pg_cur.execute("select count(*) from goods_receipts where nc_source_pk='A2:O1'")
    assert pg_cur.fetchone()[0] == 0
    assert _received_qty(pg_cur) == before
    assert counts["held_arrivals"] == [
        {"po_number": "PO-NC-O1", "po_nc_pk": "O1", "arrival": "GR-NC-A2",
         "hand_made": ["GR-20261201-0001"]}]
    assert "O1" not in counts["arrivals_synced_po_pks"]


@pytest.mark.parametrize("status", ["cancelled", "rejected"])
def test_a_dead_hand_made_receipt_does_not_hold_the_arrival(
        pg_cur, seeded_vendor, system_user_id, status):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    _hand_made_gr(pg_cur, "O1", status=status)

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)

    assert counts["grs_upserted"] == 1 and counts["held_arrivals"] == []
    assert _received_qty(pg_cur) == Decimal("15")


def test_an_invoiced_po_whose_arrivals_were_read_answers_its_refetch_request(
        pg_cur, seeded_vendor, system_user_id):
    """Arrivals NC booked before this rule existed sit behind the watermark; a
    standing re-fetch request is what brings them in. A locked PO is never in
    upserted_po_pks, so without its own signal the request would retry forever."""
    from app.services.nc_purchase_sync import service, writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    pg_cur.execute("insert into nc_purchase_refetch_requests "
                   "(id, nc_source_pk, po_number, reason, created_at, updated_at) "
                   "values (%s,'O1','PO-NC-O1','test',now(),now())", (uuid.uuid4(),))

    counts = writer.upsert(pg_cur, _payload_with_second_arrival(seeded_vendor),
                           system_user_id)
    assert counts["upserted_po_pks"] == [] and counts["arrivals_synced_po_pks"] == ["O1"]
    service.settle_refetch_requests(
        pg_cur, ["O1"], set(counts["upserted_po_pks"]), {"O1"},
        arrivals_synced_pks=set(counts["arrivals_synced_po_pks"]))

    pg_cur.execute("select fulfilled_at is not null, outcome from "
                   "nc_purchase_refetch_requests where nc_source_pk='O1'")
    assert pg_cur.fetchone() == (True, "arrivals_synced")


def test_upsert_heartbeat_called_during_write(pg_cur, seeded_vendor, system_user_id):
    """FIX 3: upsert invokes the heartbeat callable so a long full load can refresh
    its run row and dodge the stale sweep. Threshold is every ~500 rows, so force a
    payload past it and assert the callback fired."""
    from app.services.nc_purchase_sync import writer
    payload = _mini_payload(seeded_vendor)
    base_line = payload["order_lines"][0]
    payload["order_lines"] = [
        {**base_line, "nc_source_pk": f"OL{i}", "sort_order": i} for i in range(600)
    ]
    beats = []
    writer.upsert(pg_cur, payload, system_user_id, heartbeat=lambda: beats.append(1))
    assert len(beats) >= 1


def test_upsert_persists_realistic_composite_gr_key(pg_cur, seeded_vendor, system_user_id):
    """GR nc_source_pk is transform's "{arr_pk}:{ord_pk}" — ~41 chars on real
    20-char NC pks. Must persist without truncation (fails against String(20))."""
    from app.services.nc_purchase_sync import writer
    long_pk = "1001A1100000003CIP7S:1001A1100000003CGZLN"   # 41 chars, two 20-char pks
    assert len(long_pk) == 41
    payload = _mini_payload(seeded_vendor)
    payload["grs"][0]["nc_source_pk"] = long_pk
    payload["gr_lines"][0]["gr_nc_pk"] = long_pk
    writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select nc_source_pk from goods_receipts "
                   "where source='nc' and nc_source_pk=%s", (long_pk,))
    row = pg_cur.fetchone()
    assert row is not None and row[0] == long_pk     # no truncation


# ── service orchestration ────────────────────────────────────────────────────

def _empty_raw():
    return {"orders": [], "order_lines": [], "arrivals": [], "arrival_lines": [],
            "suppliers": {}, "materials": {}, "uoms": {}, "currencies": {},
            "max_modifiedtime": None}


def _raw_fetch(max_mt="2026-08-01 10:00:00"):
    """A reader.fetch_nc(cutover, watermark, refetch_pks)-shaped fake yielding O1/OL1/A1/AL1
    for a supplier whose ERP code (0000415) matches seeded_vendor."""
    def fetch(cutover, watermark, refetch_pks=None):
        return {
            "orders": [{"pk_order": "O1", "vbillcode": "PO-NC-O1", "pk_supplier": "SUP1",
                        "corigcurrencyid": "C1", "ntotalorigmny": Decimal("100"),
                        "vmemo": "memo", "vtrantypecode": "21-Cxx-CRM01"}],
            "order_lines": [{"pk_order_b": "OL1", "pk_order": "O1", "crowno": "1",
                             "pk_material": "M1", "vvendinventoryname": "Widget",
                             "castunitid": "U1", "nastnum": Decimal("10"),
                             "norigtaxprice": Decimal("10"), "norigtaxmny": Decimal("100")}],
            "arrivals": [{"pk_arriveorder": "A1", "vbillcode": "GR-NC-A1"}],
            "arrival_lines": [{"pk_arriveorder_b": "AL1", "pk_arriveorder": "A1",
                               "pk_order": "O1", "pk_order_b": "OL1", "crowno": "1",
                               "pk_material": "M1", "nastnum": Decimal("10"),
                               "norigtaxprice": Decimal("10"), "norigtaxmny": Decimal("100")}],
            "suppliers": {"SUP1": "0000415"},
            "materials": {"M1": ("MAT-1", "Widget")},
            "uoms": {"U1": "EA"}, "currencies": {"C1": "CAD"},
            "max_modifiedtime": max_mt,
        }
    return fetch


def _raw_fetch_unknown_supplier():
    """Same shape as _raw_fetch, but the order's ERP supplier has no vendor —
    the exact condition that silently dropped PO-029-2609-01 in production."""
    def fetch(cutover, watermark, refetch_pks=None):
        raw = _raw_fetch()(cutover, watermark)
        raw["suppliers"] = {"SUP1": "9999999"}
        raw["supplier_names"] = {"9999999": "Independent Chemical"}
        # A change time on the order, so the run has something to hold the
        # watermark at (reader.changed_at reads these columns).
        raw["orders"][0]["taudittime"] = "2026-08-01 08:00:00"
        return raw
    return fetch


def test_start_run_rejects_concurrent(system_user_id, test_pg_dsn, clean_nc_sync_runs):
    from app.services.nc_purchase_sync import service
    rid = service.start_run("incremental", system_user_id,
                            fetch=lambda *a, **k: _empty_raw(),
                            pg_dsn=test_pg_dsn, run_worker=False)
    assert rid is not None
    with pytest.raises(service.SyncAlreadyRunning):
        service.start_run("incremental", system_user_id,
                          fetch=lambda *a, **k: _empty_raw(),
                          pg_dsn=test_pg_dsn, run_worker=False)


@pytest.fixture
def committed_nc_env(test_engine, test_pg_dsn):
    """Committed (not transactional) vendor + system user, so service worker
    connections — which open their own psycopg2 connection — can see them.
    Wipes all NC purchase data + this vendor + runs before and after."""
    dsn = test_pg_dsn
    con = psycopg2.connect(dsn); con.autocommit = True
    cur = con.cursor()

    def _wipe():
        cur.execute("delete from invoices where po_id in "
                    "(select id from purchase_orders where source='nc')")
        cur.execute("delete from goods_receipts where source='nc'")
        cur.execute("delete from purchase_orders where source='nc'")
        cur.execute("delete from business_partners where erp_id='0000415'")
        cur.execute("delete from tasks where document_type='nc_sync'")
        cur.execute("truncate nc_purchase_sync_runs")

    _wipe()
    vid = uuid.uuid4()
    cur.execute(
        "insert into business_partners "
        "(id, code, erp_id, name, category, contact_name, contact_email, "
        " payment_terms, currency, is_active, is_supplier, is_customer) "
        "values (%s,%s,%s,%s,%s,%s,%s,'net30','CAD',true,true,false)",
        (vid, "NCV-0000415", "0000415", "NC Vendor 415", "supplier",
         "NC Contact", "nc-vendor@example.com"))
    from app.services.nc_purchase_sync import writer
    uid = writer.ensure_system_user_sync(cur)
    yield dsn, vid, "NC Vendor 415", uid, con
    _wipe()
    con.close()


def test_run_worker_puts_an_unimportable_order_in_the_admin_inbox(committed_nc_env):
    """End-to-end wiring: a run that skips an order for a missing vendor leaves
    an Admin task naming it. Nothing else in the product says the order was
    dropped — the run row only carries a count."""
    from app.services.nc_purchase_sync import error_tasks, service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch_unknown_supplier(),
                      pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    cur.execute("select count(*) from purchase_orders where nc_source_pk='O1'")
    assert cur.fetchone()[0] == 0, "precondition: the order was NOT imported"
    cur.execute("select type, assigned_role, title from tasks "
                "where document_type=%s and document_number='PO-NC-O1' "
                "and is_completed is false", (error_tasks.DOC_TYPE,))
    rows = cur.fetchall()
    assert len(rows) == 1
    assert rows[0][0] == error_tasks.VENDOR_TASK and rows[0][1] == "system_admin"
    assert "9999999" in rows[0][2]
    # And the run does NOT step over the order it dropped: the watermark stays
    # at that order's change time instead of advancing to the payload's max, so
    # the next run reads it again once the vendor exists.
    cur.execute("select watermark_to from nc_purchase_sync_runs "
                "where status='success' order by started_at desc limit 1")
    assert cur.fetchone()[0] == "2026-08-01 08:00:00"


def test_run_worker_incremental_end_to_end(committed_nc_env):
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    rid = service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn,
                            run_worker=True)
    cur = con.cursor()
    cur.execute("select status, source from purchase_orders where nc_source_pk='O1'")
    assert cur.fetchone() == ("issued", "nc")
    cur.execute("select count(*) from goods_receipts where source='nc'")
    assert cur.fetchone()[0] == 1
    cur.execute("select status, watermark_to, pos_upserted, grs_upserted "
                "from nc_purchase_sync_runs where id=%s", (rid,))
    status, wm, pos, grs = cur.fetchone()
    assert status == "success"
    assert wm == "2026-08-01 10:00:00"
    assert pos == 1 and grs == 1


def test_full_reload_preserves_consumed_po(committed_nc_env):
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    _attach_matched_invoice(con.cursor(), "O1")     # committed (autocommit conn)

    rid = service.start_run("full", uid, fetch=_raw_fetch("2026-08-02 09:00:00"),
                            pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    cur.execute("select count(*) from purchase_orders where nc_source_pk='O1'")
    assert cur.fetchone()[0] == 1     # consumed PO survived the full reload
    cur.execute("select status, skipped_consumed from nc_purchase_sync_runs where id=%s", (rid,))
    status, skipped = cur.fetchone()
    assert status == "success"
    assert skipped >= 1


def test_full_reload_preserves_invoice_linked_po(committed_nc_env):
    """A NC PO referenced by a NON-consumed invoice (unmatched, no gr) must also
    survive a full reload — invoices.po_id is ON DELETE RESTRICT, so deleting it
    would abort the run. The run succeeds and the PO is kept."""
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    _attach_unmatched_invoice(con.cursor(), "O1")     # invoice-linked but NOT consumed

    rid = service.start_run("full", uid, fetch=_raw_fetch("2026-08-03 09:00:00"),
                            pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    cur.execute("select count(*) from purchase_orders where nc_source_pk='O1'")
    assert cur.fetchone()[0] == 1     # kept despite non-matched invoice; run didn't FK-fail
    cur.execute("select status, skipped_consumed from nc_purchase_sync_runs where id=%s", (rid,))
    status, skipped = cur.fetchone()
    assert status == "success"
    assert skipped >= 1


# ── buyer-edited data survives re-sync ───────────────────────────────────────

def test_upsert_preserves_buyer_details_and_manual_tax(pg_cur, seeded_vendor, system_user_id):
    """A PO whose buyer_edited_at is set keeps its hand-entered columns and its
    hand-set tax rate. The money is re-derived from NC's new subtotal so the
    header still satisfies subtotal + tax_amount == total."""
    from app.services.nc_purchase_sync import writer
    payload = _mini_payload(seeded_vendor)
    writer.upsert(pg_cur, payload, system_user_id)

    pg_cur.execute(
        "update purchase_orders set buyer_notes=%s, incoterms=%s, tax_rate=%s, "
        "buyer_edited_at=now() where nc_source_pk='O1'",
        ("Ship in one lot", "FOB Shanghai", Decimal("0.13")))
    pg_cur.execute(
        "update po_line_items set supplier_item_id=%s, sample=%s where nc_source_pk='OL1'",
        ("SKU-9", "500 g"))

    # NC re-sends the order with a bigger subtotal and its own zero tax.
    payload["orders"][0]["subtotal"] = Decimal("200.00")
    payload["orders"][0]["tax_rate"] = Decimal("0")
    payload["orders"][0]["tax_amount"] = Decimal("0")
    payload["orders"][0]["total"] = Decimal("200.00")
    writer.upsert(pg_cur, payload, system_user_id)

    pg_cur.execute(
        "select buyer_notes, incoterms, subtotal, tax_rate, tax_amount, total "
        "from purchase_orders where nc_source_pk='O1'")
    notes, inco, subtotal, rate, tax_amount, total = pg_cur.fetchone()
    assert notes == "Ship in one lot"
    assert inco == "FOB Shanghai"
    assert subtotal == Decimal("200.00")      # NC still owns the subtotal
    assert rate == Decimal("0.13")            # buyer's rate survives
    assert tax_amount == Decimal("26.00")     # re-derived off the new subtotal
    assert total == Decimal("226.00")
    assert subtotal + tax_amount == total

    pg_cur.execute(
        "select supplier_item_id, sample from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone() == ("SKU-9", "500 g")


def test_upsert_takes_nc_tax_when_edit_did_not_touch_tax_rate(pg_cur, seeded_vendor, system_user_id):
    """A buyer edit that only fills in Incoterms/Supplier Item ID — never the tax
    rate — must NOT arm the tax-rate guard. crud.po.update_imported_details only
    stamps buyer_edited_at when "tax_rate" is among the changed fields, so this
    simulates that: buyer_notes/incoterms/supplier_item_id/sample change but
    buyer_edited_at is left NULL. The next NC upsert must still adopt NC's
    tax_rate/tax_amount/total verbatim, not silently freeze them."""
    from app.services.nc_purchase_sync import writer
    payload = _mini_payload(seeded_vendor)
    writer.upsert(pg_cur, payload, system_user_id)

    # A buyer edit that never touched tax_rate — buyer_edited_at stays NULL.
    pg_cur.execute(
        "update purchase_orders set buyer_notes=%s, incoterms=%s "
        "where nc_source_pk='O1'",
        ("Ship in one lot", "FOB Shanghai"))
    pg_cur.execute(
        "update po_line_items set supplier_item_id=%s, sample=%s where nc_source_pk='OL1'",
        ("SKU-9", "500 g"))
    pg_cur.execute(
        "select buyer_edited_at from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone()[0] is None

    # NC re-sends the order with a new subtotal and its own non-zero tax.
    payload["orders"][0]["subtotal"] = Decimal("200.00")
    payload["orders"][0]["tax_rate"] = Decimal("0.05")
    payload["orders"][0]["tax_amount"] = Decimal("10.00")
    payload["orders"][0]["total"] = Decimal("210.00")
    writer.upsert(pg_cur, payload, system_user_id)

    pg_cur.execute(
        "select tax_rate, tax_amount, total from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone() == (Decimal("0.05"), Decimal("10.00"), Decimal("210.00"))

    # And the buyer's earlier edits are still intact — untouched by this sync.
    pg_cur.execute(
        "select buyer_notes, incoterms from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone() == ("Ship in one lot", "FOB Shanghai")
    pg_cur.execute(
        "select supplier_item_id, sample from po_line_items where nc_source_pk='OL1'")
    assert pg_cur.fetchone() == ("SKU-9", "500 g")


def test_upsert_takes_nc_tax_when_po_was_never_buyer_edited(pg_cur, seeded_vendor, system_user_id):
    """Guard against over-reach: with buyer_edited_at NULL the mirror must still
    take NC's tax verbatim, exactly as before this change."""
    from app.services.nc_purchase_sync import writer
    payload = _mini_payload(seeded_vendor)
    writer.upsert(pg_cur, payload, system_user_id)

    payload["orders"][0]["subtotal"] = Decimal("200.00")
    payload["orders"][0]["tax_rate"] = Decimal("0.05")
    payload["orders"][0]["tax_amount"] = Decimal("10.00")
    payload["orders"][0]["total"] = Decimal("210.00")
    writer.upsert(pg_cur, payload, system_user_id)

    pg_cur.execute(
        "select tax_rate, tax_amount, total from purchase_orders where nc_source_pk='O1'")
    assert pg_cur.fetchone() == (Decimal("0.05"), Decimal("10.00"), Decimal("210.00"))


def test_queue_script_lists_invoiced_nc_pos_only(pg_cur, seeded_vendor, system_user_id):
    """scripts.queue_nc_arrival_refetch — the one-off for arrivals NC booked
    before this rule: only POs the sync locks, and not ones already queued."""
    from app.services.nc_purchase_sync import writer
    from scripts import queue_nc_arrival_refetch as q
    payload = _mini_payload(seeded_vendor)
    payload["orders"].append({**payload["orders"][0], "nc_source_pk": "O2",
                              "number": "PO-NC-O2", "place_order_reference": "PO-NC-O2"})
    writer.upsert(pg_cur, payload, system_user_id)
    _attach_matched_invoice(pg_cur, "O1")

    rows = q.candidates(pg_cur)
    assert ("O1", "PO-NC-O1") in rows
    assert "O2" not in {pk for pk, _n in rows}       # no invoice: not locked
    assert q.candidates(pg_cur, ["PO-NC-O2"]) == []

    assert q.queue(pg_cur, [("O1", "PO-NC-O1")]) == 1
    pg_cur.execute("select reason, fulfilled_at from nc_purchase_refetch_requests "
                   "where nc_source_pk='O1'")
    assert pg_cur.fetchone() == (q.REASON, None)
    assert ("O1", "PO-NC-O1") not in q.candidates(pg_cur)   # already pending


# ── orders NC deleted after approving them ───────────────────────────────────
#
# PO-034-2612-01 / PO-022-2612-02: approved in NC, mirrored as 'issued', then
# deleted in NC (the row goes to dr=1). The mirror stayed 'issued'.

def _po_state(cur, nc_pk):
    cur.execute("select status, notes from purchase_orders "
                "where nc_source_pk=%s and source='nc'", (nc_pk,))
    return cur.fetchone()


def test_a_po_nc_deleted_is_tagged_and_cancelled(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    payload = _mini_payload(seeded_vendor)
    payload["orders"].append({**payload["orders"][0], "nc_source_pk": "O2",
                              "number": "PO-NC-O2", "place_order_reference": "PO-NC-O2",
                              "notes": None})
    writer.upsert(pg_cur, payload, system_user_id)
    pg_cur.execute("select id from purchase_orders where nc_source_pk='O1'")
    po_id = pg_cur.fetchone()[0]
    pg_cur.execute(
        "insert into tasks (id,type,priority,document_type,document_id,document_number,"
        "assigned_role,title,is_completed,created_at,updated_at) values "
        "(%s,'create_pa','normal','po',%s,'PO-NC-O1','erp_pa_officer','t',false,now(),now())",
        (uuid.uuid4(), po_id))

    result = writer.reconcile_deleted(pg_cur, {"O2"})       # NC still holds O2 only

    assert result == {"cancelled": ["PO-NC-O1"], "kept": []}
    assert _po_state(pg_cur, "O1") == ("cancelled", "nc order [NC Deleted]")
    assert _po_state(pg_cur, "O2") == ("issued", None)
    pg_cur.execute("select is_completed from tasks where document_id=%s", (po_id,))
    assert pg_cur.fetchone()[0] is True
    # A second pass finds nothing left to do.
    assert writer.reconcile_deleted(pg_cur, {"O2"}) == {"cancelled": [], "kept": []}
    assert _po_state(pg_cur, "O1") == ("cancelled", "nc order [NC Deleted]")


def test_a_deleted_po_with_an_invoice_is_tagged_but_not_cancelled(
        pg_cur, seeded_vendor, system_user_id):
    """Money was recorded against it here: say what NC did, leave the status
    for a person."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    _attach_matched_invoice(pg_cur, "O1")

    result = writer.reconcile_deleted(pg_cur, set())

    assert result == {"cancelled": [], "kept": ["PO-NC-O1"]}
    assert _po_state(pg_cur, "O1") == ("issued", "nc order [NC Deleted]")
    writer.reconcile_deleted(pg_cur, set())
    assert _po_state(pg_cur, "O1") == ("issued", "nc order [NC Deleted]")   # tagged once


def test_reconcile_deleted_leaves_other_sources_alone(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    pg_cur.execute("update purchase_orders set source='pms' where nc_source_pk='O1'")

    assert writer.reconcile_deleted(pg_cur, set()) == {"cancelled": [], "kept": []}


def test_run_worker_cancels_a_po_nc_deleted(committed_nc_env):
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    assert _po_state(cur, "O1")[0] == "issued"     # no live set reported: untouched

    def fetch(cutover, watermark, refetch_pks=None):
        raw = _empty_raw()
        raw["max_modifiedtime"] = "2026-08-06 10:00:00"
        raw["in_scope_pks"], raw["in_scope_numbers"] = set(), set()
        raw["live_pks"] = {"SOME-OTHER-ORDER"}
        return raw

    rid = service.start_run("incremental", uid, fetch=fetch, pg_dsn=dsn, run_worker=True)
    cur.execute("select status, error from nc_purchase_sync_runs where id=%s", (rid,))
    assert cur.fetchone() == ("success", None)
    status, notes = _po_state(cur, "O1")
    assert status == "cancelled" and notes.endswith("[NC Deleted]")


# ── invoiced PO: arrivals end to end ─────────────────────────────────────────

def _raw_fetch_second_arrival(max_mt="2026-08-05 10:00:00"):
    def fetch(cutover, watermark, refetch_pks=None):
        raw = _raw_fetch(max_mt)(cutover, watermark)
        raw["arrivals"].append({"pk_arriveorder": "A2", "vbillcode": "GR-NC-A2"})
        raw["arrival_lines"].append({
            "pk_arriveorder_b": "AL2", "pk_arriveorder": "A2", "pk_order": "O1",
            "pk_order_b": "OL1", "crowno": "1", "pk_material": "M1",
            "nastnum": Decimal("5"), "norigtaxprice": Decimal("10"),
            "norigtaxmny": Decimal("50")})
        raw["in_scope_pks"] = {"O1"}
        raw["in_scope_numbers"] = {"PO-NC-O1"}
        return raw
    return fetch


def test_run_worker_brings_a_new_arrival_to_an_invoiced_po(committed_nc_env):
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    _attach_matched_invoice(cur, "O1")
    cur.execute("delete from nc_purchase_refetch_requests where nc_source_pk='O1'")
    cur.execute("insert into nc_purchase_refetch_requests "
                "(id, nc_source_pk, po_number, reason, created_at, updated_at) "
                "values (%s,'O1','PO-NC-O1','test',now(),now())", (uuid.uuid4(),))
    try:
        rid = service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(),
                                pg_dsn=dsn, run_worker=True)
        cur.execute("select status, error, grs_upserted, skipped_consumed "
                    "from nc_purchase_sync_runs where id=%s", (rid,))
        assert cur.fetchone() == ("success", None, 1, 1)
        cur.execute("select count(*) from goods_receipts where source='nc'")
        assert cur.fetchone()[0] == 2
        cur.execute("select received_qty from po_line_items where nc_source_pk='OL1'")
        assert cur.fetchone()[0] == Decimal("15")
        cur.execute("select outcome from nc_purchase_refetch_requests where nc_source_pk='O1'")
        assert cur.fetchone()[0] == "arrivals_synced"
    finally:
        cur.execute("delete from nc_purchase_refetch_requests where nc_source_pk='O1'")


def test_run_worker_reports_a_held_arrival_and_keeps_asking_for_it(committed_nc_env):
    """A held arrival is behind the watermark by the next run, so the run files
    a standing re-fetch request for its PO and an Admin task that names both
    receipts; both end by themselves once the hand-made receipt is out of the way."""
    from app.services.nc_purchase_sync import error_tasks, service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    _attach_matched_invoice(cur, "O1")
    cur.execute("delete from nc_purchase_refetch_requests where nc_source_pk='O1'")
    gid = _hand_made_gr(cur, "O1")
    try:
        service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(),
                          pg_dsn=dsn, run_worker=True)
        cur.execute("select count(*) from goods_receipts where nc_source_pk='A2:O1'")
        assert cur.fetchone()[0] == 0
        cur.execute("select fulfilled_at, reason from nc_purchase_refetch_requests "
                    "where nc_source_pk='O1'")
        assert cur.fetchone() == (None, error_tasks.HELD_ARRIVAL_REASON)
        cur.execute("select title, description from tasks where document_type=%s "
                    "and type=%s and document_number=%s and is_completed is false",
                    (error_tasks.DOC_TYPE, error_tasks.FAILURE_TASK,
                     error_tasks.held_arrival_key("GR-NC-A2")))
        rows = cur.fetchall()
        assert len(rows) == 1
        assert "PO-NC-O1" in rows[0][0]
        assert "GR-20261201-0001" in rows[0][1] and "GR-NC-A2" in rows[0][1]

        # The same run again: one task, not two.
        service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(),
                          pg_dsn=dsn, run_worker=True)
        cur.execute("select count(*) from tasks where document_type=%s and "
                    "document_number=%s and is_completed is false",
                    (error_tasks.DOC_TYPE, error_tasks.held_arrival_key("GR-NC-A2")))
        assert cur.fetchone()[0] == 1

        cur.execute("update goods_receipts set status='cancelled' where id=%s", (gid,))
        service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(),
                          pg_dsn=dsn, run_worker=True)
        cur.execute("select count(*) from goods_receipts where nc_source_pk='A2:O1'")
        assert cur.fetchone()[0] == 1
        cur.execute("select outcome from nc_purchase_refetch_requests where nc_source_pk='O1'")
        assert cur.fetchone()[0] == "arrivals_synced"
        cur.execute("select count(*) from tasks where document_type=%s and "
                    "document_number=%s and is_completed is false",
                    (error_tasks.DOC_TYPE, error_tasks.held_arrival_key("GR-NC-A2")))
        assert cur.fetchone()[0] == 0
    finally:
        cur.execute("delete from nc_purchase_refetch_requests where nc_source_pk='O1'")
        cur.execute("delete from goods_receipts where id=%s", (gid,))


@pytest.mark.asyncio
async def test_create_pa_follows_an_arrival_on_an_invoiced_po(committed_nc_env):
    """The invoice was matched before any goods arrived, so nothing asked for a
    PA. The sync has no create_pa hook of its own; it links the receipt to the
    invoice and the Task Inbox backfill — which admits a header-linked invoice
    only with gr_id set — raises the task for the ERP PA Officers."""
    from sqlalchemy import select

    import app.db.session as sm
    from app.crud.task import _backfill_create_pa_tasks
    from app.models.task import Task
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    _attach_matched_invoice(cur, "O1")
    cur.execute("update invoices set gr_id=null where internal_ref='INV-O1'")
    cur.execute("select id from purchase_orders where nc_source_pk='O1'")
    po_id = cur.fetchone()[0]

    async def _open_create_pa():
        async with sm.AsyncSessionLocal() as db:
            await _backfill_create_pa_tasks(db)
            await db.flush()
            rows = (await db.execute(select(Task.assigned_role).where(
                Task.type == "create_pa", Task.document_id == po_id,
                Task.is_completed.is_(False)))).scalars().all()
            await db.rollback()
            return rows

    assert await _open_create_pa() == []          # precondition: nothing asks yet
    service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(),
                      pg_dsn=dsn, run_worker=True)
    cur.execute("select gr_id is not null from invoices where internal_ref='INV-O1'")
    assert cur.fetchone()[0] is True
    assert await _open_create_pa() == ["erp_pa_officer"]


# ── arrivals NC has deleted ──────────────────────────────────────────────────
#
# PO-057-2610-01: the warehouse booked the same delivery twice in NC and deleted
# DH2026121600024442. The mirror had both by then and kept counting both.

def _two_arrivals(cur, seeded_vendor, system_user_id):
    """O1 with A1 (10) and A2 (5), both mirrored. Returns (po_id, a1_id, a2_id)."""
    from app.services.nc_purchase_sync import writer
    writer.upsert(cur, _payload_with_second_arrival(seeded_vendor), system_user_id)
    cur.execute("select id from purchase_orders where nc_source_pk='O1'")
    po_id = cur.fetchone()[0]
    ids = []
    for pk in ("A1:O1", "A2:O1"):
        cur.execute("select id from goods_receipts where nc_source_pk=%s", (pk,))
        ids.append(cur.fetchone()[0])
    return po_id, *ids


def _link_invoice(cur, *gr_ids, status="matched"):
    import json
    cur.execute("update invoices set status=%s, gr_id=%s, gr_ids=%s::jsonb, "
                "gr_number='both', gr_value=150 where internal_ref='INV-O1'",
                (status, gr_ids[0], json.dumps([str(g) for g in gr_ids])))


def _invoice_links(cur):
    cur.execute("select status, gr_id, gr_ids, gr_number, gr_value from invoices "
                "where internal_ref='INV-O1'")
    return cur.fetchone()


def _add_pa(cur, po_id, *, status="approved", pa_type="regular", number="PA-T-1"):
    cur.execute("select vendor_id, vendor_name, created_by from purchase_orders where id=%s",
                (po_id,))
    vid, vname, uid = cur.fetchone()
    from app.models.pa import PaymentApplication
    values = {"id": uuid.uuid4(), "pa_number": number, "title": "t", "po_id": po_id,
              "vendor_id": vid, "vendor_name": vname, "pa_type": pa_type,
              "status": status, "currency": "CAD", "subtotal": 100,
              "payment_amount": 100, "created_by": uid}
    for c in PaymentApplication.__table__.columns:      # the other NOT NULL columns
        if c.name in values or c.nullable or c.server_default is not None:
            continue
        d = c.default.arg if c.default is not None else None
        values[c.name] = "[]" if "JSON" in str(c.type) else (None if callable(d) else d)
    values = {k: v for k, v in values.items() if v is not None}
    cols = ",".join(values)
    cur.execute(f"insert into payment_applications ({cols},created_at,updated_at) values "
                f"({','.join(['%s'] * len(values))},now(),now())", list(values.values()))


def _gr_state(cur, gr_id):
    cur.execute("select status, notes from goods_receipts where id=%s", (gr_id,))
    return cur.fetchone()


def test_a_deleted_arrival_is_cancelled_and_no_longer_counted(
        pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    _, a1, a2 = _two_arrivals(pg_cur, seeded_vendor, system_user_id)
    pg_cur.execute(
        "insert into tasks (id,type,priority,document_type,document_id,document_number,"
        "assigned_role,title,is_completed,created_at,updated_at) values "
        "(%s,'x','normal','gr',%s,'GR-NC-A2','requester','t',false,now(),now())",
        (uuid.uuid4(), a2))
    assert _received_qty(pg_cur) == Decimal("15")

    result = writer.reconcile_deleted_arrivals(pg_cur, {"A1"})

    assert result == [{"gr_number": "GR-NC-A2", "po_number": "PO-NC-O1",
                       "paid_invoices": [], "unreceived_pas": []}]
    assert _gr_state(pg_cur, a2) == ("cancelled", "[NC Deleted]")
    assert _gr_state(pg_cur, a1)[0] == "confirmed"      # NC still holds A1
    assert _received_qty(pg_cur) == Decimal("10")
    pg_cur.execute("select is_completed from tasks where document_id=%s", (a2,))
    assert pg_cur.fetchone()[0] is True
    assert _po_state(pg_cur, "O1")[0] == "issued"
    # Idempotent, and reading the order again does not bring it back.
    assert writer.reconcile_deleted_arrivals(pg_cur, {"A1"}) == []
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    assert _gr_state(pg_cur, a2)[0] == "cancelled"
    assert _received_qty(pg_cur) == Decimal("10")


def test_a_deleted_arrival_comes_off_a_matched_invoice(pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    po_id, a1, a2 = _two_arrivals(pg_cur, seeded_vendor, system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    _link_invoice(pg_cur, a2, a1)                 # the deleted one is also gr_id
    _add_pa(pg_cur, po_id)

    result = writer.reconcile_deleted_arrivals(pg_cur, {"A1"})

    # Goods remain, so the approved PA needs nobody's attention.
    assert result[0]["paid_invoices"] == [] and result[0]["unreceived_pas"] == []
    assert _invoice_links(pg_cur) == ("matched", a1, [str(a1)], "GR-NC-A1", Decimal("100.00"))
    assert _received_qty(pg_cur) == Decimal("10")
    pg_cur.execute("select status, payment_amount from payment_applications where po_id=%s",
                   (po_id,))
    assert pg_cur.fetchone() == ("approved", Decimal("100.00"))


@pytest.mark.parametrize("status", ["approved", "partially_paid", "paid"])
def test_an_invoice_in_payment_keeps_its_receipt_and_is_reported(
        pg_cur, seeded_vendor, system_user_id, status):
    from app.services.nc_purchase_sync import writer
    _, a1, a2 = _two_arrivals(pg_cur, seeded_vendor, system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    _link_invoice(pg_cur, a1, a2, status=status)

    result = writer.reconcile_deleted_arrivals(pg_cur, {"A1"})

    assert result[0]["paid_invoices"] == ["INV-O1"]
    assert _gr_state(pg_cur, a2)[0] == "cancelled"
    assert _invoice_links(pg_cur) == (status, a1, [str(a1), str(a2)], "both", Decimal("150.00"))


@pytest.mark.parametrize("pa_status,pa_type,reported", [
    ("approved", "regular", ["PA-T-1"]),
    ("cancelled", "regular", []),
    ("approved", "prepayment", []),
])
def test_a_po_left_with_nothing_received(pg_cur, seeded_vendor, system_user_id,
                                         pa_status, pa_type, reported):
    from app.services.nc_purchase_sync import writer
    po_id, a1, a2 = _two_arrivals(pg_cur, seeded_vendor, system_user_id)
    _attach_matched_invoice(pg_cur, "O1")
    _link_invoice(pg_cur, a1, a2)
    _add_pa(pg_cur, po_id, status=pa_status, pa_type=pa_type)
    pg_cur.execute(
        "insert into tasks (id,type,priority,document_type,document_id,document_number,"
        "assigned_role,title,is_completed,created_at,updated_at) values "
        "(%s,'create_pa','normal','po',%s,'PO-NC-O1','erp_pa_officer','t',false,now(),now())",
        (uuid.uuid4(), po_id))

    result = writer.reconcile_deleted_arrivals(pg_cur, {"SOME-OTHER"})

    assert [r["unreceived_pas"] for r in result] == [reported, reported]
    assert _received_qty(pg_cur) == 0
    assert _invoice_links(pg_cur) == ("matched", None, None, None, None)
    pg_cur.execute("select is_completed, completed_by from tasks where document_id=%s", (po_id,))
    # No completed_by: a system close, so the inbox may raise it again.
    assert pg_cur.fetchone() == (True, None)


def test_hand_made_receipts_are_never_cancelled_as_deleted(
        pg_cur, seeded_vendor, system_user_id):
    from app.services.nc_purchase_sync import writer
    writer.upsert(pg_cur, _mini_payload(seeded_vendor), system_user_id)
    gid = _hand_made_gr(pg_cur, "O1")
    assert writer.reconcile_deleted_arrivals(pg_cur, {"A1"}) == []
    assert _gr_state(pg_cur, gid)[0] == "collected"


def test_run_worker_cancels_a_receipt_nc_deleted(committed_nc_env):
    """End to end on an invoiced PO, with the Admin task a paid invoice raises.
    A run whose reader reports no arrivals at all changes nothing."""
    from app.services.nc_purchase_sync import error_tasks, service
    dsn, vid, vname, uid, con = committed_nc_env

    def fetch_with(live):
        def fetch(cutover, watermark, refetch_pks=None):
            raw = _raw_fetch()(cutover, watermark)
            raw["in_scope_pks"], raw["in_scope_numbers"] = {"O1"}, {"PO-NC-O1"}
            raw["live_arrival_pks"] = live
            return raw
        return fetch

    service.start_run("incremental", uid, fetch=_raw_fetch_second_arrival(), pg_dsn=dsn,
                      run_worker=True)
    cur = con.cursor()
    cur.execute("select id from goods_receipts where nc_source_pk='A2:O1'")
    a2 = cur.fetchone()[0]
    _attach_matched_invoice(cur, "O1")
    _link_invoice(cur, a2, status="paid")

    service.start_run("incremental", uid, fetch=fetch_with(set()), pg_dsn=dsn, run_worker=True)
    assert _gr_state(cur, a2)[0] == "collected"

    key = error_tasks.deleted_arrival_key("GR-NC-A2")
    for _ in range(2):          # the task outlives the next, uneventful run
        rid = service.start_run("incremental", uid, fetch=fetch_with({"A1"}), pg_dsn=dsn,
                                run_worker=True)
        cur.execute("select status, error from nc_purchase_sync_runs where id=%s", (rid,))
        assert cur.fetchone() == ("success", None)
        assert _gr_state(cur, a2)[0] == "cancelled"
        assert _received_qty(cur) == Decimal("10")
        cur.execute("select description from tasks where document_number=%s "
                    "and is_completed is false", (key,))
        rows = cur.fetchall()
        assert len(rows) == 1 and "INV-O1" in rows[0][0]


def test_recount_migration_moves_only_wrong_nc_lines(pg_cur, seeded_vendor, system_user_id):
    import importlib.util
    from pathlib import Path
    path = (Path(__file__).parents[1] / "alembic" / "versions"
            / "nc08_recount_nc_received_qty.py")
    spec = importlib.util.spec_from_file_location("nc08", path)
    nc08 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nc08)
    po_id, _, _ = _two_arrivals(pg_cur, seeded_vendor, system_user_id)
    pg_cur.execute(
        "insert into po_line_items (id,po_id,description,qty,unit,unit_price,line_total,"
        "received_qty,sort_order) values (%s,%s,'Mould',1,'EA',5,5,1,9)", (uuid.uuid4(), po_id))
    pg_cur.execute("update po_line_items set received_qty=30 where nc_source_pk='OL1'")

    pg_cur.execute(nc08.RECOUNT_SQL)
    assert pg_cur.rowcount == 1
    assert _received_qty(pg_cur) == Decimal("15")
    pg_cur.execute("select received_qty from po_line_items where po_id=%s and nc_source_pk is null",
                   (po_id,))
    assert pg_cur.fetchone()[0] == 1            # a buyer-added line is not NC's
    pg_cur.execute(nc08.RECOUNT_SQL)
    assert pg_cur.rowcount == 0


@pytest.mark.asyncio
async def test_a_cancelled_receipt_does_not_ask_for_a_pa(committed_nc_env):
    """An invoice matched by allocation: the inbox backfill used to accept any GR
    row on the PO, cancelled ones too, and would raise a create_pa the PA receipt
    gate then refuses."""
    from sqlalchemy import select

    import app.db.session as sm
    from app.crud.task import _backfill_create_pa_tasks
    from app.models.task import Task
    from app.services.nc_purchase_sync import service
    dsn, vid, vname, uid, con = committed_nc_env
    service.start_run("incremental", uid, fetch=_raw_fetch(), pg_dsn=dsn, run_worker=True)
    cur = con.cursor()
    _attach_matched_invoice(cur, "O1")
    cur.execute("select id, po_id from invoices where internal_ref='INV-O1'")
    inv_id, po_id = cur.fetchone()
    cur.execute("update invoices set gr_id=null where id=%s", (inv_id,))
    cur.execute("insert into invoice_po_allocations (id,invoice_id,invoice_line_id,po_id,allocated_amount,"
                "allocated_tax,allocated_total,variance,variance_pct,created_at,updated_at) "
                "values (%s,%s,%s,%s,100,0,100,0,0,now(),now())",
                (uuid.uuid4(), inv_id, uuid.uuid4(), po_id))

    async def _asked():
        async with sm.AsyncSessionLocal() as db:
            await _backfill_create_pa_tasks(db)
            await db.flush()
            rows = (await db.execute(select(Task.id).where(
                Task.type == "create_pa", Task.document_id == po_id,
                Task.is_completed.is_(False)))).scalars().all()
            await db.rollback()
            return len(rows)

    assert await _asked() == 1                  # a live receipt: ask
    cur.execute("update goods_receipts set status='cancelled' where po_id=%s", (po_id,))
    assert await _asked() == 0
