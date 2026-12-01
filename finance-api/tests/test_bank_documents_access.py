"""Bank Reconciliation documents: who may list them and which files may be
downloaded (ISS-0312).

The download proxies file-api with the finance SERVICE token, so it must be
gated twice: the caller needs View Finance (the permission the Bank
Reconciliation page itself sits behind), and the storage key must belong to a
bank statement, a payment advice or a reconciliation report. Any other id is a
404 and file-api is never asked for it.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import text

from app.core.config import settings
from app.db.base import get_db
from app.main import app
from app.models.bank import BankAccount
from app.models.bank_recon import (
    FINALIZED, BankPaymentAdvice, BankReconciliation, BankStatement,
)
from app.services import bank_files

BASE = "/finance/v1/bank-recon"


def _h(role="finance_manager", user_id=None):
    tok = jwt.encode({"sub": str(user_id or uuid.uuid4()), "role": role, "type": "access",
                      "name": "Doc Test",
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
async def view_finance(db_session):
    """The matrix row identity owns (seed_authz / 0008_payment_officer_role):
    View Finance for finance_manager and the payment_officer additional role —
    not for requester. conftest does not seed this key, so add it here."""
    await db_session.execute(text(
        "INSERT INTO permission_defs (key, module, label, sort) "
        "VALUES ('view_finance', 'finance', 'View Finance', 99) ON CONFLICT DO NOTHING"))
    for role in ("finance_manager", "payment_officer"):
        await db_session.execute(text(
            "INSERT INTO role_permissions (role_code, permission_key) "
            "VALUES (:r, 'view_finance') ON CONFLICT DO NOTHING"), {"r": role})
    await db_session.flush()


@pytest_asyncio.fixture
async def docs(db_session, view_finance):
    """One account, one July period with a stored statement, payment file and
    signed-off report."""
    acct = BankAccount(name="RBC CAD", bank_name="RBC", account_masked="3760",
                       currency="CAD", ledger_account_code="100201")
    db_session.add(acct)
    await db_session.flush()
    st_key, adv_key, rep_key = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    st = BankStatement(bank_account_id=acct.id, period_start=date(2026, 7, 1),
                       period_end=date(2026, 7, 31), opening_balance=Decimal("0"),
                       closing_balance=Decimal("0"), source_storage_key=st_key,
                       source_filename="july.pdf", parse_method="text")
    adv = BankPaymentAdvice(bank_account_id=acct.id, advice_kind="pds_batch",
                            advice_date=date(2026, 7, 2), total=Decimal("13103.70"),
                            line_count=3, tie_ok=True, source_storage_key=adv_key,
                            source_filename="advice.pdf", source_sha256="a" * 64)
    rec = BankReconciliation(bank_account_id=acct.id, period_start=date(2026, 7, 1),
                             period_end=date(2026, 7, 31), status=FINALIZED,
                             finalized_at=datetime(2026, 8, 3, tzinfo=timezone.utc),
                             report_storage_key=rep_key)
    db_session.add_all([st, adv, rec])
    await db_session.flush()
    return {"account": acct, "recon": rec, "statement_key": st_key,
            "advice_key": adv_key, "report_key": rep_key}


class _FakeResp:
    content = b"%PDF-1.4 fake"
    headers = {"content-type": "application/pdf",
               "content-disposition": 'attachment; filename="july.pdf"'}


@pytest_asyncio.fixture
async def fetch_calls(monkeypatch):
    calls: list = []

    async def _fake_fetch(storage_key, bearer_token):
        calls.append(storage_key)
        return _FakeResp()
    monkeypatch.setattr(bank_files, "fetch", _fake_fetch)
    return calls


async def _payment_officer(db_session):
    """Production's shape: primary role requester, payment_officer ADDITIONAL."""
    uid = uuid.uuid4()
    await db_session.execute(text(
        "INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'payment_officer')"),
        {"u": uid})
    await db_session.flush()
    return _h("requester", uid)


# ── download ───────────────────────────────────────────────────────────────────

async def test_view_finance_downloads_a_stored_statement(client, docs, fetch_calls):
    key = docs["statement_key"]
    r = await client.get(f"{BASE}/documents/{key}", headers=_h())
    assert r.status_code == 200, r.text
    assert r.content == _FakeResp.content
    assert r.headers["content-type"].startswith("application/pdf")
    assert fetch_calls == [key]


