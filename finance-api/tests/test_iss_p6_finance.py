"""Batch p6 (Finance): ISS-0388 points 1-2, ISS-0402 points 2-5."""
import uuid
from datetime import date
from decimal import Decimal

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.api.v1.ap_ledger_health import _authorize_judgement
from app.crud import account_balance as ab
from app.crud import gl as gl_crud
from app.crud import journal_voucher as jv_crud
from app.db.base import get_db
from app.main import app
from app.models.mirrors import BudgetAccount
from app.services import ap_duplicate_invoices as dup
from app.services import ap_ledger_health as health
from tests.test_account_balance import _cc, _posted_dim_event, _posted_event
from tests.test_ap_duplicate_invoices import _bill as _dup_bill
from tests.test_ap_duplicate_invoices import _exec
from tests.test_ap_health_evidence import _bill as _health_bill
from tests.test_payments_hub import _h, _rec


@pytest_asyncio.fixture
async def client(db_session):
    async def _override():
        yield db_session
    app.dependency_overrides[get_db] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


# ── ISS-0388: Payments hub ───────────────────────────────────────────────────

async def test_total_paid_leaves_out_reversed_payments(client, db_session):
    await _rec(db_session, amount="100.00")
    await _rec(db_session, amount="21.83")
    reversed_ = await _rec(db_session, amount="103.00")
    reversed_.status = "cancelled"
    await db_session.flush()

    rows = (await client.get("/finance/v1/payments/summary", headers=_h())).json()
    cad = next(r for r in rows if r["currency"] == "CAD")
    assert (cad["count"], cad["total"]) == (2, "121.83")
    # The list itself still shows every payment, reversed ones included.
    assert (await client.get("/finance/v1/payments", headers=_h())).json()["total"] == 3
    # Asked for explicitly, the cancelled ones are summed on their own.
    rows = (await client.get("/finance/v1/payments/summary?status=cancelled",
                             headers=_h())).json()
    assert [(r["count"], r["total"]) for r in rows] == [(1, "103.00")]


async def test_method_filter_offers_the_stored_methods(client, db_session):
    await _rec(db_session, method="bank_transfer")
    await _rec(db_session, method="bank_transfer")
    await _rec(db_session, method="cheque")
    r = await client.get("/finance/v1/payments/methods", headers=_h())
    assert r.status_code == 200, r.text
    assert r.json() == ["bank_transfer", "cheque"]
    # Every option finds its payments.
    body = (await client.get("/finance/v1/payments?payment_method=bank_transfer",
                             headers=_h())).json()
    assert body["total"] == 2
    # Same read gate as the list.
    assert (await client.get("/finance/v1/payments/methods",
                             headers=_h("requester"))).status_code == 403


# ── ISS-0402 point 2: AP Subledger Health tripwire ───────────────────────────

async def test_disagreeing_gaps_do_not_cancel_out(db_session):
    _health_bill("B-NEG", [("INV-N", "100.00", "90.00")], sc="SN", name="Neg Co")
    _health_bill("B-POS", [("INV-P", "100.00", "110.00")], sc="SP", name="Pos Co")
    out = await health.summary(db_session)
    cad = next(c for c in out["currencies"] if c["currency"] == "CAD")
    inc = cad["inconsistent"]
    assert inc["suppliers"] == 2
    assert Decimal(inc["gap"]) == 0                 # the net, as before
    assert Decimal(inc["abs_gap"]) == Decimal("20.00")


# ── ISS-0402 point 3: Budget Actual exceptions ───────────────────────────────

async def test_exceptions_list_every_line_the_grid_cannot_place(db_session):
    cc = await _cc(db_session, "GA-0107", "SC")
    it, pay = uuid.uuid4(), uuid.uuid4()
    db_session.add_all([
        BudgetAccount(id=it, code="CRM003", name="IT General Fee", is_active=True),
        BudgetAccount(id=pay, code="CRM007", name="Payroll", is_active=True),
    ])
    await db_session.flush()
    # no cost center, with an NC cost-center code (was already listed)
    await _posted_dim_event(db_session, "6602", "102.00", ba_id=it, period="2025-08")
    # no cost center and no NC code either (was left out)
    await _posted_dim_event(db_session, "6602", "101.00", ba_id=it, period="2025-08")
    # cost center but no budget account (was left out)
    await _posted_dim_event(db_session, "6602", "207.00", cc_id=cc, period="2025-08")
    # payroll with no cost center: category level, not an exception
    await _posted_dim_event(db_session, "6602", "300.00", ba_id=pay, period="2025-08")
    # placed normally
    await _posted_dim_event(db_session, "6602", "50.00", cc_id=cc, ba_id=it, period="2025-08")
    await jv_crud.backfill_posted_jvs(db_session)
    await db_session.execute(text(
        "update journal_voucher_lines set nc_cc_code = 'X' "
        "where account_code = '6602' and cost_center_id is null and local_debit = 102"))
    await db_session.flush()

    grid = await ab.budget_actual_grid(db_session, "2025-08", {})
    rows = grid["unmapped"]
    got = sorted(((r["nc_cc_code"], r["actual"], tuple(r["missing"])) for r in rows),
                 key=lambda t: (t[0] or "", t[1]))
    assert got == sorted([
        ("X", "102.00", ("cost_center",)),
        (None, "101.00", ("cost_center",)),
        (None, "207.00", ("budget_account",)),
    ], key=lambda t: (t[0] or "", t[1]))
    assert sum(r["line_count"] for r in rows) == 3
    # Each row's Vouchers drill lists exactly its own line (ISS-0402 leftover).
    for r in rows:
        d = await ab.budget_actual_exception_vouchers(
            db_session, "2025-08", r["account_code"], r["nc_cc_code"],
            r["income_expense_code"], tuple(r["missing"]))
        assert [x["local_debit"] for x in d["rows"]] == [r["actual"]]


