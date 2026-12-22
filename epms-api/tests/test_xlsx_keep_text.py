"""ISS-0420 A14 (EPMS part): text starting with "=" stays text in the
Receiving Report and AI Assistant Excel exports (Cassie, 2026-12-15).
Pure builder tests, no database."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook

from app.services.assistant_export import build_workbook
from app.services.receiving_report_xlsx import build_receiving_workbook


def _cells(data: bytes):
    wb = load_workbook(BytesIO(data))
    return [c for ws in wb.worksheets for row in ws.iter_rows() for c in row]


def _row(**over):
    base = dict(material_id="M-1", description="=HYPERLINK(\"http://x\",\"click\")",
                supplier="=ACME", po_number="PO-1", unit="EA", quantity=Decimal("2"),
                department="QA", requested_by="=1+1", date_ordered=date(2026, 12, 1),
                arrival_date=date(2026, 12, 2), left_warehouse_date=None,
                warehouse_receiver="", person_accepting="", lead_time_days=1,
                gr_number="GR-1")
    base.update(over)
    return SimpleNamespace(**base)


def test_receiving_report_keeps_equals_text():
    cells = _cells(build_receiving_workbook([_row()]))
    eq = [c for c in cells if isinstance(c.value, str) and c.value.startswith("=")]
    assert {c.value for c in eq} == {"=HYPERLINK(\"http://x\",\"click\")", "=ACME", "=1+1"}
    assert all(c.data_type == "s" for c in eq)
    # numbers and dates are untouched
    qty = [c for c in cells if c.row == 2 and c.column == 6][0]
    assert qty.value == 2 and qty.data_type == "n"


def test_receiving_report_without_equals_unchanged():
    cells = _cells(build_receiving_workbook([_row(description="Gloves", supplier="ACME",
                                                  requested_by="Jane")]))
    assert not any(c.data_type == "f" for c in cells)


def test_assistant_export_keeps_equals_text():
    data = build_workbook(
        question="=list vendors", entity_label="Vendors", query={"entity": "vendor"},
        rows=[{"name": "=ACME", "amount": "12.50"}], labels=["name", "amount"],
        headers={"name": "Name", "amount": "Amount"}, totals=None,
        truncated=False, row_cap=500, generated_for=None)
    cells = _cells(data)
    eq = [c for c in cells if isinstance(c.value, str) and c.value.startswith("=")]
    assert "=ACME" in {c.value for c in eq}
    assert "=list vendors" in {c.value for c in eq}
    assert all(c.data_type == "s" for c in eq)
    assert not any(c.data_type == "f" for c in cells)
