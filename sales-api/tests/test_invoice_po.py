"""The Invoices list's PO (the user, 2026-12-01: "why doesn't the PO have header tools?"): the order's Customer PO /
reference as a SQL expression (Invoice.po_sql), so the list sorts, filters and searches by it like the order's ref —
and the value the expression gives is the row's own PO, for every invoice."""
import sqlalchemy as sa

from app.models.invoices import Invoice
from app.platform.query import Filter, QuerySpec, SortKey
from app.services.invoicing.invoice_views import InvoiceRepository, InvoiceService
from tests.test_invoicing import OP, confirm, p6, shipped_850  # noqa: F401 — p6 is a fixture
from tests.test_orders import env  # noqa: F401 — a fixture (p6 needs it)
from tests.test_outbound import edi as p4_edi  # noqa: F401 — a fixture (p6 needs it)


async def test_the_invoices_po_sorts_filters_and_searches_and_is_the_rows_own_po(p6):  # noqa: F811
    o = await shipped_850(p6, price="50")
    await p6.inv.advance()
    await confirm(p6, o.id)
    field = {f["name"]: f for f in InvoiceRepository.field_meta(InvoiceService.read_schema)}["po"]
    assert field["sortable"] and field["filterable"] and field["in_row"]  # its header has sort, search and the menu
    async with p6.factory(OP) as u:
        svc = InvoiceService(u)
        rows = (await svc.list(QuerySpec(page_size=200))).items
        assert rows and all(r.po for r in rows)
        # The expression and the row's PO (enrich, from the order) agree, invoice by invoice.
        by_sql = dict((await u.session.execute(sa.select(Invoice.id, Invoice.po_sql))).all())
        assert {r.id: r.po for r in rows} == by_sql
        po = rows[0].po
        assert [r.id for r in (await svc.list(QuerySpec(filters=[Filter(field="po", op="eq", value=po)]))).items] == [r.id for r in rows if r.po == po]
        assert (await svc.list(QuerySpec(filters=[Filter(field="po", op="eq", value="no such PO")]))).total == 0
        assert (await svc.list(QuerySpec(search=po))).total >= 1
        assert (await svc.list(QuerySpec(sort=[SortKey(field="po", desc=True)]))).total == len(rows)