# ── ISS-0402 leftover: drill of an unmapped NC income-expense code ───────────

async def test_exception_drill_lists_only_the_rows_lines(client, db_session):
    cc = await _cc(db_session, "GA-0108", "SC")
    it, pay = uuid.uuid4(), uuid.uuid4()
    db_session.add_all([
        BudgetAccount(id=it, code="CRM003", name="IT General Fee", is_active=True),
        BudgetAccount(id=pay, code="CRM007", name="Payroll", is_active=True),
    ])
    await db_session.flush()
    # The exception row: an NC code with no budget account, cost center set.
    for amt in ("10.00", "20.00", "30.00"):
        await _posted_dim_event(db_session, "6602", amt, cc_id=cc,
                                value_text="CRM777", period="2025-01")
    # Same account, other rows / not exceptions: must not be in the drill.
    await _posted_dim_event(db_session, "6602", "500.00", cc_id=cc, ba_id=it, period="2025-01")
    await _posted_dim_event(db_session, "6602", "40.00", cc_id=cc,
                            value_text="CRM888", period="2025-01")
    await _posted_dim_event(db_session, "6602", "60.00", ba_id=it, period="2025-01")
    await _posted_dim_event(db_session, "6602", "70.00", ba_id=pay, period="2025-01")
    await jv_crud.backfill_posted_jvs(db_session)

    rows = (await ab.budget_actual_grid(db_session, "2025-01", {}))["unmapped"]
    row = next(r for r in rows if r["income_expense_code"] == "CRM777")
    assert (row["missing"], row["actual"], row["line_count"]) == (
        ["budget_account"], "60.00", 3)

    r = await client.get("/finance/v1/gl/budget-actual-grid/exception-vouchers",
                         params={"period": "2025-01", "account_code": "6602",
                                 "income_expense_code": "CRM777",
                                 "missing": "budget_account"}, headers=_h())
    assert r.status_code == 200, r.text
    got = r.json()["rows"]
    assert sorted(x["local_debit"] for x in got) == ["10.00", "20.00", "30.00"]
    assert sum(Decimal(x["local_debit"]) for x in got) == Decimal(row["actual"])

    # The no-cost-center row with a mapped item: its one line, not the payroll one.
    r = await client.get("/finance/v1/gl/budget-actual-grid/exception-vouchers",
                         params={"period": "2025-01", "account_code": "6602",
                                 "income_expense_code": "CRM003",
                                 "missing": "cost_center"}, headers=_h())
    assert [x["local_debit"] for x in r.json()["rows"]] == ["60.00"]

    bad = await client.get("/finance/v1/gl/budget-actual-grid/exception-vouchers",
                           params={"period": "2025-01", "account_code": "6602",
                                   "missing": "other"}, headers=_h())
    assert bad.status_code == 422


# ── ISS-0402 point 4: Balance Sheet rows left out ────────────────────────────

async def test_balance_sheet_lists_accounts_not_in_the_chart(db_session):
    await _posted_event(db_session, "2026-07", debit_acct="1010", amount="399.00")
    await jv_crud.backfill_posted_jvs(db_session)
    # The credit side ("2000" in _posted_event) re-pointed at an account the
    # chart of accounts does not have.
    await db_session.execute(text(
        "update journal_voucher_lines set account_code = '9988' where account_code = '2000'"))
    await db_session.flush()

    bs = await gl_crud.balance_sheet(db_session, "2026-07")
    assert bs["balanced"] is False
    assert bs["unmapped"] == [{"account_code": "9988", "amount": "-399.00"}]
    assert bs["unmapped_total"] == "-399.00"
    is_ = await gl_crud.income_statement(db_session, "2026-07")
    assert [r["account_code"] for r in is_["unmapped"]] == ["9988"]


# ── ISS-0402 point 5: reviewer's name ────────────────────────────────────────

async def test_judgement_is_recorded_under_the_users_name(db_session):
    uid = uuid.uuid4()
    await db_session.execute(text(
        "INSERT INTO users (id, email, full_name) VALUES (:id, 'ap@example.com', 'Alice Clerk')"),
        {"id": uid})
    await db_session.flush()
    # The access token carries only sub and role.
    got_uid, name = await _authorize_judgement(
        db_session, {"sub": str(uid), "role": "finance_manager"})
    assert (got_uid, name) == (uid, "Alice Clerk")


async def test_review_without_a_stored_name_shows_the_reviewer(db_session):
    uid = uuid.uuid4()
    await db_session.execute(text(
        "INSERT INTO users (id, email, full_name) VALUES (:id, 'bp@example.com', 'Bob Reviewer')"),
        {"id": uid})
    await db_session.commit()
    _dup_bill("D7001", "10.00", inv="Z1")
    _dup_bill("D7002", "10.00", inv="Z1", open_="10.00")
    today = date(2026, 9, 25)
    f = next(f for f in await dup.findings(db_session, today=today))
    assert (await dup.review(db_session, f.key, f.bill_nos, "recovered", None, uid, None))["applied"]
    assert _exec("select reviewed_by_name from nc_ap_invoice_dup_reviews") == [(None,)]
    f = next(f for f in await dup.findings(db_session, today=today))
    assert f.review["reviewed_by_name"] == "Bob Reviewer"
