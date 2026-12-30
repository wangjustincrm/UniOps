"""ISS-0386 ④ ⑤: Chinese text and the template's header / footer notes on the
PR, PO, GR and PA PDFs.

PDF_TMPL-001: the header note prints below the document title, the footer note
at the bottom of every page. Chinese used to print as black squares because the
only font was Helvetica, which has no Chinese glyphs.
"""
import re
import uuid
from decimal import Decimal

import pytest

from app.models.gr import GoodsReceipt, GrLineItem
from app.models.pa import PaLineItem, PaymentApplication
from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PrLineItem, PurchaseRequest
from app.services.pdf_gr import generate_gr_pdf
from app.services.pdf_pa import generate_pa_pdf
from app.services.pdf_po import generate_po_pdf
from app.services.pdf_pr import generate_pr_pdf
from app.services.pdf_template import esc
from tests.test_pr_pdf_budget_account import _decompress_pdf_content_streams, _shown_text

ZH = "不锈钢管，食品级"
KINDS = ["pr", "po", "gr", "pa"]
TITLE = {"pr": "Purchase Request", "po": "Purchase Order", "gr": "Goods Receipt",
         "pa": "Payment Application"}
D = Decimal("1")


def _tmpl(header="", footer=""):
    return {k: {"show_logo": False, "header_note": header, "footer_note": footer} for k in KINDS}


def _pdf(kind: str, *, text="Widget", n=1, templates=None) -> bytes:
    me = uuid.uuid4()
    if kind == "pr":
        return generate_pr_pdf(PurchaseRequest(
            number="PR-1", title=text, type=2, status="approved", amount=D, currency="CAD",
            vendor_name=text, created_by=me, notes=text,
            line_items=[PrLineItem(description=text, qty=D, unit="ea", unit_price=D, line_total=D,
                                   sort_order=i) for i in range(n)]), "Co", templates)
    if kind == "po":
        po = PurchaseOrder(
            id=uuid.uuid4(), number="PO-1", title="t", type=1, status="issued", currency="CAD",
            vendor_id=me, vendor_name=text, subtotal=D, tax_rate=Decimal("0"), tax_amount=Decimal("0"),
            total=D, created_by=me, buyer_notes=text, incoterms=text)
        po.line_items = [PoLineItem(id=uuid.uuid4(), po_id=po.id, description=text, qty=D, unit="ea",
                                    unit_price=D, line_total=D, received_qty=Decimal("0"), sort_order=i)
                         for i in range(n)]
        return generate_po_pdf(po, "Co", templates, signatory_name=text)
    if kind == "gr":
        return generate_gr_pdf(GoodsReceipt(
            number="GR-1", title=text, po_id=uuid.uuid4(), po_number="PO-1", vendor_id=me,
            vendor_name=text, gr_type="physical", currency="CAD", status="confirmed", created_by=me,
            notes=text, line_items=[GrLineItem(
                description=text, qty_ordered=D, qty_received=D, unit="ea", unit_price=D,
                line_total=D, condition="good", sort_order=i) for i in range(n)]), "Co", templates)
    return generate_pa_pdf(PaymentApplication(
        pa_number="PA-1", title=text, vendor_id=me, vendor_name=text, pa_type="regular", subtotal=D,
        tax_amount=Decimal("0"), payment_amount=D, currency="CAD", status="approved", created_by=me,
        notes=text, line_items=[PaLineItem(description=text, qty=D, unit="ea", unit_price=D,
                                           line_total=D, sort_order=i) for i in range(n)]),
        "Co", templates)


def _pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b(?!s)", pdf))


# ── ④ Chinese ────────────────────────────────────────────────────────────────

def test_esc_sets_only_the_chinese_parts_in_the_chinese_font():
    assert esc("304 不锈钢管 <DN25>") == (
        '304 <font name="STSong-Light">不锈钢管</font> &lt;DN25&gt;')
    assert esc("第一行\n第二行") == (
        '<font name="STSong-Light">第一行</font><br/><font name="STSong-Light">第二行</font>')
    assert esc("Café — 5 ± 1 °C") == "Café — 5 ± 1 °C"      # Latin text is untouched


@pytest.mark.parametrize("kind", KINDS)
def test_chinese_text_is_printed_in_a_chinese_font(kind):
    pdf = _pdf(kind, text=ZH)
    assert b"/STSong-Light" in pdf and b"/UniGB-UCS2-H" in pdf
    content = _decompress_pdf_content_streams(pdf)
    # ReportLab writes these as 2-byte character codes; "\\" and ")" are escaped.
    raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), content)
    raw = re.sub(rb"\\([()\\])", rb"\1", raw)
    assert "不锈钢管".encode("utf-16-be") in raw


@pytest.mark.parametrize("kind", KINDS)
def test_a_document_without_chinese_keeps_its_fonts(kind):
    assert b"STSong" not in _pdf(kind, text="Widget, 5 ± 1 °C")


def test_long_chinese_text_wraps_inside_its_cell():
    """No spaces to break at: the line must still be split to the column width."""
    short, long = _pdf("pr", text="钢"), _pdf("pr", text="钢" * 400)
    assert _decompress_pdf_content_streams(long).count(b"Tj") > \
        _decompress_pdf_content_streams(short).count(b"Tj") + 20


# ── ⑤ header and footer notes ────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_footer_note_is_on_every_page(kind):
    pdf = _pdf(kind, n=90, templates=_tmpl(footer="FOOTNOTE"))
    assert _pages(pdf) >= 2
    assert _shown_text(pdf).count("FOOTNOTE") == _pages(pdf)


@pytest.mark.parametrize("kind", KINDS)
def test_header_note_is_below_the_document_title(kind):
    shown = _shown_text(_pdf(kind, templates=_tmpl(header="HEADNOTE")))
    assert shown.count("HEADNOTE") == 1
    number = {"pr": "PR-1", "po": "PO-1", "gr": "GR-1", "pa": "PA-1"}[kind]
    assert shown.index(TITLE[kind]) < shown.index("HEADNOTE")
    assert shown.index(number) < shown.index("HEADNOTE") < shown.index("Vendor")


@pytest.mark.parametrize("kind", KINDS)
def test_a_long_footer_note_still_leaves_room_for_the_document(kind):
    note = "Payment terms apply to every order. " * 60
    pdf = _pdf(kind, n=40, templates=_tmpl(footer=note))
    assert 1 < _pages(pdf) < 10


@pytest.mark.parametrize("kind", KINDS)
def test_no_notes_no_change_of_layout(kind):
    assert _pages(_pdf(kind, templates=_tmpl())) == 1
