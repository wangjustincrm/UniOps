"""Bank Reconciliation v2 through the API — open, match, sign off, report.

The scenario is July 2026 in miniature, with the shapes that make the real month
hard kept intact:

  - a merged batch: one statement line, one payment file, three vendor payments,
    three ledger lines
  - a bill payment joined by its confirmation number
  - an internal transfer as a credit
  - a bank charge, one to one
  - a statement line whose ledger side is two lines and has no payment file

The ledger side is built the way nc_sync builds it — journal_voucher_lines on
100201 with a bank_account_id — because that column IS the feature's
prerequisite, and a test that faked the book side would not prove the wiring.
"""
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt

from app.core.config import settings
from app.db.base import get_db
from app.main import app
from app.models.bank import UNMATCHED, BankAccount, BankTransaction
from app.models.bank_recon import BankPaymentAdvice, BankPaymentAdviceLine
from app.models.coa import ChartOfAccount
from app.models.journal_voucher import POSTED, JournalVoucher, JournalVoucherLine
from app.models.nc_bank_account import NcBankAccount

D = Decimal
JUL = lambda d: date(2026, 7, d)  # noqa: E731


def _h(role="finance_manager"):
    tok = jwt.encode({"type": "access", "sub": str(uuid.uuid4()), "role": role, "name": "Test Preparer",
                      "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                     settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return {"Authorization": f"Bearer {tok}"}


@pytest_asyncio.fixture
async def client(db_session):
    async def _override():
        yield db_session
    app.dependency_overrides[get_db] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def scene(db_session):
    """One bank account, wired to NC, with both sides of a small July."""
    db_session.add_all([
        ChartOfAccount(code="1002", name="Cash on Bank", account_type="asset",
                       normal_balance="debit", is_postable=False),
        ChartOfAccount(code="100201", name="Checking", account_type="asset",
                       normal_balance="debit", is_postable=True, parent_code="1002"),
        ChartOfAccount(code="2202", name="Accounts payable", account_type="liability",
                       normal_balance="credit", is_postable=True),
        ChartOfAccount(code="6603", name="Financial expenses", account_type="expense",
                       normal_balance="debit", is_postable=True),
    ])
    nc = NcBankAccount(nc_pk="NCBANK1", code="1033760", acc_num="1033760",
                       # NC really does name this one in Chinese — that is the
                       # whole reason the label cannot come from here.
                       name="RBC加拿大元活期户", acc_name="RBC", bank_name="RBC-York Street",
                       currency="CAD")
    acct = BankAccount(name="RBC CAD", bank_name="RBC", account_masked="3760",
                       currency="CAD", ledger_account_code="100201",
                       nc_bank_account_code="1033760")
    db_session.add_all([nc, acct])
    await db_session.flush()

    other = NcBankAccount(nc_pk="NCBANK2", code="1060", name="BOC CAD", currency="CAD")
    db_session.add(other)
    await db_session.flush()

    async def voucher(num, day, lines, period="2026-07", month=7):
        jv = JournalVoucher(jv_number=f"JV-2026{month:02d}-{num:04d}", voucher_word="JV",
                            voucher_date=date(2026, month, day), fiscal_period=period,
                            status=POSTED, nc_source_pk=f"NCPK{num}", source_service="nc")
        db_session.add(jv)
        await db_session.flush()
        for i, (acc, dr, cr, summary, bank_id) in enumerate(lines, start=1):
            db_session.add(JournalVoucherLine(
                jv_id=jv.id, line_no=i, account_code=acc, summary=summary,
                orig_debit=D(dr), orig_credit=D(cr),
                local_debit=D(dr), local_credit=D(cr), currency="CAD",
                bank_account_id=bank_id))
        await db_session.flush()
        return jv

    B, O = nc.id, other.id
    # June activity, carried into July as the opening balance. Dated in JUNE, not
    # on 1 July: a voucher inside the period is period activity, not an opening.
    await voucher(1, 30, [("100201", "1000.00", "0", "Opening funding", B),
                          ("2202", "0", "1000.00", "Opening funding", None)],
                  period="2026-06", month=6)
    # a batch of three vendor payments (bank date 02 Jul, book date 03 Jul)
    await voucher(10, 3, [("100201", "0", "340.75", "Alpha SupplyEFT-$340.75", B),
                          ("2202", "340.75", "0", "Alpha Supply", None)])
    await voucher(11, 3, [("100201", "0", "11997.21", "Beta SteelEFT-$11997.21", B),
                          ("2202", "11997.21", "0", "Beta Steel", None)])
    await voucher(12, 3, [("100201", "0", "765.74", "Gamma FreightEFT-$765.74", B),
                          ("2202", "765.74", "0", "Gamma Freight", None)])
    # a bill payment
    await voucher(20, 3, [("100201", "0", "31.64", "Zeta Propane eft $31.64", B),
                          ("2202", "31.64", "0", "Zeta Propane", None)])
    # an internal transfer: BOTH legs on 100201, told apart only by the aux
    await voucher(30, 7, [("100201", "400000.00", "0", "BOC transfer to RBC CAD", B),
                          ("100201", "0", "400000.00", "BOC transfer to RBC CAD", O)])
    # a bank charge
    await voucher(40, 7, [("100201", "0", "455.60", "RBC CAD activity fee", B),
                          ("6603", "455.60", "0", "RBC CAD activity fee", None)])
    # two lines with no payment file, summing to one statement line
    await voucher(50, 31, [("100201", "0", "28209.32", "Elevator CoEFT-$28209.32", B),
                           ("2202", "28209.32", "0", "Elevator Co", None)])
    await voucher(51, 30, [("100201", "0", "708.76", "Freight CoEFT-$708.76", B),
                           ("2202", "708.76", "0", "Freight Co", None)])

    # the statement side (an import that did not need the AI)
    def txn(day, desc, amount, seq, balance=None):
        return BankTransaction(
            bank_account_id=acct.id, txn_date=JUL(day), description=desc,
            amount=D(amount), currency="CAD", status=UNMATCHED, sort_seq=seq,
            running_balance=D(balance) if balance else None,
            import_hash=f"h{seq}-{uuid.uuid4()}")

    db_session.add_all([
        txn(2, "Bill payment - 8642 ZETA PROP", "-31.64", 1),
        txn(2, "Direct Deposits (PDS) service total GRADS9804420000", "-13103.70", 2),
        txn(7, "Funds transfer credit TT 1/CANADA ROY", "400000.00", 3),
        txn(7, "Activity fee", "-455.60", 4),
        txn(31, "Direct Deposits (PDS) service total GRADS9804420000", "-28918.08", 5),
    ])

    # the payment files
    batch = BankPaymentAdvice(
        bank_account_id=acct.id, advice_kind="pds_batch", advice_date=JUL(2),
        currency="CAD", client_number="9804420000", total=D("13103.70"),
        line_count=3, printed_total=D("13103.70"), printed_count=3, tie_ok=True,
        source_filename="7.2.pdf", source_sha256="sha-batch", status="imported")
    bill = BankPaymentAdvice(
        bank_account_id=acct.id, advice_kind="bill_payment", advice_date=JUL(2),
        currency="CAD", confirmation_number="8642", total=D("31.64"), line_count=1,
        tie_ok=True, source_filename="7.2-bill.pdf", source_sha256="sha-bill",
        status="imported")
    db_session.add_all([batch, bill])
    await db_session.flush()
    for i, (name, amt) in enumerate(
            [("Alpha Supply", "340.75"), ("Beta Steel", "11997.21"),
             ("Gamma Freight", "765.74")], start=1):
        db_session.add(BankPaymentAdviceLine(
            advice_id=batch.id, seq=i, payee_name=name, amount=D(amt), currency="CAD"))
    db_session.add(BankPaymentAdviceLine(
        advice_id=bill.id, seq=1, payee_name="ZETA PROPANE", amount=D("31.64"),
        currency="CAD"))
    await db_session.flush()
    return {"account": acct, "nc": nc, "batch": batch, "bill": bill}


# ── the book side ─────────────────────────────────────────────────────────────

async def test_book_side_is_scoped_to_one_bank_account(client, scene):
    """The transfer posts BOTH legs to 100201. Only the aux tells them apart, and
    without it the 400,000 would net to zero and vanish."""
    r = await client.get(f"/finance/v1/bank-recon/{scene['account'].id}/book"
                         "?date_from=2026-07-01&date_to=2026-07-31", headers=_h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bank_account"] == "RBC CAD", (
        "the label is the Name column of Bank Settings — not NC's Chinese name, "
        "and not NC's code either")
    amounts = sorted(D(l["amount"]) for l in body["lines"])
    assert D("400000.00") in amounts            # our leg, not the BOC one
    assert amounts.count(D("-400000.00")) == 0
    assert body["opening"] == "1000.00"         # June carried in
    kinds = {l["contra_kind"] for l in body["lines"]}
    assert {"ap", "bank_transfer", "bank_fee"} <= kinds


async def test_an_unmapped_account_says_so_instead_of_looking_empty(client, db_session):
    acct = BankAccount(name="Unmapped", bank_name="X", currency="CAD")
    db_session.add(acct)
    await db_session.flush()
    r = await client.get(f"/finance/v1/bank-recon/{acct.id}/book"
                         "?date_from=2026-07-01&date_to=2026-07-31", headers=_h())
    assert r.status_code == 409
    assert "not linked to an NC bank account" in r.json()["detail"]


# ── the session ───────────────────────────────────────────────────────────────

async def _open(client, acct):
    r = await client.post(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                          json={"period_start": "2026-07-01", "period_end": "2026-07-31"},
                          headers=_h())
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_the_whole_period_reconciles_to_zero(client, scene):
    rid = await _open(client, scene["account"])
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                          headers=_h())
    assert r.status_code == 200, r.text
    got = r.json()

    assert got["bank_lines_cleared"] == 5
    assert got["book_lines_cleared"] == 8
    assert set(got["by_method"]) == {"confirmation_no", "advice_total", "direct",
                                     "book_subset"}
    s = got["summary"]
    assert s["outstanding_bank_lines"] == 0
    assert s["outstanding_book_lines"] == 0
    # book closing = 1000 opening - 13103.70 - 31.64 + 400000 - 455.60 - 28918.08
    assert s["book_closing"] == "358490.98"
    # the no-payment-file line is cleared AND reported
    assert [f["kind"] for f in got["findings"]] == ["no_advice"]


async def test_auto_match_is_idempotent(client, scene):
    rid = await _open(client, scene["account"])
    first = (await client.post(
        f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match", headers=_h())).json()
    second = (await client.post(
        f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match", headers=_h())).json()
    assert first["matched_groups"] > 0
    assert second["matched_groups"] == 0
    assert second["summary"]["outstanding_bank_lines"] == 0


async def test_the_workbench_payload_carries_both_sides_and_the_groups(client, scene):
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    r = await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}", headers=_h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["bank_lines"]) == 5 and all(b["cleared"] for b in body["bank_lines"])
    assert len(body["book_lines"]) == 8 and all(b["cleared"] for b in body["book_lines"])
    batch_group = next(m for m in body["matches"] if m["method"] == "advice_total")
    assert len(batch_group["book_lines"]) == 3        # one bank line, three ledger lines
    assert batch_group["advice_id"] == str(scene["batch"].id)
    # every ledger reference carries NC's natural key, for the post-sync healer
    assert all(b["nc_voucher_pk"] for b in batch_group["book_lines"])


async def test_the_vendor_breakdown_links_through_to_the_ledger(client, scene):
    """What finance opens the payment-file PDF for today."""
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    r = await client.get(f"/finance/v1/bank-recon/advices/{scene['batch'].id}/lines",
                         headers=_h())
    lines = r.json()
    assert len(lines) == 3
    assert all(l["matched_jv_line_id"] for l in lines)


# ── manual matching ───────────────────────────────────────────────────────────

async def test_a_manual_group_must_balance(client, scene):
    rid = await _open(client, scene["account"])
    book = (await client.get(f"/finance/v1/bank-recon/{scene['account'].id}/book"
                             "?date_from=2026-07-01&date_to=2026-07-31",
                             headers=_h())).json()["lines"]
    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    fee_txn = next(b for b in page["bank_lines"] if b["amount"] == "-455.60")
    wrong = next(b for b in book if b["amount"] == "-340.75")
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/matches",
                          json={"bank_transaction_ids": [fee_txn["id"]],
                                "jv_line_ids": [wrong["jv_line_id"]]}, headers=_h())
    assert r.status_code == 422
    assert "do not balance" in r.json()["detail"]


async def test_a_balanced_manual_group_clears_and_can_be_undone(client, scene):
    rid = await _open(client, scene["account"])
    book = (await client.get(f"/finance/v1/bank-recon/{scene['account'].id}/book"
                             "?date_from=2026-07-01&date_to=2026-07-31",
                             headers=_h())).json()["lines"]
    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    fee_txn = next(b for b in page["bank_lines"] if b["amount"] == "-455.60")
    fee_book = next(b for b in book if b["amount"] == "-455.60")
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/matches",
                          json={"bank_transaction_ids": [fee_txn["id"]],
                                "jv_line_ids": [fee_book["jv_line_id"]],
                                "note": "bank charge"}, headers=_h())
    assert r.status_code == 200, r.text
    match_id = r.json()["id"]

    again = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/matches",
                              json={"bank_transaction_ids": [fee_txn["id"]],
                                    "jv_line_ids": [fee_book["jv_line_id"]]}, headers=_h())
    assert again.status_code == 422 and "already cleared" in again.json()["detail"]

    undo = await client.delete(
        f"/finance/v1/bank-recon/reconciliations/{rid}/matches/{match_id}", headers=_h())
    assert undo.status_code == 200
    page2 = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                              headers=_h())).json()
    assert not next(b for b in page2["bank_lines"] if b["id"] == fee_txn["id"])["cleared"]


