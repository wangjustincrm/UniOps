"""Shared PDF template utilities — applied uniformly to all document PDFs."""
import base64
import re
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.fonts import addMapping
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import HRFlowable, Image, KeepInFrame, Paragraph, Spacer, Table, TableStyle

from app.core.plant_time import fmt_date

_GRAY = colors.HexColor("#737373")
_PRIMARY = colors.HexColor("#0A7C7C")
_DARK = colors.HexColor("#1A1A1A")
_LIGHT = colors.HexColor("#F5F5F5")


# Helvetica has no Chinese characters: they printed as black squares (ISS-0386).
# STSong-Light is ReportLab's own Simplified Chinese font; the PDF only names it
# and the viewer draws it, so no font file is needed. It has one weight.
CJK_FONT = "STSong-Light"
pdfmetrics.registerFont(UnicodeCIDFont(CJK_FONT))
for _bold in (0, 1):
    for _italic in (0, 1):
        addMapping(CJK_FONT, _bold, _italic, CJK_FONT)
# Chinese characters, their punctuation and full-width forms, and the signs
# Chinese text uses that Helvetica lacks (numero, roman numerals, degree signs).
_CJK_RUN = re.compile(
    "[\u2103\u2109\u2116\u2160-\u216b\u2170-\u217b"
    "\u2e80-\ua4cf\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]+")


def _s(name: str, **kw) -> ParagraphStyle:
    return ParagraphStyle(name, **kw)


def esc(text: Any) -> str:
    """User-entered text made safe for a ReportLab Paragraph (PDF-ESC-001).

    Paragraph parses its content as mini-XML: an unescaped "<tag>" is taken for
    markup and silently dropped, an "&" swallows what follows it, and a line
    break collapses into a space. Escape &, < and >, and keep line breaks as
    breaks. Every value a person typed (titles, names, descriptions, notes, the
    Admin PDF-template texts) goes through this before it reaches Paragraph.
    Chinese parts are set in CJK_FONT, the rest keeps the paragraph's font.
    """
    if text is None:
        return ""
    out = _CJK_RUN.sub(rf'<font name="{CJK_FONT}">\g<0></font>', escape(str(text)))
    return out.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")


#: The ERP quotes purchase prices to five decimals; the columns hold five.
_PRICE_DP = 5
_MONEY_DP = 2


def unit_price_text(value) -> str:
    """A unit price as a document should show it: at least two decimals, at most
    five, with nothing but padding trimmed.

    Two floors and one ceiling, each for a reason. Two decimals minimum because
    a price on a document people read as money must not print as "10" — that
    reads as a rounded figure, not an exact one. Five maximum because that is
    what the column holds. And trailing zeros past the second place are trimmed
    because "0.94400" invites the reader to wonder what was rounded away, when
    nothing was.

    Applies ONLY to unit prices. Line totals and every header amount keep two
    decimals: those are payable currency amounts, and more digits there would
    not be more accurate, only unpayable.
    """
    d = Decimal(str(value)).quantize(Decimal(1).scaleb(-_PRICE_DP), rounding=ROUND_HALF_UP)
    whole, _, frac = f"{d:,.{_PRICE_DP}f}".partition(".")
    frac = frac.rstrip("0").ljust(_MONEY_DP, "0")
    return f"{whole}.{frac}"


def qty_text(value) -> str:
    """A quantity as a document should show it: no padding zeros, no exponents.

    `str(Decimal("30.0000").normalize())` is `"3E+1"` -- normalize() strips the
    trailing zeros of an integral value by raising the exponent, so every
    quantity that is a multiple of ten printed as scientific notation on the
    document. Integral values are therefore quantized rather than normalized;
    fractional ones normalize safely (`"1.500"` -> `"1.5"`).
    """
    d = Decimal(str(value))
    d = d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()
    return f"{d:,f}"


def build_logo(logo_data_url: str | None, size_mm: float = 18.0) -> Image | None:
    """Decode a base64 data-URL logo and return a ReportLab Image preserving aspect ratio.

    The longest dimension is capped at size_mm; the other side scales proportionally
    so the logo is never distorted.
    """
    if not logo_data_url:
        return None
    try:
        if "," in logo_data_url:
            _, data = logo_data_url.split(",", 1)
        else:
            data = logo_data_url
        img_bytes = base64.b64decode(data)
        img = Image(BytesIO(img_bytes))
        # img.imageWidth / imageHeight are the natural pixel dimensions
        nat_w = img.imageWidth or 1
        nat_h = img.imageHeight or 1
        max_dim = size_mm * mm
        if nat_w >= nat_h:
            img.drawWidth  = max_dim
            img.drawHeight = max_dim * nat_h / nat_w
        else:
            img.drawHeight = max_dim
            img.drawWidth  = max_dim * nat_w / nat_h
        return img
    except Exception:
        return None


