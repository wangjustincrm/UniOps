"""AP Reconciliation: one total per currency (FIN-RL-06) and a match needs the
supplier as well as the number (FIN-APR-02) — ISS-0380."""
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
from app.models.ap_invoice import ApInvoice
from tests.test_list_paging import _bill, _exec

DAY = date(2026, 9, 1)


def _h(role="ap_clerk"):
    tok = jwt.encode({"type": "access", "sub": str(uuid.uuid4()), "role": role, "full_name": "T",
                      "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                     settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return {"Authorization": f"Bearer {tok}"}


@pytest_asyncio.fixture
async def client(db_session):
    async def _db():
        yield db_session
    app.dependency_overrides[get_db] = _db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c
    app.dependency_overrides.clear()


def _vendor(erp_id):
    vid = uuid.uuid4()
    _exec("insert into vendors values (%s,%s,'net30',true,now())", (vid, erp_id))
    return vid


async def _ours(db, number, total, *, vendor=None, ccy="CAD", status="posted", paid="0",
                due=None, day=DAY):
    db.add(ApInvoice(ap_invoice_number=f"AP-{number}", source="epms", source_invoice_id=uuid.uuid4(),
                     vendor_id=vendor, vendor_name="Our vendor", vendor_invoice_number=number,
                     total_amount=Decimal(total), paid_amount=Decimal(paid), currency=ccy,
                     invoice_date=day, due_date=due, status=status))
    await db.flush()


async def _get(client, path, **params):
    r = await client.get(f"/finance/v1/ap-recon/{path}", params=params, headers=_h())
    assert r.status_code == 200, r.text
    return r.json()


async def _cats(client):
    return {c["category"]: c for c in (await _get(client, "summary"))["categories"]}


async def _rows(client, category):
    return {i["vendor_invoice_number"]: i
            for i in (await _get(client, "items", category=category))["items"]}


# ── mirror freshness (FIN-SYNC-34, ISS-0420) ─────────────────────────────────

async def test_every_ap_mirror_page_carries_the_last_sync(client, db_session):
    """AP Reconciliation, AP Subledger Health and AP Duplicate Invoices all say
    when the NC mirror last synced — and say "never" rather than nothing."""
    from app.models.nc_ap import NcApSyncRun

    async def mirrors():
        out = []
        for path in ("/finance/v1/ap-recon/summary", "/finance/v1/ap-ledger-health/summary",
                     "/finance/v1/ap-duplicate-invoices"):
            r = await client.get(path, headers=_h())
            assert r.status_code == 200, (path, r.text)
            out.append(r.json()["mirror"])
        return out

    before = await mirrors()
    if any(m["synced_at"] is not None for m in before):
        pytest.skip("this database already holds a successful AP sync run")
    assert all(m["synced_at"] is None and m["stale"] is True for m in before)

    done = datetime(2026, 9, 2, 6, 0, tzinfo=timezone.utc)
    db_session.add(NcApSyncRun(mode="incremental", status="success",
                               started_at=done - timedelta(minutes=5), finished_at=done,
                               tie_out_ok=True))
    await db_session.flush()
    for m in await mirrors():
        assert m["synced_at"] == done.isoformat() and m["tie_out_ok"] is True


# ── currencies ───────────────────────────────────────────────────────────────

async def test_summary_has_one_total_per_currency(client, db_session):
    for n, total, ccy, paid in (("M1", "100.00", "CAD", "40.00"), ("M2", "10.00", "CAD", "0"),
                                ("M3", "88.00", "USD", "0"), ("M4", "7.00", "AUD", "0"),
                                ("M5", "5.00", "RMB", "0"), ("M6", "6.00", "CNY", "0")):
        await _ours(db_session, n, total, ccy=ccy, paid=paid)
    cat = (await _cats(client))["missing_in_nc"]
    assert cat["invoices"] == 6
    # CAD first; RMB and CNY are one currency (FIN-FX-01)
    assert cat["our_totals"] == [
        {"currency": "CAD", "total": "110.00", "outstanding": "70.00"},
        {"currency": "AUD", "total": "7.00", "outstanding": "7.00"},
        {"currency": "CNY", "total": "11.00", "outstanding": "11.00"},
        {"currency": "USD", "total": "88.00", "outstanding": "88.00"}]
    assert cat["nc_open_totals"] == []
    # nothing in a category = no totals, and no mixed figure is left over
    empty = (await _cats(client))["in_nc_settled"]
    assert empty == {"category": "in_nc_settled", "invoices": 0, "our_totals": [],
                     "nc_open_totals": []}


async def test_nc_open_is_totalled_in_the_nc_bill_currency(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "O1", "100.00", vendor=v)
    await _ours(db_session, "O2", "50.00", vendor=v, ccy="USD")
    _bill("B1", "100.00", sc="S1", inv="O1", open_="100.00")
    _bill("B2", "50.00", sc="S1", inv="O2", open_="20.00", ccy="USD")
    cat = (await _cats(client))["in_nc_open"]
    assert cat["nc_open_totals"] == [{"currency": "CAD", "amount": "100.00"},
                                     {"currency": "USD", "amount": "20.00"}]


async def test_items_carry_the_real_currency(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "U1", "88.00", vendor=v, ccy="USD")
    await _ours(db_session, "U2", "9.00", ccy="RMB")
    _bill("B1", "88.00", sc="S1", inv="U1", open_="88.00", ccy="USD")
    row = (await _rows(client, "in_nc_open"))["U1"]
    assert (row["currency"], row["nc"]["currency"]) == ("USD", "USD")
    assert row["nc"]["currency_differs"] is False and row["nc"]["amount_differs"] is False
    assert (await _rows(client, "missing_in_nc"))["U2"]["currency"] == "RMB"


async def test_amount_mismatch_never_subtracts_two_currencies(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "G1", "100.00", vendor=v)
    await _ours(db_session, "G2", "100.00", vendor=v, ccy="USD")
    await _ours(db_session, "G3", "100.00", vendor=v)                  # NC billed it in USD
    await _ours(db_session, "G4", "100.00", vendor=v, ccy="RMB")       # NC says CNY: the same
    await _ours(db_session, "G5", "100.00", vendor=v)
    _bill("B1", "119.00", sc="S1", inv="G1")
    _bill("B2", "105.00", sc="S1", inv="G2", ccy="USD")
    _bill("B3", "130.00", sc="S1", inv="G3", ccy="USD")
    _bill("B4", "100.00", sc="S1", inv="G4", ccy="CNY")
    _bill("B5", "98.00", sc="S1", inv="G5")
    gaps = await _get(client, "amount-mismatches")
    assert gaps["total"] == 4
    assert gaps["nc_billed_more"] == {"invoices": 2, "amounts": [
        {"currency": "CAD", "amount": "19.00"}, {"currency": "USD", "amount": "5.00"}]}
    assert gaps["nc_billed_less"] == {"invoices": 1, "amounts": [
        {"currency": "CAD", "amount": "2.00"}]}
    assert gaps["different_currency"] == 1
    g3 = next(i for i in gaps["items"] if i["vendor_invoice_number"] == "G3")
    assert (g3["currency"], g3["nc_currency"], g3["currency_differs"], g3["amount_gap"]) == (
        "CAD", "USD", True, None)
    row = (await _rows(client, "in_nc_settled"))["G3"]
    assert row["nc"]["currency_differs"] is True and row["nc"]["amount_gap"] is None
    assert row["nc"]["amount_differs"] is True


async def test_same_number_billed_in_two_currencies_takes_ours(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "T1", "100.00", vendor=v, ccy="USD")
    _bill("B1", "5.00", sc="S1", inv="T1", open_="5.00")               # CAD, sorts first
    _bill("B2", "100.00", sc="S1", inv="T1", open_="100.00", ccy="USD")
    row = (await _rows(client, "in_nc_open"))["T1"]
    assert (row["nc"]["bill_no"], row["nc"]["money_cr"], row["nc"]["currency"]) == (
        "B2", "100.00", "USD")


async def test_date_anomalies_carry_the_currency(client, db_session):
    await _ours(db_session, "D1", "88.00", ccy="USD", due=DAY - timedelta(days=3))
    (item,) = (await _get(client, "date-anomalies"))["items"]
    assert item["currency"] == "USD"


# ── supplier ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nc_status,approved", [((1, 1), True), ((-1, -1), False)])
async def test_another_suppliers_bill_is_not_a_match(client, db_session, nc_status, approved):
    v = _vendor("S1")
    await _ours(db_session, "F1-2E", "358.21", vendor=v)
    _bill("B9", "5001.00", sc="S9", name="Other Ltd", inv="F1-2E", open_="5001.00",
          status=nc_status)
    cats = await _cats(client)
    assert {k: c["invoices"] for k, c in cats.items() if c["invoices"]} == {"missing_in_nc": 1}
    assert cats["missing_in_nc"]["nc_open_totals"] == []
    row = (await _rows(client, "missing_in_nc"))["F1-2E"]
    assert row["nc"] is None and row["unapproved_bill_no"] is None
    assert row["other_supplier"] == {"bill_no": "B9", "supplier_code": "S9",
                                     "supplier_name": "Other Ltd", "approved": approved}
    # nor is it "matched, but NC billed a different amount"
    assert (await _get(client, "amount-mismatches"))["total"] == 0


async def test_own_suppliers_bill_wins_over_another_suppliers(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "W1", "100.00", vendor=v)
    _bill("A1", "5.00", sc="S9", inv="W1", open_="5.00")
    _bill("B1", "100.00", sc="S1", inv="W1", open_="100.00")
    row = (await _rows(client, "in_nc_open"))["W1"]
    assert row["nc"]["bill_no"] == "B1" and row["nc"]["supplier_agrees"] is True
    assert row["other_supplier"] is None


async def test_own_suppliers_unapproved_bill_is_still_found(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "N1", "100.00", vendor=v)
    _bill("A1", "5.00", sc="S9", inv="N1", open_="5.00")               # approved, other supplier
    _bill("B1", "100.00", sc="S1", inv="N1", status=(-1, -1))
    row = (await _rows(client, "in_nc_unapproved"))["N1"]
    assert row["unapproved_bill_no"] == "B1"


async def test_amount_is_searched_before_an_invoice_is_called_missing(client, db_session):
    """FIN-RL-05: another supplier's bill with our number must not stop the
    search for our supplier's bill of the same amount under another number."""
    v = _vendor("S1")
    await _ours(db_session, "R1", "358.21", vendor=v)
    _bill("B9", "5001.00", sc="S9", inv="R1", open_="5001.00")
    _bill("B1", "358.21", sc="S1", inv="R-TYPO", open_="358.21")
    row = (await _rows(client, "invoice_no_mismatch"))["R1"]
    assert row["nc_amount_match"]["bill_no"] == "B1"
    assert row["other_supplier"]["bill_no"] == "B9"


@pytest.mark.parametrize("ours,theirs", [(None, "S9"), ("", "S9"), ("S1", None)],
                         ids=["no_erp_id", "blank_erp_id", "no_nc_supplier"])
async def test_unknown_supplier_still_matches_by_number(client, db_session, ours, theirs):
    v = _vendor(ours)
    await _ours(db_session, "K1", "100.00", vendor=v)
    _bill("B9", "100.00", sc=theirs, name="Some Ltd", inv="K1", open_="100.00")
    row = (await _rows(client, "in_nc_open"))["K1"]
    assert row["nc"]["bill_no"] == "B9" and row["nc"]["supplier_agrees"] is not True
    assert row["other_supplier"] is None


async def test_same_amount_in_another_currency_is_not_a_number_mismatch(client, db_session):
    v = _vendor("S1")
    await _ours(db_session, "Y1", "100.00", vendor=v, ccy="USD")
    await _ours(db_session, "Y2", "70.00", vendor=v, ccy="USD")
    await _ours(db_session, "Y3", "60.00", vendor=v, ccy="RMB")        # NC says CNY: the same
    _bill("B1", "100.00", sc="S1", inv="Y1-TYPO")                      # CAD 100
    _bill("B2", "70.00", sc="S1", inv="Y2-TYPO", ccy="USD")
    _bill("B3", "60.00", sc="S1", inv="Y3-TYPO", ccy="CNY")
    pairs = await _rows(client, "invoice_no_mismatch")
    assert {n: i["nc_amount_match"]["bill_no"] for n, i in pairs.items()} == {
        "Y2": "B2", "Y3": "B3"}
    assert set(await _rows(client, "missing_in_nc")) == {"Y1"}