async def test_candidates_are_offered_for_a_line_a_human_must_clear(client, scene):
    rid = await _open(client, scene["account"])
    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    fee = next(b for b in page["bank_lines"] if b["amount"] == "-455.60")
    r = await client.get(
        f"/finance/v1/bank-recon/reconciliations/{rid}/candidates/{fee['id']}", headers=_h())
    assert r.status_code == 200
    got = r.json()
    assert got and got[0]["exact"] is True and got[0]["amount"] == "-455.60"


# ── sign-off ──────────────────────────────────────────────────────────────────

async def test_finalize_refuses_while_the_statement_is_missing(client, scene):
    """No statement row means no statement_verified, and an unverified period
    cannot be signed off."""
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/finalize",
                          headers=_h())
    assert r.status_code == 422
    assert "not been verified" in r.json()["detail"] or "does not reconcile" in r.json()["detail"]


async def _with_statement(db_session, acct):
    from app.models.bank_recon import BankStatement
    st = BankStatement(
        bank_account_id=acct.id, period_start=date(2026, 6, 30),
        period_end=date(2026, 7, 31), currency="CAD",
        opening_balance=D("1000.00"), closing_balance=D("358490.98"),
        total_debits=D("42509.02"), total_credits=D("400000.00"),
        debit_count=4, credit_count=1, verified=True, status="imported",
        parse_method="ai")
    db_session.add(st)
    await db_session.flush()
    return st


async def test_a_signed_off_period_is_frozen_and_reports_from_its_snapshot(
        client, scene, db_session):
    await _with_statement(db_session, scene["account"])
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/finalize",
                          headers=_h())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "finalized"

    blocked = await client.post(
        f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match", headers=_h())
    assert blocked.status_code == 409 and "finalized" in blocked.json()["detail"]

    pdf = await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}/report",
                           headers=_h())
    assert pdf.status_code == 200
    assert pdf.content[:5] == b"%PDF-"
    assert "attachment" in pdf.headers["content-disposition"]

    # The report goes to auditors, so the account has to be named the way
    # finance names it, not the way NC does (this one is "RBC加拿大元活期户"
    # over there).
    import pypdf
    header = (pypdf.PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text() or "")
    assert "RBC CAD, Period Ending" in header
    assert "活期户" not in header

    xlsx = await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}/report?fmt=xlsx",
                            headers=_h())
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"

    reopened = await client.post(
        f"/finance/v1/bank-recon/reconciliations/{rid}/reopen", headers=_h())
    assert reopened.status_code == 200 and reopened.json()["status"] == "open"


