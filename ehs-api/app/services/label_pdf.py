"""Rendering an approved workplace label to PDF.

Deliberately plain. A workplace label is read at arm's length by somebody
holding a container, often in poor light, so the product name is large, the
signal word is larger, and the hazard statements are the only body text. Two
labels to an A4 sheet, laid out for a laminator.

**About the pictograms.** GHS pictograms are specific artwork — the flame, the
skull, the exploding chest — published by Health Canada for WHMIS 2015. Nothing
here draws one. The artwork is uploaded once per hazard class under Settings
and composed in; a label claiming a class whose artwork is missing cannot be
approved, so it cannot print. What this used to do was render the red diamond
and the hazard
class name inside it rather than the symbol, because the symbol files are not
in this repository and drawing an approximation of a regulated pictogram would
be worse than not drawing one. The label says so in the footer: the diamonds
are placed and named, and the official sticker goes on top. That is how most
plants already do it, and it is honest about what the system produced.

The QR is reportlab's own barcode widget rather than a new dependency, and it
points at the product record — so somebody holding the drum reaches the current
data sheet, which is the point of putting a code on it at all.

**Sizes, and why nothing is truncated any more.** Round 5, TC-21: "need a means
to resize the label as some of the data is being cut off and PPE required
freeform text is not being copied to the label."

Both were real. The PPE note was stored on the label and drawn nowhere. And the
layout was a fixed box with caps written into it — the first six hazard
statements, two lines each, five pictograms — so a product with seven statements
printed six and said nothing. **A workplace label that silently omits a hazard
statement is a WHMIS problem, not a cosmetic one.**

So the layout is measured before it is drawn. The same routine runs twice: once
to find out how tall the content is, then again to draw it. If it does not fit,
the type shrinks within a floor; if it still does not fit at the floor, rendering
*fails* and names what overflowed, so the answer is a bigger label rather than a
quietly incomplete one. Three sizes are offered, and the caller can ask for any
of them.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.utils import ImageReader
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch, mm
from reportlab.pdfgen import canvas as pdfcanvas

from app.core.config import settings
from app.services import pdf_fonts

GHS_RED = HexColor("#D0021B")

MARGIN_X = 10 * mm

# The QR's side at scale 1. Named because the text column's width is derived
# from it: the two have to move together or a pictogram ends up over the code,
# and the code is the only thing on the label that reaches the data sheet.
# ★ Round 7, TC-07: "increase the QR code 25%." Changed here, where the
# right-hand column's width is derived from it, and nowhere else — scaled only
# where it is drawn, it would grow over the words (uniops-55).
QR_SIDE = 32.5 * mm

# ★ Round 7, TC-07: "the font is too small, increase the font size to 10
# point." On the small label the body — every statement, PPE, first aid, the
# manufacturer — is printed at these sizes and does not shrink. ★ Round 8,
# question 1, HSE chose (b): 10 pt on the small label only. At 10 pt
# everywhere 8 of 10 real labels no longer fitted the standard size; the
# standard and large labels are back to 8.5 pt times their scale, shrinking to
# a readable floor (MIN_SCALE_FACTOR) as before round 7.
BODY_PT = 10.0
HAZARD_PT = 10.5
BODY_LEAD = 4.4 * mm
HAZARD_LEAD = 4.8 * mm


class LabelTooLarge(ValueError):
    """The content does not fit the chosen label, even at the smallest type."""


@dataclass(frozen=True)
class LabelSize:
    code: str
    label: str
    width: float
    height: float
    # How many fit on one page, stacked.
    per_page: int
    # Type scale at this size. A small label is read closer, so the type does
    # not shrink in proportion to the box.
    scale: float
    # The page it is printed on: A4 unless this is label stock of its own.
    page: tuple[float, float] | None = None
    # ★ Never refused. Round 6, TC-09: "regardless of the information on the
    # SDS, the whmis requirements say the label must be on workplace bottles."
    # Asked for by name, this size shrinks the type until everything is on it
    # rather than saying it does not fit; "fit automatically" still moves up a
    # size first, while the type is readable.
    always_prints: bool = False
    # ★ UAT 20 / 21: Zebra label stock, laid out by `_one_label_zebra` at
    # fixed printed sizes, none under 8 pt.
    zebra: bool = False


# The margin on label stock that is the page itself.
STOCK_MARGIN = 1.5 * mm

# ★ Named by what somebody is sticking it on, not by millimetres, because the
# person choosing is holding the container.
SIZES: tuple[LabelSize, ...] = (
    # Round 6, TC-09: "scale the small label to print on a 4 inch tall, by 6 inch
    # long label." A 4 × 6 roll prints a label per page, so the page *is* the
    # label — stacking them on A4 would print nothing a label printer can use.
    # ★ UAT 20: "it was unreadable on the 4 inch by 6 inch label printed on a
    # zebra printer … ZDesigner ZT410-203dpi ZPL and it prints a 4 inch wide by
    # 6 inch long label." The page was 6 wide by 4 tall, so the driver turned
    # or shrank it onto the roll. It is now the roll's own shape — 4 in wide,
    # 6 in tall, portrait — laid out in one column at fixed sizes no smaller
    # than 8 pt, so printed at 100 % nothing is scaled.
    # ★ UAT 21, TC-11: "change the label to be 6 in wide × 4 in tall." Back to
    # landscape, but at the fixed sizes of round 21 — round 20's landscape label
    # was the standard layout scaled to 0.8, which put the body at 6.8 pt.
    LabelSize("bottle", "Small — 6 in wide × 4 in tall, a Zebra label (a bottle or a spray can)",
              6 * inch - 2 * STOCK_MARGIN, 4 * inch - 2 * STOCK_MARGIN, 1, 0.8,
              page=(6 * inch, 4 * inch), always_prints=True, zebra=True),
    LabelSize("drum", "Standard — a drum or a pail", 190 * mm, 128 * mm, 2, 1.0),
    LabelSize("sheet", "Large — a full page, for a tank or a store room",
              190 * mm, 258 * mm, 1, 1.25),
)
BY_SIZE = {s.code: s for s in SIZES}

# ★ The default is to fit, not to pick. A real label on the dev database — six
# hazard statements and eight precautionary ones — does not fit a half-A4 sheet
# at type you can read at arm's length. Before this round it printed anyway,
# six of each, silently. Refusing instead would be correct and would also make
# the Print button fail out of the box, which reads as broken.
#
# So FIT walks the stock from smallest up and uses the first that holds
# everything. The chooser is still there for somebody who knows what is in the
# printer, and the size actually used comes back in a header.
FIT = "fit"
DEFAULT_SIZE = FIT
CHOICES = (FIT,) + tuple(s.code for s in SIZES)

# How far the type may shrink before the label is declared too small. Below
# this a hazard statement stops being readable at arm's length, which is the
# whole function of the label.
# Not on the small label (round 8, (b)): its body is a fixed 10 pt, and
# shrinking would only squeeze the spacing under it; what does not fit there
# leaves statements for the data sheet and says how many.
MIN_SCALE_FACTOR = 0.72


def _wrap(c: pdfcanvas.Canvas, text: str, font: str, size: float,
          width: float) -> list[str]:
    """Greedy wrap. reportlab has Paragraph for this, but a label is four short
    blocks and a full flowable document costs more than it saves."""
    c.setFont(font, size)
    words, lines, current = text.split(), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if c.stringWidth(trial, font, size) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
            # A run with no spaces — Chinese is written without them — is
            # broken by character rather than run off the edge.
            while c.stringWidth(current, font, size) > width and len(current) > 1:
                cut = len(current) - 1
                while cut > 1 and c.stringWidth(current[:cut], font, size) > width:
                    cut -= 1
                lines.append(current[:cut])
                current = current[cut:]
    if current:
        lines.append(current)
    return lines


def _pictogram(c: pdfcanvas.Canvas, x: float, y: float, size: float,
               artwork: bytes | None, name: str, *, small_pt: float = 6) -> None:
    """The official artwork for one hazard class, at `size` square.

    Where it is missing this draws a plainly empty slot rather than an
    approximation. A near-enough diamond is the worse failure: it looks like a
    pictogram, so nobody checks it, and a label that looks right while being
    non-compliant goes on a drum and stays there. An empty slot is a question
    somebody asks. Approval is blocked before it gets this far anyway — this is
    the second line, for a label approved before its artwork was removed.
    """
    if artwork is not None:
        c.drawImage(ImageReader(io.BytesIO(artwork)), x, y, width=size, height=size,
                    preserveAspectRatio=True, anchor="c", mask="auto")
        return

    c.saveState()
    c.setStrokeColor(HexColor("#999999"))
    c.setFillColor(white)
    c.setLineWidth(1)
    c.setDash(2, 2)
    c.rect(x, y, size, size, stroke=1, fill=1)
    c.setDash()
    c.setFillColor(HexColor("#999999"))
    big = small_pt / 6
    c.setFont("Helvetica", small_pt)
    c.drawCentredString(x + size / 2, y + size / 2 + 3 * big, "pictogram")
    c.drawCentredString(x + size / 2, y + size / 2 - 4 * big, "not uploaded")
    c.setFont("Helvetica-Bold", 5.5 if big == 1 else small_pt)
    c.drawCentredString(x + size / 2, y + 2.5 * big, name[:22 if big == 1 else 14])
    c.restoreState()


def _one_label(c: pdfcanvas.Canvas, label, chemical_id: str, top: float,
               artwork: dict[str, bytes] | None = None, *,
               size: LabelSize, scale: float, draw: bool = True,
               left: float = MARGIN_X, draft: bool = False) -> float:
    """Lay one label out, and return how much height it needed.

    ★ The same routine measures and draws. Two routines would drift, and a
    measurement that disagrees with the drawing is worse than no measurement:
    it would promise the content fits and then cut it off anyway.

    Two columns. The words on the left; on the right the QR code and, under it,
    the pictograms — round 6, TC-09: "to save room, move the hazard pictogram to
    beside or under the qr code." The pictograms used to take rows across the
    top of the words. The taller column decides the height.

    `draw=False` still calls `setFont` — `stringWidth` needs it — but puts no
    marks on the canvas.
    """
    if size.zebra:
        return _one_label_zebra(c, label, chemical_id, top, artwork, size=size,
                                draw=draw, left=left, draft=draft)
    y = top
    inner = left + 6 * mm
    pict = 20 * mm * scale
    pict_gap = 2.5 * mm * scale
    qr_side = QR_SIDE * scale
    # Two pictograms abreast, or the code, whichever is wider. ★ The text column
    # is derived from it, so nothing on the right can walk under the words —
    # the round-5 review caught a pictogram over the QR once already.
    right_w = max(qr_side, 2 * pict + pict_gap)
    right_x = left + size.width - right_w - 6 * mm
    text_w = right_x - 4 * mm - inner

    def at(points: float) -> float:
        return points * scale

    # ★ Line spacing shrinks with the type once the type is below the size's
    # own scale. It did not: the spacing was fixed in millimetres, so shrinking
    # the type only ever saved the lines that stopped wrapping, and a label with
    # a long list of statements could not be made to fit however small the type
    # went. Found making the small label always print (round 6, TC-09).
    squeeze = min(1.0, scale / size.scale)

    # The body's size and spacing, as `line` takes them (it multiplies by the
    # scale). Fixed printed sizes on the small label; scaled ones elsewhere.
    fixed = size.always_prints
    hazard_pt, hazard_lead = ((HAZARD_PT / scale, HAZARD_LEAD / scale) if fixed
                              else (9.5, 4.6 * mm / scale))
    body_pt, body_lead = ((BODY_PT / scale, BODY_LEAD / scale) if fixed
                          else (8.5, 4.1 * mm / scale))

    def line(text: str, font: str, pts: float, lead: float, colour=black) -> None:
        nonlocal y
        # ★ Round-6 review: a supplier named in Chinese printed as black boxes.
        # Text with CJK is set in the embedded face, here and on every line.
        if pdf_fonts.has_cjk(text):
            font = pdf_fonts.font_for(text, bold=font.endswith("Bold"))
        for wrapped in _wrap(c, text, font, at(pts), text_w):
            c.setFont(font, at(pts))
            if draw:
                c.setFillColor(colour)
                c.drawString(inner, y, wrapped)
                c.setFillColor(black)
            y -= at(lead) * squeeze

    if draw:
        c.setStrokeColor(black)
        c.setLineWidth(1)
        c.rect(left, top - size.height, size.width, size.height)

    y -= 12 * mm * scale

    # ── Product identifier, then the signal word ────────────────────────────
    line(label.product_identifier, "Helvetica-Bold", 20, 8 * mm / scale)

    if label.signal_word:
        c.setFont("Helvetica-Bold", at(24))
        if draw:
            c.setFillColor(GHS_RED if label.signal_word == "Danger" else black)
            c.drawString(inner, y, label.signal_word.upper())
            c.setFillColor(black)
        y -= 10 * mm * scale

    # ── Manufacturer and the emergency health contact ───────────────────────
    # Round 6, TC-09: "the manufacturer's name contact must be shown." ★ Round
    # 12, CHM-05: "at the top of the label, just under the hazard warning, add
    # the manufacturer information and the emergency health contact" — and
    # CHM-03, the hazard statements "just under" that. It used to sit at the
    # foot of the label, after first aid.
    contact = getattr(label, "supplier_contact", None)
    if label.supplier or contact:
        line("MANUFACTURER", "Helvetica-Bold", body_pt, body_lead)
        line(" · ".join(x for x in (label.supplier, contact) if x), "Helvetica", body_pt,
             body_lead, colour=HexColor("#444444"))
    emergency = getattr(label, "emergency_contact", None)
    if emergency:
        line("EMERGENCY HEALTH CONTACT", "Helvetica-Bold", body_pt, body_lead,
             colour=GHS_RED)
        line(emergency, "Helvetica", body_pt, body_lead)
    if label.supplier or contact or emergency:
        y -= 1.5 * mm * scale

    # ── Hazard statements ───────────────────────────────────────────────────
    # ★ No cap. Six of seven statements printed, with nothing saying so, is the
    # fault round 5 reported as "data is being cut off".
    for entry in list(label.hazard_statements or []):
        line(_statement(entry), "Helvetica-Bold", hazard_pt, hazard_lead)

    y -= 1 * mm * scale
    for entry in list(label.precautionary_statements or []):
        line(_statement(entry), "Helvetica", body_pt, body_lead)

    # ★ Said on the label when the small stock could not hold every statement —
    # never left out silently. See `render`.
    omitted = getattr(label, "omitted_statements", 0)
    if omitted:
        line(f"+{omitted} more statement{'s' if omitted != 1 else ''} on the safety "
             "data sheet — scan the code", "Helvetica-Bold", body_pt, body_lead)

    # ── PPE, then first aid ─────────────────────────────────────────────────
    # ★ Round 5: "PPE required freeform text is not being copied to the label."
    # Before first aid, because it is what somebody needs *before* opening the
    # container.
    if label.ppe_note:
        y -= 1.5 * mm * scale
        line("PPE REQUIRED", "Helvetica-Bold", body_pt, body_lead)
        line(label.ppe_note, "Helvetica", body_pt, body_lead)

    if label.first_aid:
        y -= 1.5 * mm * scale
        line("FIRST AID", "Helvetica-Bold", body_pt, body_lead, colour=GHS_RED)
        line(label.first_aid, "Helvetica", body_pt, body_lead)

    text_height = top - y

    # ── Right: the QR to the product record, then the pictograms ────────────
    qr_top = top - 12 * mm * scale
    if draw:
        # ★ Round 7, TC-07: the code opens the data sheet, and the one in force
        # when it is scanned — the product's fixed address, resolved then, not
        # a revision's file (CurrentSdsPage). It used to open the register.
        target = f"{settings.SAFETY_WEB_URL.rstrip('/')}/chemicals/{chemical_id}/sds"
        widget = qr.QrCodeWidget(target)
        bounds = widget.getBounds()
        drawing = Drawing(qr_side, qr_side, transform=[
            qr_side / (bounds[2] - bounds[0]), 0, 0, qr_side / (bounds[3] - bounds[1]),
            0, 0])
        drawing.add(widget)
        qr_x = right_x + (right_w - qr_side) / 2
        renderPDF.draw(drawing, c, qr_x, qr_top - qr_side)
        c.setFont("Helvetica", at(6))
        c.drawCentredString(qr_x + qr_side / 2, qr_top - qr_side - 4 * mm * scale,
                            "Scan for the data sheet")
    ry = qr_top - qr_side - 7 * mm * scale
    names = list(label.pictograms or [])
    for i, name in enumerate(names):
        col = i % 2
        if col == 0 and i:
            ry -= pict + pict_gap
        if draw:
            key = str(name).strip().upper()
            _pictogram(c, right_x + col * (pict + pict_gap), ry - pict, pict,
                       (artwork or {}).get(key), str(name))
    if names:
        ry -= pict
    right_height = top - ry

    if draw:
        # ── Footer ──────────────────────────────────────────────────────────
        c.setFont("Helvetica-Oblique", at(6.5))
        c.setFillColor(HexColor("#666666"))
        approved = (f"{label.approved_at:%Y-%m-%d}" if label.approved_at else "—")
        footer = (f"Approved {approved} by {label.approved_by_name or 'HSE'} · "
                  "a safety data sheet for this product is available — scan the code")
        if draft:
            footer = "DRAFT — not approved by HSE. Do not put this on a container."
        c.drawString(inner, top - size.height + 4 * mm * min(scale, 1), footer[:150])
        c.setFillColor(black)

    if draw and draft:
        # ★ Round 12, CHM-02: a preview before approval is stamped across the
        # label, in grey over the content, so it cannot be mistaken for — or
        # used as — the real one.
        c.saveState()
        c.setFillColor(HexColor("#9a9a9a"))
        if hasattr(c, "setFillAlpha"):
            c.setFillAlpha(0.35)
        c.translate(left + size.width / 2, top - size.height / 2)
        c.rotate(28)
        c.setFont("Helvetica-Bold", min(size.width, size.height) / 3.2)
        c.drawCentredString(0, -min(size.width, size.height) / 10, "DRAFT")
        c.restoreState()

    # The footer sits at the bottom of the box, so the content has to stop
    # above it rather than merely inside the box.
    return max(text_height, right_height) + 7 * mm * min(scale, 1)


# ★ UAT 20: the Zebra label, printed at 203 dpi (8 dots a millimetre).
# ★ UAT 21, TC-11: "change the label to be 6 in wide × 4 in tall." Landscape.
# Fixed sizes, none under 8 pt; rules no thinner than 1 pt (about 3 dots).
ZEBRA_PAD = 3 * mm
ZEBRA_QR = 20 * mm
ZEBRA_PICT = 19 * mm
ZEBRA_PICT_GAP = 2 * mm
ZEBRA_COL_GAP = 5 * mm
ZEBRA_FOOT_PT = 8.0
ZEBRA_FOOT_LEAD = 3.6 * mm
# Below this the product name beside the pictograms wraps a word to a line,
# so they go under it instead.
ZEBRA_MIN_TITLE_W = 42 * mm


def _qr(c: pdfcanvas.Canvas, chemical_id: str, x: float, y: float, side: float) -> None:
    """The code to the data sheet in force when it is scanned (round 7, TC-07)."""
    target = f"{settings.SAFETY_WEB_URL.rstrip('/')}/chemicals/{chemical_id}/sds"
    widget = qr.QrCodeWidget(target)
    bounds = widget.getBounds()
    drawing = Drawing(side, side, transform=[
        side / (bounds[2] - bounds[0]), 0, 0, side / (bounds[3] - bounds[1]), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, c, x, y)


def _footer_text(label, draft: bool) -> str:
    if draft:
        return "DRAFT — not approved by HSE. Do not put this on a container."
    approved = (f"{label.approved_at:%Y-%m-%d}" if label.approved_at else "—")
    return (f"Approved {approved} by {label.approved_by_name or 'HSE'} · "
            "a safety data sheet for this product is available — scan the code")


def _one_label_zebra(c: pdfcanvas.Canvas, label, chemical_id: str, top: float,
                     artwork: dict[str, bytes] | None = None, *, size: LabelSize,
                     draw: bool = True, left: float = MARGIN_X,
                     draft: bool = False) -> float:
    """★ UAT 21, TC-11: one label on 6 in wide × 4 in tall stock, landscape.

    Across the top: the product and the signal word, the pictograms (beside
    the name when there is room for both, under it when not) and the code at
    the top right. Under that, two columns read down then across: the
    manufacturer, the emergency contact, every statement, PPE and first aid.
    The approval line across the foot. Every size fixed, none under 8 pt.

    Measured and drawn by the same routine, as `_one_label` is. Returns the
    height it needs; when the second column runs past the foot, that is more
    than the label has, which is how the caller knows to leave statements off.
    """
    inner = left + ZEBRA_PAD
    full_w = size.width - 2 * ZEBRA_PAD
    box_bottom = top - size.height

    def lines_of(text: str, font: str, pts: float, width: float) -> tuple[str, list[str]]:
        if pdf_fonts.has_cjk(text):
            font = pdf_fonts.font_for(text, bold=font.endswith("Bold"))
        return font, _wrap(c, text, font, pts, width)

    def set_font(font: str, pts: float, lead: float) -> None:
        # The leading travels with the size, so a text object never inherits
        # one set for a different size.
        c.setFont(font, pts, leading=lead)

    if draw:
        c.setStrokeColor(black)
        c.setLineWidth(1)
        c.rect(left, box_bottom, size.width, size.height)

    # ── The code, top right ─────────────────────────────────────────────────
    caption = "Scan for the SDS"
    qr_col = max(ZEBRA_QR, c.stringWidth(caption, "Helvetica", 8))
    qr_x = left + size.width - ZEBRA_PAD - qr_col
    qr_bottom = top - ZEBRA_PAD - ZEBRA_QR
    caption_y = qr_bottom - 3.4 * mm
    if draw:
        _qr(c, chemical_id, qr_x + (qr_col - ZEBRA_QR) / 2, qr_bottom, ZEBRA_QR)
        set_font("Helvetica", 8, 9.6)
        c.drawCentredString(qr_x + qr_col / 2, caption_y, caption)
    head_w = qr_x - 3 * mm - inner

    # ── Product, signal word and pictograms ─────────────────────────────────
    title = [(label.product_identifier, "Helvetica-Bold", 15.0, 6.2 * mm, black)]
    if label.signal_word:
        title.append((label.signal_word.upper(), "Helvetica-Bold", 18.0, 7.2 * mm,
                      GHS_RED if label.signal_word == "Danger" else black))

    def title_height(width: float) -> float:
        return sum(len(lines_of(t, f, p, width)[1]) * lead for t, f, p, lead, _ in title)

    names = list(label.pictograms or [])

    def pict_rows(width: float) -> tuple[int, float]:
        """How many abreast, and their side, in `width`."""
        if not names:
            return 0, 0.0
        # (A hair of slack: exactly three abreast must not round down to two.)
        fits = max(1, int((width + ZEBRA_PICT_GAP + 0.01) // (ZEBRA_PICT + ZEBRA_PICT_GAP)))
        per_row = min(len(names), fits)
        rows = -(-len(names) // per_row)
        per_row = -(-len(names) // rows)          # even the rows out
        side = min(ZEBRA_PICT, (width - (per_row - 1) * ZEBRA_PICT_GAP) / per_row)
        return per_row, side

    def pict_height(width: float) -> float:
        per_row, side = pict_rows(width)
        if not per_row:
            return 0.0
        rows = -(-len(names) // per_row)
        return rows * side + (rows - 1) * ZEBRA_PICT_GAP

    # Beside: the pictograms at the right of the head, the name in what is left.
    beside_pict_w = 0.0
    if names:
        per_row = min(len(names), 4)
        rows = -(-len(names) // per_row)
        per_row = -(-len(names) // rows)
        beside_pict_w = per_row * ZEBRA_PICT + (per_row - 1) * ZEBRA_PICT_GAP
    beside_title_w = head_w - beside_pict_w - 3 * mm
    beside_h = (max(title_height(beside_title_w), pict_height(beside_pict_w))
                if names and beside_title_w >= ZEBRA_MIN_TITLE_W else None)
    under_h = title_height(head_w) + (1.5 * mm + pict_height(head_w) if names else 0)
    beside = beside_h is not None and beside_h <= under_h
    title_w = beside_title_w if beside else head_w

    y = top - ZEBRA_PAD
    for text, font, pts, lead, colour in title:
        font, wrapped = lines_of(text, font, pts, title_w)
        for one in wrapped:
            if draw:
                set_font(font, pts, lead)
                c.setFillColor(colour)
                c.drawString(inner, y - pts, one)
                c.setFillColor(black)
            y -= lead
    if names:
        if beside:
            px0, pw, py = inner + title_w + 3 * mm, beside_pict_w, top - ZEBRA_PAD
        else:
            px0, pw, py = inner, head_w, y - 1.5 * mm
        per_row, side = pict_rows(pw)
        for start in range(0, len(names), per_row):
            row = names[start:start + per_row]
            if draw:
                row_w = len(row) * side + (len(row) - 1) * ZEBRA_PICT_GAP
                x0 = px0 + (pw - row_w) / 2
                for k, name in enumerate(row):
                    _pictogram(c, x0 + k * (side + ZEBRA_PICT_GAP), py - side, side,
                               (artwork or {}).get(str(name).strip().upper()),
                               str(name), small_pt=8)
            py -= side + ZEBRA_PICT_GAP
        y = min(y, py + ZEBRA_PICT_GAP)
    y = min(y, caption_y - 1.5 * mm) - 2 * mm

    # ── The approval line, at the foot ──────────────────────────────────────
    foot_font, foot = lines_of(_footer_text(label, draft), "Helvetica-Oblique",
                               ZEBRA_FOOT_PT, full_w)
    foot_h = len(foot) * ZEBRA_FOOT_LEAD
    floor = box_bottom + ZEBRA_PAD + foot_h + 1.5 * mm

    # ── Everything else, in two columns ─────────────────────────────────────
    # (text, font, pts, lead, colour, gap above, kept with the next line)
    body, lead = BODY_PT, BODY_LEAD
    blocks: list[tuple[str, str, float, float, object, float, bool]] = []
    contact = getattr(label, "supplier_contact", None)
    if label.supplier or contact:
        blocks.append(("MANUFACTURER", "Helvetica-Bold", body, lead, black, 0, True))
        blocks.append((" · ".join(x for x in (label.supplier, contact) if x), "Helvetica",
                       body, lead, HexColor("#333333"), 0, False))
    emergency = getattr(label, "emergency_contact", None)
    if emergency:
        blocks.append(("EMERGENCY HEALTH CONTACT", "Helvetica-Bold", body, lead, GHS_RED,
                       1.5 * mm if blocks else 0, True))
        blocks.append((emergency, "Helvetica", body, lead, black, 0, False))
    first_statement = 1.5 * mm if blocks else 0
    for entry in list(label.hazard_statements or []):
        blocks.append((_statement(entry), "Helvetica-Bold", HAZARD_PT, HAZARD_LEAD, black,
                       first_statement, False))
        first_statement = 0
    gap = 1 * mm
    for entry in list(label.precautionary_statements or []):
        blocks.append((_statement(entry), "Helvetica", body, lead, black, gap, False))
        gap = 0
    omitted = getattr(label, "omitted_statements", 0)
    if omitted:
        blocks.append((f"+{omitted} more statement{'s' if omitted != 1 else ''} on the safety "
                       "data sheet — scan the code", "Helvetica-Bold", body, lead, black,
                       0, False))
    if label.ppe_note:
        blocks.append(("PPE REQUIRED", "Helvetica-Bold", body, lead, black, 1.5 * mm, True))
        blocks.append((label.ppe_note, "Helvetica", body, lead, black, 0, False))
    if label.first_aid:
        blocks.append(("FIRST AID", "Helvetica-Bold", body, lead, GHS_RED, 1.5 * mm, True))
        blocks.append((label.first_aid, "Helvetica", body, lead, black, 0, False))

    col_w = (full_w - ZEBRA_COL_GAP) / 2
    lines: list[tuple[str, str, float, float, object, float, bool]] = []
    for text, font, pts, ld, colour, above, keep in blocks:
        font, wrapped = lines_of(text, font, pts, col_w)
        for k, one in enumerate(wrapped):
            lines.append((one, font, pts, ld, colour, above if k == 0 else 0, keep))

    col_top = y
    column = 0
    x = inner
    lowest = y
    for k, (one, font, pts, ld, colour, above, keep) in enumerate(lines):
        need = above + ld + (lines[k + 1][3] if keep and k + 1 < len(lines) else 0)
        if column == 0 and y - need < floor and y < col_top:
            column, x, y = 1, inner + col_w + ZEBRA_COL_GAP, col_top
            above = 0
        if y < col_top:
            y -= above
        if draw:
            set_font(font, pts, ld)
            c.setFillColor(colour)
            c.drawString(x, y - pts, one)
            c.setFillColor(black)
        y -= ld
        lowest = min(lowest, y)

    if draw:
        c.setFillColor(HexColor("#444444"))
        fy = box_bottom + ZEBRA_PAD + foot_h - ZEBRA_FOOT_PT
        for one in foot:
            set_font(foot_font, ZEBRA_FOOT_PT, ZEBRA_FOOT_LEAD)
            c.drawString(inner, fy, one)
            fy -= ZEBRA_FOOT_LEAD
        c.setFillColor(black)
    if draw and draft:
        c.saveState()
        c.setFillColor(HexColor("#9a9a9a"))
        if hasattr(c, "setFillAlpha"):
            c.setFillAlpha(0.35)
        c.translate(left + size.width / 2, top - size.height / 2)
        c.rotate(28)
        c.setFont("Helvetica-Bold", size.height / 2.4)
        c.drawCentredString(0, -size.height / 8, "DRAFT")
        c.restoreState()
    return (top - lowest) + 1.5 * mm + foot_h + ZEBRA_PAD


def _statement(entry) -> str:
    """One hazard or precautionary statement as a line of text.

    ★ Round 9, TC-01: "remove the hazard statement and precautionary
    numberings from the label. they do not need to print … leave the
    statements as is." The wording only; the code (H302, P210) is printed
    only for a statement that has no wording, where it is all there is.
    """
    if isinstance(entry, dict):
        code = (entry.get("code") or "").strip()
        text = (entry.get("text") or "").strip()
        if text and code and text.startswith(code):
            text = text[len(code):].lstrip(" :-—")
        return text or code
    return str(entry)


class _Trimmed:
    """The label as printed on the small stock when not everything fits: the
    same label, its statement lists shortened, and the count of what went."""

    def __init__(self, label, hazards: list, precautions: list, omitted: int):
        self._label = label
        self.hazard_statements = hazards
        self.precautionary_statements = precautions
        self.omitted_statements = omitted

    def __getattr__(self, name):
        return getattr(self._label, name)


def render(label, *, chemical_id: str, copies: int = 2,
           artwork: dict[str, bytes] | None = None,
           size: str = DEFAULT_SIZE, _strict: bool = False,
           sds_available: bool = False, draft: bool = False) -> tuple[bytes, LabelSize]:
    """The PDF and the stock it was laid out for. See `render_with_omitted`."""
    pdf, used, _ = render_with_omitted(
        label, chemical_id=chemical_id, copies=copies, artwork=artwork, size=size,
        _strict=_strict, sds_available=sds_available, draft=draft)
    return pdf, used


def render_with_omitted(label, *, chemical_id: str, copies: int = 2,
                        artwork: dict[str, bytes] | None = None,
                        size: str = DEFAULT_SIZE, _strict: bool = False,
                        sds_available: bool = False,
                        draft: bool = False) -> tuple[bytes, LabelSize, int]:
    """One or more labels to an A4 sheet, laid out for a laminator.

    ★ Measured before it is drawn. The type shrinks to fit within a floor, and
    if the content will not fit even there this raises `LabelTooLarge` naming
    what overflowed — because the alternative, which is what this did before, is
    a label missing a hazard statement and saying nothing about it.
    """
    if size == FIT:
        # Smallest first, each held to readable type — "fit" never shrinks a
        # label below that to stay small. The last is tried without a net so
        # its own overflow message is the one that reaches the caller.
        for candidate in SIZES[:-1]:
            try:
                return render_with_omitted(label, chemical_id=chemical_id, copies=copies,
                                           artwork=artwork, size=candidate.code, _strict=True,
                                           draft=draft)
            except LabelTooLarge:
                continue
        return render_with_omitted(label, chemical_id=chemical_id, copies=copies,
                                   artwork=artwork, size=SIZES[-1].code, draft=draft)

    chosen = BY_SIZE.get(size) or SIZES[1]
    page_w, page_height = chosen.page or A4
    on_stock = chosen.page is not None
    left = STOCK_MARGIN if on_stock else MARGIN_X
    first_top = page_height - (STOCK_MARGIN if on_stock else 10 * mm)

    buffer = io.BytesIO()
    c = pdfcanvas.Canvas(buffer, pagesize=(page_w, page_height))

    # ── Find a scale that fits ──────────────────────────────────────────────
    # Stepped rather than solved: the layout is not linear in the scale, because
    # wrapping changes the number of lines.
    # The Zebra label keeps its own padding inside the box (ZEBRA_PAD).
    usable = chosen.height - (0 if chosen.zebra else 2 * mm if on_stock else 10 * mm)

    def need(at_scale: float, lbl=label) -> float:
        return _one_label(c, lbl, chemical_id, first_top, artwork,
                          size=chosen, scale=at_scale, draw=False, left=left)

    scale = chosen.scale
    needed = need(scale)
    floor = chosen.scale if chosen.always_prints else chosen.scale * MIN_SCALE_FACTOR
    while needed > usable and scale > floor:
        scale = max(floor, scale - 0.02)
        needed = need(scale)

    # ★ Round 6, TC-09: "regardless of the information on the SDS, the whmis
    # requirements say the label must be on workplace bottles." So the small
    # label, asked for by name, is not refused for want of room: at its readable
    # floor it leaves statements off the end — precautionary first, then hazard —
    # and prints how many, pointing to the data sheet the code opens. A workplace
    # label must carry the identifier, safe handling and a reference to the SDS;
    # the identifier, signal word, pictograms, PPE, first aid and manufacturer
    # always stay. ★ Only where there is a current data sheet to point to — with
    # none, "scan the code" would lead nowhere and this refuses as before. HSE is
    # asked to confirm this reading on the round-7 page.
    printed = label
    omitted = 0
    if needed > usable and chosen.always_prints and not _strict and sds_available:
        hazards = list(label.hazard_statements or [])
        precautions = list(label.precautionary_statements or [])
        while needed > usable and (hazards or precautions):
            if precautions:
                precautions.pop()
            else:
                hazards.pop()
            omitted += 1
            printed = _Trimmed(label, hazards, precautions, omitted)
            needed = need(scale, printed)

    if needed > usable:
        over = (needed - usable) / mm
        raise LabelTooLarge(
            f"This label does not fit {chosen.label.split(' — ')[0].lower()} — "
            f"it needs about {over:.0f} mm more than the label has, with "
            f"{len(label.hazard_statements or [])} hazard statements and "
            f"{len(label.precautionary_statements or [])} precautionary ones. "
            f"Print it on a larger label, or shorten the PPE and first-aid notes."
        )

    per_page = chosen.per_page
    for index in range(max(1, copies)):
        slot = index % per_page
        if slot == 0 and index:
            c.showPage()
        top = first_top - slot * (chosen.height + 8 * mm)
        _one_label(c, printed, chemical_id, top, artwork, size=chosen, scale=scale, left=left,
                   draft=draft)

    c.showPage()
    c.save()
    return buffer.getvalue(), chosen, omitted