def header_note_element(text: str) -> list:
    """Return flowable elements for the header note banner, which prints below
    the document title (PDF_TMPL-001)."""
    if not text or not text.strip():
        return []
    style = _s("hdr_note", fontSize=8, textColor=_PRIMARY, fontName="Helvetica",
               backColor=colors.HexColor("#E8F8F8"), borderPadding=(4, 6, 4, 6))
    return [Paragraph(esc(text.strip()), style), Spacer(1, 3 * mm)]


#: Page margin of the document PDFs, and the most a footer note may take of a page.
_MARGIN = 20 * mm
_FOOTER_NOTE_MAX = 60 * mm


def build_with_footer_note(doc, story: list, text: str | None) -> None:
    """Build the PDF with the template's footer note at the bottom of EVERY page
    (PDF_TMPL-001, ISS-0386: it was printed once, after the last line).

    The bottom margin grows only as far as the note needs; without a note the
    layout is unchanged."""
    text = (text or "").strip()
    if not text:
        doc.build(story)
        return
    style = _s("ftr_note", fontSize=8, leading=10, textColor=_GRAY, fontName="Helvetica-Oblique")
    width = A4[0] - 2 * _MARGIN - 12        # the frame's own 6pt padding on each side

    _, height = Paragraph(esc(text), style).wrap(width, A4[1])
    height = min(height, _FOOTER_NOTE_MAX)          # a longer note is shrunk to fit
    bottom = 8 * mm
    doc.bottomMargin = max(doc.bottomMargin, bottom + height + 4 * mm)

    def _draw(canvas, _doc):
        note = KeepInFrame(width, height, [Paragraph(esc(text), style)], mode="shrink")
        _, h = note.wrapOn(canvas, width, height)
        note.drawOn(canvas, _MARGIN + 6, bottom + height - h)

    doc.build(story, onFirstPage=_draw, onLaterPages=_draw)


def terms_element(text: str) -> list:
    """Return flowable elements for the Terms & Conditions section."""
    if not text or not text.strip():
        return []
    sec_style = _s("terms_sec", fontSize=9, textColor=_PRIMARY, fontName="Helvetica-Bold", spaceAfter=2)
    body_style = _s("terms_body", fontSize=8, textColor=_DARK, fontName="Helvetica", leading=11)
    return [
        Spacer(1, 5 * mm),
        HRFlowable(width="100%", thickness=0.5, color=_GRAY),
        Spacer(1, 2 * mm),
        Paragraph("Terms & Conditions", sec_style),
        Paragraph(esc(text.strip()), body_style),
    ]


def approvals_element(approvals: list[dict] | None, W: float) -> list:
    """Approval-history table shared by the PR and PA PDFs.

    `approvals` comes from app/crud/signatories.approval_signatories(); each entry
    is {"role", "name", "at"}. Returns [] when there is nothing to show so the
    section disappears entirely rather than printing an empty header.
    """
    if not approvals:
        return []
    sec_style = _s("appr_sec", fontSize=10, textColor=_PRIMARY,
                   fontName="Helvetica-Bold", spaceAfter=4)
    th_style = _s("appr_th", fontSize=8, textColor=colors.white, fontName="Helvetica-Bold")
    td_style = _s("appr_td", fontSize=8, textColor=_DARK, fontName="Helvetica")

    rows = [[Paragraph(h, th_style) for h in ("Step", "Approved By", "Date")]]
    for entry in approvals:
        at = entry.get("at")
        rows.append([
            Paragraph(esc(entry.get("role")) or "—", td_style),
            Paragraph(esc(entry.get("name")) or "—", td_style),
            # YYYY-MMM-DD (UI-DATE-002), the plant's day.
            Paragraph(fmt_date(at), td_style),
        ])

    tbl = Table(rows, colWidths=[W * 0.30, W * 0.45, W * 0.25], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND",     (0, 0), (-1, 0), _PRIMARY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _LIGHT]),
        ("TOPPADDING",     (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING",  (0, 0), (-1, -1), 4),
        ("LEFTPADDING",    (0, 0), (-1, -1), 4),
        ("RIGHTPADDING",   (0, 0), (-1, -1), 4),
        ("VALIGN",         (0, 0), (-1, -1), "TOP"),
    ]))
    return [Spacer(1, 5 * mm), Paragraph("Approvals", sec_style), tbl]


def get_tmpl(cfg_pdf_templates: dict | None, doc_type: str) -> dict:
    """Extract template settings for a document type from CompanyConfig.pdf_templates."""
    if not cfg_pdf_templates:
        return {}
    return cfg_pdf_templates.get(doc_type, {})
