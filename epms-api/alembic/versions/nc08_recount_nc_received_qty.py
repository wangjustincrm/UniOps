"""recount the received quantity on lines mirrored from NC

Revision ID: nc08_recount_nc_received_qty
Revises: nc07_queue_invoiced_po_arrivals
Create Date: 2026-12-26

Data only. The sync used to add the lines of arrivals NC had deleted into
po_line_items.received_qty (75 lines on 2026-12-26, many of them exactly
double). The code no longer does, but the watermark has passed those orders, so
nothing would rewrite them.

Each line is set to the sum of its receipts in a counted status, the same count
as writer._recount_received_qty. Checked against NC before release: it gives
NC's live approved arrivals on every mirrored line, and only wrong lines move.

A receipt whose own arrival was deleted is still 'collected' when this runs; the
first sync after the release cancels it and recounts that PO.

Lines a buyer added (nc_source_pk null) are left alone.
"""
from alembic import op

revision = "nc08_recount_nc_received_qty"
down_revision = "nc07_queue_invoiced_po_arrivals"
branch_labels = None
depends_on = None

RECOUNT_SQL = """
    update po_line_items pl set received_qty = c.qty
    from (
        select l.id, coalesce((
            select sum(coalesce(gl.actual_qty, gl.qty_received))
            from gr_line_items gl join goods_receipts g on g.id = gl.gr_id
            where gl.po_line_id = l.id and g.po_id = l.po_id
              and g.status in ('collected', 'confirmed', 'discrepancy')), 0) as qty
        from po_line_items l
        join purchase_orders po on po.id = l.po_id
        where po.source = 'nc' and l.nc_source_pk is not null
    ) c
    where c.id = pl.id and pl.received_qty is distinct from c.qty
"""


def upgrade() -> None:
    op.execute(RECOUNT_SQL)


def downgrade() -> None:
    # The old figures were wrong and are not kept.
    pass
