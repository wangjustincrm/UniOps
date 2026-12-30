"""PDF generator for Purchase Orders using ReportLab."""
import base64
import logging
from datetime import datetime
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.plant_time import fmt_date, fmt_datetime, plant_now
from app.models.po import PurchaseOrder
from app.services.pdf_template import (
    build_logo, build_with_footer_note, esc, get_tmpl, header_note_element, qty_text,
    terms_element, unit_price_text,
)

_PRIMARY = colors.HexColor("#0A7C7C")
_LIGHT   = colors.HexColor("#F5F5F5")
_GRAY    = colors.HexColor("#737373")
_DARK    = colors.HexColor("#1A1A1A")


_log = logging.getLogger(__name__)


def _s(name: str, **kw) -> ParagraphStyle:
    return ParagraphStyle(name, **kw)


def _signature_image(data_url: str | None, max_w: float, max_h: float, align: str):
    """Scale a stored signature into a flowable, or None if it cannot be read.

    Always fails soft. A signature is one element of a document that must keep
    rendering: a corrupt or unexpected image has to cost the ink on that line,
    not the whole PO PDF.
    """
    if not data_url or not data_url.startswith("data:image/"):
        return None
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1])
        width, height = ImageReader(BytesIO(raw)).getSize()
        if not width or not height:
            return None
        scale = min(max_w / width, max_h / height)
        img = Image(BytesIO(raw), width=width * scale, height=height * scale)
        img.hAlign = align
        return img
    except Exception as exc:  # noqa: BLE001
        _log.warning("Could not render a stored signature: %s", exc)
        return None


