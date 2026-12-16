"""ISS-0173 (Cassie, 07/12/2026, option C): a caller who is not AP — the
assignee of a match task or the invoice's own uploader — may match the invoice
only to their own POs and their department's POs. AP keeps every same-vendor PO.
"Department" = the PR is charged to one of the department's cost centers, or was
raised by one of its members (the definition is_pr_in_departments uses)."""
import uuid
from decimal import Decimal

import pytest

INV_URL = "/api/v1/invoices"


async def _client_for_user(user_id, role="requester"):
    from httpx import ASGITransport, AsyncClient
    from app.core.security import create_access_token
    from app.main import create_app
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {create_access_token(str(user_id), role)}"})


async def _world():
    """Two departments; Alice and Bob in D1, Carol in D2. Four issued POs of one
    vendor: Bob's PR (same department), Carol's PR charged to D1's cost center,
    Carol's PR charged to D2, and a PO with no PR that Carol created."""
    import app.db.session as session_module
    from app.models.cost_center import CostCenter
    from app.models.department import Department
    from app.models.po import PurchaseOrder
    from app.models.pr import PurchaseRequest
    from app.models.user import User
    from app.models.vendor import Vendor
    tag = uuid.uuid4().hex[:6].upper()
    async with session_module.AsyncSessionLocal() as db:
        d1 = Department(code=f"S1{tag}", name="Scope D1", is_active=True)
        d2 = Department(code=f"S2{tag}", name="Scope D2", is_active=True)
        db.add_all([d1, d2])
        await db.flush()
        cc1 = CostCenter(code=f"C1{tag}", name="CC1", is_active=True, department_id=d1.id)
        cc2 = CostCenter(code=f"C2{tag}", name="CC2", is_active=True, department_id=d2.id)
        db.add_all([cc1, cc2])
        users = {}
        for name, dept in (("alice", d1), ("bob", d1), ("carol", d2)):
            u = User(id=uuid.uuid4(), email=f"{name}-{tag.lower()}@scope.test", full_name=name,
                     role="requester", is_active=True, hashed_password="x", department_id=dept.id)
            db.add(u)
            users[name] = u.id
        vendor = Vendor(code=f"VSC{tag}", name="Scope Vendor", category="Parts",
                        contact_name="C", contact_email="c@scope.test")
        db.add(vendor)
        await db.flush()

        async def po(label, creator, cc=None, with_pr=True):
            pr_id = None
            if with_pr:
                pr = PurchaseRequest(number=f"PR-{label}{tag}", title=label, type=2, status="approved",
                                     amount=Decimal("100.00"), created_by=creator, cost_center_id=cc)
                db.add(pr)
                await db.flush()
                pr_id = pr.id
            p = PurchaseOrder(number=f"PO-{label}{tag}", title=label, type=2, vendor_id=vendor.id,
                              vendor_name=vendor.name, created_by=creator, pr_id=pr_id,
                              status="issued", total=Decimal("113.00"), approval_step_idx=2)
            db.add(p)
            await db.flush()
            return str(p.id)

        pos = {
            "bob": await po("B", users["bob"]),
            "carol_d1cc": await po("C1", users["carol"], cc1.id),
            "carol_d2": await po("C2", users["carol"], cc2.id),
        }
        admin_po_creator = users["carol"]
        pos["no_pr"] = await po("N", admin_po_creator, with_pr=False)
        await db.commit()
    return users, str(vendor.id), pos


async def _invoice(admin_client, vendor_id, number):
    r = await admin_client.post(INV_URL, json={
        "vendor_id": vendor_id, "vendor_invoice_number": number,
        "amount": "100.00", "tax_amount": "0.00", "currency": "CAD",
        "invoice_date": "2026-12-01", "due_date": "2026-12-31",
        "line_items": [{"description": "x", "quantity": "1", "unit_price": "100.00", "line_total": "100.00"}],
    })
    assert r.status_code == 201, r.text
    return r.json()


async def _set_uploader(invoice_id, user_id):
    import app.db.session as session_module
    from sqlalchemy import update
    from app.models.invoice import Invoice
    async with session_module.AsyncSessionLocal() as db:
        await db.execute(update(Invoice).where(Invoice.id == uuid.UUID(invoice_id)).values(uploaded_by=user_id))
        await db.commit()


@pytest.mark.asyncio
async def test_assignee_sees_only_own_and_department_pos(admin_client):
    users, vendor_id, pos = await _world()
    inv = await _invoice(admin_client, vendor_id, f"SCOPE-A-{uuid.uuid4().hex[:6]}")
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(users["alice"])})
    assert r.status_code == 200, r.text

    async with await _client_for_user(users["alice"]) as c:
        r = await c.get(f"{INV_URL}/{inv['id']}/match-candidates")
        assert r.status_code == 200, r.text
        ids = {p["id"] for p in r.json()["items"]}
        assert pos["bob"] in ids             # a department member's PR
        assert pos["carol_d1cc"] in ids      # charged to the department's cost center
        assert pos["carol_d2"] not in ids    # another department's
        assert pos["no_pr"] not in ids       # not theirs, no department

        # the server refuses what the list does not offer
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"po_id": pos["carol_d2"]})
        assert r.status_code == 403, r.text
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [{
            "invoice_line_id": inv["line_items"][0]["id"], "po_id": pos["carol_d2"],
            "allocated_amount": "100.00"}]})
        assert r.status_code == 403, r.text
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"po_id": pos["bob"]})
        assert r.status_code != 403, r.text


@pytest.mark.asyncio
async def test_uploader_follows_the_same_rule(admin_client):
    users, vendor_id, pos = await _world()
    inv = await _invoice(admin_client, vendor_id, f"SCOPE-U-{uuid.uuid4().hex[:6]}")
    await _set_uploader(inv["id"], users["carol"])

    async with await _client_for_user(users["carol"]) as c:
        r = await c.get(f"{INV_URL}/{inv['id']}/match-candidates")
        assert r.status_code == 200, r.text
        ids = {p["id"] for p in r.json()["items"]}
        # Carol's own PRs (whatever they are charged to) and her own PO; not D1's Bob
        assert {pos["carol_d1cc"], pos["carol_d2"], pos["no_pr"]} <= ids
        assert pos["bob"] not in ids
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"po_id": pos["bob"]})
        assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_ap_still_sees_every_same_vendor_po(admin_client):
    users, vendor_id, pos = await _world()
    inv = await _invoice(admin_client, vendor_id, f"SCOPE-P-{uuid.uuid4().hex[:6]}")
    r = await admin_client.get(f"{INV_URL}/{inv['id']}/match-candidates")
    assert r.status_code == 200, r.text
    assert set(pos.values()) <= {p["id"] for p in r.json()["items"]}
