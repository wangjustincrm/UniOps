"""ISS-0309: the attachments of a PR, PO, GR or PA, and a PA's approval
history / workflow steps, follow the same row scope as the document's own
detail endpoint.

EPMS.md v2.62 §1.3 (line 214): "Detail endpoints return HTTP 404 for any
document outside the caller's scope (never 403, so existence cannot be
inferred)". Before the fix the PR / PO / GR attachment endpoints (list,
download, upload, delete, regenerate-pdf), the PA attachment read endpoints
(list, download) and GET /pa/{id}/events and /workflow-steps checked only that
the caller was signed in.

The matrix pins both halves, document by document:
  * everyone who can open the document today (GET detail 200) gets the same
    answers as before on every attachment endpoint - these cases pass on the
    unchanged code too;
  * only a caller the detail endpoint answers 404 now gets 404 "<Doc> not
    found" here, and nothing is added or deleted.
Every case first asserts the detail endpoint's own answer, so the table below
cannot drift from GET /{doc}/{id}.

Kept as it was on purpose: the creator of a PR / PO may still upload to it
(New PR / New PO save the document, then upload the files picked on the form,
then submit) even when their roles do not show them their own document.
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
from app.models.gr import GoodsReceipt
from app.models.gr_attachment import GrAttachment
from app.models.pa import PaymentApplication
from app.models.pa_attachment import PaAttachment
from app.models.pa_po_link import PaPoLink
from app.models.po import PurchaseOrder
from app.models.po_attachment import PoAttachment
from app.models.pr import PurchaseRequest
from app.models.pr_attachment import PrAttachment
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

API = "/api/v1"
_ATT = {"pr": (PrAttachment, "pr_id"), "po": (PoAttachment, "po_id"),
        "gr": (GrAttachment, "gr_id"), "pa": (PaAttachment, "pa_id")}
_NOT_FOUND = {"pr": "PR not found", "po": "PO not found", "gr": "GR not found", "pa": "PA not found"}
_STEPS = [{"id": "dept_manager", "role": "dept_manager", "label": "Department Manager"}]
_ALL = {"pr", "po", "gr", "pa"}

# Who can open which document in _world (the test seed's default matrix).
_OPENS = {
    "creator": _ALL,
    "dept_manager_same_dept": _ALL,
    "dept_admin_same_dept": _ALL,
    "procurement_officer": _ALL,
    "finance_bp": _ALL,
    "ap_clerk": _ALL,
    "requester_plus_additional_procurement_officer": _ALL,
    "pa_task_holder_other_dept": _ALL,      # open approve_pa task on the PA
    "pr_task_holder_other_dept": _ALL,      # open approve_pr task on the PR
    "pr_service_owner_other_dept": _ALL,    # named owner of the PR
    "po_signoff_submitter_other_dept": {"po"},  # raised the PO's sign-off only
    "warehouse_staff": {"gr"},              # seed: View GR only
    "system_admin": _ALL,
    "stranger_requester": set(),
    "stranger_dept_manager": set(),
    "delegate_of_same_dept_manager": set(),
}
_IN_SCOPE = [(d, w) for w, docs in _OPENS.items() for d in sorted(docs)]
_OUT_OF_SCOPE = [(d, w) for w, docs in _OPENS.items() for d in sorted(_ALL - docs)]


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _user(db, role: str, dept_id=None):
    u = await user_crud.create(db, RegisterRequest(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name=f"Att {role}", role=role))
    if dept_id is not None:
        u.department_id = dept_id
    await db.flush()
    return u


def _client(user_id, role: str) -> AsyncClient:
    token = create_access_token(str(user_id), role)
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _world(test_engine) -> dict:
    """Requester A (department D) raised PR -> PO -> GR -> PA; each document
    carries one file. Everyone else is created around it."""
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        d = Department(code=f"D{tag}", name=f"Dept D {tag}")
        e = Department(code=f"E{tag}", name=f"Dept E {tag}")
        db.add_all([d, e])
        await db.flush()
        people = {}

        async def add(name, role, dept=None):
            u = await _user(db, role, dept)
            people[name] = (u.id, role)
            return u

        creator = await add("creator", "requester", d.id)
        manager = await add("dept_manager_same_dept", "dept_manager", d.id)
        await add("dept_admin_same_dept", "dept_admin", d.id)
        officer = await add("procurement_officer", "procurement_officer", e.id)
        await add("finance_bp", "finance_bp")
        await add("ap_clerk", "ap_clerk")
        extra = await add("requester_plus_additional_procurement_officer", "requester", e.id)
        await db.execute(text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'procurement_officer')"),
                         {"u": str(extra.id)})
        pa_task = await add("pa_task_holder_other_dept", "dept_manager", e.id)
        pr_task = await add("pr_task_holder_other_dept", "dept_manager", e.id)
        owner = await add("pr_service_owner_other_dept", "requester", e.id)
        signer = await add("po_signoff_submitter_other_dept", "requester", e.id)
        await add("warehouse_staff", "warehouse_staff")
        await add("system_admin", "system_admin")
        await add("stranger_requester", "requester", e.id)
        await add("stranger_dept_manager", "dept_manager", e.id)
        delegate = await add("delegate_of_same_dept_manager", "requester", e.id)
        # Delegation covers approval tasks only; D's manager has none open, so
        # the delegate opens nothing (GET 404 today).
        await db.execute(text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date, "
            "end_date, created_by) VALUES (:i, :a, :b, :s, :t, :a)"),
            {"i": str(uuid.uuid4()), "a": str(manager.id), "b": str(delegate.id),
             "s": date(2020, 1, 1), "t": date(2099, 12, 31)})

        v = Vendor(code=f"V-A{tag}", name="Att Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        pr = PurchaseRequest(number=f"PR-A{tag}", title="t", type=2, status="approved",
                             currency="CAD", amount=Decimal("100"), created_by=creator.id,
                             owner_id=owner.id)
        db.add(pr)
        await db.flush()
        po = PurchaseOrder(number=f"PO-A{tag}", title="T", type=2, vendor_id=v.id,
                           vendor_name=v.name, status="fully_received", pr_id=pr.id,
                           created_by=officer.id, signoff_submitted_by=signer.id,
                           subtotal=Decimal("100"), total=Decimal("100"))
        db.add(po)
        await db.flush()
        gr = GoodsReceipt(number=f"GR-A{tag}", title="GR", po_id=po.id, po_number=po.number,
                          pr_id=pr.id, pr_number=pr.number, vendor_id=v.id, vendor_name=v.name,
                          gr_type="physical", procurement_type=2, currency="CAD",
                          status="confirmed", created_by=creator.id, line_items=[])
        db.add(gr)
        await db.flush()
        pa = PaymentApplication(
            pa_number=f"PA-A{tag}", title="Att PA", status="approved",
            pa_type="regular", subtotal=Decimal("100"), payment_amount=Decimal("100"),
            vendor_id=v.id, vendor_name=v.name, created_by=creator.id,
            po_id=po.id, po_number=po.number, invoice_ids=[],
        )
        db.add(pa)
        await db.flush()
        db.add(PaPoLink(pa_id=pa.id, po_id=po.id, po_number=po.number))
        db.add(Task(type="approve_pa", priority="normal", document_type="pa", document_id=pa.id,
                    document_number=pa.pa_number, assigned_role="dept_manager",
                    assigned_user_id=pa_task.id, title=f"Approve {pa.pa_number}", is_completed=False))
        db.add(Task(type="approve_pr", priority="normal", document_type="pr", document_id=pr.id,
                    document_number=pr.number, assigned_role="dept_manager",
                    assigned_user_id=pr_task.id, title=f"Approve {pr.number}", is_completed=False))
        ids = {"pr": pr.id, "po": po.id, "gr": gr.id, "pa": pa.id}
        att = {}
        for doc, doc_id in ids.items():
            model, fk = _ATT[doc]
            row = model(**{fk: doc_id}, filename=f"seeded-{doc}.pdf", content_type="application/pdf",
                        file_size=len(f"seeded {doc}"), file_data=f"seeded {doc}".encode())
            db.add(row)
            await db.flush()
            att[doc] = str(row.id)
        await db.commit()
        return {"people": people, "ids": ids, "att": att, "vendor_id": v.id, "dept_e": e.id}


async def _att_ids(test_engine, doc: str, doc_id) -> list[str]:
    model, fk = _ATT[doc]
    async with _factory(test_engine)() as db:
        rows = (await db.execute(select(model.id).where(getattr(model, fk) == doc_id))).scalars().all()
    return sorted(str(r) for r in rows)


@pytest.fixture
def offline_files(monkeypatch):
    """No file server / approval engine in the test stack."""
    import app.api.v1.gr_attachments as gr_att
    import app.api.v1.pa as pa_api
    import app.api.v1.pa_attachments as pa_att
    import app.api.v1.po_attachments as po_att
    import app.api.v1.pr_attachments as pr_att

    async def _up(*a, **k):
        return str(uuid.uuid4())  # storage_key is a uuid column

    async def _del(*a, **k):
        return None

    async def _steps(doc_type, doc_id, token):
        return _STEPS

    for mod in (pr_att, po_att, gr_att, pa_att):
        monkeypatch.setattr(mod, "upload_to_file_server", _up)
        monkeypatch.setattr(mod, "delete_from_file_server", _del)
    monkeypatch.setattr(pa_api.approval_client, "get_workflow_steps", _steps)


def _upload(c, url):
    return c.post(f"{url}/attachments", files={"file": ("mine.pdf", b"%PDF-1.4 m", "application/pdf")})


# ── Who can open the document: every answer as before ─────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("doc,who", _IN_SCOPE)
async def test_whoever_can_open_the_document_keeps_its_attachments(test_engine, offline_files, doc, who):
    w = await _world(test_engine)
    doc_id, kept = w["ids"][doc], w["att"][doc]
    url = f"{API}/{doc}/{doc_id}"
    async with _client(*w["people"][who]) as c:
        assert (await c.get(url)).status_code == 200  # the detail opens for them
        listed = await c.get(f"{url}/attachments")
        assert listed.status_code == 200, listed.text
        assert kept in [a["id"] for a in listed.json()]
        dl = await c.get(f"{url}/attachments/{kept}/download")
        assert dl.status_code == 200, dl.text
        assert dl.content == f"seeded {doc}".encode()
        up = await _upload(c, url)
        assert up.status_code == 201, up.text
        gone = await c.delete(f"{url}/attachments/{up.json()['id']}")
        assert gone.status_code == 204, gone.text
        if doc == "pa":
            ev = await c.get(f"{url}/events")
            assert ev.status_code == 200, ev.text
            ws = await c.get(f"{url}/workflow-steps")
            assert ws.status_code == 200, ws.text
            assert ws.json() == _STEPS
    assert await _att_ids(test_engine, doc, doc_id) == [kept]


# ── Who cannot open it: 404 like the detail, nothing changed ─────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("doc,who", _OUT_OF_SCOPE)
async def test_a_document_the_caller_cannot_open_hides_its_attachments(test_engine, offline_files, doc, who):
    w = await _world(test_engine)
    doc_id, kept = w["ids"][doc], w["att"][doc]
    url = f"{API}/{doc}/{doc_id}"
    async with _client(*w["people"][who]) as c:
        assert (await c.get(url)).status_code == 404  # the detail is hidden from them
        answers = {
            "list": await c.get(f"{url}/attachments"),
            "download": await c.get(f"{url}/attachments/{kept}/download"),
            "upload": await _upload(c, url),
            "delete": await c.delete(f"{url}/attachments/{kept}"),
        }
        if doc == "pa":
            answers["events"] = await c.get(f"{url}/events")
            answers["workflow-steps"] = await c.get(f"{url}/workflow-steps")
    wrong = {k: (r.status_code, r.text[:80]) for k, r in answers.items()
             if r.status_code != 404 or r.json().get("detail") != _NOT_FOUND[doc]}
    assert wrong == {}
    assert await _att_ids(test_engine, doc, doc_id) == [kept]


@pytest.mark.asyncio
@pytest.mark.parametrize("doc", sorted(_ALL))
async def test_a_document_that_does_not_exist_answers_like_one_outside_the_scope(
        test_engine, offline_files, doc):
    """Same 404 and text as an existing document outside the scope, so the
    answer cannot tell the two apart (§1.3)."""
    w = await _world(test_engine)
    missing = uuid.uuid4()
    async with _client(*w["people"]["creator"]) as c:
        r = await c.get(f"{API}/{doc}/{missing}/attachments")
    assert (r.status_code, r.json().get("detail")) == (404, _NOT_FOUND[doc])


# ── New PR / New PO: the creator's upload is left as it was ──────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("doc", ["pr", "po"])
async def test_the_creator_still_uploads_to_a_new_document_they_cannot_open(test_engine, offline_files, doc):
    """New PR / New PO save the document, then upload the files picked on the
    form, then submit. A GM whose mapped departments cover nothing cannot open
    a PR / PO they raised, but the files are saved as before."""
    w = await _world(test_engine)
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        gm = await _user(db, "gm", w["dept_e"])
        if doc == "pr":
            row = PurchaseRequest(number=f"PR-G{tag}", title="t", type=2, status="draft",
                                  currency="CAD", amount=Decimal("10"), created_by=gm.id)
        else:
            row = PurchaseOrder(number=f"PO-G{tag}", title="T", type=2, vendor_id=w["vendor_id"],
                                vendor_name="Att Vendor", status="draft", created_by=gm.id,
                                subtotal=Decimal("10"), total=Decimal("10"))
        db.add(row)
        await db.commit()
        doc_id, gm_id = row.id, gm.id
    url = f"{API}/{doc}/{doc_id}"
    async with _client(gm_id, "gm") as c:
        assert (await c.get(url)).status_code == 404
        up = await _upload(c, url)
    assert up.status_code == 201, up.text
    assert await _att_ids(test_engine, doc, doc_id) == [up.json()["id"]]


# ── Regenerate PDF ───────────────────────────────────────────────────────────

@pytest.fixture
def offline_pdfs(monkeypatch, offline_files):
    import app.api.v1.gr_attachments as gr_att
    import app.api.v1.po_attachments as po_att
    import app.api.v1.pr_attachments as pr_att

    async def _sign(*a, **k):
        return ("Requester", [])

    async def _account(*a, **k):
        return None

    async def _owner(*a, **k):
        return None

    async def _gr_pdf(db, gr, company_name, token=None, cfg=None):
        db.add(GrAttachment(gr_id=gr.id, filename=f"{gr.number}.pdf", content_type="application/pdf",
                            file_size=4, file_data=b"%PDF"))

    monkeypatch.setattr(pr_att, "approval_signatories", _sign)
    monkeypatch.setattr(pr_att.budget_client, "get_account_name", _account)
    monkeypatch.setattr("app.api.v1.pr._owner_display_name", _owner)
    monkeypatch.setattr(pr_att, "generate_pr_pdf", lambda *a, **k: b"%PDF-1.4 pr")
    monkeypatch.setattr(po_att, "generate_po_pdf", lambda *a, **k: b"%PDF-1.4 po")
    monkeypatch.setattr(gr_att, "_attach_gr_pdf", _gr_pdf)


@pytest.mark.asyncio
@pytest.mark.parametrize("doc", ["pr", "po", "gr"])
@pytest.mark.parametrize("who", ["creator", "system_admin", "warehouse_staff", "stranger_requester"])
async def test_regenerate_pdf_follows_the_detail(test_engine, offline_pdfs, doc, who):
    w = await _world(test_engine)
    url = f"{API}/{doc}/{w['ids'][doc]}"
    opens = doc in _OPENS[who]
    async with _client(*w["people"][who]) as c:
        assert (await c.get(url)).status_code == (200 if opens else 404)
        r = await c.post(f"{url}/attachments/regenerate-pdf")
    if opens:
        assert r.status_code == 200, r.text
    else:
        assert (r.status_code, r.json().get("detail")) == (404, _NOT_FOUND[doc])
        assert await _att_ids(test_engine, doc, w["ids"][doc]) == [w["att"][doc]]


# ── Freight PA: reached only through GET /pa/{id}, same rule ─────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("who,opens", [("creator", True), ("opm_freight_chain", True),
                                       ("system_admin", True), ("stranger_requester", False)])
async def test_freight_pa_files_and_history_follow_the_detail(test_engine, offline_files, who, opens):
    """A Freight PA has no PO; is_pa_visible admits its creator and the
    Freight PA chain roles (sees_all_freight_pas). The Freight page never
    reads PA files, so nothing there depends on the old answer."""
    w = await _world(test_engine)
    tag = uuid.uuid4().hex[:6].upper()
    async with _factory(test_engine)() as db:
        opm = await _user(db, "opm", w["dept_e"])
        pa = PaymentApplication(
            pa_number=f"PA-F{tag}", title="Freight", status="approved", source="freight",
            pa_type="regular", subtotal=Decimal("50"), payment_amount=Decimal("50"),
            vendor_id=w["vendor_id"], vendor_name="Att Vendor",
            created_by=w["people"]["creator"][0], invoice_ids=[],
        )
        db.add(pa)
        await db.flush()
        att = PaAttachment(pa_id=pa.id, filename="carrier.pdf", content_type="application/pdf",
                           file_size=7, file_data=b"carrier")
        db.add(att)
        await db.commit()
        pa_id, att_id = pa.id, str(att.id)
    people = dict(w["people"], opm_freight_chain=(opm.id, "opm"))
    url = f"{API}/pa/{pa_id}"
    async with _client(*people[who]) as c:
        detail = await c.get(url)
        answers = [await c.get(f"{url}/attachments"),
                   await c.get(f"{url}/attachments/{att_id}/download"),
                   await c.get(f"{url}/events"),
                   await c.get(f"{url}/workflow-steps")]
    assert detail.status_code == (200 if opens else 404)
    assert [r.status_code for r in answers] == ([200] * 4 if opens else [404] * 4)
