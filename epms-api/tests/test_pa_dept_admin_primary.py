"""ISS-0292: Department Admin as the PRIMARY role raising PAs.

EPMS PRD v2.62 §1.3 (line 106) and the matrix (line 153): a Department Admin
raises PAs only for the department's own requisitions' POs, when granted
Create/Edit PAs. §1.3 note (line 174) and §3.15.2 (line 2083): the same rule
as a Requester's, with the Procurement Officer / ERP PA Officer / Dept Admin
exceptions, and "the same check runs when the PO set is edited".

Before the fix the ownership check ran only for a JWT base role of
'requester', so dept_admin as the PRIMARY role skipped it: POST /pa returned
201 on another department's PO (also with receipt_override), and the creator
then got 404 opening it. dept_admin as an ADDITIONAL role was already scoped
(tests/test_pa_on_behalf_authz.py) and must stay exactly as it is.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.cost_center import CostCenter
from app.models.department import Department
from app.models.gr import GoodsReceipt
from app.models.invoice import Invoice
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

PA_URL = "/api/v1/pa"
REQUESTER_REFUSAL = "You can only create payments for purchase orders linked to your own requisitions."
DEPT_REFUSAL = ("You can only create payments for purchase orders linked to your own "
                "department's requisitions.")

_CREATED_DEPTS: list[uuid.UUID] = []
_CREATED_CCS: list[uuid.UUID] = []


@pytest.fixture(autouse=True)
async def _clean_departments(test_engine):
    """Same clean-up as test_pa_on_behalf_authz.py: a leftover cost centre
    breaks tests/test_access_scope_dept.py's `DELETE FROM departments`."""
    yield
    if not _CREATED_DEPTS and not _CREATED_CCS:
        return
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        if _CREATED_CCS:
            await db.execute(text("UPDATE purchase_requests SET cost_center_id = NULL "
                                  "WHERE cost_center_id = ANY(:ids)"),
                             {"ids": [str(i) for i in _CREATED_CCS]})
            await db.execute(text("DELETE FROM cost_centers WHERE id = ANY(:ids)"),
                             {"ids": [str(i) for i in _CREATED_CCS]})
        if _CREATED_DEPTS:
            await db.execute(text("UPDATE users SET department_id = NULL "
                                  "WHERE department_id = ANY(:ids)"),
                             {"ids": [str(i) for i in _CREATED_DEPTS]})
            await db.execute(text("DELETE FROM departments WHERE id = ANY(:ids)"),
                             {"ids": [str(i) for i in _CREATED_DEPTS]})
        await db.commit()
    _CREATED_CCS.clear(); _CREATED_DEPTS.clear()


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _grant(db):
    """Create/Edit PAs + Override Receipt as dev4's matrix has them for
    dept_admin (read-only SELECT on dev4, 26/11), plus the roles used as
    unchanged controls below."""
    for key, label in (("epms.pa.write", "Create / Edit PAs"),
                       ("pa_override_receipt", "Override Receipt")):
        await db.execute(text(
            "INSERT INTO permission_defs(key,module,label,sort) VALUES (:k,'epms',:l,900) "
            "ON CONFLICT (key) DO NOTHING"), {"k": key, "l": label})
    for role in ("dept_admin", "requester", "procurement_officer", "finance_bp"):
        await db.execute(text(
            "INSERT INTO role_permissions(role_code,permission_key) VALUES (:r,'epms.pa.write') "
            "ON CONFLICT DO NOTHING"), {"r": role})
    await db.execute(text(
        "INSERT INTO role_permissions(role_code,permission_key) "
        "VALUES ('dept_admin','pa_override_receipt') ON CONFLICT DO NOTHING"))


async def _user(db, role, *, department_id=None, additional=None):
    u = await user_crud.create(db, RegisterRequest(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name=f"T {role}", role=role, department_id=department_id))
    if additional:
        await db.execute(text("INSERT INTO user_roles(user_id, role_code) VALUES (:u, :r) "
                              "ON CONFLICT DO NOTHING"), {"u": str(u.id), "r": additional})
    return u