async def test_payment_advice_and_report_are_downloadable(client, docs, fetch_calls):
    for key in (docs["advice_key"], docs["report_key"]):
        r = await client.get(f"{BASE}/documents/{key}", headers=_h())
        assert r.status_code == 200, r.text
    assert fetch_calls == [docs["advice_key"], docs["report_key"]]


async def test_a_payment_officer_additional_role_downloads(client, db_session, docs,
                                                            fetch_calls):
    h = await _payment_officer(db_session)
    r = await client.get(f"{BASE}/documents/{docs['statement_key']}", headers=h)
    assert r.status_code == 200, r.text
    assert fetch_calls == [docs["statement_key"]]


async def test_system_admin_downloads(client, docs, fetch_calls):
    r = await client.get(f"{BASE}/documents/{docs['report_key']}", headers=_h("system_admin"))
    assert r.status_code == 200, r.text
    assert fetch_calls == [docs["report_key"]]


async def test_an_id_that_is_not_a_bank_document_is_404_and_never_fetched(
        client, docs, fetch_calls):
    """Any other file-api id — another module's attachment — must not be served
    through the finance service token."""
    for key in (uuid.uuid4(), docs["recon"].id, docs["account"].id):
        r = await client.get(f"{BASE}/documents/{key}", headers=_h())
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "Document not found"
    r = await client.get(f"{BASE}/documents/{uuid.uuid4()}", headers=_h("system_admin"))
    assert r.status_code == 404
    assert fetch_calls == []


async def test_without_view_finance_the_download_is_403_and_never_fetched(
        client, docs, fetch_calls):
    for role in ("requester", "dept_manager"):
        r = await client.get(f"{BASE}/documents/{docs['statement_key']}", headers=_h(role))
        assert r.status_code == 403, (role, r.text)
        # an unknown id gets the same 403 — the gate comes before the lookup
        r = await client.get(f"{BASE}/documents/{uuid.uuid4()}", headers=_h(role))
        assert r.status_code == 403, (role, r.text)
    assert fetch_calls == []


async def test_revoking_view_finance_in_the_matrix_closes_the_download(
        client, db_session, docs, fetch_calls):
    await db_session.execute(text(
        "DELETE FROM role_permissions WHERE role_code = 'finance_manager' "
        "AND permission_key = 'view_finance'"))
    await db_session.flush()
    r = await client.get(f"{BASE}/documents/{docs['statement_key']}", headers=_h())
    assert r.status_code == 403
    assert fetch_calls == []


async def test_a_file_server_error_is_a_502(client, docs, monkeypatch):
    async def _boom(storage_key, bearer_token):
        raise RuntimeError("File server returned 500")
    monkeypatch.setattr(bank_files, "fetch", _boom)
    r = await client.get(f"{BASE}/documents/{docs['statement_key']}", headers=_h())
    assert r.status_code == 502


# ── the documents list ─────────────────────────────────────────────────────────

async def test_view_finance_lists_the_documents(client, docs):
    r = await client.get(f"{BASE}/reconciliations/{docs['recon'].id}/documents",
                         headers=_h())
    assert r.status_code == 200, r.text
    got = {d["kind"]: d["storage_key"] for d in r.json()}
    assert got == {"statement": str(docs["statement_key"]),
                   "advice": str(docs["advice_key"]),
                   "report": str(docs["report_key"])}
    r = await client.get(f"{BASE}/reconciliations/{docs['recon'].id}/documents",
                         headers=_h("system_admin"))
    assert r.status_code == 200


async def test_without_view_finance_the_list_is_403(client, docs):
    for role in ("requester", "dept_manager"):
        r = await client.get(f"{BASE}/reconciliations/{docs['recon'].id}/documents",
                             headers=_h(role))
        assert r.status_code == 403, (role, r.text)


async def test_list_for_an_unknown_reconciliation_is_404(client, docs):
    r = await client.get(f"{BASE}/reconciliations/{uuid.uuid4()}/documents", headers=_h())
    assert r.status_code == 404
