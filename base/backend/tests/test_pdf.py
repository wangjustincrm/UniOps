"""PDF (phase 2 gap 9, uniops_base/pdf.py): the shared layout — the header, cards, a table that fits and repeats its
head, the totals, "Page n of m" — CJK text in an embedded TrueType subset (WenQuanYi Zen Hei; PDF_CJK_FONT), and
every value escaped. The checks read what is drawn: the PDF's content streams, decompressed."""
from __future__ import annotations

import base64
import logging
import re
import zlib
from datetime import date
from decimal import Decimal

import pytest

from uniops_base import pdf
from uniops_base.pdf import BLUE, GOLD, Card, Col, Company, build, cards, closing, day, gap, header, items, money, note, qty

ACME = Company("Northwind Supply", ["12 King St W", "Toronto ON M5H 1A1"], email="orders@example.com", phone="416-555-0100")


def drawn(data: bytes) -> bytes:
    """Every content stream, decoded (ReportLab writes them ASCII85 then Flate)."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1).strip()
        if raw.endswith(b"~>"):                                               # ReportLab's ASCII85: no "<~"
            raw = base64.a85decode(raw[:-2].replace(b"\n", b""))
        try:
            out.append(zlib.decompress(raw))
        except zlib.error:
            out.append(raw)
    return b"\n".join(out)


def pages(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page[^s]", data))


def embeds_cjk(data: bytes) -> bool:
    return b"/FontFile2" in data and re.search(rb"/BaseFont /[A-Z]{6}\+WenQuanYiZenHei", data) is not None


def document(rows: int = 3, *, ship_to: str = "Harbour Foods", note_text: str | None = None, company: Company = ACME,
             title: str = "PO-1042") -> bytes:
    cols = [Col("Item", 1.2), Col("Description", 4), Col("Qty", 1, "RIGHT"), Col("Price", 1.2, "RIGHT"),
            Col("Amount", 1.4, "RIGHT", strong=True)]
    body = [[f"SKU-{i:03}", (f"Milk powder 900 g, case {i}", "lot 2026-12"), qty(Decimal("1200")), money(Decimal("12.5")),
             money(Decimal("15000"))] for i in range(rows)]
    story = [header(company, BLUE, "Purchase order", title, facts=[("Date", day(date(2026, 12, 18))), ("Terms", "Net 30")]),
             gap(), cards([Card("Ship to", name=ship_to, lines=["88 Queen St", "Ottawa ON"], small=["Dock 4"]),
                           Card("Details", facts=[("Buyer", "Dana Clarke"), ("Currency", "CAD")])], BLUE),
             gap(), items(cols, body, BLUE, foot=["", "Total", "", "", money(Decimal("15000") * rows)])]
    if note_text:
        story += [gap(), note(note_text, BLUE)]
    story += [gap(), closing("Notes", ["Deliver weekdays 8–4."], [("Subtotal", money(Decimal("45000"))),
                                                               ("Balance due", money(Decimal("45000")))], BLUE)]
    return build(story, company=company, title=title, theme=BLUE)


@pytest.fixture(autouse=True)
def fresh_font():
    pdf.reset_font()
    yield
    pdf.reset_font()


def test_a_document_has_its_header_cards_table_totals_and_page_n_of_m():
    data = document()
    assert data.startswith(b"%PDF-") and pages(data) == 1
    seen = drawn(data)
    for words in (b"NORTHWIND SUPPLY", b"PURCHASE ORDER", b"PO-1042", b"18-Dec-2026", b"Harbour Foods", b"BALANCE DUE",
                  b"45,000.00", b"1,200", b"Page 1 of 1"):
        assert words in seen, words


def test_a_long_table_runs_onto_more_pages_its_head_on_each_and_every_page_counted():
    data = document(rows=120)
    n = pages(data)
    assert n >= 3
    seen = drawn(data)
    assert seen.count(b"Description") == n                                     # the head repeats on every page
    for i in range(1, n + 1):
        assert f"Page {i} of {n}".encode() in seen


def test_the_columns_are_shares_of_the_page_width_so_a_wide_table_still_fits():
    cols = [Col(f"C{i}", 1 + i % 3) for i in range(14)]
    t = items(cols, [[f"v{i}" for i in range(14)]], GOLD)
    assert abs(sum(t._colWidths) - pdf.WIDTH) < 0.01


def test_every_value_is_escaped_never_read_as_markup():
    evil = 'A <b>bold</b> & <font name="Nope">x</font> &amp; <img src="/etc/passwd"/>'
    data = document(ship_to=evil, note_text=evil)                              # unescaped, the font tag would raise
    said = [b"".join(re.findall(rb"\(((?:[^()\\]|\\.)*)\) Tj", line)) for line in drawn(data).split(b"\n")]
    shown = [line for line in said if b"bold" in line]
    assert len(shown) == 2                                                      # the card and the note
    flat = [line.replace(b" ", b"") for line in shown]                          # a word space may fall between Tj runs
    assert all(line.startswith(b'A<b>bold</b>&<fontname="Nope">x</font>&amp;<imgsrc="/etc/passwd"/>') for line in flat), shown


def test_cjk_text_is_drawn_in_the_embedded_font_and_latin_alone_embeds_nothing():
    assert not embeds_cjk(document())
    data = document(ship_to="上海光明乳业 Shanghai")
    assert embeds_cjk(data)
    assert b"Shanghai" in drawn(data)                                          # the Latin part stays Helvetica


def test_a_cjk_company_name_in_the_footer_is_drawn_in_the_cjk_font_not_as_boxes():
    assert pdf._footer_font("北方乳业 Northern Dairy") == pdf.CJK_FONT
    assert pdf._footer_font("Northern Dairy  ·  Page 1 of 2") == "Helvetica"
    data = document(company=Company("北方乳业 Northern Dairy", ["1 Main St"]), title="订单 PO-7")
    assert embeds_cjk(data)
    assert re.search(rb"/F\d+\+\d+ 7 Tf [^\n]*Page 1 of 1\) Tj", drawn(data))  # the footer in the subset font


def test_without_the_font_the_text_falls_back_and_it_is_said_once(monkeypatch, caplog):
    monkeypatch.setenv("PDF_CJK_FONT", "/nowhere/font.ttc")
    monkeypatch.setattr(pdf, "CJK_PATHS", ())
    with caplog.at_level(logging.WARNING, logger="uniops_base.pdf"):
        a = document(ship_to="上海")
        b = document(ship_to="北京")
    assert not embeds_cjk(a) and not embeds_cjk(b) and a.startswith(b"%PDF-")
    said = [r.getMessage() for r in caplog.records if r.name == "uniops_base.pdf"]
    assert said == ["PDF: no CJK font at /nowhere/font.ttc; Chinese text will not print (FileNotFoundError)"]
    assert pdf.cjk_font_status() == {"ok": False, "path": "/nowhere/font.ttc", "says": "Chinese text will not print"}


def test_with_the_font_the_status_says_chinese_prints():
    status = pdf.cjk_font_status()
    assert status["ok"] is True and status["says"] is None and str(status["path"]).endswith(".ttc")


def test_a_bad_logo_is_left_out_and_said_and_a_good_one_is_drawn(caplog):
    with caplog.at_level(logging.WARNING, logger="uniops_base.pdf"):
        data = document(company=Company("Northwind Supply", ["x"], logo=b"not an image"))
    assert data.startswith(b"%PDF-") and "company logo not drawn" in caplog.text
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    with_logo = document(company=Company("Northwind Supply", ["x"], logo=png))
    assert b"/Subtype /Image" in with_logo


def test_values_as_people_write_them():
    assert (money(Decimal("1234567.5")), money(None)) == ("1,234,567.50", "")
    assert (qty(Decimal("1200")), qty("12.50"), qty(Decimal("0.125")), qty(None)) == ("1,200", "12.5", "0.125", "")
    assert (day(date(2026, 1, 5)), day(None)) == ("05-Jan-2026", "")
