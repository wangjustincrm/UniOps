"""ISS-0295: a PA write applies the same row scope as GET /pa/{id}.

EPMS.md v2.62 §1.3 (line 214): detail endpoints return 404 for any document
outside the caller's scope (never 403). Before the fix, PATCH /pa/{id} checked
only the Create/Edit PAs key and the status, so a holder of the key could edit
a draft / returned PA that GET answered 404 for.

The matrix below pins both halves:
  * everyone who can open the PA today (GET 200) still edits it exactly as
    before — creator, department manager / department admin of the creator's
    department, unrestricted roles (Procurement Officer, Finance BP), an
    additional unrestricted role on a requester, a holder of an open task on
    the PA, System Admin — in draft and in returned;
  * only a caller outside the scope (GET 404) now gets 404 on the write too,
    and the PA is left unchanged.
Who INSIDE the scope may edit someone else's draft is not decided here (it is
waiting for the administrator), so no creator-only rule is asserted.

A Freight PA's PATCH is NOT changed: a freight manager may edit its title with
epms.freight.manage alone, possibly without View PAs (test_freight.py::
test_freight_manager_without_pa_write_can_edit_title).
pa_action, confirm-settlement and the deposit-refund endpoints are NOT changed
(approval tasks, Finance and payment execution); the action check below only
pins that their answer is unchanged.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.department import Department
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

PA_URL = "/api/v1/pa"
_WRITERS = ("requester", "dept_manager", "dept_admin", "procurement_officer", "finance_bp")


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def pa_write_key(test_engine):
    """Production grants Create/Edit PAs (epms.pa.write) per the Access Control
    matrix; the test seed has phase-1 keys only. Grant it to the roles used
    here and remove afterwards only the rows this fixture added."""
    added_def = False
    added: list[str] = []
    async with _factory(test_engine)() as db:
        added_def = (await db.execute(text(
            "INSERT INTO permission_defs(key,module,label,sort) "
            "VALUES ('epms.pa.write','epms','Create / Edit PAs',102) "
            "ON CONFLICT (key) DO NOTHING RETURNING key"))).scalar_one_or_none() is not None
        for role in _WRITERS:
            if (await db.execute(text(
                    "INSERT INTO role_permissions(role_code,permission_key) "
                    "VALUES (:r,'epms.pa.write') ON CONFLICT DO NOTHING RETURNING role_code"),
                    {"r": role})).scalar_one_or_none() is not None:
                added.append(role)
        await db.commit()
    yield
    async with _factory(test_engine)() as db:
        for role in added:
            await db.execute(text(
                "DELETE FROM role_permissions WHERE role_code = :r AND permission_key = 'epms.pa.write'"),
                {"r": role})
        if added_def:
            await db.execute(text("DELETE FROM permission_defs WHERE key = 'epms.pa.write'"))
        await db.commit()


async def _user(db, role: str, dept_id=None):
    u = await user_crud.create(db, RegisterRequest(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name=f"Scope {role}", role=role))
    if dept_id is not None:
        u.department_id = dept_id
    await db.flush()
    return u


def _client(user_id, role: str) -> AsyncClient:
    token = create_access_token(str(user_id), role)
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _world(test_engine, status: str) -> dict:
    """Requester A (department D) raised a PR → PO → PA in `status`. Other
    users are created around it; returns {name: (user_id, jwt_role)} plus ids."""
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        d = Department(code=f"D{tag}", name=f"Dept D {tag}")
        e = Department(code=f"E{tag}", name=f"Dept E {tag}")
        db.add_all([d, e])
        await db.flush()
        people = {}
        creator = await _user(db, "requester", d.id)
        people["creator"] = (creator.id, "requester")
        people["dept_manager_same_dept"] = ((await _user(db, "dept_manager", d.id)).id, "dept_manager")
        people["dept_admin_same_dept"] = ((await _user(db, "dept_admin", d.id)).id, "dept_admin")
        people["procurement_officer"] = ((await _user(db, "procurement_officer", e.id)).id,
                                         "procurement_officer")
        people["finance_bp"] = ((await _user(db, "finance_bp")).id, "finance_bp")
        people["system_admin"] = ((await _user(db, "system_admin")).id, "system_admin")
        extra = await _user(db, "requester", e.id)
        await db.execute(text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'procurement_officer')"),
                         {"u": str(extra.id)})
        people["requester_plus_additional_procurement_officer"] = (extra.id, "requester")
        task_holder = await _user(db, "dept_manager", e.id)
        people["task_holder_other_dept"] = (task_holder.id, "dept_manager")
        people["stranger_requester"] = ((await _user(db, "requester", e.id)).id, "requester")
        people["stranger_dept_manager"] = ((await _user(db, "dept_manager", e.id)).id, "dept_manager")
        # Delegate of D's department manager: delegation covers approval tasks
        # only, so it does not open a draft (GET 404 today).
        delegate = await _user(db, "requester", e.id)
        people["delegate_of_same_dept_manager"] = (delegate.id, "requester")
        await db.execute(text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date, "
            "end_date, created_by) VALUES (:i, :a, :b, :s, :t, :a)"),
            {"i": str(uuid.uuid4()), "a": str(people["dept_manager_same_dept"][0]),
             "b": str(delegate.id), "s": date(2020, 1, 1), "t": date(2099, 12, 31)})

        v = Vendor(code=f"V-{tag}", name="Scope Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        pr = PurchaseRequest(number=f"PR-S{tag}", title="t", type=2, status="approved",
                             currency="CAD", amount=Decimal("100"), created_by=creator.id)
        db.add(pr)
        await db.flush()
        po = PurchaseOrder(number=f"PO-S{tag}", title="T", type=2, vendor_id=v.id,
                           vendor_name="Scope Vendor", status="fully_received", pr_id=pr.id,
                           created_by=people["procurement_officer"][0],
                           subtotal=Decimal("100"), total=Decimal("100"))
        db.add(po)
        await db.flush()
        pa = PaymentApplication(
            pa_number=f"PA-S{tag}", title="Original title", status=status,
            pa_type="regular", subtotal=Decimal("100"), payment_amount=Decimal("100"),
            vendor_id=v.id, vendor_name="Scope Vendor", created_by=creator.id,
            po_id=po.id, po_number=po.number, invoice_ids=[],
        )
        db.add(pa)
        await db.flush()
        db.add(PaPoLink(pa_id=pa.id, po_id=po.id, po_number=po.number))
        # An open task on the PA personally assigned to a user outside the
        # department scope (is_pa_visible's open-task rule): the approval
        # task once it is submitted, a revision task otherwise.
        awaiting = status in ("submitted", "in_review")
        db.add(Task(type="approve_pa" if awaiting else "revise_pa", priority="normal",
                    document_type="pa", document_id=pa.id, document_number=pa.pa_number,
                    assigned_role="dept_manager", assigned_user_id=task_holder.id,
                    title=f"{'Approve' if awaiting else 'Revise'} {pa.pa_number}",
                    is_completed=False))
        await db.commit()
        return {"people": people, "pa_id": pa.id}


async def _pa_row(test_engine, pa_id):
    async with _factory(test_engine)() as db:
        return (await db.execute(select(PaymentApplication).where(
            PaymentApplication.id == pa_id))).scalar_one()


# Who can open the PA today and must keep editing it exactly as before.
_IN_SCOPE = [
    "creator", "dept_manager_same_dept", "dept_admin_same_dept", "procurement_officer",
    "finance_bp", "requester_plus_additional_procurement_officer", "task_holder_other_dept",
    "system_admin",
]
# Who cannot open it today (GET 404): the only callers whose edit answer changes.
_OUT_OF_SCOPE = ["stranger_requester", "stranger_dept_manager", "delegate_of_same_dept_manager"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", _IN_SCOPE)
async def test_whoever_can_open_the_pa_still_edits_it(test_engine, pa_write_key, who, status):
    w = await _world(test_engine, status)
    uid, role = w["people"][who]
    async with _client(uid, role) as c:
        assert (await c.get(f"{PA_URL}/{w['pa_id']}")).status_code == 200
        r = await c.patch(f"{PA_URL}/{w['pa_id']}", json={"title": f"Edited by {who}"})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == f"Edited by {who}"
    assert (await _pa_row(test_engine, w["pa_id"])).title == f"Edited by {who}"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", _OUT_OF_SCOPE)
async def test_a_pa_the_caller_cannot_open_cannot_be_edited(test_engine, pa_write_key, who, status):
    w = await _world(test_engine, status)
    uid, role = w["people"][who]
    async with _client(uid, role) as c:
        got = await c.get(f"{PA_URL}/{w['pa_id']}")
        r = await c.patch(f"{PA_URL}/{w['pa_id']}",
                          json={"title": "changed by a stranger", "subtotal": "1.00"})
    assert got.status_code == 404
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "PA not found"
    row = await _pa_row(test_engine, w["pa_id"])
    assert (row.title, row.subtotal) == ("Original title", Decimal("100.00"))


@pytest.mark.asyncio
async def test_out_of_scope_without_the_write_key_is_404_not_403(test_engine):
    """No key and no scope: 404 like GET, so existence cannot be inferred
    (§1.3 'never 403'). In scope but no key stays 403."""
    w = await _world(test_engine, "draft")
    async with _client(*w["people"]["stranger_requester"]) as c:
        assert (await c.patch(f"{PA_URL}/{w['pa_id']}", json={"title": "x"})).status_code == 404
    async with _client(*w["people"]["dept_manager_same_dept"]) as c:
        assert (await c.patch(f"{PA_URL}/{w['pa_id']}", json={"title": "x"})).status_code == 403


# ── Attachments of the PA ─────────────────────────────────────────────────────

@pytest.fixture
def offline_files(monkeypatch):
    import app.api.v1.pa_attachments as att_api

    async def _up(*a, **k):
        return str(uuid.uuid4())  # pa_attachments.storage_key is a uuid column

    async def _del(*a, **k):
        return None

    async def _sign(*a, **k):
        return ("Requester", [])

    monkeypatch.setattr(att_api, "upload_to_file_server", _up)
    monkeypatch.setattr(att_api, "delete_from_file_server", _del)
    monkeypatch.setattr(att_api, "approval_signatories", _sign)
    monkeypatch.setattr(att_api, "generate_pa_pdf", lambda *a, **k: b"%PDF-1.4 test")


async def _attach(c, pa_id):
    return await c.post(f"{PA_URL}/{pa_id}/attachments",
                        files={"file": ("quote.pdf", b"%PDF-1.4 q", "application/pdf")})


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["creator", "dept_admin_same_dept", "task_holder_other_dept", "system_admin"])
async def test_attachments_unchanged_for_whoever_can_open_the_pa(test_engine, offline_files, who):
    w = await _world(test_engine, "draft")
    async with _client(*w["people"][who]) as c:
        up = await _attach(c, w["pa_id"])
        assert up.status_code == 201, up.text
        gone = await c.delete(f"{PA_URL}/{w['pa_id']}/attachments/{up.json()['id']}")
        assert gone.status_code == 204, gone.text


@pytest.mark.asyncio
@pytest.mark.parametrize("who", _OUT_OF_SCOPE)
async def test_attachments_of_a_pa_the_caller_cannot_open(test_engine, offline_files, who):
    w = await _world(test_engine, "draft")
    async with _client(*w["people"]["creator"]) as owner:
        kept = (await _attach(owner, w["pa_id"])).json()["id"]
    async with _client(*w["people"][who]) as c:
        assert (await _attach(c, w["pa_id"])).status_code == 404
        assert (await c.delete(f"{PA_URL}/{w['pa_id']}/attachments/{kept}")).status_code == 404
    async with _client(*w["people"]["creator"]) as owner:
        names = [a["id"] for a in (await owner.get(f"{PA_URL}/{w['pa_id']}/attachments")).json()]
    assert names == [kept]


@pytest.mark.asyncio
async def test_regenerate_pdf_only_inside_the_scope(test_engine, offline_files):
    w = await _world(test_engine, "approved")
    async with _client(*w["people"]["dept_manager_same_dept"]) as c:
        assert (await c.post(f"{PA_URL}/{w['pa_id']}/attachments/regenerate-pdf")).status_code == 200
    async with _client(*w["people"]["stranger_requester"]) as c:
        assert (await c.post(f"{PA_URL}/{w['pa_id']}/attachments/regenerate-pdf")).status_code == 404


# ── Actions are not changed (approval tasks, Finance, payment) ────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["task_holder_other_dept", "stranger_requester", "finance_bp"])
async def test_action_endpoint_answer_is_unchanged(test_engine, monkeypatch, who):
    """POST /pa/{id}/action is left as it was: it still hands every caller to
    the approval engine, which decides (current step's approver, delegate,
    System Admin — §3.3.3). Pinned so this batch provably did not move it."""
    import app.api.v1.pa as pa_api
    calls = []

    async def _engine(doc_type, doc_id, action, comment, token, **kw):
        calls.append((doc_type, action))
        return {"new_status": "in_review"}

    monkeypatch.setattr(pa_api, "delegate_action", _engine)
    w = await _world(test_engine, "submitted")
    async with _client(*w["people"][who]) as c:
        r = await c.post(f"{PA_URL}/{w['pa_id']}/action", json={"action": "approve"})
    assert r.status_code == 200, r.text
    assert calls == [("pa", "approve")]
