"""ISS-0298: "Can I create a PA for this PO?" checks whose PO it is.

The Assistant's create-PA check (po_action_check) listed six items — the PA write
permission, the page's Create PA, an invoice to pay, a three-way match, goods
collected, no open prepayment — but not the ownership rule Create PA itself runs
(EPMS PRD v2.62 §1.3 note and §3.15.2: a Requester pays only POs from the
requisitions they raised, a Department Admin only its own department's, unless
also Procurement Officer or ERP PA Officer; ISS-0292 for a primary Department
Admin). A Requester who also holds Finance BP, and so can see a colleague's PO,
was told yes; POST /api/v1/pa then refused with 403.

Each case here asks both: what POST /api/v1/pa does, and what the check says.
They must agree, with the same reason.
"""
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.po import PurchaseOrder
from app.services import po_action_check
from tests.test_pa_dept_admin_primary import (  # noqa: F401 — _clean_departments is an autouse fixture
    DEPT_REFUSAL, PA_URL, REQUESTER_REFUSAL, _clean_departments, _client, _department, _grant,
    _payload, _po, _setup, _user)


async def _ownership(test_engine, user, po_id) -> dict:
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        po = await db.get(PurchaseOrder, po_id)
        out = await po_action_check.check(db, {"sub": str(user.id), "role": user.role}, po,
                                          "create_pa", "t")
    return next(c for c in out["checks"] if c["id"] == "you_may_pay_this_po")


async def _created(user, po_id) -> tuple[int, str]:
    async with _client(user) as c:
        r = await c.post(PA_URL, json=_payload(po_id))
    return r.status_code, r.text


@pytest.mark.parametrize("role,additional,po_in,allowed,refusal", [
    # ISS-0298: a Requester who also holds Finance BP sees a colleague's PO, may not pay it.
    ("requester", "finance_bp", "other", False, REQUESTER_REFUSAL),
    ("requester", None, "other", False, REQUESTER_REFUSAL),
    # Department Admin, primary (ISS-0292) and additional: its own department only.
    ("dept_admin", None, "own", True, None),
    ("dept_admin", None, "own_cc", True, None),
    ("dept_admin", None, "other", False, DEPT_REFUSAL),
    ("requester", "dept_admin", "own", True, None),
    ("requester", "dept_admin", "other", False, REQUESTER_REFUSAL),
    # Procurement Officer pays any PO, whatever else the person holds.
    ("dept_admin", "procurement_officer", "other", True, None),
    ("requester", "procurement_officer", "other", True, None),
    # Primary roles the rule does not bound: unchanged.
    ("procurement_officer", None, "other", True, None),
    ("finance_bp", None, "other", True, None),
])
async def test_the_check_says_what_create_pa_does(test_engine, role, additional, po_in, allowed, refusal):
    user, po = await _setup(test_engine, admin_role=role, admin_additional=additional, po_in=po_in)
    item = await _ownership(test_engine, user, po.id)
    status, text = await _created(user, po.id)
    assert (status != 403) is allowed, text
    assert item["passed"] is allowed, item
    if refusal:
        assert refusal in text
        assert item["message"].startswith(refusal), item["message"]
        assert item["owner"] == "the PR's requester or Procurement"
    else:
        assert status == 201, text
        assert item["message"] is None and item["owner"] is None


async def test_a_requester_may_pay_their_own_po(test_engine):
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        await _grant(db)
        dept, cc = await _department(db, "Own")
        me = await _user(db, "requester", department_id=dept.id, additional="finance_bp")
        po = await _po(db, me.id, cost_center_id=cc.id)
        await db.commit()
    item = await _ownership(test_engine, me, po.id)
    status, text = await _created(me, po.id)
    assert status == 201, text
    assert item["passed"] and item["message"] is None


async def test_refused_by_ownership_the_whole_check_says_no(test_engine):
    """The reply's verdict ("allowed") follows: one failed item is enough."""
    user, po = await _setup(test_engine, admin_role="requester", admin_additional="finance_bp")
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        out = await po_action_check.check(db, {"sub": str(user.id), "role": user.role},
                                          await db.get(PurchaseOrder, po.id), "create_pa", "t")
    failed = [c["id"] for c in out["checks"] if not c["passed"]]
    assert out["allowed"] is False and "you_may_pay_this_po" in failed, out["checks"]
