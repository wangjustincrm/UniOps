"""The documents a person downloads (FR-OB-55): PO, invoice, transfer order, the order's audit packet."""
import io
import zipfile
from datetime import date

from app.services.invoicing.invoice_views import InvoiceService
from app.services.orders.order_views import OrderService
from tests.test_invoicing import confirm, p4_edi, p6, shipped_850  # noqa: F401 — fixtures
from tests.test_orders import OP, env  # noqa: F401 — a fixture
from tests.test_transfers import create, p7  # noqa: F401 — a fixture


async def test_the_po_the_invoice_and_the_packet_of_an_order(p6):  # noqa: F811
    o = await shipped_850(p6, "PO-P")
    await p6.inv.advance()
    inv = await confirm(p6, o.id, when=date(2026, 11, 5))
    async with p6.factory(OP) as u:
        name, po = await OrderService(u).po_pdf(o.id)
        iname, ipdf = await InvoiceService(u).pdf(inv.id)
        zname, data = await OrderService(u).packet(o.id)
    base = f"LBL-{o.order_number}-PO-P"  # user 2026-11-26: <Doc>-<abbrev>-<order number>-<PO>.pdf
    assert name == f"PO-{base}.pdf" and po.startswith(b"%PDF")
    assert iname == f"Invoice-{base}.pdf" and ipdf.startswith(b"%PDF")
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert zname.endswith(".zip") and f"PO-{base}.pdf" in names and f"Invoice-{base}.pdf" in names
    assert f"PackingList-{base}.pdf" in names
    assert any(n.startswith("files/") and "945" in n for n in names) and any(n.startswith("files/") for n in names)


async def test_the_transfer_order_prints(p7):  # noqa: F811
    from app.services.inventory.transfer_views import TransferService
    x = await create(p7)
    async with p7.factory(OP) as u:
        name, pdf = await TransferService(u).pdf(x.id)
    assert name == f"TO-{x.transfer_number}.pdf" and pdf.startswith(b"%PDF")


async def test_the_transfer_order_s_created_date_is_the_toronto_day(p7):  # noqa: F811
    """User 2026-11-24: 01:30 UTC is still the evening before in Toronto (it printed the UTC day)."""
    from datetime import datetime, timezone

    from app.models.transfers import Transfer
    from app.services.invoicing.print_docs import transfer_pdf
    from tests.test_order_ref import pdf_text
    x = await create(p7)
    async with p7.factory(OP) as u:
        t = await u.session.get(Transfer, x.id)
        for at, shown, not_shown in (
                (datetime(2026, 7, 15, 1, 30, tzinfo=timezone.utc), b"14-Jul-2026", b"15-Jul-2026"),    # EDT
                (datetime(2026, 1, 15, 4, 30, tzinfo=timezone.utc), b"14-Jan-2026", b"15-Jan-2026"),    # EST
                (datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc), b"15-Jul-2026", b"14-Jul-2026")):   # the same day
            t.created_at = at
            text = pdf_text(await transfer_pdf(u.session, t))
            assert shown in text and not_shown not in text
        await u.rollback()


async def test_the_documents_read_as_the_templates_do_and_fit_the_page(p6):  # noqa: F811
    """2026-11-12, after the user's templates: the seller with its address, the cards, words for
    headings, amounts with separators, the delivered quantity billed, a page count on every page."""
    from tests.test_order_ref import pdf_text
    o = await shipped_850(p6, "PO-T")
    await p6.inv.advance()
    inv = await confirm(p6, o.id, when=date(2026, 11, 5))
    async with p6.factory(OP) as u:
        _, po = await OrderService(u).po_pdf(o.id)
        _, ipdf = await InvoiceService(u).pdf(inv.id)
    po_text, inv_text = pdf_text(po), pdf_text(ipdf)
    for s in (b"PURCHASE ORDER", b"PO-PO-T", b"Buyer / Bill to".upper(), b"VENDOR / SUPPLIER", b"Canada Royal Milk ULC",
              b"1680 Venture Drive", b"Unit price", b"PO TOTAL", b"Please reference PO-PO-T on all documents.", b"Page 1 of 1"):
        assert s in po_text, s
    for s in (b"INVOICE", inv.invoice_number.encode(), b"BALANCE DUE", b"INVOICE DETAILS", b"Invoiced", b"05-Nov-2026",
              f"Please reference invoice {inv.invoice_number} with payment.".encode(), b"Thank you for your business.", b"Page 1 of 1"):
        assert s in inv_text, s
    assert b"Quantity_Ordered" not in po_text + inv_text  # words, not field names


