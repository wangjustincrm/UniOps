"""Text starting with "=" stays text in every finance .xlsx export (FIN-BA-07,
ISS-0420): a name like "=ACME" must not be written as a formula."""
import io
from datetime import date

import openpyxl

from app.services import bank_recon_report as rpt
from app.services.budget_rollup_export import build_rollup_xlsx
from app.services.predreal_export import build_budget_actual_xlsx
from app.services.xlsx_text import keep_text

NAME = "=ACME Freight"


def _formula_free(data: bytes) -> list[openpyxl.cell.Cell]:
    """Every cell of every sheet whose value is NAME, after asserting none of
    the workbook's cells is a formula."""
    wb = openpyxl.load_workbook(io.BytesIO(data))
    hits = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                assert cell.data_type != "f", f"{ws.title}!{cell.coordinate} is a formula"
                if cell.value == NAME:
                    hits.append(cell)
    return hits


def test_keep_text_marks_only_equals_strings():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "=SUM(1,2)"
    ws["A2"] = "plain"
    ws["A3"] = 12.5
    assert ws["A1"].data_type == "f"
    keep_text(wb)
    assert ws["A1"].data_type == "s" and ws["A1"].value == "=SUM(1,2)"
    assert ws["A2"].data_type == "s" and ws["A3"].data_type == "n"


def test_rollup_labels_stay_text_both_groupings():
    m = {"plan_period": "1", "actual_period": "1"}
    leaf = {**m, "cost_center_name": NAME, "cost_center_code": "X-1"}
    rollup = {
        "fiscal_year": 2026, "month_from": 1, "month_to": 1, "company": m,
        "by_expense_centre": [{**m, "code": "GA", "label": NAME, "children": [leaf]}],
        "by_department": [{**m, "code": "01", "label": NAME, "children": [leaf]}],
        "unallocated": {"actual_period": "0", "actual_ytd": "0", "breakdown": []},
        "reconciliation": {"placed_actual_period": "1", "unallocated_actual_period": "0",
                           "total_actual_period": "1"},
    }
    for group_by in ("centre", "department"):
        hits = _formula_free(build_rollup_xlsx(rollup=rollup, group_by=group_by,
                                               window_label="Jan"))
        assert len(hits) == 2   # the group row and its cost centre


def test_dashboard_vendor_export_names_stay_text():
    accounts = [{"account_id": "a1", "account_code": "5101010", "account_name": NAME,
                 "l1_code": "5101", "plan_by_month": {"1": "100.00"}, "plan_year": "100.00"}]
    partners = {"a1": [{"partner_name": NAME, "source": "voucher",
                        "by_month": {"1": "50.00"}, "year_total": "50.00"}]}
    hits = _formula_free(build_budget_actual_xlsx(
        accounts=accounts, nc_monthly={"a1": {1: "50.00"}}, fiscal_year=2026,
        cost_center_label="All Cost Centers", partners=partners))
    assert len(hits) == 2   # account name and vendor name


def test_bank_recon_payee_stays_text():
    snapshot = {
        "account": "RBC", "period_start": "2026-08-01", "period_end": "2026-08-31",
        "currency": "CAD", "prepared_by": "x",
        "summary": {"statement_opening": "0", "cleared_debit_total": "1",
                    "cleared_credit_total": "0", "statement_closing": "0",
                    "book_closing": "0", "difference": "0"},
        "cleared_payments": [{"date": "2026-08-04", "type": "Cheque", "ref": "1",
                              "payee": NAME, "amount": "1"}],
        "cleared_deposits": [], "outstanding_bank": [], "outstanding_book": [],
    }
    hits = _formula_free(rpt.render_xlsx(snapshot, date(2026, 9, 1), "x"))
    assert len(hits) == 1