async def _department(db, name):
    d = Department(code=f"D-{uuid.uuid4().hex[:8]}", name=f"{name} {uuid.uuid4().hex[:4]}")
    db.add(d); await db.flush()
    cc = CostCenter(code=f"CC-{uuid.uuid4().hex[:8]}", name=f"{name} CC", department_id=d.id)
    db.add(cc); await db.flush()
    _CREATED_DEPTS.append(d.id); _CREATED_CCS.append(cc.id)
    return d, cc


async def _vendor(db):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:8]}", name="Acme", category="supplier",
               contact_name="C", contact_email="c@x.com")
    db.add(v); await db.flush()
    return v


async def _po(db, requester_id, *, cost_center_id=None, vendor=None, receipt=True):
    """A PO on a PR raised by `requester_id`; with `receipt`, a GR and a
    3-way matched invoice so the receipt gate passes."""
    v = vendor or await _vendor(db)
    pr = PurchaseRequest(number=f"PR-{uuid.uuid4().hex[:8]}", title="PR", type=1,
                         status="approved", amount=Decimal("100"), created_by=requester_id,
                         cost_center_id=cost_center_id)
    db.add(pr); await db.flush()
    po = PurchaseOrder(number=f"PO-{uuid.uuid4().hex[:8]}", title="PO", type=1,
                       vendor_id=v.id, vendor_name="Acme", status="issued",
                       created_by=requester_id, pr_id=pr.id)
    db.add(po); await db.flush()
    if receipt:
        gr = GoodsReceipt(number=f"GR-{uuid.uuid4().hex[:8]}", title="G", po_id=po.id,
                          po_number=po.number, vendor_id=v.id, vendor_name="Acme",
                          gr_type="physical", procurement_type=1, status="collected",
                          created_by=requester_id)
        db.add(gr); await db.flush()
        inv = Invoice(internal_ref=f"I-{uuid.uuid4().hex[:6]}", vendor_invoice_number=f"X-{uuid.uuid4().hex[:8]}",
                      vendor_id=v.id, vendor_name="Acme", amount=Decimal("100"),
                      tax_amount=Decimal("0"), total_amount=Decimal("100"),
                      invoice_date=date(2026, 1, 1), due_date=date(2026, 2, 1),
                      status="matched", line_items=[], po_id=po.id, gr_id=gr.id,
                      uploaded_by=requester_id)
        db.add(inv); await db.flush()
    return po


def _client(user):
    token = create_access_token(str(user.id), user.role)
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


def _payload(po_id, **extra):
    return {"po_id": str(po_id), "title": "ISS-0292", "pa_type": "regular",
            "subtotal": "100.00", "tax_amount": "0.00", "currency": "CAD",
            "line_items": [{"description": "X", "qty": "1", "unit": "EA", "unit_price": "100.00"}],
            **extra}


async def _setup(test_engine, *, admin_role="dept_admin", admin_additional=None,
                 po_in="other", receipt=True, admin_has_dept=True):
    """Department A (the admin's) and B. Returns (admin user, PO)."""
    async with _factory(test_engine)() as db:
        await _grant(db)
        mine, mine_cc = await _department(db, "DeptA")
        theirs, their_cc = await _department(db, "DeptB")
        if po_in == "own":
            colleague = await _user(db, "requester", department_id=mine.id)
            po = await _po(db, colleague.id, cost_center_id=mine_cc.id, receipt=receipt)
        elif po_in == "own_cc":   # outsider's PR charged to dept A's cost centre
            outsider = await _user(db, "requester", department_id=theirs.id)
            po = await _po(db, outsider.id, cost_center_id=mine_cc.id, receipt=receipt)
        else:
            stranger = await _user(db, "requester", department_id=theirs.id)
            po = await _po(db, stranger.id, cost_center_id=their_cc.id, receipt=receipt)
        admin = await _user(db, admin_role, additional=admin_additional,
                            department_id=mine.id if admin_has_dept else None)
        await db.commit()
    return admin, po


# ── primary dept_admin: inside the department → allowed ─────────────────────────

