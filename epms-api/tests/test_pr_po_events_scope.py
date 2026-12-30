"""ISS-0311: a PR's / PO's approval history and workflow steps follow the same
scope as the document itself.

EPMS.md §1.3 (line 214): detail endpoints return 404 for any document outside
the caller's scope (never 403). GET /pr|po/{id}/events returned the approval
history (with approvers' comments) to any signed-in user, and
/workflow-steps forwarded any caller to the approval engine. Same rule as
ISS-0309 gave the PA's /events and /workflow-steps.
"""
import uuid
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.department import Department
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _user(db, role, dept_id=None):
    u = await user_crud.create(db, RegisterRequest(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name=f"Events {role}", role=role))
    u.department_id = dept_id
    await db.flush()
    return u


def _client(user_id, role):
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {create_access_token(str(user_id), role)}"})


@pytest.fixture
def engine_calls(monkeypatch):
    """Stand-in for the approval engine: records who reached it."""
    from app.services import approval_client
    calls: list[tuple[str, str]] = []

    async def _steps(doc_type, doc_id, token):
        calls.append((doc_type, doc_id))
        return []
    monkeypatch.setattr(approval_client, "get_workflow_steps", _steps)
    return calls


async def _world(engine):
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(engine)() as db:
        d = Department(code=f"D{tag}", name=f"Dept D {tag}")
        e = Department(code=f"E{tag}", name=f"Dept E {tag}")
        db.add_all([d, e])
        await db.flush()
        creator = await _user(db, "requester", d.id)
        stranger = await _user(db, "requester", e.id)
        stranger_dm = await _user(db, "dept_manager", e.id)
        procurement = await _user(db, "procurement_officer", e.id)
        v = Vendor(code=f"V-{tag}", name="Ev Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        pr = PurchaseRequest(number=f"PR-E{tag}", title="t", type=2, status="approved",
                             currency="CAD", amount=Decimal("100"), created_by=creator.id)
        db.add(pr)
        await db.flush()
        po = PurchaseOrder(number=f"PO-E{tag}", title="T", type=2, vendor_id=v.id, vendor_name="Ev Vendor",
                           status="approved", pr_id=pr.id, created_by=procurement.id,
                           subtotal=Decimal("100"), total=Decimal("100"))
        db.add(po)
        await db.commit()
        return {"pr": pr.id, "po": po.id, "creator": creator.id, "stranger": stranger.id,
                "stranger_dm": stranger_dm.id, "procurement": procurement.id}


@pytest.mark.asyncio
@pytest.mark.parametrize("doc", ["pr", "po"])
async def test_outsider_gets_404_and_never_reaches_the_engine(test_engine, engine_calls, doc):
    w = await _world(test_engine)
    for who, role in (("stranger", "requester"), ("stranger_dm", "dept_manager")):
        async with _client(w[who], role) as c:
            assert (await c.get(f"/api/v1/{doc}/{w[doc]}")).status_code == 404  # the document itself
            assert (await c.get(f"/api/v1/{doc}/{w[doc]}/events")).status_code == 404
            assert (await c.get(f"/api/v1/{doc}/{w[doc]}/workflow-steps")).status_code == 404
    assert engine_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("doc", ["pr", "po"])
async def test_who_can_open_the_document_still_gets_history_and_steps(test_engine, engine_calls, doc):
    w = await _world(test_engine)
    for who, role in (("creator", "requester"), ("procurement", "procurement_officer")):
        async with _client(w[who], role) as c:
            if (await c.get(f"/api/v1/{doc}/{w[doc]}")).status_code != 200:
                continue  # procurement holds no View PR in every matrix; only compare like with like
            assert (await c.get(f"/api/v1/{doc}/{w[doc]}/events")).status_code == 200
            assert (await c.get(f"/api/v1/{doc}/{w[doc]}/workflow-steps")).status_code == 200
    assert (doc, str(w[doc])) in engine_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("doc", ["pr", "po"])
async def test_unknown_document_is_404(test_engine, engine_calls, doc):
    w = await _world(test_engine)
    async with _client(w["creator"], "requester") as c:
        missing = uuid.uuid4()
        assert (await c.get(f"/api/v1/{doc}/{missing}/events")).status_code == 404
        assert (await c.get(f"/api/v1/{doc}/{missing}/workflow-steps")).status_code == 404
    assert engine_calls == []
