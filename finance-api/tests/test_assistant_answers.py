"""finance-api's POST /assistant-data/answer/{name} (split step 3.7)."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt

import uniops_authz
from app.core.config import settings
from app.db.base import get_db
from app.main import app
from app.models.bank import BankAccount
from app.models.payment import PaymentRecord
from app.models.remittance import RemittanceNotification

URL = "/finance/v1/assistant-data/answer/"

GRANTS = {"finance_manager": {"view_finance": True}, "cfo": {"view_finance": True},
          "requester": {"view_pa": True, "finance.budget.view_all": True}, "system_admin": {}}


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    async def fake(db, user_id, base_role):
        return dict(GRANTS.get(base_role, {}))
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "assistant_answers_enabled", True)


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


@pytest_asyncio.fixture
async def paid(db_session):
    number = f"PA-{uuid.uuid4().hex[:8]}"
    bank = BankAccount(name="RBC Chequing", bank_name="RBC", account_masked="4411", currency="CAD")
    db_session.add(bank)
    await db_session.flush()
    rec = PaymentRecord(doc_kind="pa", doc_id=uuid.uuid4(), doc_number=number, pa_number=number,
                        vendor_name="Acme", payment_date=date(2026, 11, 3), payment_method="eft",
                        amount=Decimal("90.50"), credit_applied=Decimal("9.50"), currency="CAD",
                        recorded_by=uuid.uuid4(), status="completed", bank_account_id=bank.id)
    db_session.add(rec)
    await db_session.flush()
    db_session.add(RemittanceNotification(
        scope_kind="payment", scope_id=rec.id, recipient_kind="vendor", party_id=uuid.uuid4(),
        party_name="Acme", email="ap@acme.test", payment_record_ids=[str(rec.id)], amount=Decimal("90.50"),
        currency="CAD", status="sent", sent_at=datetime(2026, 11, 3, 15, tzinfo=timezone.utc),
        created_by=uuid.uuid4()))
    await db_session.flush()
    return number


async def test_off_by_default(client, paid):
    assert settings.assistant_answers_enabled is False
    assert (await client.post(URL + "payment_records", headers=_h("finance_manager"), json={"number": paid})).status_code == 404


async def test_the_payment_and_its_remittance(client, paid, enabled):
    r = await client.post(URL + "payment_records", headers=_h("finance_manager"), json={"number": paid})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payments"] == [{
        "payment_date": "2026-11-03", "bank_account.name": "RBC Chequing", "bank_account.account_masked": "4411",
        "payment_method": "eft", "amount": "90.50", "credit_applied": "9.50", "currency": "CAD"}]
    assert [(n["status"], n["email"]) for n in body["remittance"]] == [("sent", "ap@acme.test")]


async def test_a_pa_without_payments(client, enabled):
    r = await client.post(URL + "payment_records", headers=_h("cfo"), json={"number": "PA-NONE"})
    assert r.json() == {"payments": [], "remittance": []}


@pytest.mark.parametrize("role", ["requester", "system_admin"])
async def test_without_view_finance_nothing_is_said(client, paid, enabled, role):
    r = await client.post(URL + "payment_records", headers=_h(role), json={"number": paid})
    assert r.status_code == 200 and r.json() == {"denied": True}


async def test_tokens(client, paid, enabled):
    body = {"number": paid}
    assert (await client.post(URL + "payment_records", json=body)).status_code in (401, 403)
    assert (await client.post(URL + "payment_records", headers=_h("finance_manager", "refresh"), json=body)).status_code == 401


@pytest.mark.parametrize("body", [{}, {"number": 5}, {"number": "x" * 65}, {"number": "PA-1", "scope": {"perms": {"view_finance": True}}},
                                  {"number": "PA-1", "user": {}}, {"number": ["PA-1"]}])
async def test_wrong_arguments(client, enabled, body):
    assert (await client.post(URL + "payment_records", headers=_h("finance_manager"), json=body)).status_code == 422


@pytest.mark.parametrize("name", ["plan", "payment", "nope", "__class__"])
async def test_only_what_is_served_exists(client, enabled, name):
    assert (await client.post(URL + name, headers=_h("finance_manager"), json={})).status_code == 404

# ── fx_rates: each document at its own date's rate (FIN-FX-04, AST-055) ───────

async def test_fx_rates_follow_finance_lookup(client, db_session, enabled):
    from app.models.bank import ExchangeRate

    db_session.add_all([
        ExchangeRate(from_currency="USD", to_currency="CAD", rate=Decimal("1.4271"),
                     effective_date=date(2099, 10, 9), source="boc"),        # a Friday
        ExchangeRate(from_currency="CNY", to_currency="CAD", rate=Decimal("0.1950"),
                     effective_date=date(2099, 10, 9), source="boc")])
    await db_session.flush()
    r = await client.post(URL + "fx_rates", headers=_h("requester"), json={"pairs": [
        {"currency": "USD", "day": "2099-10-11"},        # weekend: the Friday's rate
        {"currency": "RMB", "day": "2099-10-09"},        # RMB is looked up as CNY
        {"currency": "USD", "day": "2099-10-30"},        # nothing within 7 days: no rate, never 1
        {"currency": "CAD", "day": "2099-10-30"}]})
    assert r.status_code == 200, r.text
    rates = r.json()["rates"]
    assert [Decimal(x["rate"]) if x["rate"] else None for x in rates] == [
        Decimal("1.4271"), Decimal("0.1950"), None, Decimal("1")]
    assert rates[0]["effective_date"] == "2099-10-09"


async def test_fx_rates_refuse_too_many_pairs(client, enabled):
    pairs = [{"currency": "USD", "day": "2099-01-01"}] * 401
    r = await client.post(URL + "fx_rates", headers=_h("requester"), json={"pairs": pairs})
    assert r.status_code == 422
