"""ISS-0282: Requester held as an ADDITIONAL role counts for "own documents".

EPMS.md §1.3 multi-role rule: without an unrestricted role the user sees the
union of the scopes of all restricted roles they hold. The Requester scope
includes POs the user created (direct POs), invoices they uploaded and PAs
they created (§1.3 linked document chain, §3.16). Those three rules looked at
the primary role only, while the PR rule already looked at every role — so a
Department Manager (or Department Admin) who also holds Requester could not
open their own direct PO, uploaded invoice or PA. The Assistant used the same
two rules (ontology.scope_invoice / scope_pa).

Unchanged and pinned here: a primary Requester, a Requester with an
additional Department Manager role, a Department Manager WITHOUT Requester
(their own direct documents stay outside their scope), and strangers.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.access_scope import build_scope
from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.department import Department
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _user(db, role, dept_id, extra=()):
    u = await user_crud.create(db, RegisterRequest(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name=f"Own {role}", role=role))
    u.department_id = dept_id
    await db.flush()
    for r in extra:
        await db.execute(text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, :r)"),
                         {"u": str(u.id), "r": r})
    return u


def _client(user_id, role):
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {create_access_token(str(user_id), role)}"})


# name: (primary role, additional roles, sees own direct documents?)
CASES = {
    "dept_manager + requester": ("dept_manager", ("requester",), True),     # ISS-0282
    "dept_admin + requester": ("dept_admin", ("requester",), True),         # ISS-0282
    "requester": ("requester", (), True),                                   # unchanged
    "requester + dept_manager": ("requester", ("dept_manager",), True),     # unchanged
    "dept_manager only": ("dept_manager", (), False),                       # unchanged
}


async def _world(engine):
    """Each case user (department C) created a direct PO (no PR), uploaded an
    unmatched invoice and raised a PA on a PO of department B they cannot
    otherwise see."""
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(engine)() as db:
        b = Department(code=f"B{tag}", name=f"B {tag}")
        c = Department(code=f"C{tag}", name=f"C {tag}")
        db.add_all([b, c])
        await db.flush()
        owner_b = await _user(db, "requester", b.id)
        stranger = await _user(db, "requester", b.id)
        v = Vendor(code=f"V-{tag}", name="Own Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        pr_b = PurchaseRequest(number=f"PR-O{tag}", title="t", type=2, status="approved",
                               currency="CAD", amount=Decimal("100"), created_by=owner_b.id)
        db.add(pr_b)
        await db.flush()
        po_b = PurchaseOrder(number=f"PO-O{tag}", title="T", type=2, vendor_id=v.id, vendor_name="Own Vendor",
                             status="fully_received", pr_id=pr_b.id, created_by=owner_b.id,
                             subtotal=Decimal("100"), total=Decimal("100"))
        db.add(po_b)
        await db.flush()
        out = {"stranger": stranger.id, "cases": {}}
        for i, (name, (role, extra, _)) in enumerate(CASES.items()):
            u = await _user(db, role, c.id, extra)
            t = f"{tag}{i}"
            po = PurchaseOrder(number=f"PO-D{t}", title="Direct", type=2, vendor_id=v.id, vendor_name="Own Vendor",
                               status="issued", pr_id=None, created_by=u.id,
                               subtotal=Decimal("5"), total=Decimal("5"))
            inv = Invoice(id=uuid.uuid4(), internal_ref=f"INV-D{t}", vendor_invoice_number=f"VD-{t}",
                          vendor_id=v.id, vendor_name="Own Vendor", amount=Decimal("5"), total_amount=Decimal("5"),
                          invoice_date=date(2026, 11, 1), due_date=date(2026, 12, 1), uploaded_by=u.id,
                          status="unmatched", po_id=None)
            pa = PaymentApplication(pa_number=f"PA-D{t}", title="Own PA", status="draft", pa_type="regular",
                                    subtotal=Decimal("5"), payment_amount=Decimal("5"), vendor_id=v.id,
                                    vendor_name="Own Vendor", created_by=u.id, po_id=po_b.id,
                                    po_number=po_b.number, invoice_ids=[])
            db.add_all([po, inv, pa])
            await db.flush()
            db.add(PaPoLink(pa_id=pa.id, po_id=po_b.id, po_number=po_b.number))
            out["cases"][name] = {"user": u.id, "role": role, "po": po.id, "invoices": inv.id, "pa": pa.id}
        await db.commit()
        return out


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(CASES))
async def test_own_direct_documents_detail_and_list(test_engine, case):
    w = await _world(test_engine)
    c = w["cases"][case]
    expected = CASES[case][2]
    async with _client(c["user"], c["role"]) as cl:
        for path in ("po", "invoices", "pa"):
            detail = (await cl.get(f"/api/v1/{path}/{c[path]}")).status_code
            assert detail == (200 if expected else 404), (case, path, detail)
            r = await cl.get(f"/api/v1/{path}", params={"page_size": 200})
            assert r.status_code == 200
            listed = {str(i["id"]) for i in r.json()["items"]}
            assert (str(c[path]) in listed) is expected, (case, path)


@pytest.mark.asyncio
async def test_strangers_still_do_not_see_them(test_engine):
    w = await _world(test_engine)
    async with _client(w["stranger"], "requester") as cl:
        for c in w["cases"].values():
            for path in ("po", "invoices", "pa"):
                assert (await cl.get(f"/api/v1/{path}/{c[path]}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(CASES))
async def test_assistant_scope_follows_the_same_rule(test_engine, case):
    """ontology.scope_invoice / scope_pa (the Assistant's row scope) agree with
    the list endpoints."""
    from app.core.ontology import scope_invoice, scope_pa
    w = await _world(test_engine)
    c = w["cases"][case]
    expected = CASES[case][2]
    async with _factory(test_engine)() as db:
        scope = await build_scope(db, {"sub": str(c["user"]), "role": c["role"]})
        inv_ids = set((await db.execute(
            await scope_invoice(select(Invoice.id), scope, db))).scalars().all())
        pa_ids = set((await db.execute(
            await scope_pa(select(PaymentApplication.id), scope, db))).scalars().all())
    assert (c["invoices"] in inv_ids) is expected
    assert (c["pa"] in pa_ids) is expected