async def test_primary_dept_admin_pays_own_department_po_and_can_open_it(test_engine):
    admin, po = await _setup(test_engine, po_in="own")
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
        assert r.status_code == 201, r.text
        r_get = await c.get(f"{PA_URL}/{r.json()['id']}")
    assert r_get.status_code == 200, r_get.text


async def test_primary_dept_admin_pays_pr_charged_to_own_department(test_engine):
    admin, po = await _setup(test_engine, po_in="own_cc")
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 201, r.text


# ── primary dept_admin: another department → 403 on every PO path ──────────────

async def test_primary_dept_admin_refused_on_other_department_po(test_engine):
    admin, po = await _setup(test_engine)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 403, r.text
    assert DEPT_REFUSAL in r.text


async def test_primary_dept_admin_refused_with_receipt_override(test_engine):
    admin, po = await _setup(test_engine, receipt=False)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(
            po.id, receipt_override=True, receipt_override_reason="no GR yet"))
    assert r.status_code == 403, r.text
    assert DEPT_REFUSAL in r.text


async def test_primary_dept_admin_refused_prepayment_on_other_department_po(test_engine):
    admin, po = await _setup(test_engine, receipt=False)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id, pa_type="prepayment",
                                               prepayment_pct="10"))
    assert r.status_code == 403, r.text
    assert DEPT_REFUSAL in r.text


async def test_primary_dept_admin_refused_settlement_on_other_department_po(test_engine):
    admin, po = await _setup(test_engine)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id, pa_type="settlement",
                                               prepayment_pa_id=str(uuid.uuid4())))
    assert r.status_code == 403, r.text
    assert DEPT_REFUSAL in r.text


async def test_primary_dept_admin_without_department_refused(test_engine):
    admin, po = await _setup(test_engine, admin_has_dept=False)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 403, r.text


async def test_primary_dept_admin_cannot_patch_other_department_po_onto_draft(test_engine):
    """§3.15.2 'The same check runs when the PO set is edited'."""
    async with _factory(test_engine)() as db:
        await _grant(db)
        mine, mine_cc = await _department(db, "DeptA")
        theirs, their_cc = await _department(db, "DeptB")
        v = await _vendor(db)
        colleague = await _user(db, "requester", department_id=mine.id)
        stranger = await _user(db, "requester", department_id=theirs.id)
        own_po = await _po(db, colleague.id, cost_center_id=mine_cc.id, vendor=v)
        other_po = await _po(db, stranger.id, cost_center_id=their_cc.id, vendor=v)
        admin = await _user(db, "dept_admin", department_id=mine.id)
        await db.commit()
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(own_po.id))
        assert r.status_code == 201, r.text
        r_patch = await c.patch(f"{PA_URL}/{r.json()['id']}",
                                json={"po_ids": [str(own_po.id), str(other_po.id)]})
    assert r_patch.status_code == 403, r_patch.text
    assert DEPT_REFUSAL in r_patch.text


async def test_primary_dept_admin_with_procurement_officer_keeps_any_po(test_engine):
    """The Procurement Officer exception is not narrowed for a dept_admin login."""
    admin, po = await _setup(test_engine, admin_additional="procurement_officer")
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 201, r.text


# ── unchanged: additional-role dept_admin and other primary roles ──────────────

async def test_additional_dept_admin_on_requester_unchanged(test_engine):
    admin, po = await _setup(test_engine, admin_role="requester", admin_additional="dept_admin")
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 403, r.text
    assert REQUESTER_REFUSAL in r.text


async def test_additional_dept_admin_on_requester_own_department_unchanged(test_engine):
    admin, po = await _setup(test_engine, admin_role="requester", admin_additional="dept_admin",
                             po_in="own")
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("role", ["procurement_officer", "finance_bp"])
async def test_other_primary_roles_unchanged(test_engine, role):
    admin, po = await _setup(test_engine, admin_role=role)
    async with _client(admin) as c:
        r = await c.post(PA_URL, json=_payload(po.id))
    assert r.status_code == 201, r.text
