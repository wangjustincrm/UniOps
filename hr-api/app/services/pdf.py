"""A review printed in its form's layout (PR-RES-12): header, rating scale, the
sections in HR's order, comment boxes, signature lines, the company footer.
The probation form prints its 4 / 10 / 16-week columns side by side."""
from __future__ import annotations

import io
from datetime import date
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core import clock
from app.forms import builtin
from app.models.performance import HrReview, HrReviewRound

_S = getSampleStyleSheet()
TITLE = ParagraphStyle("t", parent=_S["Title"], fontSize=15, spaceAfter=4)
H = ParagraphStyle("h", parent=_S["Heading3"], fontSize=10.5, spaceBefore=8, spaceAfter=3)
BODY = ParagraphStyle("b", parent=_S["BodyText"], fontSize=8.5, leading=11)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#555555"))
GRID = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee"))]


def _p(text, style=BODY) -> Paragraph:
    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _date(d) -> str:
    """The site's date format, YYYY-MMM-DD."""
    if not d:
        return ""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d.year}-{d.strftime('%b').upper()}-{d.day:02d}"


def _service(start: date | None, on: date | None) -> str:
    if not start or not on:
        return ""
    months = (on.year - start.year) * 12 + on.month - start.month - (on.day < start.day)
    years, months = divmod(max(months, 0), 12)
    return f"{years} yr {months} mo" if years else f"{months} mo"


