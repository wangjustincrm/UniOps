"""finance-api's /finance/v1/assistant-data (assistant split, step 2).

The assistant's finance rule, unchanged by the move: every finance entity needs
`view_finance` (the cost-centre map also opens to the two budget keys), checked
server-side here; there is no row filter. A ledger line's links still reach its
cost centre, department and budget account, which are not served at the top
level here.
"""
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt

import uniops_authz
from app.core.config import settings
from app.db.base import get_db
from app.main import app

BASE = "/finance/v1/assistant-data"

GRANTS = {
    "finance_manager": {"view_finance": True},
    "requester": {"finance.budget.view_dept": True},
    "warehouse_staff": {},
}


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    async def fake(db, user_id, base_role):
        return dict(GRANTS.get(base_role, {}))
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest_asyncio.fixture
async def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c
    app.dependency_overrides.clear()


def _h(role: str, kind: str = "access") -> dict:
    tok = jwt.encode({"sub": str(uuid.uuid4()), "role": role, "type": kind,
                      "exp": datetime.now(timezone.utc).timestamp() + 3600},
                     settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return {"Authorization": f"Bearer {tok}"}


async def test_view_finance_reads_the_ledger_with_its_links(client, seed_posted_jv_two_cc):
    r = await client.post(f"{BASE}/query", headers=_h("finance_manager"), json={
        "entity": "journal_voucher_line", "select": ["cost_centre.code"], "limit": 100,
        "where": [{"field": "cost_centre.code", "op": "in", "value": ["SCOPE-CC-A", "SCOPE-CC-B"]}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert not body.get("denied")
    assert sorted({row["cost_centre.code"] for row in body["rows"]}) == ["SCOPE-CC-A", "SCOPE-CC-B"]


async def test_without_view_finance_the_books_are_refused(client, seed_posted_jv_two_cc):
    for role in ("requester", "warehouse_staff"):
        for entity in ("journal_voucher_line", "journal_voucher", "chart_of_account",
                       "payment_record", "bank_account", "ap_invoice", "business_partner"):
            r = await client.post(f"{BASE}/query", headers=_h(role),
                                  json={"entity": entity, "select": ["created_at"]})
            assert r.status_code == 200 and r.json()["denied"] is True, (role, entity)


async def test_the_cost_centre_map_also_opens_to_budget_readers(client, seed_posted_jv_two_cc):
    r = await client.post(f"{BASE}/query", headers=_h("requester"),
                          json={"entity": "nc_cost_center_map", "metrics": ["count"]})
    assert r.status_code == 200 and not r.json().get("denied"), r.text
    r = await client.post(f"{BASE}/query", headers=_h("warehouse_staff"),
                          json={"entity": "nc_cost_center_map", "metrics": ["count"]})
    assert r.json()["denied"] is True


async def test_schema_lists_finance_entities_only(client, seed_posted_jv_two_cc):
    r = await client.get(f"{BASE}/schema", headers=_h("finance_manager"))
    assert r.status_code == 200, r.text
    assert {e["name"] for e in r.json()["entities"]} == {
        "chart_of_account", "journal_voucher", "journal_voucher_line", "nc_cost_center_map",
        "ap_invoice", "bank_account", "business_partner", "payment_record"}
    r = await client.get(f"{BASE}/schema", headers=_h("requester"))
    assert {e["name"] for e in r.json()["entities"]} == {"nc_cost_center_map"}


async def test_tokens_and_other_modules(client, seed_posted_jv_two_cc):
    body = {"entity": "journal_voucher", "select": ["created_at"]}
    assert (await client.post(f"{BASE}/query", json=body)).status_code in (401, 403)
    r = await client.post(f"{BASE}/query", headers=_h("finance_manager", kind="refresh"), json=body)
    assert r.status_code == 401
    for entity in ("cost_center", "budget_account", "purchase_order"):
        r = await client.post(f"{BASE}/query", headers=_h("finance_manager"),
                              json={"entity": entity, "select": ["code"]})
        assert r.status_code == 422 and "not finance data" in r.json()["detail"], entity


# ── credit share, by the database (PRD draft AST-064, 2026-12-02) ─────────────

async def test_credit_share_of_a_payment(client, db_session):
    from datetime import date
    from decimal import Decimal

    from app.models.payment import PaymentRecord

    number = f"PA-CS-{uuid.uuid4().hex[:6]}"
    db_session.add_all([
        PaymentRecord(doc_kind="pa", doc_id=uuid.uuid4(), doc_number=number, pa_number=number,
                      vendor_name="Acme", payment_date=date(2026, 11, 3), payment_method="eft",
                      amount=Decimal("90.50"), credit_applied=Decimal("9.50"), currency="CAD",
                      recorded_by=uuid.uuid4(), status="completed"),
        PaymentRecord(doc_kind="pa", doc_id=uuid.uuid4(), doc_number=number + "Z", pa_number=number + "Z",
                      vendor_name="Acme", payment_date=date(2026, 11, 3), payment_method="eft",
                      amount=Decimal("0"), credit_applied=Decimal("0"), currency="CAD",
                      recorded_by=uuid.uuid4(), status="completed")])
    await db_session.flush()
    r = await client.post(f"{BASE}/query", headers=_h("finance_manager"), json={
        "entity": "payment_record", "select": ["pa_number", "credit_share_pct"],
        "where": [{"field": "pa_number", "op": "in", "value": [number, number + "Z"]}]})
    assert r.status_code == 200, r.text
    got = {x["pa_number"]: x["credit_share_pct"] for x in r.json()["rows"]}
    assert Decimal(str(got[number])) == Decimal("9.5")          # 9.50 ÷ 100.00
    assert got[number + "Z"] is None                           # nothing settled, no share