async def test_finalize_refuses_a_non_zero_difference(client, scene, db_session):
    from app.models.bank_recon import BankStatement
    db_session.add(BankStatement(
        bank_account_id=scene["account"].id, period_start=date(2026, 6, 30),
        period_end=date(2026, 7, 31), currency="CAD", opening_balance=D("1000.00"),
        closing_balance=D("999999.00"), verified=True, status="imported",
        parse_method="ai"))
    await db_session.flush()
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/finalize",
                          headers=_h())
    assert r.status_code == 422
    assert "does not reconcile" in r.json()["detail"]


# ── surviving an NC re-sync ───────────────────────────────────────────────────

async def test_matches_survive_a_full_nc_resync(client, scene, db_session):
    """A full nc_sync deletes every nc-sourced voucher and regenerates the line
    ids. The SET NULL foreign keys keep the match rows; the healer re-points them
    from NC's natural key."""
    from sqlalchemy import delete, select

    from app.models.bank_recon import BankReconMatchBook

    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    before = (await db_session.execute(select(BankReconMatchBook))).scalars().all()
    assert before and all(b.jv_line_id for b in before)
    n = len(before)

    # what nc_sync does, then re-inserts the same vouchers with new line ids
    old = (await db_session.execute(
        select(JournalVoucher).where(JournalVoucher.nc_source_pk.is_not(None))
    )).scalars().all()
    payload = []
    for jv in old:
        lines = (await db_session.execute(
            select(JournalVoucherLine).where(JournalVoucherLine.jv_id == jv.id)
        )).scalars().all()
        payload.append((jv.nc_source_pk, jv.jv_number, jv.voucher_date, jv.fiscal_period,
                        [(l.line_no, l.account_code, l.summary, l.orig_debit,
                          l.orig_credit, l.local_debit, l.local_credit,
                          l.bank_account_id) for l in lines]))
    await db_session.execute(
        delete(JournalVoucher).where(JournalVoucher.nc_source_pk.is_not(None)))
    await db_session.flush()

    # The FK fires in the DATABASE. Without expiring, the session hands back the
    # rows it loaded before the delete, still carrying their old jv_line_id — the
    # assertion below would pass for the wrong reason.
    db_session.expire_all()
    orphaned = (await db_session.execute(select(BankReconMatchBook))).scalars().all()
    assert len(orphaned) == n, "the match rows must survive the delete"
    assert all(b.jv_line_id is None for b in orphaned), "SET NULL, never CASCADE"

    for pk, num, vdate, period, lines in payload:
        jv = JournalVoucher(jv_number=num, voucher_word="JV", voucher_date=vdate,
                            fiscal_period=period, status=POSTED, nc_source_pk=pk,
                            source_service="nc")
        db_session.add(jv)
        await db_session.flush()
        for (no, acc, summary, odr, ocr, ldr, lcr, bank_id) in lines:
            db_session.add(JournalVoucherLine(
                jv_id=jv.id, line_no=no, account_code=acc, summary=summary,
                orig_debit=odr, orig_credit=ocr, local_debit=ldr, local_credit=lcr,
                currency="CAD", bank_account_id=bank_id))
    await db_session.flush()

    healed = await client.post("/finance/v1/bank-recon/heal", headers=_h())
    assert healed.status_code == 200, healed.text
    assert healed.json() == {"orphans": n, "healed": n, "unresolved": 0}

    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    assert page["summary"]["outstanding_bank_lines"] == 0


async def test_the_healer_skips_finalized_periods(client, scene, db_session):
    """A signed-off reconciliation must not silently acquire different ledger
    rows — its snapshot is the record."""
    from sqlalchemy import delete, select

    from app.models.bank_recon import BankReconMatchBook

    await _with_statement(db_session, scene["account"])
    rid = await _open(client, scene["account"])
    await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                      headers=_h())
    assert (await client.post(
        f"/finance/v1/bank-recon/reconciliations/{rid}/finalize",
        headers=_h())).status_code == 200

    await db_session.execute(
        delete(JournalVoucher).where(JournalVoucher.nc_source_pk.is_not(None)))
    await db_session.flush()
    healed = await client.post("/finance/v1/bank-recon/heal", headers=_h())
    assert healed.json()["orphans"] == 0          # skipped, not touched

    rows = (await db_session.execute(select(BankReconMatchBook))).scalars().all()
    assert rows and all(r.nc_voucher_pk for r in rows)   # the natural key is still there


# ── access ────────────────────────────────────────────────────────────────────

async def test_a_reader_cannot_change_a_reconciliation(client, scene):
    """Paired with the positive cases above: `ap_clerk` reads finance data but is
    not allowed to clear or sign off a bank account."""
    rid = await _open(client, scene["account"])
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/auto-match",
                          headers=_h(role="ap_clerk"))
    assert r.status_code == 403
    ok = await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                          headers=_h(role="ap_clerk"))
    assert ok.status_code == 200, "a reader must still be able to READ it"


# ── the import endpoints ──────────────────────────────────────────────────────
#
# The parsers have their own tests and are measured against the real July files by
# scripts/validate_bank_docs.py. What was untested is the HOP: multipart upload ->
# crud -> database -> file retention -> response. That is the first thing anyone
# touches, so it gets covered here with the parse stubbed — patching the
# module-bound name the crud actually calls, not the definition site.

from datetime import date as _date  # noqa: E402
from decimal import Decimal as _D  # noqa: E402


def _parsed_statement(verified=True, errors=None):
    from app.services.bank_statement_parse import ParsedStatement, StatementLine
    return ParsedStatement(
        period_start=_date(2026, 6, 30), period_end=_date(2026, 7, 31),
        opening_balance=_D("1000.00"), closing_balance=_D("968.36"),
        lines=[StatementLine(seq=1, txn_date=_date(2026, 7, 2),
                             description="Bill payment - 8642 ZETA PROP",
                             amount=_D("-31.64"), running_balance=_D("968.36"))],
        currency="CAD", account_no="02705 103-376-0",
        printed_total_debits=_D("31.64"), printed_total_credits=_D("0"),
        printed_debit_count=1, printed_credit_count=0,
        parse_method="ai", parse_model="claude-haiku-4-5-20251001",
        verified=verified, verify_errors=errors or [],
        raw_payload={"stub": True})


def _parsed_advice(tie_ok=True):
    from app.services.bank_advice_parse import AdviceLine, ParsedAdvice
    return ParsedAdvice(
        kind="pds_batch", advice_date=_date(2026, 7, 2), currency="CAD",
        lines=[AdviceLine(seq=1, payee_code="ALPHA", payee_name="Alpha Supply",
                          currency="CAD", amount=_D("340.75"))],
        client_number="9804420000", printed_total=_D("340.75"), printed_count=1,
        tie_ok=tie_ok, tie_error=None if tie_ok else "lines sum to 340.75 but the file prints 999.00",
    )


async def test_uploading_a_statement_stores_it_and_its_lines(client, scene, monkeypatch):
    from app.services import bank_statement_parse
    asked = {}

    def parse(data, filename="", currency=None):
        asked["currency"] = currency
        return _parsed_statement()
    monkeypatch.setattr(bank_statement_parse, "parse_statement", parse)
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("RBC.pdf", b"%PDF-1.4 stub", "application/pdf")}, headers=_h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verified"] is True and body["lines"] == 1 and body["imported"] == 1
    # the reader is told which currency section to take (ICBC mixes them)
    assert asked["currency"] == "CAD"
    # No file server in the test environment: retention fails, is REPORTED, and does
    # not take the import down with it.
    assert body["retention_warning"]

    listed = (await client.get(f"/finance/v1/bank-recon/{scene['account'].id}/statements",
                               headers=_h())).json()
    assert len(listed) == 1
    assert listed[0]["opening_balance"] == "1000.00"
    assert listed[0]["has_document"] is False       # honest about what was kept