def _header(review: HrReview | None, definition: dict, printed_on: date) -> list:
    r = review
    cells = [
        ["Date", _date(printed_on), "", ""],
        ["Supervisor Name", r.reviewer_name if r else "", "Title", (r.reviewer_title or "") if r else ""],
        ["Employee Name", r.employee_name if r else "", "Title", (r.job_title or "") if r else ""],
    ]
    if "hire_date" in definition.get("header_fields", []):
        cells.append(["Employee Hire Date", _date(r.hire_date) if r else "", "Length of Service",
                      _service(r.hire_date, printed_on) if r else ""])
    t = Table([[_p(c) for c in row] for row in cells], colWidths=[34 * mm, 58 * mm, 30 * mm, 58 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return [t]


def _scale(definition: dict) -> list:
    scale = definition["scale"]
    out = [_p("Scoring    " + "     ".join(f"{s['value']} – {s['label']}" for s in scale), BODY)]
    if definition.get("show_scale_guideline"):
        out.append(Spacer(1, 3))
        rows = [[_p("Rating"), _p("Performance Level"), _p("Definition")]] + \
               [[_p(s["value"]), _p(s["label"]), _p(s["description"])] for s in scale]
        t = Table(rows, colWidths=[16 * mm, 40 * mm, 124 * mm])
        t.setStyle(TableStyle(GRID))
        out.append(t)
    return out


def _label(definition, value) -> str:
    return f"{value} – {builtin.scale_label(definition, value)}" if value is not None else ""


# A table cell never splits across pages: text taller than a page raised
# LayoutError (a 500 on the PDF; comments go up to 10,000 characters). Short
# text keeps the form's table layout as it was. A long comment box becomes one
# bordered paragraph that flows onto the next pages; a long item comment in a
# competency table is cut into a few rows that read as one cell.
_CHUNK = 2400          # "cost" of one piece: characters, plus _LINE per line break
_LINE = 80
# An item comment's rows are smaller pieces: a row that does not fit moves to
# the next page whole, and a big one left a third of the page empty.
_ROW = 800


def _cost(text: str) -> int:
    return len(text) + _LINE * (text.count("\n") + 1)


def _chunks(text: str | None, size: int = _CHUNK) -> list[str]:
    """Pieces of at most `size` cost, cut at a line break, else after a
    sentence, else at a space."""
    limit = size - _LINE
    pieces: list[str] = []
    for para in str(text or "").split("\n"):
        while len(para) > limit:
            cut = para.rfind(". ", 0, limit) + 1
            if cut < limit // 2:
                cut = para.rfind(" ", 0, limit)
            if cut < limit // 2:
                cut = limit
            pieces.append(para[:cut])
            para = para[cut:].lstrip(" ")
        pieces.append(para)
    out: list[str] = []
    cost = 0
    for piece in pieces:
        c = len(piece) + _LINE
        if out and cost + c <= size:
            out[-1] += "\n" + piece
            cost += c
        else:
            out.append(piece)
            cost = c
    return out or [""]


BOXED = ParagraphStyle("boxed", parent=BODY, borderWidth=0.4, borderColor=colors.HexColor("#999999"),
                       borderPadding=6, leftIndent=9, rightIndent=9, spaceBefore=9, spaceAfter=9)


# Room a long box needs to start on the page: its heading, prompt and a few lines.
_LONG_START = 40 * mm


def _box(title: str, text: str | None, prompt: str | None = None, lead: list | None = None) -> list:
    """`lead`: a heading above the box (e.g. the checkpoint's) that must not be
    left alone at the foot of a page."""
    lead = list(lead or [])
    if text and _cost(text) > _CHUNK:
        # A long box starts right under its heading and flows on: it moves to
        # the next page (with its headings) only when there is no room for a
        # start, never as a whole, which left a page almost empty.
        head = [_p(title, H)] + ([_p(prompt, SMALL)] if prompt else [])
        return [CondPageBreak(_LONG_START)] + lead + head + [_p(text, BOXED)]
    rows = [[_p(title, H)]]
    if prompt:
        rows.append([_p(prompt, SMALL)])
    rows.append([_p(text or " ")])
    t = Table(rows, colWidths=[180 * mm], minRowHeights=[0] * (len(rows) - 1) + [16 * mm])
    t.setStyle(TableStyle([("BOX", (0, -1), (-1, -1), 0.4, colors.HexColor("#999999"))]))
    return [KeepTogether(lead + [t])]


def _signatures(definition: dict, review: HrReview | None, rnd: HrReviewRound | None) -> list:
    names = {"supervisor": "Supervisor Name/Signature", "manager": "Manager Signature",
             "employee": "Employee Signature", "hr": "HR Signature (if applicable)"}
    rows = []
    for who in definition.get("signatures", []):
        signed = ""
        if rnd is not None and who == "employee" and rnd.acknowledged_at and rnd.ack_mode == "system":
            signed = f"Acknowledged in UniOps {_date(clock.local_date(rnd.acknowledged_at))}"
        if rnd is not None and who in ("supervisor", "manager") and rnd.submitted_at and review:
            signed = f"{review.reviewer_name} — submitted {_date(clock.local_date(rnd.submitted_at))}"
        rows.append([_p(names[who] + ":"), _p(signed), _p("Date:")])
    t = Table(rows, colWidths=[52 * mm, 98 * mm, 30 * mm], minRowHeights=[11 * mm] * len(rows))
    t.setStyle(TableStyle([("LINEBELOW", (1, 0), (1, -1), 0.4, colors.black), ("VALIGN", (0, 0), (-1, -1), "BOTTOM")]))
    return [Spacer(1, 6), t]


def _probation(review, rounds, definition, blank) -> list:
    out = []
    by_seq = {r.seq: r for r in rounds}
    cols = definition["rounds"]
    comp = next(s for s in definition["sections"] if s["type"] == "competencies")
    head = [_p("COMPETENCY")] + [_p(c["label"]) for c in cols]
    rows = [head]
    for item in comp["items"]:
        cells = [_p(f"<b>{escape(item['name'])}</b>", BODY)]
        cells[0] = Paragraph(f"<b>{escape(item['name'])}</b><br/>" + escape(item["description"]).replace("\n", "<br/>"), SMALL)
        for i, _ in enumerate(cols, start=1):
            r = by_seq.get(i)
            v = None if blank or r is None or r.answers is None else (r.answers.get("ratings") or {}).get(item["key"])
            cells.append(_p(v if v is not None else ""))
        rows.append(cells)
    rows.append([_p("<b>Overall Rating</b>")] + [
        _p("" if blank or by_seq.get(i) is None else builtin.scale_label(definition, (by_seq[i].answers or {}).get("overall")) or "")
        for i, _ in enumerate(cols, start=1)])
    rows[-1][0] = Paragraph("<b>Overall Rating</b>", BODY)
    t = Table(rows, colWidths=[96 * mm, 28 * mm, 28 * mm, 28 * mm])
    t.setStyle(TableStyle(GRID))
    out.append(t)
    for i, c in enumerate(cols, start=1):
        r = by_seq.get(i)
        answers = {} if blank or r is None else (r.answers or {})
        if not blank and (r is None or r.stage == "waiting"):
            continue
        lead = [_p(f"{c['label']}", H)]                 # the checkpoint's heading goes with its first box
        for s in definition["sections"]:
            if s["type"] == "comment":
                out += _box(s["title"], (answers.get("comments") or {}).get(s["key"]), s.get("prompt"), lead)
                lead = []
        if r is not None and r.employee_comments and not blank:
            out += _box("Employee Comments", r.employee_comments, lead=lead)
            lead = []
        out += lead
        out += _signatures(definition, review, None if blank else r)
    return out


def _single(review, rnd, definition, blank) -> list:
    out = []
    answers = {} if blank or rnd is None else (rnd.answers or {})
    ratings, item_comments = answers.get("ratings") or {}, answers.get("item_comments") or {}
    for s in definition["sections"]:
        kind = s["type"]
        if kind == "competencies":
            out.append(_p(s["title"] + (f" — {s['weight']}%" if s.get("weight") else ""), H))
            rows = [[_p("COMPETENCY"), _p("Rating")]]
            seams: list[int] = []
            for item in s["items"]:
                rows.append([Paragraph(f"<b>{escape(item['name'])}</b><br/>" + escape(item["description"]).replace("\n", "<br/>"), SMALL),
                             _p(_label(definition, ratings.get(item["key"])))])
                if s.get("item_comment"):
                    pieces = _chunks(item_comments.get(item["key"]), _ROW)
                    for n, piece in enumerate(pieces):
                        rows.append([_p(("Comments: " if n == 0 else "") + piece), _p("")])
                        if n:
                            seams.append(len(rows) - 1)
            t = Table(rows, colWidths=[140 * mm, 40 * mm])
            # A long comment's continuation rows read as one cell: no line above them.
            t.setStyle(TableStyle(GRID + [s for r in seams for s in (
                ("LINEABOVE", (0, r), (-1, r), 0.6, colors.white), ("TOPPADDING", (0, r), (-1, r), 0),
                ("BOTTOMPADDING", (0, r - 1), (-1, r - 1), 0))]))
            out.append(t)
        elif kind == "kpis":
            out.append(_p(f"{s['title']} — {s.get('weight', '')}%", H))
            if s.get("prompt"):
                out.append(_p(s["prompt"], SMALL))
            rows = [[_p(h) for h in ("KPI / Responsibility", "Target / Expected Standard", "Weight", "Actual Result", "Rating")]]
            kpis = answers.get("kpis") or [{}] * s.get("max_items", 5)
            for k in kpis:
                rows.append([_p(k.get("name")), _p(k.get("target")), _p(f"{k['weight']}%" if k.get("weight") else "%"),
                             _p(k.get("actual")), _p(k.get("rating") or "")])
            t = Table(rows, colWidths=[44 * mm, 52 * mm, 16 * mm, 50 * mm, 18 * mm])
            t.setStyle(TableStyle(GRID))
            out.append(t)
        elif kind == "comment":
            out += _box(s["title"], (answers.get("comments") or {}).get(s["key"]), s.get("prompt"))
        elif kind == "goals":
            out.append(_p(s["title"], H))
            rows = [[_p("Goal / Objective"), _p("Measure of Success"), _p("Target Date")]]
            for g in (answers.get("goals") or [{}] * s.get("max_items", 3)):
                rows.append([_p(g.get("goal")), _p(g.get("measure")), _p(g.get("target_date"))])
            t = Table(rows, colWidths=[70 * mm, 80 * mm, 30 * mm])
            t.setStyle(TableStyle(GRID))
            out.append(t)
        elif kind == "overall":
            sc = None if blank else builtin.score(definition, answers)
            if s.get("mode") == "calculated":
                total = f"{sc['total']:.2f} / 5.00 — {sc['level']}" if sc else "____ / 5.00"
                out.append(_p(f"{s['title']}: {total}", H))
            else:
                out.append(_p(f"{s['title']}: {_label(definition, answers.get('overall'))}", H))
        elif kind == "employee_comments":
            out += _box(s["title"], None if blank or rnd is None else rnd.employee_comments)
    if definition.get("acknowledgement"):
        out.append(Spacer(1, 4))
        out.append(_p(definition["acknowledgement"], SMALL))
    out += _signatures(definition, review, None if blank else rnd)
    return out


def _build(story_fn, definition: dict) -> bytes:
    buf = io.BytesIO()
    footer = definition.get("footer") or ""

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.drawCentredString(LETTER[0] / 2, 10 * mm, footer)
        canvas.drawRightString(LETTER[0] - 15 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=LETTER, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=18 * mm, title=definition.get("title"))
    doc.build(story_fn(), onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


def render(review: HrReview, rounds: list[HrReviewRound], definition: dict, *, blank: bool = False) -> bytes:
    def story():
        out = [_p(definition["title"], TITLE)]
        out += _header(review, definition, clock.today())
        out.append(Spacer(1, 4))
        out += _scale(definition)
        if definition.get("intro"):
            out += [Spacer(1, 4), _p(definition["intro"], SMALL)]
        out.append(Spacer(1, 6))
        if definition.get("rounds"):
            out += _probation(review, rounds, definition, blank)
        else:
            out += _single(review, rounds[0] if rounds else None, definition, blank)
        return out
    return _build(story, definition)


def render_blank_form(definition: dict) -> bytes:
    def story():
        out = [_p(definition["title"], TITLE)]
        out += _header(None, definition, clock.today())
        out += [Spacer(1, 4)] + _scale(definition)
        if definition.get("intro"):
            out += [Spacer(1, 4), _p(definition["intro"], SMALL)]
        out.append(Spacer(1, 6))
        out += _probation(None, [], definition, True) if definition.get("rounds") else _single(None, None, definition, True)
        return out
    return _build(story, definition)
