"""ISS-0315: GET /tasks returns each task's document currency with its amount.

A task stores its document's amount but not the currency, and the EPMS Task
Inbox and Portal Home printed every amount as CAD (PORTAL.md INB-003 / PO-17
list "EPMS amounts are always formatted as CAD" as a defect). The currency is
read from the document when the list is built; tasks on documents of other
services (OA claims) and tasks without an amount carry none.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_tasks_carry_their_document_currency(test_engine):
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        me = await user_crud.create(db, RegisterRequest(
            email=f"cur-{tag.lower()}@example.com", password="TestPass1!",
            full_name="Currency Holder", role="finance_bp"))
        v = Vendor(code=f"V-{tag}", name="Cur Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        pr = PurchaseRequest(number=f"PR-C{tag}", title="t", type=2, status="approved",
                             currency="CAD", amount=Decimal("50"), created_by=me.id)
        # A second approved PR with no PO yet: the task list closes a create_po
        # task as soon as its PR has a PO, so the open one needs its own PR.
        pr_open = PurchaseRequest(number=f"PR-O{tag}", title="t", type=2, status="approved",
                                  currency="CAD", amount=Decimal("50"), created_by=me.id)
        db.add_all([pr, pr_open])
        await db.flush()
        po = PurchaseOrder(number=f"PO-C{tag}", title="T", type=2, vendor_id=v.id, vendor_name="Cur Vendor",
                           status="approved", pr_id=pr.id, created_by=me.id, currency="USD",
                           subtotal=Decimal("635.94"), total=Decimal("635.94"))
        db.add(po)
        await db.flush()
        pa = PaymentApplication(pa_number=f"PA-C{tag}", title="t", status="submitted", pa_type="regular",
                                subtotal=Decimal("2583"), payment_amount=Decimal("2583"), currency="USD",
                                vendor_id=v.id, vendor_name="Cur Vendor", created_by=me.id,
                                po_id=po.id, po_number=po.number, invoice_ids=[])
        inv = Invoice(id=uuid.uuid4(), internal_ref=f"INV-C{tag}", vendor_invoice_number=f"VC-{tag}",
                      vendor_id=v.id, vendor_name="Cur Vendor", amount=Decimal("10"), total_amount=Decimal("10"),
                      currency="EUR", invoice_date=date(2026, 11, 1), due_date=date(2026, 12, 1),
                      uploaded_by=me.id, status="unmatched")
        db.add_all([pa, inv])
        await db.flush()

        def task(ttype, doc_type, doc_id, amount):
            return Task(type=ttype, priority="normal", document_type=doc_type, document_id=doc_id,
                        document_number=f"{doc_type}-{tag}", assigned_role="finance_bp",
                        assigned_user_id=me.id, title=f"{ttype} {tag}", amount=amount, is_completed=False)
        db.add_all([
            task("approve_pa", "pa", pa.id, Decimal("2583")),
            task("place_order", "po", po.id, Decimal("635.94")),
            task("create_po", "pr", pr_open.id, Decimal("50")),
            task("match_invoice", "invoice", inv.id, Decimal("10")),
            task("approve_exp", "exp", uuid.uuid4(), Decimal("12")),   # an OA claim: not an EPMS document
            task("acknowledge_gr", "gr", uuid.uuid4(), None),          # no amount
        ])
        await db.commit()

    token = create_access_token(str(me.id), "finance_bp")
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                           headers={"Authorization": f"Bearer {token}"}) as c:
        r = await c.get("/api/v1/tasks", params={"is_completed": False})
    assert r.status_code == 200
    got = {t["type"]: (t["amount"], t["currency"]) for t in r.json()["items"] if tag in t["title"]}
    assert got["approve_pa"][1] == "USD"
    assert got["place_order"][1] == "USD"
    assert got["create_po"][1] == "CAD"
    assert got["match_invoice"][1] == "EUR"
    assert got["approve_exp"][1] is None
    assert got["acknowledge_gr"] == (None, None)
