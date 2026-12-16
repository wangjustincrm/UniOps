"""ISS-0386 ③: placing an order by email says whether the email went out,
and the PO keeps it until Resend Email gets it out.

PRD PT-005: a send error does not block the order — the PO is issued either
way. The page showed "Email Sent" even when nothing was sent; later the PO
itself showed nothing once the window was closed, there was no way to resend,
and an email went out without the PO PDF (PT-004: always attached). No real
mail is sent here: send_email is replaced in every test.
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
from app.models.po_attachment import PoAttachment
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

MAIL = {"method": "email", "to": "vendor@example.test", "subject": "PO", "body": "Dear vendor"}
RESEND = {"to": "vendor@example.test", "subject": "PO", "body": "Dear vendor"}
PDF = b"%PDF-1.4 po pdf"


async def _approved_po(test_engine, *, pdf: bool = True):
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
        await db.flush()
        if pdf:   # what the approval's PDF generation leaves on the PO
            db.add(PoAttachment(po_id=po.id, filename=f"{po.number}.pdf",
                                content_type="application/pdf", file_size=len(PDF), file_data=PDF))
        await db.commit()
        return factory, admin, po.id


async def _post(user, url, body, expect=200):
    token = create_access_token(str(user.id), user.role)
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                           headers={"Authorization": f"Bearer {token}"}) as c:
        r = await c.post(url, json=body)
    assert r.status_code == expect, r.text
    return r.json()


async def _place(admin, po_id, body):
    return await _post(admin, f"/api/v1/po/{po_id}/place-order", body)


async def _resend(user, po_id, body=RESEND, expect=200):
    return await _post(user, f"/api/v1/po/{po_id}/resend-email", body, expect)


async def _history(factory, po_id, action="issue") -> list[str]:
    async with factory() as db:
        return list((await db.execute(select(ApprovalEvent.comment).where(
            ApprovalEvent.document_id == po_id, ApprovalEvent.action == action))).scalars().all())


async def _stored(factory, po_id) -> PurchaseOrder:
    async with factory() as db:
        return (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))).scalar_one()


def _mail_down(monkeypatch):
    async def _down(*a, **k):
        raise OSError("mail server cannot be reached")
    monkeypatch.setattr("app.services.email.send_email", _down)


def _mail_ok(monkeypatch) -> list:
    sent = []
    async def _ok(to, subject, html, **k):
        sent.append((to, k.get("attachments")))
    monkeypatch.setattr("app.services.email.send_email", _ok)
    return sent


@pytest.mark.asyncio
async def test_a_failed_send_places_the_order_and_says_so(test_engine, monkeypatch):
    _mail_down(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)

    out = await _place(admin, po_id, MAIL)

    assert out["status"] == "issued"              # PT-005: never blocked
    assert out["place_order_email_sent"] is False
    assert "could not be sent" in (await _history(factory, po_id))[0]
    # ...and the PO keeps it after the window is closed
    assert out["vendor_email_failed_at"] is not None
    assert "mail server cannot be reached" in out["vendor_email_error"]
    po = await _stored(factory, po_id)
    assert po.vendor_email_failed_at is not None and "mail server" in po.vendor_email_error


@pytest.mark.asyncio
async def test_an_email_without_text_is_not_reported_as_sent(test_engine, monkeypatch):
    """The endpoint skips the send when the subject or the body is empty."""
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, {**MAIL, "body": ""})
    assert sent == [] and out["status"] == "issued"
    assert out["place_order_email_sent"] is False
    assert (await _stored(factory, po_id)).vendor_email_failed_at is not None


@pytest.mark.asyncio
async def test_a_sent_email_is_reported_as_before(test_engine, monkeypatch):
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, MAIL)
    po = await _stored(factory, po_id)
    assert sent == [("vendor@example.test", [(f"{po.number}.pdf", PDF, "application/pdf")])]
    assert out["status"] == "issued"
    assert out["place_order_email_sent"] is True
    assert out["vendor_email_failed_at"] is None and out["vendor_email_error"] is None
    assert await _history(factory, po_id) == ["Order placed via email to vendor@example.test"]


@pytest.mark.asyncio
async def test_online_placement_says_nothing_about_an_email(test_engine):
    factory, admin, po_id = await _approved_po(test_engine)
    out = await _place(admin, po_id, {"method": "online", "reference": "R1"})
    assert out["status"] == "issued" and out["place_order_email_sent"] is None
    assert out["vendor_email_failed_at"] is None


@pytest.mark.asyncio
async def test_no_po_pdf_means_no_email(test_engine, monkeypatch):
    """PT-004: the PDF is always attached — without it nothing is sent."""
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine, pdf=False)

    out = await _place(admin, po_id, MAIL)

    assert sent == []
    assert out["status"] == "issued" and out["place_order_email_sent"] is False
    assert out["vendor_email_error"] == "PO PDF could not be attached"
    assert "could not be sent" in (await _history(factory, po_id))[0]


@pytest.mark.asyncio
async def test_resend_success_clears_the_mark_and_writes_history(test_engine, monkeypatch):
    _mail_down(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _place(admin, po_id, MAIL)

    sent = _mail_ok(monkeypatch)
    out = await _resend(admin, po_id, {**RESEND, "cc": "buyer@example.test"})

    assert [to for to, _ in sent] == ["vendor@example.test"]
    assert sent[0][1][0][1] == PDF                 # the PO PDF again
    assert out["place_order_email_sent"] is True
    assert out["vendor_email_failed_at"] is None and out["vendor_email_error"] is None
    assert out["status"] == "issued"
    assert (await _stored(factory, po_id)).vendor_email_failed_at is None
    assert await _history(factory, po_id, "email_sent") == ["PO email resent to vendor@example.test"]
    # sent now: a second resend is refused and sends nothing (Cassie 15/12/2026)
    await _resend(admin, po_id, expect=409)
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_resend_failure_keeps_the_mark(test_engine, monkeypatch):
    _mail_down(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    placed = await _place(admin, po_id, MAIL)

    out = await _resend(admin, po_id)

    assert out["place_order_email_sent"] is False
    assert out["vendor_email_failed_at"] is not None
    assert out["vendor_email_failed_at"] >= placed["vendor_email_failed_at"]
    assert "mail server cannot be reached" in out["vendor_email_error"]
    assert await _history(factory, po_id, "email_sent") == []


@pytest.mark.asyncio
async def test_resend_without_the_pdf_is_not_sent(test_engine, monkeypatch):
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine, pdf=False)
    await _place(admin, po_id, MAIL)

    out = await _resend(admin, po_id)

    assert sent == []
    assert out["place_order_email_sent"] is False
    assert out["vendor_email_error"] == "PO PDF could not be attached"
    assert await _history(factory, po_id, "email_sent") == []


@pytest.mark.asyncio
async def test_resend_needs_po_write(test_engine, monkeypatch):
    """Same gate as Place Order: a requester (no epms.po.write) is refused."""
    _mail_down(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _place(admin, po_id, MAIL)
    async with factory() as db:
        requester = await user_crud.create(db, RegisterRequest(
            email=f"req-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
            full_name="Rita Requester", role="requester"))
        await db.commit()

    sent = _mail_ok(monkeypatch)
    await _resend(requester, po_id, expect=403)

    assert sent == []
    assert (await _stored(factory, po_id)).vendor_email_failed_at is not None


@pytest.mark.asyncio
async def test_resend_only_on_an_open_order_placed_by_email(test_engine, monkeypatch):
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _resend(admin, po_id, expect=409)                 # not placed yet
    await _place(admin, po_id, {"method": "online"})
    await _resend(admin, po_id, expect=409)                 # placed online

    _mail_down(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _place(admin, po_id, MAIL)
    async with factory() as db:
        po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))).scalar_one()
        po.status = "closed"
        await db.commit()
    sent = _mail_ok(monkeypatch)
    await _resend(admin, po_id, expect=409)                 # closed
    assert sent == []


@pytest.mark.asyncio
async def test_po_list_finds_the_pos_whose_email_was_not_sent(test_engine, monkeypatch):
    _mail_down(monkeypatch)
    factory, admin, failed_id = await _approved_po(test_engine)
    await _place(admin, failed_id, MAIL)
    _mail_ok(monkeypatch)
    _, _, sent_id = await _approved_po(test_engine)
    await _place(admin, sent_id, MAIL)

    token = create_access_token(str(admin.id), admin.role)
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                           headers={"Authorization": f"Bearer {token}"}) as c:
        r = await c.get("/api/v1/po", params={"email_not_sent": "true", "page_size": 200})
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert str(failed_id) in ids and str(sent_id) not in ids
    assert all(i["vendor_email_failed_at"] for i in r.json()["items"])


@pytest.mark.asyncio
async def test_no_resend_when_the_email_went_out(test_engine, monkeypatch):
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _place(admin, po_id, MAIL)
    assert len(sent) == 1
    await _resend(admin, po_id, expect=409)
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_a_second_place_order_sends_nothing_0436(test_engine, monkeypatch):
    """ISS-0436: a PO that is no longer Approved is refused before any email."""
    sent = _mail_ok(monkeypatch)
    factory, admin, po_id = await _approved_po(test_engine)
    await _place(admin, po_id, MAIL)
    assert len(sent) == 1
    await _post(admin, f"/api/v1/po/{po_id}/place-order", MAIL, 409)
    assert len(sent) == 1
