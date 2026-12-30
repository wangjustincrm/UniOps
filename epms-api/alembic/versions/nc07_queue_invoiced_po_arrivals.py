"""queue every invoiced NC purchase order for one re-read of its arrivals

Revision ID: nc07_queue_invoiced_po_arrivals
Revises: po02_vendor_email_not_sent
Create Date: 2026-12-21

Data only. Until this release the NC purchase sync skipped an invoiced PO
whole, arrivals included, and the incremental watermark has long passed every
arrival that was skipped that way (PO-057-2608-02 / DH2026121100024445). The
writer now mirrors a new arrival on an invoiced PO, but nothing in NC will
change to make the sync read those orders again.

A standing request in nc_purchase_refetch_requests does: the next incremental
run reads each of these orders regardless of the watermark, mirrors the
arrivals that are missing, recounts the received quantity, links the receipts
to the matched invoices and settles the request as 'arrivals_synced'. Header,
line price / quantity and existing receipts are not touched.

The same statement as scripts/queue_nc_arrival_refetch.py, which stays for
re-queueing a single PO by hand. A request that is already pending is left
alone; a settled one is re-opened.
"""
from alembic import op

revision = "nc07_queue_invoiced_po_arrivals"
down_revision = "po02_vendor_email_not_sent"
branch_labels = None
depends_on = None

REASON = "arrivals_after_invoice"


def upgrade() -> None:
    op.execute(f"""
        insert into nc_purchase_refetch_requests
            (id, nc_source_pk, po_number, reason, created_at, updated_at)
        select gen_random_uuid(), po.nc_source_pk, po.number, '{REASON}', now(), now()
        from purchase_orders po
        where po.source = 'nc' and po.nc_source_pk is not null
          and po.status <> 'cancelled'
          and exists (select 1 from invoices i where i.po_id = po.id)
          and not exists (select 1 from nc_purchase_refetch_requests r
                          where r.nc_source_pk = po.nc_source_pk
                            and r.fulfilled_at is null)
        on conflict (nc_source_pk) do update
            set po_number = excluded.po_number, reason = excluded.reason,
                fulfilled_at = null, outcome = null, updated_at = now()
    """)


def downgrade() -> None:
    # Only what is still waiting: a request a run has already answered is
    # history, and the receipts it brought in are not this migration's to undo.
    op.execute(f"delete from nc_purchase_refetch_requests "
               f"where reason = '{REASON}' and fulfilled_at is null")
