"""ISS-0273 point 2: a submitted settlement's Finance BP Confirmation names
who holds it, as the other waiting steps name their holders (ISS-0085).

It is a confirm_settlement task (Finance BP pool), not an approval step, so
current_step stays empty; GET /pa/{id} now returns settlement_waiting_on.
"""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PurchaseOrder
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _pa(test_engine, *, status="submitted", task=None, assignee_name=None):
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        creator = await user_crud.create(db, RegisterRequest(
            email=f"sw-{tag.lower()}@example.com", password="TestPass1!",
            full_name=f"SW Creator {tag}", role="procurement_officer"))
        v = Vendor(code=f"V-SW-{tag}", name="SW Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        po = PurchaseOrder(number=f"PO-SW{tag}", title="T", type=2, vendor_id=v.id,
                           vendor_name="SW Vendor", status="fully_received",
                           created_by=creator.id, subtotal=Decimal("100"), total=Decimal("100"))
        db.add(po)
        await db.flush()
        pa = PaymentApplication(
            pa_number=f"PA-SW{tag}", title="Settlement", status=status, pa_type="settlement",
            subtotal=Decimal("0"), payment_amount=Decimal("0"), vendor_id=v.id,
            vendor_name="SW Vendor", created_by=creator.id, po_id=po.id, po_number=po.number,
            invoice_ids=[])
        db.add(pa)
        await db.flush()
        db.add(PaPoLink(pa_id=pa.id, po_id=po.id, po_number=po.number))
        assigned_user_id = None
        if assignee_name:
            bp = await user_crud.create(db, RegisterRequest(
                email=f"sw-bp-{tag.lower()}@example.com", password="TestPass1!",
                full_name=assignee_name, role="finance_bp"))
            assigned_user_id = bp.id
        if task:
            db.add(Task(type=task, priority="normal", document_type="pa", document_id=pa.id,
                        document_number=pa.pa_number, assigned_role="finance_bp",
                        assigned_user_id=assigned_user_id, title=f"Confirm Settlement — {pa.pa_number}",
                        is_completed=False))
        await db.commit()
        return pa.id


@pytest.mark.asyncio
async def test_assigned_finance_bp_is_named(test_engine, admin_client):
    pa_id = await _pa(test_engine, task="confirm_settlement", assignee_name="Amy Settlement")
    r = await admin_client.get(f"/api/v1/pa/{pa_id}")
    assert r.status_code == 200, r.text
    assert r.json()["settlement_waiting_on"] == "Amy Settlement"
    assert r.json()["current_step"] is None  # not an approval step


@pytest.mark.asyncio
async def test_finance_bp_pool_holders_are_named(test_engine, admin_client):
    async with _factory(test_engine)() as db:
        await user_crud.create(db, RegisterRequest(
            email=f"sw-pool-{uuid.uuid4().hex[:6]}@example.com", password="TestPass1!",
            full_name="Aaa Pool Holder", role="finance_bp"))
        await db.commit()
    pa_id = await _pa(test_engine, task="confirm_settlement")
    waiting = (await admin_client.get(f"/api/v1/pa/{pa_id}")).json()["settlement_waiting_on"]
    # Sorted by name, at most three shown ("A, B, C +n"): the "Aaa…" holder comes first.
    assert waiting and waiting.startswith("Aaa Pool Holder")


@pytest.mark.asyncio
async def test_nothing_is_named_without_an_open_confirmation(test_engine, admin_client):
    for kwargs in ({"status": "draft", "task": "confirm_settlement", "assignee_name": "Bo Draft"},
                   {"status": "submitted"},
                   {"status": "processed", "task": None}):
        pa_id = await _pa(test_engine, **kwargs)
        assert (await admin_client.get(f"/api/v1/pa/{pa_id}")).json()["settlement_waiting_on"] is None
