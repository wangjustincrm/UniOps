"""ISS-0420.

A22: after an Approval Workflows save approves a claim, epms-api asks for its PDF
with its own service token (PORTAL.md WF-P-009 (e)). Regenerate PDF accepts that
token, and only that service's; the file is stored with this service's token.

A24: when no chain is stored for a claim type, the Approval Status card and the
PDF use the chain the engine runs (approval-api GET /workflows/{key}); when the
engine cannot answer, they behave as before (no steps).
"""
import uuid
from datetime import date, datetime, timedelta, timezone

from jose import jwt

from app.api.v1 import expenses as expenses_api
from app.core.config import settings
from app.models.expense import ExpenseClaim
from app.services import approval_client, claim_pdf
from tests.conftest import _client, _make_token

ENGINE_STEPS = [
    {"id": "dept_manager", "role": "dept_manager", "label": "Department Manager"},
    {"id": "finance_bp", "role": "finance_bp", "label": "Finance BP"},
]


def _service_token(service: str) -> str:
    return jwt.encode(
        {"sub": f"service:{service}", "type": "service", "service": service,
         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


async def _claim(db_session, status="approved", claim_type="MIL") -> ExpenseClaim:
    owner = uuid.uuid4()
    claim = ExpenseClaim(
        claim_number=f"{claim_type}-T420-{uuid.uuid4().hex[:6]}", claim_type=claim_type,
        employee_id=owner, employee_name="TEST Requester", department_name="Ops",
        submission_date=date(2026, 12, 1), status=status, created_by=owner,
    )
    db_session.add(claim)
    await db_session.commit()
    return claim


# ── A22 ─────────────────────────────────────────────────────────────────────

async def test_epms_service_token_regenerates_the_pdf_as_oa(db_session, monkeypatch):
    claim = await _claim(db_session)
    seen = {}

    async def fake_attach(db, c, token):
        seen["token"] = token
        return {"file_name": f"{c.claim_number}.pdf", "file_id": "x", "replaced": 0}

    monkeypatch.setattr(claim_pdf, "attach_pdf", fake_attach)
    async with _client(_service_token("epms")) as c:
        r = await c.post(f"/api/v1/expenses/{claim.id}/regenerate-pdf")
    assert r.status_code == 200, r.text
    stored_as = jwt.decode(seen["token"], settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    assert stored_as["type"] == "service" and stored_as["service"] == "oa"


async def test_other_service_tokens_are_refused(db_session, monkeypatch):
    claim = await _claim(db_session)
    monkeypatch.setattr(claim_pdf, "attach_pdf", lambda *a, **k: None)
    for service in ("vms", "oa", "finance"):
        async with _client(_service_token(service)) as c:
            r = await c.post(f"/api/v1/expenses/{claim.id}/regenerate-pdf")
        assert r.status_code == 401, (service, r.text)


async def test_epms_service_token_opens_nothing_else(db_session):
    claim = await _claim(db_session)
    async with _client(_service_token("epms")) as c:
        assert (await c.get(f"/api/v1/expenses/{claim.id}")).status_code == 401


async def test_service_token_still_needs_an_approved_claim(db_session, monkeypatch):
    claim = await _claim(db_session, status="in_review")
    async with _client(_service_token("epms")) as c:
        r = await c.post(f"/api/v1/expenses/{claim.id}/regenerate-pdf")
    assert r.status_code == 409, r.text


# ── A24 ─────────────────────────────────────────────────────────────────────

def _no_stored_chain(monkeypatch, engine_answer):
    calls = []

    async def no_defs(db):
        return {}

    async def engine(key, token):
        calls.append((key, token))
        return engine_answer

    monkeypatch.setattr(expenses_api, "_get_workflow_defs", no_defs)
    monkeypatch.setattr(approval_client, "effective_workflow", engine)
    return calls


async def test_status_card_shows_the_engine_chain_when_none_is_stored(db_session, monkeypatch):
    calls = _no_stored_chain(monkeypatch, ENGINE_STEPS)
    claim = await _claim(db_session, status="in_review")
    token = _make_token("requester", str(claim.employee_id))
    async with _client(token) as c:
        r = await c.get(f"/api/v1/expenses/{claim.id}/approval-status")
    assert r.status_code == 200, r.text
    assert [s["label"] for s in r.json()] == ["Department Manager", "Finance BP"]
    assert calls == [("mil", token)]


async def test_status_card_as_before_when_the_engine_cannot_answer(db_session, monkeypatch):
    _no_stored_chain(monkeypatch, [])
    claim = await _claim(db_session, status="in_review")
    async with _client(_make_token("requester", str(claim.employee_id))) as c:
        r = await c.get(f"/api/v1/expenses/{claim.id}/approval-status")
    assert r.status_code == 200 and r.json() == []


async def test_a_stored_chain_is_used_without_asking_the_engine(db_session, monkeypatch):
    calls = []

    async def stored(db):
        return {"mil": [{"id": "x", "role": "gm_or_opm", "label": "GM"}]}

    async def engine(key, token):
        calls.append(key)
        return ENGINE_STEPS

    monkeypatch.setattr(expenses_api, "_get_workflow_defs", stored)
    monkeypatch.setattr(approval_client, "effective_workflow", engine)
    steps = await expenses_api.claim_workflow_steps(None, "MIL", "tok")
    assert [s["label"] for s in steps] == ["GM"] and calls == []


async def test_pdf_record_uses_the_engine_chain_when_none_is_stored(db_session, monkeypatch):
    _no_stored_chain(monkeypatch, ENGINE_STEPS)
    claim = await _claim(db_session)
    rows = await claim_pdf.approval_trail(db_session, claim, "tok")
    assert [r["step"] for r in rows] == ["Department Manager", "Finance BP"]
    # No token (as before): no steps to print.
    assert await claim_pdf.approval_trail(db_session, claim) == []