def test_a_long_order_breaks_over_pages_and_counts_them():
    from app.services.invoicing import pdf_layout as L
    from tests.test_order_ref import pdf_text
    company = L.Company("Seller", ["1 Road"], logo=b"not an image")  # a bad logo prints without it
    rows = [[f"ITEM{i}", ("Description", "UPC 1"), "1", "EA", "1.00", "1,000.00"] for i in range(120)]
    pdf = L.build([L.header(company, L.PO, "Purchase order", "PO-1"),
                   L.items([L.Col("Item", 1), L.Col("Description", 3), L.Col("Qty", 1, "RIGHT"), L.Col("UOM", 1),
                            L.Col("Unit price", 1, "RIGHT"), L.Col("Amount", 1, "RIGHT", strong=True)], rows, L.PO)],
                  company=company, title="Purchase order PO-1", theme=L.PO)
    body = pdf_text(pdf)
    n = body.count(b"Page ")
    assert n >= 3 and f"Page {n} of {n}".encode() in body and b"ITEM119" in body
    assert L.money(__import__("decimal").Decimal("42182.4")) == "42,182.40" and L.qty(__import__("decimal").Decimal("1200.000")) == "1,200"


async def test_the_bill_to_and_the_notes_are_masked_in_every_pdf_for_whom_may_not_read_customers(p6):  # noqa: F811
    """User 2026-12-02: a reader without sales.customer.read gets the PO, invoice and packing list with the bill-to
    masked as an address (city / province / country / postal start kept) and the PO notes' emails and phones masked;
    a holder (and the customer's own email) gets them whole. The ship-to stays as it is."""
    import sqlalchemy as sa

    from app.models.invoices import Invoice
    from app.models.orders import Order
    from app.platform.actors import SYSTEM_ACTOR
    from app.services.invoicing import print_docs
    from tests.test_order_ref import pdf_text
    o = await shipped_850(p6, "PO-M")
    await p6.inv.advance()
    await confirm(p6, o.id, when=date(2026, 11, 5))
    async with p6.factory(SYSTEM_ACTOR) as u:
        row = await u.session.get(Order, o.id)
        row.bill_to = {"name": "Sentinel Billname", "address1": "77 Secretive Rd", "city": "Ottawa", "province": "ON",
                       "zip": "K1A 0B1", "country": "CA"}
        row.notes = "call 416-555-0177 or bill.sentinel@example.test"
        await u.commit()
    async with p6.factory(SYSTEM_ACTOR) as u:
        s = u.session
        order = await s.get(Order, o.id)
        inv = (await s.execute(sa.select(Invoice).where(Invoice.order_id == o.id))).scalar_one()
        pdfs = {
            whole: {"po": pdf_text(await print_docs.po_pdf(s, order, whole=whole)).decode("latin-1"),
                    "invoice": pdf_text(await print_docs.invoice_pdf(s, inv, order, whole=whole)).decode("latin-1"),
                    "packing": pdf_text(await print_docs.shipped_pdf(s, order, None, whole=whole)).decode("latin-1")}
            for whole in (False, True)}
    for name, text in pdfs[False].items():
        assert "Sentinel" not in text and "Secretive" not in text and "0B1" not in text, name
        assert "Ottawa" in text and "K1A" in text, name  # the place kept
    assert "416-555-0177" not in pdfs[False]["po"] and "bill.sentinel" not in pdfs[False]["po"]
    for name, text in pdfs[True].items():
        assert "Sentinel Billname" in text and "77 Secretive Rd" in text, name
    assert "416-555-0177" in pdfs[True]["po"]