async def test_an_unverified_statement_is_kept_with_its_reasons(client, scene, monkeypatch):
    """Storing it is the point: the errors name the line to fix, and throwing the
    parse away would leave a human with "it failed" and nothing to look at. The
    reconciliation is what refuses to use it."""
    from app.services import bank_statement_parse
    monkeypatch.setattr(
        bank_statement_parse, "parse_statement",
        lambda data, filename="", currency=None: _parsed_statement(
            verified=False, errors=["Line 5 (BR TO BR): the statement shows 530858.97 here"]))
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("RBC.pdf", b"%PDF-1.4 stub", "application/pdf")}, headers=_h())
    assert r.status_code == 200, r.text
    assert r.json()["verified"] is False
    assert "BR TO BR" in r.json()["verify_errors"][0]


async def test_re_importing_a_period_supersedes_rather_than_duplicating(
        client, scene, monkeypatch):
    from app.services import bank_statement_parse
    monkeypatch.setattr(bank_statement_parse, "parse_statement",
                        lambda data, filename="", currency=None: _parsed_statement())
    url = f"/finance/v1/bank-recon/{scene['account'].id}/statements"
    first = (await client.post(url, files={"file": ("a.pdf", b"%PDF-1", "application/pdf")},
                               headers=_h())).json()
    second = (await client.post(url, files={"file": ("b.pdf", b"%PDF-2", "application/pdf")},
                                headers=_h())).json()
    assert second["superseded"] == first["statement_id"]
    # the line is re-pointed, not duplicated — so matches made against it survive
    assert second["imported"] == 0 and second["reused"] == 1
    live = [s for s in (await client.get(url, headers=_h())).json()
            if s["status"] == "imported"]
    assert len(live) == 1


async def test_an_unreadable_statement_is_a_422_not_a_500(client, scene, monkeypatch):
    from app.services import bank_statement_parse
    from app.services.bank_statement_parse import StatementUnparseable

    def boom(data, filename="", currency=None):
        raise StatementUnparseable("Could not read this statement PDF.")
    monkeypatch.setattr(bank_statement_parse, "parse_statement", boom)
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("x.pdf", b"not a pdf", "application/pdf")}, headers=_h())
    assert r.status_code == 422
    assert "Could not read" in r.json()["detail"]


async def test_an_ai_outage_is_a_503_and_says_it_is_not_your_file(client, scene, monkeypatch):
    """The distinction that mattered in 2026-09: an account-level limit told a
    clerk their document was unreadable when nothing was wrong with it."""
    from app.services import bank_statement_parse

    def limit(data, filename="", currency=None):
        raise RuntimeError("Statement reading is temporarily unavailable — the AI "
                           "service account has reached a usage or billing limit. "
                           "This is NOT a problem with your file.")
    monkeypatch.setattr(bank_statement_parse, "parse_statement", limit)
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("x.pdf", b"%PDF", "application/pdf")}, headers=_h())
    assert r.status_code == 503
    assert "NOT a problem with your file" in r.json()["detail"]


async def test_uploading_many_payment_files_at_once(client, scene, monkeypatch):
    """A month is ~20 files. One at a time is how they end up not uploaded."""
    from app.services import bank_advice_parse
    monkeypatch.setattr(bank_advice_parse, "parse_advice",
                        lambda data: _parsed_advice())
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/advices",
        files=[("files", ("7.2.pdf", b"%PDF-A", "application/pdf")),
               ("files", ("7.6.pdf", b"%PDF-B", "application/pdf"))], headers=_h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 2 and body["failed"] == 0


async def test_the_same_payment_file_twice_is_one_advice(client, scene, monkeypatch):
    from app.services import bank_advice_parse
    monkeypatch.setattr(bank_advice_parse, "parse_advice", lambda data: _parsed_advice())
    url = f"/finance/v1/bank-recon/{scene['account'].id}/advices"
    await client.post(url, files=[("files", ("7.2.pdf", b"%PDF-SAME", "application/pdf"))],
                      headers=_h())
    again = (await client.post(
        url, files=[("files", ("7.2-renamed.pdf", b"%PDF-SAME", "application/pdf"))],
        headers=_h())).json()
    assert again["duplicates"] == 1 and again["imported"] == 0


async def test_a_payment_file_that_does_not_tie_is_flagged_not_silently_used(
        client, scene, monkeypatch):
    from app.services import bank_advice_parse
    monkeypatch.setattr(bank_advice_parse, "parse_advice",
                        lambda data: _parsed_advice(tie_ok=False))
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/advices",
        files=[("files", ("bad.pdf", b"%PDF", "application/pdf"))], headers=_h())
    body = r.json()
    assert len(body["not_tied"]) == 1
    assert "prints" in body["not_tied"][0]["tie_error"]


async def test_one_bad_file_does_not_lose_the_rest_of_the_batch(client, scene, monkeypatch):
    from app.services import bank_advice_parse
    from app.services.bank_advice_parse import AdviceUnparseable
    seen = {"n": 0}

    def sometimes(data):
        seen["n"] += 1
        if seen["n"] == 1:
            raise AdviceUnparseable("This does not look like a bank payment file.")
        return _parsed_advice()
    monkeypatch.setattr(bank_advice_parse, "parse_advice", sometimes)
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/advices",
        files=[("files", ("junk.pdf", b"%PDF-1", "application/pdf")),
               ("files", ("good.pdf", b"%PDF-2", "application/pdf"))], headers=_h())
    body = r.json()
    assert body["failed"] == 1 and body["imported"] == 1
    bad = next(x for x in body["results"] if x.get("error"))
    assert bad["filename"] == "junk.pdf"


async def test_an_empty_upload_is_refused(client, scene):
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("empty.pdf", b"", "application/pdf")}, headers=_h())
    assert r.status_code == 422


async def test_a_reader_cannot_import(client, scene):
    r = await client.post(
        f"/finance/v1/bank-recon/{scene['account'].id}/statements",
        files={"file": ("x.pdf", b"%PDF", "application/pdf")}, headers=_h(role="ap_clerk"))
    assert r.status_code == 403


# ── the NC account picker ─────────────────────────────────────────────────────

async def test_nc_account_picker_offers_only_this_book_and_what_is_linked(
        client, scene, db_session):
    """Reported from production: the picker listed 123 accounts, ~100 of them the
    FeiHe group's Chinese ones.

    Narrowing the sync's scope could not fix it on its own. nc_bank_accounts is an
    upsert-only mirror by design — an account that stops appearing in vouchers may
    still have reconciliation matches hanging off it — so rows a previous sync
    wrote stay for good, and no later sync takes them back out. Deriving the list
    from journal_voucher_lines is self-correcting instead: an account with no line
    on this book has no ledger side, so a reconciliation against it could never
    balance.
    """
    from app.models.nc_bank_account import NcBankAccount

    # An account this book DOES post to but nobody has linked yet — the case the
    # whole picker exists for. Without this assertion a rule that only ever
    # offered already-linked accounts would pass every check below, and setting up
    # a new account would become impossible.
    used_unlinked = NcBankAccount(nc_pk="NCBANK3", code="4010351",
                                  name="RBC USD", currency="USD")
    # The group's account: in the mirror because an earlier sync wrote it, but no
    # line on this book ever touches it and nobody has linked it. This is the ~100
    # that were cluttering the production picker.
    group_account = NcBankAccount(nc_pk="NCBANK4", code="23050162515100000035",
                                  name="中国建设银行股份有限公司齐齐哈尔分行0035",
                                  currency="CNY")
    db_session.add_all([used_unlinked, group_account])
    await db_session.flush()
    jv = JournalVoucher(jv_number="JV-202607-9001", voucher_word="JV",
                        voucher_date=date(2026, 7, 9), fiscal_period="2026-07",
                        status=POSTED, nc_source_pk="NCPK9001", source_service="nc")
    db_session.add(jv)
    await db_session.flush()
    db_session.add(JournalVoucherLine(
        jv_id=jv.id, line_no=1, account_code="100201", local_debit=D("10"),
        orig_debit=D("10"), currency="CAD", bank_account_id=used_unlinked.id))
    await db_session.flush()

    r = await client.get("/finance/v1/bank-recon/nc-accounts", headers=_h())
    assert r.status_code == 200, r.text
    codes = {a["code"] for a in r.json()["accounts"]}

    assert "4010351" in codes   # ★ posted to by this book, not yet linked -> offered
    assert "1033760" in codes   # linked to a BankAccount -> offered whatever else
    # 1060 IS offered: the scene's inter-bank transfer posts its far leg there, so
    # it has a ledger side like any other.
    assert "1060" in codes
    # ★ the one that must NOT be there
    assert "23050162515100000035" not in codes


