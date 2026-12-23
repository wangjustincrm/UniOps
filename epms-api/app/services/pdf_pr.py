"""PDF generator for Purchase Requests using ReportLab."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.plant_time import fmt_date, fmt_datetime, plant_now
from app.models.pr import PurchaseRequest
from app.schemas.gr import is_service
from app.services.pdf_template import (
    approvals_element, build_logo, build_with_footer_note, esc, get_tmpl,
    header_note_element, qty_text, terms_element,
)

PR_TYPES = {
    1: "Raw Materials",
    2: "Consumables",
    3: "Spare Parts",
    4: "Service",
    5: "Fixed Assets",
    # "Project-Related", matching the label on the picker users actually click
    # (epms ProcurementTypeSelector) and the PR Detail page. This map was the
    # only place in the stack still calling type 6 "Software", so the printed
    # document disagreed with every screen — and now that the Service Owner row
    # below appears for type 6, that disagreement is on the same page as the row.
    6: "Project-Related",
}

_PRIMARY = colors.HexColor("#0A7C7C")
_LIGHT = colors.HexColor("#F5F5F5")
_GRAY = colors.HexColor("#737373")
_DARK = colors.HexColor("#1A1A1A")


def _s(name: str, **kw) -> ParagraphStyle:
    return ParagraphStyle(name, **kw)


def line_item_col_widths(W: float, n_extra: int) -> list[float]:
    """Line Items column widths. They fill the full usable width W, like the
    tables above and below; narrower, ReportLab centered the table so it
    started further right (ISS-0455 C2). n_extra = Material ID / Supplier ID
    columns shown (0-2)."""
    desc_w = W * (0.55 - 0.10 * n_extra)
    return (
        [W * 0.04, desc_w]
        + [W * 0.10] * n_extra
        + [W * 0.08, W * 0.07, W * 0.13, W * 0.13]
    )


def generate_pr_pdf(
    pr: PurchaseRequest,
    company_name: str = "EPMS",
    pdf_templates: dict | None = None,
    logo_data_url: str | None = None,
    requester_name: str | None = None,
    approvals: list[dict] | None = None,
    budget_account_name: str | None = None,
    owner_name: str | None = None,
) -> bytes:
    """Render a PurchaseRequest to PDF applying Admin Panel → PDF Templates settings."""
    tmpl = get_tmpl(pdf_templates, "pr")
    buf = BytesIO()
    W = A4[0] - 40 * mm  # usable page width

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )

    # ── Shared styles ────────────────────────────────────────────────────────
    # ReportLab's ParagraphStyle leading defaults to 12 regardless of fontSize, so an
    # 18pt company name overflowed its line box by 9.6pt and sat on the subtitle.
    co_style = _s("co", fontSize=15, leading=18, textColor=_DARK, fontName="Helvetica-Bold")
    sub_style = _s("sub", fontSize=10, leading=13, textColor=_GRAY, fontName="Helvetica")
    num_style = _s("num", fontSize=14, leading=17, textColor=_PRIMARY, fontName="Helvetica-Bold", alignment=2)
    tag_style = _s("tag", fontSize=8, leading=10, textColor=_PRIMARY, fontName="Helvetica-Bold", alignment=2)
    lbl_style = _s("lbl", fontSize=8, textColor=_GRAY, fontName="Helvetica")
    val_style = _s("val", fontSize=9, textColor=_DARK, fontName="Helvetica")
    sec_style = _s("sec", fontSize=10, textColor=_PRIMARY, fontName="Helvetica-Bold", spaceAfter=4)
    th_style = _s("th", fontSize=8, textColor=colors.white, fontName="Helvetica-Bold")
    td_style = _s("td", fontSize=8, textColor=_DARK, fontName="Helvetica")
    footer_style = _s("ft", fontSize=7, textColor=_GRAY, fontName="Helvetica")

    elements = []

    # ── Header ───────────────────────────────────────────────────────────────
    logo = build_logo(logo_data_url) if tmpl.get("show_logo", True) else None
    left_col = [logo, Spacer(1, 1 * mm), Paragraph(esc(company_name), co_style), Paragraph("Purchase Request", sub_style)] if logo else [Paragraph(esc(company_name), co_style), Paragraph("Purchase Request", sub_style)]
    header = Table(
        [[left_col, [Paragraph(pr.number, num_style), Paragraph("PURCHASE REQUEST", tag_style)]]],
        colWidths=[W * 0.6, W * 0.4],
    )
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    elements.append(header)
    elements.append(HRFlowable(width="100%", thickness=2, color=_PRIMARY, spaceAfter=6))
    elements.extend(header_note_element(tmpl.get("header_note", "")))

    # ── Meta grid ────────────────────────────────────────────────────────────
    # Every value is escaped here (PDF-ESC-001), so callers pass raw text.
    def _cell(lbl: str, val: str | None) -> list:
        return [Paragraph(lbl, lbl_style), Paragraph(esc(val) or "—", val_style)]

    # YYYY-MMM-DD like every page of the app (UI-DATE-002), the plant's day.
    created_str = fmt_date(pr.created_at)
    required_str = fmt_date(pr.required_by)
    pr_type_str = PR_TYPES.get(pr.type, str(pr.type))
    submitted_str = fmt_date(pr.submitted_at)
    # "CRM00901 — Building Repairs & maintenance", the same code-and-name form
    # the PR Detail page shows. The name is resolved by the caller (budget-api
    # owns the catalog); when it can't be, the code alone still stands.
    #
    # Escaped by _cell, because Paragraph parses its content as mini-XML: 16 of
    # the 168 budget accounts have "&" in their name, and the no-space form is
    # the one that breaks -- unescaped, "Food&Beverage for hospitality" renders
    # as "Food &Beverage;".
    budget_str = pr.budget_code
    if budget_str and budget_account_name:
        budget_str = f"{pr.budget_code} — {budget_account_name}"

    # Service/Project only, and the pair travels together on purpose: the row
    # answers "when should this be finished, and who says it was". Both values
    # are what app/tasks/service_gr_due.py acts on months after this PDF is
    # filed, so the signed document has to state them. owner_name resolves the
    # NULL-means-requester fallback at the caller (crud.pr_owner), so it reads
    # as a person even on a PR raised before the column existed.
    #
    # Escaped by _cell for the same reason budget_str is: Paragraph parses its
    # content as mini-XML, so an unescaped "&" in a name swallows the text after it.
    owner_row = []
    if is_service(pr.type):
        completion_str = fmt_date(pr.service_completion_date)
        owner_row = [[
            *_cell("Service Owner", owner_name),
            *_cell("Expected Completion", completion_str),
        ]]

    meta = Table(
        [
            [*_cell("PR Number", pr.number),        *_cell("Date", created_str)],
            [*_cell("Title", pr.title),              *_cell("Type", pr_type_str)],
            [*_cell("Vendor", pr.vendor_name),       *_cell("Currency", pr.currency)],
            [*_cell("Department", pr.department_name), *_cell("Required By", required_str)],
            [*_cell("Cost Center", pr.cost_center_name), *_cell("Budget Code", budget_str)],
            [*_cell("Requested By", requester_name), *_cell("Submitted", submitted_str)],
            *owner_row,
        ],
        # Label columns widened from 0.12 to 0.14 (value narrowed 0.38 -> 0.36 to
        # compensate) so "Requested By" (~50.2pt at 8pt Helvetica) fits without
        # wrapping onto two lines within the available cell width after padding.
        colWidths=[W * 0.14, W * 0.36, W * 0.14, W * 0.36],
    )
    meta.setStyle(TableStyle([
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, _LIGHT]),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING",   (0, 0), (-1, -1), 4),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 4),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
    ]))
    elements.append(meta)
    elements.append(Spacer(1, 6 * mm))

    # ── Line items ───────────────────────────────────────────────────────────
    elements.append(Paragraph("Line Items", sec_style))

    has_material = any(item.material_id for item in pr.line_items)
    # Always show Supplier ID for consistency with the Create PR page, which always exposes it.
    has_supplier = True

    col_headers = ["#", "Description"]
    if has_material:
        col_headers.append("Material ID")
    if has_supplier:
        col_headers.append("Supplier ID")
    col_headers += ["Qty", "Unit", "Unit Price", "Total"]

    rows: list = [[Paragraph(h, th_style) for h in col_headers]]
    for i, item in enumerate(pr.line_items, 1):
        row: list = [Paragraph(str(i), td_style), Paragraph(esc(item.description), td_style)]
        if has_material:
            row.append(Paragraph(esc(item.material_id), td_style))
        if has_supplier:
            row.append(Paragraph(esc(item.supplier_item_id), td_style))
        row += [
            Paragraph(qty_text(item.qty), td_style),
            Paragraph(esc(item.unit), td_style),
            Paragraph(f"{item.unit_price:,.2f}", td_style),
            Paragraph(f"{item.line_total:,.2f}", td_style),
        ]
        rows.append(row)

    n_extra = (1 if has_material else 0) + (1 if has_supplier else 0)
    col_widths = line_item_col_widths(W, n_extra)

    items_tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    items_tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, 0), _PRIMARY),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [colors.white, _LIGHT]),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING",   (0, 0), (-1, -1), 4),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 4),
        ("ALIGN",         (-2, 0), (-1, -1), "RIGHT"),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
    ]))
    elements.append(items_tbl)

    # ── Total ────────────────────────────────────────────────────────────────
    total_tbl = Table(
        [[
            Paragraph("Total Amount", _s("tl", fontSize=10, fontName="Helvetica-Bold", alignment=2)),
            Paragraph(
                f"{pr.currency} {pr.amount:,.2f}",
                _s("tv", fontSize=12, textColor=_PRIMARY, fontName="Helvetica-Bold", alignment=2),
            ),
        ]],
        colWidths=[W * 0.75, W * 0.25],
    )
    total_tbl.setStyle(TableStyle([
        ("TOPPADDING",    (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LINEABOVE",     (0, 0), (-1, 0), 1, _PRIMARY),
    ]))
    elements.append(total_tbl)

    # ── Approvals ────────────────────────────────────────────────────────────
    elements.extend(approvals_element(approvals, W))

    # ── Notes ────────────────────────────────────────────────────────────────
    if pr.notes:
        elements.append(Spacer(1, 5 * mm))
        elements.append(Paragraph("Notes", sec_style))
        elements.append(Paragraph(esc(pr.notes), val_style))

    # ── Delivery address ─────────────────────────────────────────────────────
    if pr.delivery_address:
        elements.append(Spacer(1, 5 * mm))
        elements.append(Paragraph("Delivery Address", sec_style))
        elements.append(Paragraph(esc(pr.delivery_address), val_style))

    # ── Terms & Conditions (from template) ───────────────────────────────────
    if tmpl.get("show_terms") and tmpl.get("terms_text"):
        elements.extend(terms_element(tmpl["terms_text"]))

    # ── Footer ───────────────────────────────────────────────────────────────
    elements.append(Spacer(1, 8 * mm))
    elements.append(HRFlowable(width="100%", thickness=0.5, color=_GRAY))
    elements.append(Paragraph(
        f"Generated {fmt_datetime(plant_now())} · Status: Approved · {pr.number}",
        footer_style,
    ))

    build_with_footer_note(doc, elements, tmpl.get("footer_note"))
    return buf.getvalue()