def generate_po_pdf(
    po: PurchaseOrder,
    company_name: str = "EPMS",
    pdf_templates: dict | None = None,
    logo_data_url: str | None = None,
    signatory_name: str | None = None,
    signatures: list[dict] | None = None,
    default_delivery_address: str | None = None,
    po_date: datetime | None = None,
) -> bytes:
    """Render an approved PurchaseOrder to PDF applying Admin Panel → PDF Templates settings.

    `default_delivery_address` is the company delivery address (Admin → Company
    Config). PO-IMP-002: an NC PO's Delivery Address defaults to it until the
    buyer edits it, so the PDF prints it when the PO has none — the same as PO
    Detail and Edit Details show (ISS-0183). Nothing is written to the PO.

    `po_date` is the PO's own date (see po_pdf_date). It is passed in because
    this runs in an executor with no DB session; without it the PO's creation
    date is printed. Never the generation date (ISS-0236).
    """
    tmpl = get_tmpl(pdf_templates, "po")
    buf = BytesIO()
    W = A4[0] - 40 * mm

    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=20 * mm, bottomMargin=20 * mm,
    )

    co_style  = _s("co",  fontSize=18, textColor=_DARK, fontName="Helvetica-Bold")
    sub_style = _s("sub", fontSize=10, textColor=_GRAY, fontName="Helvetica")
    num_style = _s("num", fontSize=14, textColor=_PRIMARY, fontName="Helvetica-Bold", alignment=2)
    tag_style = _s("tag", fontSize=8,  textColor=_PRIMARY, fontName="Helvetica-Bold", alignment=2)
    lbl_style = _s("lbl", fontSize=8,  textColor=_GRAY,    fontName="Helvetica")
    val_style = _s("val", fontSize=9,  textColor=_DARK,    fontName="Helvetica")
    sec_style = _s("sec", fontSize=10, textColor=_PRIMARY, fontName="Helvetica-Bold", spaceAfter=4)

    story = []

    # ── Header ────────────────────────────────────────────────────────────────
    logo = build_logo(logo_data_url, size_mm=27.0) if tmpl.get("show_logo", True) else None
    left_col = [logo, Spacer(1, 2 * mm), Paragraph("Purchase Order", co_style)] if logo else [Paragraph("Purchase Order", co_style)]
    header = Table(
        [[left_col, [Paragraph(po.number, num_style)]]],
        colWidths=[W * 0.6, W * 0.4],
    )
    header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [header, HRFlowable(width=W, color=_PRIMARY, thickness=1.5), Spacer(1, 4 * mm)]
    story.extend(header_note_element(tmpl.get("header_note", "")))

    # ── Meta grid ─────────────────────────────────────────────────────────────
    # ISS-0236 (Cassie, 2026-12-04): PO Date is the PO's own date, so it no
    # longer moves to the day the PDF is (re)generated. The generation time is
    # printed only in the footer.
    po_date_str = fmt_date(po_date or po.created_at or plant_now())   # plant date (UI-DATE-002)

    def _cell(label: str, value: str):
        return [Paragraph(label, lbl_style), Paragraph(esc(value) or "—", val_style)]

    # expected_delivery is a human-entered header override; NC-synced POs never
    # populate it (the ERP has no header delivery date). Fall back to the
    # earliest non-null line-level planned_arrival_date — NC's own "Delivery
    # Date" list column is that same rollup — but keep the header value's
    # precedence. This PDF goes to the vendor, so no internal provenance
    # marker is printed; only the resolved date is shown.
    if po.expected_delivery:
        delivery_str = fmt_date(po.expected_delivery)
    else:
        line_dates = [
            item.planned_arrival_date for item in po.line_items
            if item.planned_arrival_date
        ]
        delivery_str = fmt_date(min(line_dates)) if line_dates else "—"

    # PO-007: no address of its own means the company address (Company
    # Settings) — for an NC PO and for a manual one saved before blank was
    # stored as the company address (ISS-0453); "—" only when neither is set.
    delivery_address = po.delivery_address or default_delivery_address or "—"

    meta = Table(
        [
            [_cell("Vendor",    po.vendor_name or "—"), _cell("PO Date",   po_date_str)],
            [_cell("PO Number", po.number      or "—"), _cell("Delivery",  delivery_str)],
            [_cell("Delivery Address", delivery_address), _cell("Currency", po.currency or "CAD")],
        ],
        colWidths=[W * 0.55, W * 0.45],
    )
    meta.setStyle(TableStyle([
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING",    (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [meta, Spacer(1, 5 * mm)]

    # ── Line items ────────────────────────────────────────────────────────────
    story.append(Paragraph("LINE ITEMS", sec_style))

    th_style = _s("th", fontSize=8, textColor=colors.white, fontName="Helvetica-Bold")
    td_style = _s("td", fontSize=8, textColor=_DARK, fontName="Helvetica", leading=11)
    td_r_style = _s("td_r", fontSize=8, textColor=_DARK, fontName="Helvetica",
                    leading=11, alignment=2)

    # Columns are modelled as an ordered list of descriptors — header, fixed
    # width (None for the flex column), cell style, cell renderer, and
    # whether the column is optional. Headers, widths and body cells are all
    # derived from this one list, so the three can never drift apart. An
    # optional column is dropped from the document when every line's value
    # for it is empty (None or whitespace-only) — e.g. Material ID and
    # Supplier Item ID on POs that never populate them, or Sample on POs
    # with no buyer-supplied sample data. With zero line items every
    # optional column is (harmlessly) dropped too, since there is no line to
    # supply data for it; the table still renders with just its header row.
    #
    # Width budget (W = 170mm; every cell also loses 8mm to LEFTPADDING(4) +
    # RIGHTPADDING(4)): # 8, Material ID 18, Supplier Item ID 20, Qty 18,
    # UOM 13, Unit Price 18, Line Total 22, Sample 15. Description has no
    # fixed width — it always takes whatever remains of W, so dropping an
    # optional column widens Description automatically instead of leaving a
    # gap, and the arithmetic can't silently drift if a fixed width changes.
    class _Col:
        __slots__ = ("header", "width", "style", "cell", "optional")

        def __init__(self, header, width, style, cell, optional=False):
            self.header = header
            self.width = width      # None => flex (Description)
            self.style = style
            self.cell = cell        # (line_no, item) -> str
            self.optional = optional

    def _blank(value) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    all_columns = [
        _Col("#",                8 * mm,  td_style,   lambda i, item: str(i)),
        _Col("Material ID",      18 * mm, td_style,   lambda i, item: item.material_id or "",
             optional=True),
        _Col("Supplier Item ID", 20 * mm, td_style,   lambda i, item: item.supplier_item_id or "",
             optional=True),
        _Col("Description",      None,    td_style,   lambda i, item: item.description),
        _Col("Qty",               18 * mm, td_r_style, lambda i, item: qty_text(item.qty)),
        _Col("UOM",               13 * mm, td_style,   lambda i, item: item.unit or ""),
        _Col("Unit Price",        18 * mm, td_r_style, lambda i, item: unit_price_text(item.unit_price)),
        _Col("Line Total",        22 * mm, td_r_style, lambda i, item: f"{float(item.line_total):,.2f}"),
        _Col("Sample",            15 * mm, td_style,   lambda i, item: getattr(item, "sample", None) or "",
             optional=True),
    ]

    def _has_data(col: "_Col") -> bool:
        return any(not _blank(col.cell(i, item)) for i, item in enumerate(po.line_items, 1))

    columns = [c for c in all_columns if not c.optional or _has_data(c)]

    desc_w = W - sum(c.width for c in columns if c.width is not None)
    headers = [c.header for c in columns]
    col_w = [c.width if c.width is not None else desc_w for c in columns]

    rows: list = [[Paragraph(h, th_style) for h in headers]]
    for i, item in enumerate(po.line_items, 1):
        rows.append([Paragraph(esc(c.cell(i, item)), c.style) for c in columns])

    tbl = Table(rows, colWidths=col_w, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, 0),  _PRIMARY),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [colors.white, _LIGHT]),
        ("GRID",          (0, 0), (-1, -1), 0.3, colors.HexColor("#CCCCCC")),
        ("TOPPADDING",    (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING",   (0, 0), (-1, -1), 4),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 4),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(tbl)

    # ── Totals ────────────────────────────────────────────────────────────────
    currency = po.currency or "CAD"
    totals = Table(
        [
            ["", "Subtotal", f"{currency} {float(po.subtotal):,.2f}"],
            ["", "Tax",      f"{currency} {float(po.tax_amount):,.2f}"],
            ["", "TOTAL",    f"{currency} {float(po.total):,.2f}"],
        ],
        colWidths=[W - 80 * mm, 30 * mm, 50 * mm],
    )
    totals.setStyle(TableStyle([
        ("ALIGN",      (1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME",   (1, 2), (-1, 2),  "Helvetica-Bold"),
        ("FONTSIZE",   (0, 0), (-1, -1), 9),
        ("LINEABOVE",  (1, 2), (-1, 2),  0.8, _PRIMARY),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
    ]))
    story += [Spacer(1, 3 * mm), totals, Spacer(1, 6 * mm)]

    # ── Incoterms ─────────────────────────────────────────────────────────────
    # Free text from the buyer-detail form — escape before handing to Paragraph,
    # which parses its content as mini-XML (unescaped "&"/"<"/">" raise or
    # silently swallow text; see the other esc() sites in this function).
    # Code (picked) + named place (free text), e.g. "FOB Arbuckle, CA".
    _incoterms = " ".join(x for x in (getattr(po, "incoterms_code", None), po.incoterms) if x)
    if _incoterms:
        story += [
            Table([[Paragraph("Incoterms", lbl_style),
                    Paragraph(esc(_incoterms), val_style)]],
                  colWidths=[25 * mm, W - 25 * mm]),
            Spacer(1, 4 * mm),
        ]

    # ── Buyer Notes ───────────────────────────────────────────────────────────
    # NC owns purchase_orders.notes: every sync rewrites it with NC's memo plus
    # [NC Paid] / [NC Closed] markers meant for finance. Falling back to it on an
    # NC PO would print those internal markers on the vendor's copy, so only
    # non-NC POs fall back (that is where the Create PO page's "Buyer Notes /
    # Terms & Conditions" box lands — it never reached the PDF before).
    buyer_text = po.buyer_notes or (po.notes if po.source != "nc" else None)
    if buyer_text and buyer_text.strip():
        story += [
            Paragraph("BUYER NOTES", sec_style),
            Paragraph(esc(buyer_text.strip()), val_style),
            Spacer(1, 4 * mm),
        ]

    # ── Terms & Conditions (from template) ───────────────────────────────────
    if tmpl.get("show_terms") and tmpl.get("terms_text"):
        story.extend(terms_element(tmpl["terms_text"]))

    # ── Signature Block (Type 1 POs only) ────────────────────────────────────
    # Countersigned commercial-document layout: our company on the left (named
    # signatory = the OPM, resolved by the caller — see po.py / po_attachments.py),
    # the vendor on the right, left blank for them to fill in by hand. No Date
    # row on either side (per spec). signatory_name is left None/blank by the
    # caller whenever the "opm" role has zero or more-than-one active holder,
    # so this never prints an arbitrarily-chosen name — the Title line still
    # prints regardless, since it is a fixed literal, not role-derived.
    if po.type == 1:
        # Entity names and the Name:/Title: labels carry the same accent colour as
        # the LINE ITEMS / BUYER NOTES section headings (sec_style's _PRIMARY), so the
        # signature block reads as part of the same document rather than a bolt-on.
        # Derived from _PRIMARY rather than hard-coded so a palette change moves both.
        _accent = f"#{_PRIMARY.hexval()[2:]}"
        sig_entity_style = _s("sig_entity", fontSize=10, textColor=_PRIMARY, fontName="Helvetica-Bold")
        # 70/30/70 rather than the original 80/10/80: the middle column stopped
        # being a spacer once it started carrying the Purchasing Manager's
        # initials, and 10mm cannot hold a signature. The two blocks stay wide
        # enough for a long vendor name.
        col_w = 70 * mm
        gap_w = W - 2 * col_w
        line_w = col_w - 8 * mm

        # Signatures captured during sign-off, keyed by the slot their workflow
        # step declares. A step with no slot is still signed and still recorded
        # — it just does not appear on this vendor-facing document.
        by_slot = {s["sig_slot"]: s for s in (signatures or []) if s.get("sig_slot")}
        our_signature = by_slot.get("signature")
        initials = by_slot.get("initials")
        # Once signed, the person who actually signed names the block. Falling
        # back to the resolved OPM keeps unsigned POs printing exactly as before.
        our_name = (our_signature or {}).get("signer_name") or signatory_name

        # Built as a 3-row table — entity names / rules / Name+Title — rather
        # than two independently-flowing column cells, so that the rules
        # (row 2) always start at the same y in both columns. A table row's
        # height is the max of its cells' natural heights, so whichever
        # entity name wraps to more lines (e.g. a long vendor name) grows
        # row 1 for *both* columns together, instead of only pushing down
        # the rule beneath the taller name.
        # Every cell holds a SINGLE flowable, never a list. A list-valued cell makes
        # ReportLab wrap the contents in an internal table whose own padding is not
        # governed by this table's LEFTPADDING, which pushed the Name:/Title: rows
        # 6pt out of line with the entity names above them (measured: 56.69pt vs
        # 62.69pt for every other left-edge element on the page). One flowable per
        # cell keeps the whole block on the frame's left edge, aligned with the
        # LINE ITEMS / BUYER NOTES headings.
        #
        # The bands are separate ROWS so the signature rules share a row and land at
        # the same y even when one entity name wraps to more lines than the other.
        def _entity(name: str | None):
            return Paragraph(esc(name) if name else "—", sig_entity_style)

        def _field(label: str, value: str | None):
            txt = esc(value) if value else ""
            return Paragraph(
                f'<font color="{_accent}"><b>{label}:</b></font>&nbsp;&nbsp;&nbsp;{txt}',
                val_style,
            )

        def _rule():
            return HRFlowable(width=line_w, color=_GRAY, thickness=0.5)

        sig_table = Table(
            [
                [_entity(company_name), "", _entity(po.vendor_name)],
                # Signing space: our signature sits on its own rule, the
                # Purchasing Manager's initials go between the two blocks —
                # the same places they occupy on the paper form. Unsigned, all
                # three stay blank and the sheet can still be signed by hand.
                [
                    _signature_image((our_signature or {}).get("signature_image"),
                                     line_w, 11 * mm, "LEFT") or "",
                    _signature_image((initials or {}).get("signature_image"),
                                     gap_w - 6 * mm, 9 * mm, "CENTER") or "",
                    "",
                ],
                [_rule(), "", _rule()],
                [_field("Name", our_name), "", _field("Name", None)],
                # "Operations Manager" — the same spelling the opm role label
                # carries everywhere else (identity's seed_authz, epms config,
                # all three frontends). This block was the one place that said
                # "Operation Manager", on the one document that goes to a vendor.
                [_field("Title", "Operations Manager"), "", _field("Title", None)],
            ],
            colWidths=[col_w, gap_w, col_w],
            # The signing band is a fixed height so a signed and an unsigned PO
            # lay out identically — the image is scaled to fit it, never the
            # other way round.
            rowHeights=[None, 13 * mm, None, None, None],
        )
        sig_table.setStyle(TableStyle([
            ("VALIGN",        (0, 0), (-1, -1), "TOP"),
            # Signatures sit ON the rule beneath them, not floating at the top
            # of the band.
            ("VALIGN",        (0, 1), (-1, 1), "BOTTOM"),
            # Keep ReportLab's default 6pt horizontal cell padding. Every W-wide
            # table on this page is laid out 6pt left of the frame's content edge,
            # and they all line up with the section headings only *because* that
            # default padding puts their contents back at the same x. Zeroing it
            # here is what made this block hang 6pt to the left of LINE ITEMS /
            # BUYER NOTES (measured: 56.69pt vs 62.69pt).
            ("LEFTPADDING",   (0, 0), (-1, -1), 6),
            ("RIGHTPADDING",  (0, 0), (-1, -1), 6),
            ("TOPPADDING",    (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING",    (0, 3), (-1, 3), 2 * mm),         # gap under the rule
        ]))
        story += [Spacer(1, 8 * mm), KeepTogether([sig_table])]

    # ── Footer ────────────────────────────────────────────────────────────────
    # Like the PR, PA and GR footers: when it was generated, with the time (plant
    # time, UI-DATE-002) and the number (ISS-0307). Unlike them it keeps the
    # company name (on a Type 2/3 PO the only text naming the buyer) and prints
    # no status: this page goes to the vendor and is the same document whatever
    # the PO status (see test_po_pdf_buyer_details.py).
    story += [
        HRFlowable(width=W, color=_GRAY, thickness=0.5),
        Spacer(1, 2 * mm),
        Paragraph(
            f"Generated by {esc(company_name)} · {fmt_datetime(plant_now())} · {esc(po.number)}",
            _s("ft", fontSize=7, textColor=_GRAY),
        ),
    ]

    build_with_footer_note(doc, story, tmpl.get("footer_note"))
    return buf.getvalue()


async def po_pdf_date(db, po: PurchaseOrder) -> datetime | None:
    """The date printed as "PO Date" (ISS-0236, Cassie 2026-12-04).

    A PO raised in EPMS: the day it was approved, i.e. its last `approve`
    approval event. An NC-mirrored PO: None, so the PDF prints its creation
    time, which the NC sync takes from NC's own record (`creationtime`). Any
    other PO with no approval yet: None as well (creation date). The value does
    not depend on when the PDF is generated, so a regenerated PDF keeps it.
    """
    if po.source == "nc":
        return None
    from sqlalchemy import func, select
    from app.models.approval import ApprovalEvent
    return (await db.execute(
        select(func.max(ApprovalEvent.created_at)).where(
            ApprovalEvent.document_type == "po",
            ApprovalEvent.document_id == po.id,
            ApprovalEvent.action == "approve",
        )
    )).scalar_one_or_none()