# ── the opening balance ───────────────────────────────────────────────────────

async def test_opening_excludes_ncs_opening_voucher_but_keeps_real_postings(db_session):
    """Sign off refused on RBC July 2026 over a difference of −820,087.14 while
    every one of the 260 ledger lines was matched — because the difference was
    not in the period at all. It was the carry-in.

    NC writes an opening voucher (VOUCHERKIND 2) into period 00 to carry a year's
    closing forward. Summing it alongside the transactions it summarises counts
    the same money twice: 245,567.79 (the 2025 one, equal to all of 2024) plus
    574,519.35 (the 2026 one, equal to 2024 + 2025) — exactly the difference.
    """
    from app.models.nc_bank_account import NcBankAccount
    from app.services.bank_book import opening_balance

    db_session.add_all([
        ChartOfAccount(code="1002", name="Cash on Bank", account_type="asset",
                       normal_balance="debit", is_postable=False),
        ChartOfAccount(code="100201", name="Checking", account_type="asset",
                       normal_balance="debit", is_postable=True, parent_code="1002"),
    ])
    nc = NcBankAccount(nc_pk="NCOPEN1", code="9999", name="Opening test", currency="CAD")
    db_session.add(nc)
    await db_session.flush()

    async def line(num, day, dr, cr, kind):
        # As NC lays them out: movements in 2025, and the kind-2 voucher in period
        # 2026-00 (dated 0001-01-01) restating them. A kind-2 voucher with no
        # earlier movement is a go-live balance instead — see
        # test_the_go_live_opening_voucher_is_the_initial_balance.
        opening = kind == 2
        jv = JournalVoucher(jv_number=f"JV-202601-{num:04d}", voucher_word="JV",
                            voucher_date=date(1, 1, 1) if opening else date(2025, 12, day),
                            fiscal_period="2026-00" if opening else "2025-12",
                            status=POSTED, nc_source_pk=f"OPK{num}", source_service="nc",
                            nc_voucher_kind=kind)
        db_session.add(jv)
        await db_session.flush()
        db_session.add(JournalVoucherLine(
            jv_id=jv.id, line_no=1, account_code="100201",
            orig_debit=D(dr), orig_credit=D(cr), local_debit=D(dr), local_credit=D(cr),
            currency="CAD", bank_account_id=nc.id))
        await db_session.flush()

    await line(1, 5, "100.00", "0", 0)     # ordinary movement
    await line(2, 6, "0", "30.00", 0)      # ordinary movement
    await line(3, 7, "7.00", "0", 4)       # ★ R&D carry-forward — a real posting
    await line(4, 8, "70.00", "0", 2)      # ★ NC's opening voucher — a restatement

    got = await opening_balance(db_session, nc.id, date(2026, 2, 1))

    # 100 − 30 + 7 = 77. The kind-2 restatement of 70 must NOT be added on top;
    # kinds other than 2 must still count, or the number breaks the other way.
    assert got == D("77.00")


async def test_difference_says_whether_it_was_carried_in_or_arose_this_period(
        client, scene, db_session):
    """"This period does not reconcile" was read as "some lines are unmatched"
    when every line was ticked — because with two closing balances and one number
    between them, that is the only reading left. The halves say which.

    They must also sum to the whole: a split that does not add up is worse than
    no split, because each half then looks actionable on its own.
    """
    from decimal import Decimal as Dc

    acct_id = scene["account"].id
    opened = await client.post(f"/finance/v1/bank-recon/{acct_id}/reconciliations",
                               json={"period_start": "2026-07-01", "period_end": "2026-07-31"},
                               headers=_h())
    assert opened.status_code == 200, opened.text
    r = await client.get(
        f"/finance/v1/bank-recon/reconciliations/{opened.json()['id']}", headers=_h())
    assert r.status_code == 200, r.text
    s = r.json()["summary"]

    total = Dc(s["difference"])
    opening = Dc(s["opening_difference"])
    movement = Dc(s["movement_difference"])
    assert opening + movement == total

    # And the halves are derived from the right sides, not from each other
    assert opening == Dc(s["statement_opening"] or "0") - Dc(s["book_opening"])


# ── one period, one statement ─────────────────────────────────────────────────

async def test_a_later_statement_does_not_hijack_an_earlier_period(db_session):
    """Banks date a statement from the previous closing date, so consecutive
    months share an endpoint: July runs 06-30 → 07-31 and August 07-31 → 08-31.
    Picking "the latest statement that overlaps" therefore handed July the August
    statement the moment August was imported, and a July period signed off at
    0.00 began reporting −255,207.81 (production, 2026-09-24).
    """
    from app.crud import bank_recon as crud
    from app.models.bank import BankAccount
    from app.models.bank_recon import BankReconciliation, BankStatement, IMPORTED
    from app.models.nc_bank_account import NcBankAccount

    db_session.add_all([
        ChartOfAccount(code="1002", name="Cash on Bank", account_type="asset",
                       normal_balance="debit", is_postable=False),
        ChartOfAccount(code="100201", name="Checking", account_type="asset",
                       normal_balance="debit", is_postable=True, parent_code="1002"),
    ])
    nc = NcBankAccount(nc_pk="NCHIJ1", code="8888", name="Hijack test", currency="CAD")
    acct = BankAccount(name="Test CAD", bank_name="T", currency="CAD",
                       ledger_account_code="100201", nc_bank_account_code="8888")
    db_session.add_all([nc, acct])
    await db_session.flush()

    for ps, pe, op, cl in (("2026-06-30", "2026-07-31", "100.00", "200.00"),
                           ("2026-07-31", "2026-08-31", "200.00", "50.00")):
        db_session.add(BankStatement(
            bank_account_id=acct.id, period_start=date.fromisoformat(ps),
            period_end=date.fromisoformat(pe), status=IMPORTED, verified=True,
            opening_balance=D(op), closing_balance=D(cl), currency="CAD"))
    rec = BankReconciliation(bank_account_id=acct.id, period_start=date(2026, 7, 1),
                             period_end=date(2026, 7, 31), currency="CAD")
    db_session.add(rec)
    await db_session.flush()

    s = await crud.recompute(db_session, rec, acct)

    # July's own statement: 31 days of overlap against August's single shared day.
    assert s["statement_opening"] == "100.00"
    assert s["statement_closing"] == "200.00"


async def test_a_signed_off_period_is_not_recomputed_when_read(db_session):
    """Sign-off froze the snapshot the report is rendered from, and then every
    read recomputed and OVERWROTE the stored figures anyway. Frozen has to mean
    the number the auditor sees, not only the PDF."""
    from app.crud import bank_recon as crud
    from app.models.bank import BankAccount
    from app.models.bank_recon import FINALIZED, BankReconciliation
    from app.models.nc_bank_account import NcBankAccount

    nc = NcBankAccount(nc_pk="NCFRZ1", code="7777", name="Frozen test", currency="CAD")
    acct = BankAccount(name="Frozen CAD", bank_name="T", currency="CAD",
                       ledger_account_code="100201", nc_bank_account_code="7777")
    db_session.add_all([nc, acct])
    await db_session.flush()

    rec = BankReconciliation(
        bank_account_id=acct.id, period_start=date(2026, 7, 1),
        period_end=date(2026, 7, 31), currency="CAD", status=FINALIZED,
        statement_opening=D("100.00"), statement_closing=D("200.00"),
        book_opening=D("100.00"), book_closing=D("200.00"), difference=D("0.00"))
    db_session.add(rec)
    await db_session.flush()

    s = await crud.recompute(db_session, rec, acct)

    # Read back exactly as signed — and the row is untouched, which is the half a
    # snapshot alone never protected.
    assert s["difference"] == "0.00"
    assert rec.difference == D("0.00")
    assert rec.statement_closing == D("200.00")


