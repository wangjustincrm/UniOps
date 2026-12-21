"""ISS-0327: who may cancel a claim (OA.md §7.3 Cancel).

Claims are cancelled, not deleted (Cassie, 07/12/2026): draft or returned, by
the claim's creator or a System Admin. A Travel Application is deleted instead
(TRA-005), so it is never offered Cancel. The list rows and the permissions
endpoint carry the answer; the pages hold no rule of their own.
"""
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt

import app.db.base as db_module
from app.api.v1.expenses import can_cancel_claim
from app.core.config import settings
from app.main import create_app
from app.models.expense import ExpenseClaim

OWNER = uuid.uuid4()
OTHER = uuid.uuid4()


def _claim(status="draft", claim_type="EXP", created_by=OWNER):
    return SimpleNamespace(claim_type=claim_type, status=status,
                           created_by=created_by, employee_id=created_by)


@pytest.mark.parametrize("status", ["draft", "returned"])
def test_creator_may_cancel_draft_or_returned(status):
    assert can_cancel_claim(_claim(status), OWNER, "requester")


@pytest.mark.parametrize("status", ["submitted", "in_review", "approved", "paid", "rejected", "cancelled"])
def test_no_cancel_once_submitted_or_final(status):
    assert not can_cancel_claim(_claim(status), OWNER, "requester")
    assert not can_cancel_claim(_claim(status), OTHER, "system_admin")


def test_system_admin_may_cancel_anyones_draft():
    assert can_cancel_claim(_claim(), OTHER, "system_admin")


def test_someone_else_may_not_cancel():
    assert not can_cancel_claim(_claim(), OTHER, "requester")
    assert not can_cancel_claim(_claim(), OTHER, "finance_manager")


@pytest.mark.parametrize("claim_type", ["EXP", "MIL", "TRV", "CFM_TEST"])
def test_every_reimbursement_type_may_be_cancelled(claim_type):
    assert can_cancel_claim(_claim(claim_type=claim_type), OWNER, "requester")


def test_travel_application_is_never_cancelled_here():
    assert not can_cancel_claim(_claim(claim_type="TRA"), OWNER, "requester")
    assert not can_cancel_claim(_claim(claim_type="TRA"), OTHER, "system_admin")


def _client(role: str, user_id: uuid.UUID) -> AsyncClient:
    token = jwt.encode(
        {"sub": str(user_id), "role": role, "type": "access",
         "exp": datetime.utcnow() + timedelta(hours=8)},
        settings.jwt_secret_key, algorithm=settings.jwt_algorithm,
    )
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _seed(owner: uuid.UUID, status: str) -> str:
    async with db_module.AsyncSessionLocal() as db:
        c = ExpenseClaim(
            claim_number=f"EXP-TEST-{uuid.uuid4().hex[:8]}", claim_type="EXP",
            employee_id=owner, employee_name="Owner", department_name="Ops",
            submission_date=date(2026, 12, 7), status=status, created_by=owner,
        )
        db.add(c)
        await db.commit()
        return str(c.id)


@pytest.mark.asyncio
async def test_permissions_endpoint_reports_can_cancel():
    owner = uuid.uuid4()
    draft = await _seed(owner, "draft")
    approved = await _seed(owner, "approved")
    async with _client("requester", owner) as c:
        assert (await c.get(f"/api/v1/expenses/{draft}/permissions")).json()["can_cancel"] is True
        assert (await c.get(f"/api/v1/expenses/{approved}/permissions")).json()["can_cancel"] is False
    async with _client("system_admin", uuid.uuid4()) as c:
        assert (await c.get(f"/api/v1/expenses/{draft}/permissions")).json()["can_cancel"] is True


@pytest.mark.asyncio
async def test_list_rows_carry_can_cancel():
    owner = uuid.uuid4()
    draft = await _seed(owner, "draft")
    approved = await _seed(owner, "approved")
    async with _client("system_admin", uuid.uuid4()) as c:
        r = await c.get("/api/v1/expenses?page=1&page_size=100&exclude_type=TRA")
        rows = {i["id"]: i for i in r.json()["items"]}
    assert rows[draft]["can_cancel"] is True
    assert rows[approved]["can_cancel"] is False
