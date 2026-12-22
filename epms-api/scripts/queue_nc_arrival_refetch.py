"""Queue invoiced NC purchase orders for one re-read, so the arrivals NC booked
on them after the invoice reach the mirror.

**Why this exists.** Until this change the sync skipped an invoiced PO whole,
arrivals included (PO-057-2608-02 never showed DH2026121100024445). The writer
now mirrors a new arrival on an invoiced PO — but an incremental run only reads
an order whose own change stamp, or one of whose arrivals, is at or after the
watermark, and the watermark is already past every arrival that was skipped
before. Nothing in NC will change to bring those back.

A standing re-fetch request (`nc_purchase_refetch_requests`) makes the next
incremental run read the order regardless of the watermark. The run then mirrors
the arrivals that are missing, recounts the received quantity, links the new
receipts to the matched invoices, and settles the request as `arrivals_synced`.
Header, line price / quantity and the receipts already there are not touched.

**Why not a full reload or a watermark rewind.** Both re-read far more than the
orders in question; a full reload also deletes and rebuilds every PO that has no
invoice.

Writes only `nc_purchase_refetch_requests`. Reports by default; `--apply` writes.

Usage (from epms-api, with POSTGRES_* in the environment):

    python -m scripts.queue_nc_arrival_refetch                       # report: every invoiced NC PO
    python -m scripts.queue_nc_arrival_refetch --po PO-057-2608-02   # report: one PO
    python -m scripts.queue_nc_arrival_refetch --po PO-057-2608-02 --apply
    python -m scripts.queue_nc_arrival_refetch --apply
"""
from __future__ import annotations

import argparse
import uuid

import psycopg2
from psycopg2.extras import register_uuid

register_uuid()

#: `nc_purchase_refetch_requests.reason` for requests this script files.
REASON = "arrivals_after_invoice"


def candidates(cur, po_numbers=None) -> list[tuple]:
    """(nc_source_pk, number) of the mirrored POs an invoice references — the
    ones the sync locks — that have no request pending already. Cancelled
    mirrors are left out: NC has withdrawn them and they take no arrivals."""
    sql = ("select po.nc_source_pk, po.number from purchase_orders po "
           "where po.source='nc' and po.nc_source_pk is not null "
           "and po.status <> 'cancelled' "
           "and exists (select 1 from invoices i where i.po_id = po.id) "
           "and not exists (select 1 from nc_purchase_refetch_requests r "
           "                where r.nc_source_pk = po.nc_source_pk "
           "                and r.fulfilled_at is null) ")
    params: tuple = ()
    if po_numbers:
        sql += "and po.number = any(%s) "
        params = (list(po_numbers),)
    cur.execute(sql + "order by po.number", params)
    return cur.fetchall()


def queue(cur, rows) -> int:
    """File (or re-open) one request per row. Returns how many."""
    for nc_pk, number in rows:
        cur.execute(
            "insert into nc_purchase_refetch_requests "
            "(id, nc_source_pk, po_number, reason, created_at, updated_at) "
            "values (%s,%s,%s,%s,now(),now()) "
            "on conflict (nc_source_pk) do update set po_number=excluded.po_number, "
            "reason=excluded.reason, fulfilled_at=null, outcome=null, updated_at=now()",
            (uuid.uuid4(), nc_pk, number, REASON))
    return len(rows)


def main() -> int:
    from app.services.nc_purchase_sync.service import _pg_dsn

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--po", action="append", default=[],
                    help="limit to this PO number (repeatable); default: every invoiced NC PO")
    ap.add_argument("--apply", action="store_true", help="write the requests")
    args = ap.parse_args()

    dsn = _pg_dsn()
    print("database :", " ".join(p for p in dsn.split() if not p.startswith("password=")))
    con = psycopg2.connect(dsn)
    con.autocommit = False
    try:
        cur = con.cursor()
        rows = candidates(cur, args.po)
        print(f"invoiced NC POs to re-read : {len(rows)}")
        for _pk, number in rows[:200]:
            print(f"    {number}")
        if len(rows) > 200:
            print(f"    ... and {len(rows) - 200} more")
        missing = sorted(set(args.po) - {n for _pk, n in rows})
        if missing:
            print(f"not queued (not an invoiced NC PO, or already pending): {missing}")
        if not args.apply:
            print("\nReport only: nothing written. Add --apply to queue them.")
            return 0
        n = queue(cur, rows)
        con.commit()
        print(f"\n{n} request(s) queued. The next incremental run (or Sync NC) "
              "re-reads these orders.")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