async def test_the_period_list_reports_a_signed_off_row_from_its_snapshot(
        client, db_session):
    """The detail cards and the history row must not disagree. They did: the
    cards read the snapshot and showed 0.00 while the list read the stored
    column and showed −255,207.81, because a later statement had overwritten the
    column and finalized periods are no longer recomputed to correct it."""
    from app.models.bank import BankAccount
    from app.models.bank_recon import FINALIZED, BankReconciliation
    from app.models.nc_bank_account import NcBankAccount

    nc = NcBankAccount(nc_pk="NCSNAP1", code="6666", name="Snap test", currency="CAD")
    acct = BankAccount(name="Snap CAD", bank_name="T", currency="CAD",
                       ledger_account_code="100201", nc_bank_account_code="6666")
    db_session.add_all([nc, acct])
    await db_session.flush()

    db_session.add(BankReconciliation(
        bank_account_id=acct.id, period_start=date(2026, 7, 1),
        period_end=date(2026, 7, 31), currency="CAD", status=FINALIZED,
        finalized_at=datetime(2026, 9, 24, tzinfo=timezone.utc),
        # what a later read wrote over the row …
        difference=D("-255207.81"), statement_closing=D("454660.91"),
        book_closing=D("709868.72"),
        # … and what was actually signed off
        snapshot={"summary": {"difference": "0.00", "statement_closing": "709868.72",
                              "book_closing": "709868.72"}}))
    await db_session.flush()

    r = await client.get(f"/finance/v1/bank-recon/{acct.id}/reconciliations", headers=_h())
    assert r.status_code == 200, r.text
    row = r.json()[0]
    assert row["difference"] == "0.00"
    assert row["statement_closing"] == "709868.72"


async def test_an_open_period_still_reports_live_figures(client, db_session):
    """The positive half: only FINALIZED rows come from a snapshot. An open period
    has no signed-off truth to preserve, and freezing it would hide the very
    number the reconciliation exists to drive to zero."""
    from app.models.bank import BankAccount
    from app.models.bank_recon import IMPORTED, BankReconciliation, BankStatement
    from app.models.nc_bank_account import NcBankAccount

    nc = NcBankAccount(nc_pk="NCSNAP2", code="5555", name="Open test", currency="CAD")
    acct = BankAccount(name="Open CAD", bank_name="T", currency="CAD",
                       ledger_account_code="100201", nc_bank_account_code="5555")
    db_session.add_all([nc, acct])
    await db_session.flush()
    db_session.add(BankStatement(
        bank_account_id=acct.id, period_start=date(2026, 8, 1),
        period_end=date(2026, 8, 31), status=IMPORTED, verified=True,
        opening_balance=D("0"), closing_balance=D("-42.00"), currency="CAD"))
    db_session.add(BankReconciliation(
        bank_account_id=acct.id, period_start=date(2026, 8, 1),
        period_end=date(2026, 8, 31), currency="CAD",
        snapshot={"summary": {"difference": "0.00"}}))   # must be ignored while open
    await db_session.flush()

    r = await client.get(f"/finance/v1/bank-recon/{acct.id}/reconciliations", headers=_h())
    assert r.json()[0]["difference"] == "-42.00"


async def test_the_period_list_agrees_with_the_cards_of_an_open_period(client, db_session):
    """ISS-0341: the list printed the figure the last opening had stored, in no
    currency at all, while the cards work it out — RBC USD July read
    -CA$5,035.89 in the list and US$0.00 in its own cards."""
    from app.models.bank_recon import IMPORTED, BankReconciliation, BankStatement

    nc = NcBankAccount(nc_pk="NCLIST1", code="4444", name="List test", currency="USD")
    acct = BankAccount(name="List USD", bank_name="T", currency="USD",
                       ledger_account_code="100201", nc_bank_account_code="4444")
    db_session.add_all([nc, acct])
    await db_session.flush()
    db_session.add(BankStatement(
        bank_account_id=acct.id, period_start=date(2026, 7, 1),
        period_end=date(2026, 7, 31), status=IMPORTED, verified=True,
        opening_balance=D("12.00"), closing_balance=D("15.00"), currency="USD"))
    rec = BankReconciliation(
        bank_account_id=acct.id, period_start=date(2026, 7, 1), period_end=date(2026, 7, 31),
        currency="USD", difference=D("-5035.89"), statement_closing=D("1.00"))
    db_session.add(rec)
    await db_session.flush()

    row = (await client.get(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                            headers=_h())).json()[0]
    await db_session.refresh(rec)
    assert rec.difference == D("-5035.89")      # reading the list writes nothing

    card = (await client.get(f"/finance/v1/bank-recon/reconciliations/{row['id']}",
                             headers=_h())).json()
    assert row["currency"] == card["summary"]["currency"] == "USD"
    for key, value in (("difference", "15.00"), ("statement_closing", "15.00")):
        assert row[key] == card["summary"][key] == value


async def test_the_period_list_still_loads_for_an_account_without_a_ledger_side(
        client, db_session):
    """No NC link = nothing to work out; the stored figure is all there is."""
    from app.models.bank_recon import BankReconciliation

    acct = BankAccount(name="Unlinked USD", bank_name="T", currency="USD",
                       ledger_account_code="100201")
    db_session.add(acct)
    await db_session.flush()
    db_session.add(BankReconciliation(
        bank_account_id=acct.id, period_start=date(2026, 7, 1),
        period_end=date(2026, 7, 31), currency="USD", difference=D("-7.00")))
    await db_session.flush()
    r = await client.get(f"/finance/v1/bank-recon/{acct.id}/reconciliations", headers=_h())
    assert r.status_code == 200, r.text
    assert (r.json()[0]["difference"], r.json()[0]["currency"]) == ("-7.00", "USD")


# ── a foreign-currency account ────────────────────────────────────────────────

