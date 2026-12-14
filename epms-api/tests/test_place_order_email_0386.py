"""ISS-0386 ③: placing an order by email says whether the email went out.

PRD PT-005: a send error does not block the order — the PO is issued either
way. The page showed "Email Sent" even when nothing was sent. No real mail is
sent here: send_email is replaced in every test.
"""
import uuid
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.approval import ApprovalEvent
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

MAIL = {"method": "email", "to": "vendor@example.test", "subject": "PO", "body": "Dear vendor"}


async def _approved_po(test_engine):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        admin = await user_crud.create(db, RegisterRequest(
            email=f"adm-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
            full_name="Ada Admin", role="system_admin"))
        vendor = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name="Acme", category="x",
                        contact_name="C", contact_email="c@p.test")
        db.add(vendor)
        await db.flush()
        po = PurchaseOrder(number=f"PO-{uuid.uuid4().hex[:6]}", title="Order", type=2,
                           vendor_id=vendor.id, vendor_name=vendor.name, created_by=admin.id,
                           status="approved", total=Decimal("100"), approval_step_idx=2)
        db.add(po)
        await db.commit()
        return factory, admin, po.id


async def _place(admin, po_id, body):
    token = create_access_token(str(admin.id), admin.role)
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                           headers={"Authorization": f"Bearer {token}"}) as c:
        r = await c.post(f"/api/v1/po/{po_id}/place-order", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _history(factory, po_id) -> str:
    async with factory() as db:
        return (await db.execute(select(ApprovalEvent.comment).where(
            ApprovalEvent.document_id == po_id, ApprovalEvent.action == "issue"))).scalar_one()


@pytest.mark.asyncio
async def test_a_failed_send_places_the_order_and_says_so(test_engine, monkeypatch):
    async def _down(*a, **k):
        raise OSError("mail server cannot be reached")
    monkeypatch.setattr("app.services.email.send_email", _down)
    factory, admin, po_id = await _approved_po(test_engine)

    out = await _place(admin, po_id, MAIL)

    assert out["status"] == "issued"              # PT-005: never blocked
    assert out["place_order_email_sent"] is False
    assert "could not be sent" in await _history(factory, po_id)


@pytest.mark.asyncio
async def test_an_email_without_text_is_not_reported_as_sent(test_engine, monkeypatch):
    """The endpoint skips the send when the subject or the body is empty."""
    sent = []
    async def _ok(*a, **k):
        sent.append(a)
    monkeypatch.setattr("app.services.email.send_email", _ok)
    _, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, {**MAIL, "body": ""})
    assert sent == [] and out["status"] == "issued"
    assert out["place_order_email_sent"] is False


@pytest.mark.asyncio
async def test_a_sent_email_is_reported_as_before(test_engine, monkeypatch):
    sent = []
    async def _ok(to, *a, **k):
        sent.append(to)
    monkeypatch.setattr("app.services.email.send_email", _ok)
    factory, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, MAIL)
    assert sent == ["vendor@example.test"] and out["status"] == "issued"
    assert out["place_order_email_sent"] is True
    assert await _history(factory, po_id) == "Order placed via email to vendor@example.test"


@pytest.mark.asyncio
async def test_online_placement_says_nothing_about_an_email(test_engine):
    _, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, {"method": "online", "reference": "R1"})
    assert out["status"] == "issued" and out["place_order_email_sent"] is None