async def test_a_usd_account_reconciles_in_usd_not_in_cad(db_session):
    """RBC USD 4010351, July 2026 — the real figures. The book side summed
    local_debit/local_credit (CAD), so a USD account whose ledger agrees with the
    statement to the cent showed Ledger opening 18,665.16 / closing 17,535.00
    against a statement of 13,135.23 / 12,499.11, and a difference of −5,035.89
    that no matching could ever clear.

    Three shapes NC really puts on a USD bank account:
      - ordinary USD lines: orig in USD, local in CAD at the day's rate
      - 汇兑损益结转: currency USD, orig 0.00, local only — a CAD revaluation
      - "interest + Carry forward": lines booked in CAD on the USD account, a pair
        that nets to zero; no USD amount at all
    Only the first kind is the bank's money.
    """
    from app.crud import bank_recon as crud
    from app.models.bank_recon import BankReconciliation, BankStatement, IMPORTED
    from app.services import bank_book

    db_session.add_all([
        ChartOfAccount(code="1002", name="Cash on Bank", account_type="asset",
                       normal_balance="debit", is_postable=False),
        ChartOfAccount(code="100201", name="Checking", account_type="asset",
                       normal_balance="debit", is_postable=True, parent_code="1002"),
        ChartOfAccount(code="2001", name="Short-term loans", account_type="liability",
                       normal_balance="credit", is_postable=True),
        ChartOfAccount(code="6603", name="Financial expenses", account_type="expense",
                       normal_balance="debit", is_postable=True),
    ])
    usd = NcBankAccount(nc_pk="NCUSD1", code="4010351", name="RBC美元活期户", currency="USD")
    cad = NcBankAccount(nc_pk="NCCAD1", code="1033760", name="RBC加拿大元活期户",
                        currency="CAD")
    acct = BankAccount(name="RBC USD Checking", bank_name="RBC", currency="USD",
                       ledger_account_code="100201", nc_bank_account_code="4010351")
    cad_acct = BankAccount(name="RBC CAD Checking", bank_name="RBC", currency="CAD",
                           ledger_account_code="100201", nc_bank_account_code="1033760")
    db_session.add_all([usd, cad, acct, cad_acct])
    await db_session.flush()

    async def voucher(num, d, lines):
        jv = JournalVoucher(jv_number=f"JV-{d:%Y%m}-{num:04d}", voucher_word="JV",
                            voucher_date=d, fiscal_period=f"{d:%Y-%m}", status=POSTED,
                            nc_source_pk=f"USDPK{num}", source_service="nc")
        db_session.add(jv)
        await db_session.flush()
        ids = []
        for i, (acc, ccy, odr, ocr, ldr, lcr, summary, bank) in enumerate(lines, 1):
            ln = JournalVoucherLine(
                jv_id=jv.id, line_no=i, account_code=acc, summary=summary,
                orig_debit=D(odr), orig_credit=D(ocr), local_debit=D(ldr),
                local_credit=D(lcr), currency=ccy, bank_account_id=bank)
            db_session.add(ln)
            await db_session.flush()
            ids.append(ln.id)
        return ids

    U, C = usd.id, cad.id
    # June: the carry-in. 13,135.23 USD was 18,665.16 CAD when booked.
    await voucher(1, date(2026, 6, 10), [
        ("100201", "USD", "13135.23", "0", "18665.16", "0", "Funding", U),
        ("6603", "USD", "0", "13135.23", "0", "18665.16", "Funding", None)])
    # June: revaluation — CAD only. Must not reach the USD opening.
    await voucher(2, date(2026, 6, 29), [
        ("100201", "USD", "0", "0", "556.75", "0", "2026年06月汇兑损益结转", U),
        ("6603", "CAD", "0", "556.75", "0", "556.75", "2026年06月汇兑损益结转", None)])
    # July: the one real movement — the credit-card payment.
    await voucher(3, JUL(28), [
        ("100201", "USD", "0", "636.12", "0", "897.82", "Credit Card USD Payment", U),
        ("2001", "USD", "636.12", "0", "897.82", "0", "Credit Card USD Payment", None)])
    # July: revaluation.
    await voucher(4, JUL(30), [
        ("100201", "USD", "0", "0", "0", "232.34", "2026年07月汇兑损益结转", U),
        ("6603", "CAD", "232.34", "0", "232.34", "0", "2026年07月汇兑损益结转", None)])
    # July: interest booked in CAD on the USD account, and its carry-forward.
    await voucher(5, JUL(30), [
        ("100201", "CAD", "-18.66", "0", "-18.66", "0", "JP Morgan USD interest", U),
        ("6603", "CAD", "0", "-18.66", "0", "-18.66", "JP Morgan USD interest", None)])
    await voucher(6, JUL(30), [
        ("100201", "CAD", "0", "-18.66", "0", "-18.66", "Carry forward", U),
        ("6603", "CAD", "-18.66", "0", "-18.66", "0", "Carry forward", None)])
    # July: USD → CAD transfer. The legs are 1,000.00 USD and 1,400.00 CAD — they
    # never have the same amount, so the counterpart cannot be found by amount.
    xfer = await voucher(7, JUL(15), [
        ("100201", "USD", "0", "1000.00", "0", "1400.00", "USD to CAD", U),
        ("100201", "CAD", "1400.00", "0", "1400.00", "0", "USD to CAD", C)])

    period = await bank_book.book_period(db_session, acct, JUL(1), JUL(31))

    assert period.currency == "USD"
    assert period.opening == D("13135.23")                 # not 18,665.16 + 556.75
    assert period.closing == D("11499.11")                 # 13,135.23 − 636.12 − 1,000
    assert sorted(ln.amount for ln in period.lines) == [D("-1000.00"), D("-636.12")]
    card = next(ln for ln in period.lines if ln.amount == D("-636.12"))
    assert card.local_amount == D("-897.82")                # CAD kept for display
    # Revaluation + the CAD pair: listed, not matchable, not in the balance.
    assert len(period.base_only) == 3
    assert period.base_only_local_total == D("-232.34")

    counterparts = await bank_book.transfer_counterparts(db_session, period.lines)
    assert counterparts[xfer[0]]["code"] == "1033760"

    # The CAD side of the same transfer is untouched: CAD reads local, as before.
    cad_period = await bank_book.book_period(db_session, cad_acct, JUL(1), JUL(31))
    assert cad_period.currency == "CAD"
    assert [ln.amount for ln in cad_period.lines] == [D("1400.00")]
    assert cad_period.base_only == []

    # And the reconciliation itself: statement and ledger agree, to the cent.
    db_session.add(BankStatement(
        bank_account_id=acct.id, period_start=date(2026, 6, 30),
        period_end=date(2026, 7, 31), status=IMPORTED, verified=True,
        opening_balance=D("13135.23"), closing_balance=D("11499.11"), currency="USD"))
    rec = BankReconciliation(bank_account_id=acct.id, period_start=JUL(1),
                             period_end=JUL(31), currency="USD")
    db_session.add(rec)
    await db_session.flush()

    s = await crud.recompute(db_session, rec, acct)
    assert s["difference"] == "0.00"
    assert s["opening_difference"] == "0.00"
    assert s["currency"] == "USD"
    assert s["base_only_count"] == 3
    assert s["base_only_local_total"] == "-232.34"


async def test_the_go_live_opening_voucher_is_the_initial_balance(db_session):
    """BOC 1060 went live in NC in 2020. Its 2020-00 opening voucher is not a
    restatement of anything before it — nothing IS before it — it is the balance
    the account arrived with (5,670,888.07). Excluding every kind-2 voucher left
    the July 2026 ledger opening at −4,307,455.32 against a statement opening of
    1,363,432.75, with the month's own movement agreeing to the cent.

    Later years' opening vouchers still restate the ledger and stay out; an
    account whose first movement predates its first opening voucher (RBC) has no
    go-live voucher at all.
    """
    from app.services.bank_book import opening_balance

    db_session.add_all([
        ChartOfAccount(code="1002", name="Cash on Bank", account_type="asset",
                       normal_balance="debit", is_postable=False),
        ChartOfAccount(code="100201", name="Checking", account_type="asset",
                       normal_balance="debit", is_postable=True, parent_code="1002"),
    ])
    boc = NcBankAccount(nc_pk="NCGOLIVE1", code="1060", name="BOC CAD", currency="CAD")
    rbc = NcBankAccount(nc_pk="NCGOLIVE2", code="1033760", name="RBC CAD", currency="CAD")
    db_session.add_all([boc, rbc])
    await db_session.flush()

    n = iter(range(1, 100))

    async def line(bank, period, d, dr, cr, kind):
        k = next(n)
        jv = JournalVoucher(jv_number=f"JV-GL-{k:04d}", voucher_word="JV", voucher_date=d,
                            fiscal_period=period, status=POSTED, nc_source_pk=f"GLPK{k}",
                            source_service="nc", nc_voucher_kind=kind)
        db_session.add(jv)
        await db_session.flush()
        db_session.add(JournalVoucherLine(
            jv_id=jv.id, line_no=1, account_code="100201",
            orig_debit=D(dr), orig_credit=D(cr), local_debit=D(dr), local_credit=D(cr),
            currency="CAD", bank_account_id=bank.id))
        await db_session.flush()

    NC_OPENING_DATE = date(1, 1, 1)     # how NC dates period-00 vouchers
    # BOC: go-live balance in 2020-00, then real movements, then the yearly
    # restatements (2021-00 = the 2020 closing, and so on).
    await line(boc, "2020-00", NC_OPENING_DATE, "1000.00", "0", 2)
    await line(boc, "2020-09", date(2020, 9, 2), "0", "300.00", 0)
    await line(boc, "2021-00", NC_OPENING_DATE, "700.00", "0", 2)
    await line(boc, "2021-03", date(2021, 3, 1), "50.00", "0", 0)
    # RBC: movements first, restatements after — nothing to keep.
    await line(rbc, "2024-05", date(2024, 5, 30), "500.00", "0", 0)
    await line(rbc, "2025-00", NC_OPENING_DATE, "500.00", "0", 2)

    # 1000 go-live − 300 + 50; the 2021 restatement of 700 must not be added.
    assert await opening_balance(db_session, boc.id, date(2026, 7, 1)) == D("750.00")
    assert await opening_balance(db_session, rbc.id, date(2026, 7, 1)) == D("500.00")


def _stmt(lines):
    """A parsed July statement with these (day, description, amount, balance) rows."""
    from app.services.bank_statement_parse import ParsedStatement, StatementLine
    rows = [StatementLine(seq=i, txn_date=_date(2026, 7, d), description=desc,
                          amount=_D(amt), running_balance=_D(bal) if bal else None)
            for i, (d, desc, amt, bal) in enumerate(lines, start=1)]
    return ParsedStatement(
        period_start=_date(2026, 6, 30), period_end=_date(2026, 7, 31),
        opening_balance=_D("1000.00"),
        closing_balance=_D("1000.00") + sum((r.amount for r in rows), _D("0")),
        lines=rows, currency="CAD", account_no="x", parse_method="ai",
        parse_model="claude-haiku-4-5-20251001", verified=True, verify_errors=[],
        raw_payload={"stub": True})


async def test_a_re_read_keeps_its_lines_even_when_the_description_changes(
        client, scene, monkeypatch):
    """BOC CNY July 2026, re-imported: the AI read "…Online Banking ZZFC260717"
    the first time and "…Online Banking" the second. The line key included the
    description, so the second read added −20,200.00 AGAIN next to the matched
    one, and the old misread rows were never cleared out either."""
    from app.services import bank_statement_parse
    url = f"/finance/v1/bank-recon/{scene['account'].id}/statements"

    async def upload(st, name):
        monkeypatch.setattr(bank_statement_parse, "parse_statement",
                            lambda data, filename="", currency=None: st)
        r = await client.post(url, files={"file": (name, name.encode(), "application/pdf")},
                              headers=_h())
        assert r.status_code == 200, r.text
        return r.json()

    await upload(_stmt([(7, "Activity fee ZZFC260717", "-455.60", "544.40"),
                        (8, "a row the AI made up", "-1.00", None)]), "a.pdf")

    # match the fee by hand
    rid = await _open(client, scene["account"])
    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    fee = next(b for b in page["bank_lines"] if b["description"] == "Activity fee ZZFC260717")
    book = next(b for b in page["book_lines"] if b["amount"] == "-455.60")
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{rid}/matches",
                          json={"bank_transaction_ids": [fee["id"]],
                                "jv_line_ids": [book["jv_line_id"]]}, headers=_h())
    assert r.status_code == 200, r.text

    # re-read: the reference fell off the description, the made-up row is gone
    second = await upload(_stmt([(7, "Activity fee", "-455.60", "544.40")]), "b.pdf")
    assert second["reused"] == 1 and second["imported"] == 0
    assert second["removed"] == 1 and second["stale_matched"] == []

    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    kept = next(b for b in page["bank_lines"] if b["id"] == fee["id"])
    assert kept["cleared"] and kept["description"] == "Activity fee"   # same row, match intact
    assert not any(b["description"] == "a row the AI made up" for b in page["bank_lines"])
    # ours plus the scene's own seeded −455.60 — not a third copy
    same_day = [b for b in page["bank_lines"]
                if b["txn_date"] == "2026-07-07" and b["amount"] == "-455.60"]
    assert len(same_day) == 2

    # a read that no longer has the MATCHED line: kept, and said out loud
    third = await upload(_stmt([(9, "something else", "-2.00", None)]), "c.pdf")
    assert [t["id"] for t in third["stale_matched"]] == [fee["id"]]
    page = (await client.get(f"/finance/v1/bank-recon/reconciliations/{rid}",
                             headers=_h())).json()
    assert any(b["id"] == fee["id"] and b["cleared"] for b in page["bank_lines"])


# ── who may reconcile: its own Access Control keys ────────────────────────────

def _h_as(user_id, role):
    tok = jwt.encode({"type": "access", "sub": str(user_id), "role": role, "name": "Perm Test",
                      "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                     settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return {"Authorization": f"Bearer {tok}"}


async def _payment_officer(db_session):
    """Production's shape: primary role requester, payment_officer ADDITIONAL."""
    from sqlalchemy import text
    uid = uuid.uuid4()
    await db_session.execute(text(
        "INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'payment_officer')"),
        {"u": uid})
    await db_session.flush()
    return _h_as(uid, "requester")


async def test_a_payment_officer_can_reconcile_without_the_chart_of_accounts(
        client, scene, db_session):
    """Bank reconciliation borrowed finance.coa.manage, so the only way to let a
    Payment Officer reconcile was to let them edit the chart of accounts too —
    which is what production did on 2026-09-25. It has its own keys now."""
    h = await _payment_officer(db_session)
    acct = scene["account"]

    perms = (await client.get("/finance/v1/bank/permissions", headers=h)).json()
    assert perms == {"can_reconcile": True, "can_manage_settings": True}
    r = await client.post(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                          json={"period_start": "2026-07-01", "period_end": "2026-07-31"},
                          headers=h)
    assert r.status_code == 200, r.text
    r = await client.post(f"/finance/v1/bank-recon/reconciliations/{r.json()['id']}/auto-match",
                          headers=h)
    assert r.status_code == 200, r.text

    # ...and still cannot touch the chart of accounts
    coa = (await client.get("/finance/v1/coa/permissions", headers=h)).json()
    assert coa["can_manage"] is False


async def test_the_bank_gates_read_the_bank_keys_not_the_coa_key(client, scene, db_session):
    """Revoke finance.bank.reconcile from finance_manager in the matrix: it keeps
    the chart of accounts and loses reconciliation — the gate follows the row."""
    from sqlalchemy import text
    acct = scene["account"]
    body = {"period_start": "2026-07-01", "period_end": "2026-07-31"}
    ok = await client.post(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                           json=body, headers=_h())
    assert ok.status_code == 200          # admitted while the row is there

    await db_session.execute(text(
        "DELETE FROM role_permissions WHERE role_code = 'finance_manager' "
        "AND permission_key = 'finance.bank.reconcile'"))
    await db_session.flush()
    r = await client.post(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                          json=body, headers=_h())
    assert r.status_code == 403 and "finance.bank.reconcile" in r.json()["detail"]
    assert (await client.get("/finance/v1/coa/permissions", headers=_h())).json()["can_manage"]
    perms = (await client.get("/finance/v1/bank/permissions", headers=_h())).json()
    assert perms == {"can_reconcile": False, "can_manage_settings": True}


async def test_bank_settings_has_its_own_key(client, scene, db_session):
    from sqlalchemy import text
    acct = scene["account"]
    body = {"name": acct.name, "bank_name": acct.bank_name, "currency": "CAD",
            "ledger_account_code": "100201", "nc_bank_account_code": "1033760"}
    ok = await client.put(f"/finance/v1/bank/accounts/{acct.id}", json=body, headers=_h())
    assert ok.status_code == 200, ok.text

    await db_session.execute(text(
        "DELETE FROM role_permissions WHERE role_code = 'finance_manager' "
        "AND permission_key = 'finance.bank.settings'"))
    await db_session.flush()
    r = await client.put(f"/finance/v1/bank/accounts/{acct.id}", json=body, headers=_h())
    assert r.status_code == 403 and "finance.bank.settings" in r.json()["detail"]
    # reconciling is a different key, still held
    r = await client.post(f"/finance/v1/bank-recon/{acct.id}/reconciliations",
                          json={"period_start": "2026-07-01", "period_end": "2026-07-31"},
                          headers=_h())
    assert r.status_code == 200, r.text


async def test_a_requester_without_the_role_is_still_refused(client, scene):
    h = _h_as(uuid.uuid4(), "requester")
    r = await client.post(f"/finance/v1/bank-recon/{scene['account'].id}/reconciliations",
                          json={"period_start": "2026-07-01", "period_end": "2026-07-31"},
                          headers=h)
    assert r.status_code == 403
    assert (await client.get("/finance/v1/bank/permissions", headers=h)).json() == \
        {"can_reconcile": False, "can_manage_settings": False}
