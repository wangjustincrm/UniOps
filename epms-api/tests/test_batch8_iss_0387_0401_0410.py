"""ISS-0387 / 0400 / 0401 / 0410 server points: requester filter, empty price,
budget export, invoice search and variance, PO offered for a PA, Direct PA
dates, the file server's reason, and who may resolve an exception."""
import csv
import io
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.cost_center import CostCenter
from app.models.department import Department
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.pa import PaymentApplication
from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

API = "/api/v1"


def _sf(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _client(user):
    return AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test",
        headers={"Authorization": f"Bearer {create_access_token(str(user.id), user.role)}"})


async def _user(db, role, dept=None, name=None):
    return await user_crud.create(db, RegisterRequest(
        email=f"b8-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
        full_name=name or f"B8 {role}", role=role, department_id=dept.id if dept else None))


async def _vendor(db):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:8]}", name="B8 Vendor", category="Parts",
               contact_name="C", contact_email="c@x.com")
    db.add(v)
    await db.flush()
    return v


async def _po(db, vendor, by, **kw):
    po = PurchaseOrder(number=f"PO-{uuid.uuid4().hex[:8]}", title="T", type=2, vendor_id=vendor.id,
                       vendor_name=vendor.name, status="issued", created_by=by.id,
                       subtotal=Decimal("100"), total=Decimal("100"), **kw)
    db.add(po)
    await db.flush()
    return po


async def _invoice(db, vendor, by, po=None, amount="40", status="matched", **kw):
    inv = Invoice(internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number=f"X-{uuid.uuid4().hex[:8]}",
                  vendor_id=vendor.id, vendor_name=vendor.name, amount=Decimal(amount),
                  tax_amount=Decimal("0"), total_amount=Decimal(amount), currency="CAD",
                  invoice_date=date(2026, 12, 10), due_date=date(2026, 12, 31), status=status,
                  line_items=[], po_id=po.id if po else None, po_number=po.number if po else None,
                  uploaded_by=by.id, **kw)
    db.add(inv)
    await db.flush()
    return inv


def _alloc(inv, po, amount, line=None):
    return InvoicePoAllocation(invoice_id=inv.id, invoice_line_id=uuid.uuid4(), po_id=po.id,
                               po_line_id=line.id if line else None,
                               allocated_amount=Decimal(amount), allocated_tax=Decimal("0"),
                               allocated_total=Decimal(amount))


# ── ISS-0387 point 5: the Requester filter ───────────────────────────────────

async def test_requester_filter_lists_whoever_raised_a_visible_pr(test_engine):
    t = uuid.uuid4().hex[:6]
    async with _sf(test_engine)() as db:
        d, e = Department(code=f"D{t}", name=f"D {t}"), Department(code=f"E{t}", name=f"E {t}")
        db.add_all([d, e])
        await db.flush()
        cc_d = CostCenter(code=f"CD{t}", name="D", department_id=d.id)
        cc_e = CostCenter(code=f"CE{t}", name="E", department_id=e.id)
        db.add_all([cc_d, cc_e])
        await db.flush()
        mgr = await _user(db, "dept_manager", d, f"Manager {t}")
        # a requester role is not needed to raise a PR, nor is the department
        buyer = await _user(db, "procurement_officer", None, f"Buyer {t}")
        req_e = await _user(db, "requester", e, f"Requester E {t}")
        wh = await _user(db, "system_admin", None, f"Admin {t}")
        nobody = await _user(db, "warehouse_staff", None, f"Warehouse {t}")
        for by, cc, dept in ((buyer, cc_d, d), (mgr, cc_d, d), (req_e, cc_e, e)):
            db.add(PurchaseRequest(number=f"PR-{uuid.uuid4().hex[:8]}", title="t", type=2,
                                   status="approved", cost_center_id=cc.id, department_id=dept.id,
                                   created_by=by.id))
        await db.commit()
    async with _client(mgr) as c:
        r = await c.get(f"{API}/pr/requesters")
        assert r.status_code == 200, r.text
        assert [x["full_name"] for x in r.json()] == [f"Buyer {t}", f"Manager {t}"]
        listed = (await c.get(f"{API}/pr", params={"page_size": 200})).json()["items"]
        assert {p["created_by"] for p in listed} == {x["id"] for x in r.json()}
    async with _client(wh) as c:
        names = {x["full_name"] for x in (await c.get(f"{API}/pr/requesters")).json()}
        assert {f"Buyer {t}", f"Manager {t}", f"Requester E {t}"} <= names
    async with _client(nobody) as c:        # no view_pr
        assert (await c.get(f"{API}/pr/requesters")).json() == []


# ── ISS-0387 point 1: an empty price is refused, 0 and negative are not ───────

@pytest.mark.parametrize("price,ok", [(None, False), ("", False), ("missing", False),
                                      ("0", True), ("-5.00", True)])
async def test_line_price(admin_client, price, ok):
    line = {"description": "Pump", "qty": "1", "unit": "EA", "unit_price": price}
    if price == "missing":
        del line["unit_price"]
    other = {"description": "Frame", "qty": "1", "unit": "EA", "unit_price": "50.00"}
    r = await admin_client.post(f"{API}/pr", json={"title": "t", "type": 2, "currency": "CAD",
                                                   "line_items": [other, line]})
    assert r.status_code == (201 if ok else 422), r.text


# ── ISS-0387 point 6: the Budget Accounts export ─────────────────────────────

_CC = {"dept_manager": ["cc-a"], "finance_manager": ["cc-a", "cc-b"], "nobody": []}


@pytest.fixture
def fake_budget_api(monkeypatch):
    """budget-api as it behaves: it scopes the answer by the CALLER'S token, and
    an out-of-scope cost centre gets the caller's whole department."""
    from app.core.security import decode_token
    plans = {"cc-a": [("A1", "CRM01", "100", "10", "5")], "cc-b": [("B1", "CRM02", "900", "0", "0")]}
    seen = {}

    async def _summary(token, year, cost_center_id=None, include_unposted=False):
        seen.update(year=year, unposted=include_unposted)
        role = decode_token(token)["role"]
        ccs = _CC.get(role, [])
        return {"accounts": [
            {"account_code": a, "account_name": f"Account {a}", "l1_code": l1,
             "annual_budget": b, "committed": c, "actual_spent": s,
             "available": str(Decimal(b) - Decimal(c) - Decimal(s)), "utilisation_pct": 15.0}
            for cc in ccs for a, l1, b, c, s in plans[cc]]}

    monkeypatch.setattr("app.services.budget_client.get_actuals_summary", _summary)
    return seen


async def test_budget_export_has_only_the_callers_own_rows(test_engine, fake_budget_api):
    async with _sf(test_engine)() as db:
        people = {r: await _user(db, r) for r in ("dept_manager", "finance_manager", "warehouse_staff")}
        await db.commit()
    got = {}
    for role, u in people.items():
        async with _client(u) as c:
            r = await c.get(f"{API}/reports/budget")
            got[role] = (r.status_code, [x["account_code"] for x in csv.DictReader(io.StringIO(r.text))]
                         if r.status_code == 200 else None)
            if role == "dept_manager":
                row = next(csv.DictReader(io.StringIO(r.text)))
                assert (row["l1_code"], row["account_name"]) == ("CRM01", "Account A1")
                assert [Decimal(row[k]) for k in ("annual_budget", "committed", "actual_spent", "available")] \
                    == [Decimal(100), Decimal(10), Decimal(5), Decimal(85)]
    assert got == {"dept_manager": (200, ["A1"]), "finance_manager": (200, ["A1", "B1"]),
                   "warehouse_staff": (403, None)}
    assert fake_budget_api["unposted"] is True      # the Budget Dashboard's default basis


async def test_budget_export_says_so_when_budget_api_is_down(admin_client, monkeypatch):
    async def _down(*a, **k):
        return None
    monkeypatch.setattr("app.services.budget_client.get_actuals_summary", _down)
    r = await admin_client.get(f"{API}/reports/budget")
    assert r.status_code == 502 and "budget" in r.json()["detail"].lower()


# ── ISS-0401 point 2: search finds the second PO of a split invoice ───────────

async def test_invoice_search_finds_every_po_of_a_split_invoice(test_engine, admin_client):
    async with _sf(test_engine)() as db:
        u, v = await _user(db, "ap_clerk"), await _vendor(db)
        first, second = await _po(db, v, u), await _po(db, v, u)
        inv = await _invoice(db, v, u, first, amount="60")
        db.add_all([_alloc(inv, first, "30"), _alloc(inv, second, "30")])
        await db.commit()
    for po in (first, second):
        r = (await admin_client.get(f"{API}/invoices", params={"search": po.number})).json()
        assert [i["internal_ref"] for i in r["items"]] == [inv.internal_ref] and r["total"] == 1


# ── ISS-0401 point 4: Exceptions list = invoice page ─────────────────────────

async def test_exceptions_list_shows_the_variance_of_the_invoice_page(test_engine, admin_client):
    async with _sf(test_engine)() as db:
        u, v = await _user(db, "ap_clerk"), await _vendor(db)
        tag = uuid.uuid4().hex[:6]
        refs = []
        # header-level: 80 + 40 on a PO of 100 → +20 / 20 %
        po = await _po(db, v, u)
        other = await _invoice(db, v, u, po, amount="80")
        over = await _invoice(db, v, u, po, amount="40", status="exception",
                              variance=Decimal("-60"), variance_pct=Decimal("-60"))
        db.add_all([_alloc(other, po, "80"), _alloc(over, po, "40")])
        refs.append(over.internal_ref)
        # two lines, one over by 5 and one under: only the over-billed line counts
        po2 = await _po(db, v, u)
        l1, l2 = (PoLineItem(po_id=po2.id, description=f"L{n}", qty=Decimal("1"), unit="EA",
                             unit_price=Decimal("50"), line_total=Decimal("50")) for n in (1, 2))
        db.add_all([l1, l2])
        await db.flush()
        lined = await _invoice(db, v, u, po2, amount="75", status="exception",
                               variance=Decimal("-25"), variance_pct=Decimal("-25"))
        db.add_all([_alloc(lined, po2, "55", l1), _alloc(lined, po2, "20", l2)])
        # nothing allocated: its own variance stays
        bare = await _invoice(db, v, u, await _po(db, v, u), amount="107", status="exception",
                              variance=Decimal("7"), variance_pct=Decimal("7"))
        for i in (over, lined, bare):
            i.notes = tag
            i.vendor_invoice_number = f"{tag}-{i.vendor_invoice_number}"
        await db.commit()
    params = {"status": "exception", "search": tag}
    rows = {i["internal_ref"]: i for i in
            (await admin_client.get(f"{API}/invoices", params=params)).json()["items"]}
    assert Decimal(rows[over.internal_ref]["cumulative_variance"]) == 20
    assert Decimal(rows[lined.internal_ref]["cumulative_variance"]) == 5
    assert rows[bare.internal_ref]["cumulative_variance"] is None
    for inv in (over, lined, bare):
        page = (await admin_client.get(f"{API}/invoices/{inv.id}")).json()
        for k in ("cumulative_variance", "cumulative_variance_pct"):
            a, b = page[k], rows[inv.internal_ref][k]
            assert (a is None and b is None) or Decimal(a) == Decimal(b), (inv.internal_ref, k, a, b)
    for key, order in (("variance", [lined, bare, over]), ("variance_pct", [bare, lined, over])):
        got = (await admin_client.get(f"{API}/invoices", params={**params, "sort": key})).json()["items"]
        assert [i["internal_ref"] for i in got] == [i.internal_ref for i in order], key


# ── ISS-0401 point 5: a settled prepayment PO has nothing to pay ─────────────

@pytest.mark.parametrize("case,claimed", [
    ("no invoice yet", False), ("unclaimed", False), ("on the prepayment only", False),
    ("on a settlement", True), ("on a cancelled settlement", False), ("one of two on a settlement", False),
])
async def test_prepaid_po_whose_invoices_are_all_claimed(test_engine, admin_client, case, claimed):
    from app.services import po_action_check
    async with _sf(test_engine)() as db:
        u, v = await _user(db, "procurement_officer"), await _vendor(db)
        po = await _po(db, v, u, is_prepaid=True)
        if case != "no invoice yet":
            inv = await _invoice(db, v, u, po)
            if case.startswith("one of two"):
                await _invoice(db, v, u, po)
            if case != "unclaimed":
                db.add(PaymentApplication(
                    pa_number=f"PA-{uuid.uuid4().hex[:8]}", title="t", po_id=po.id, po_number=po.number,
                    vendor_id=v.id, vendor_name=v.name, invoice_ids=[str(inv.id)], gr_ids=[],
                    pa_type="prepayment" if "prepayment" in case else "settlement",
                    subtotal=Decimal("40"), payment_amount=Decimal("40"), created_by=u.id,
                    status="cancelled" if "cancelled" in case else "processed"))
        await db.commit()
        checks, _ = await po_action_check._create_pa(db, {"sub": str(u.id), "role": u.role}, po)
        assert next(c for c in checks if c["id"] == "an_invoice_to_pay")["passed"] is not claimed
    assert (await admin_client.get(f"{API}/po/{po.id}")).json()["invoices_all_claimed"] is claimed
    listed = (await admin_client.get(f"{API}/po", params={"search": po.number})).json()["items"]
    assert [p["invoices_all_claimed"] for p in listed] == [claimed]


# ── ISS-0401 point 8: Direct PA line text ─────────────────────────────────────

async def test_direct_pa_line_text_uses_the_screen_date(test_engine):
    from app.crud import pa as pa_crud
    from app.schemas.pa import DirectPaCreate
    async with _sf(test_engine)() as db:
        t = uuid.uuid4().hex[:6]
        d = Department(code=f"D{t}", name=f"D {t}")
        db.add(d)
        await db.flush()
        cc = CostCenter(code=f"C{t}", name="C", department_id=d.id)
        db.add(cc)
        u, v = await _user(db, "finance_bp"), await _vendor(db)
        inv = await _invoice(db, v, u, match_route="direct")
        pa = await pa_crud.create_direct(db, DirectPaCreate(
            invoice_ids=[inv.id], department_id=d.id, cost_center_id=cc.id,
            budget_account_code="CRM0150101", notes="n"), u.id)
        assert [x.description for x in pa.line_items] == [
            f"Invoice {inv.vendor_invoice_number} (2026-DEC-10)"]
        await db.rollback()


# ── ISS-0410: the file server's reason reaches the user ──────────────────────

async def test_the_file_servers_refusal_reaches_the_user(admin_client, monkeypatch):
    pr = (await admin_client.post(f"{API}/pr", json={
        "title": "t", "type": 2, "currency": "CAD",
        "line_items": [{"description": "x", "qty": "1", "unit": "EA", "unit_price": "1"}]})).json()
    import app.services.attachment_helper as helper

    def _answer(code, detail):
        transport = httpx.MockTransport(lambda _req: httpx.Response(code, json={"detail": detail}))
        real = httpx.AsyncClient
        monkeypatch.setattr(helper, "httpx", SimpleNamespace(
            AsyncClient=lambda **kw: real(transport=transport)))

    for code in (413, 415):
        _answer(code, "Unsupported file type")
        r = await admin_client.post(f"{API}/pr/{pr['id']}/attachments",
                                    files={"file": ("tool.exe", b"MZ", "application/octet-stream")})
        assert (r.status_code, r.json()["detail"]) == (code, "Unsupported file type")
    # anything else is not about the file and keeps its old path
    _answer(401, "bad token")
    with pytest.raises(RuntimeError):
        await helper.upload_to_file_server(b"x", "a.pdf", "application/pdf", "pr", uuid.uuid4(), "t")


# ── E2: who may resolve an exception (the page now asks the same question) ────

async def test_resolve_exception_needs_invoice_match(test_engine):
    roles = ["requester", "dept_admin", "dept_manager", "supervisor", "director", "gm", "opm",
             "procurement_officer", "procurement_manager", "warehouse_staff", "ap_clerk",
             "finance_bp", "finance_manager", "vendor_manager", "cfo", "auditor", "system_admin"]
    async with _sf(test_engine)() as db:
        people = {r: await _user(db, r) for r in roles}
        holders = {c for (c,) in (await db.execute(text(
            "SELECT role_code FROM role_permissions WHERE permission_key='epms.invoice.match'"))).all()}
        await db.commit()
    got = {}
    for role, u in people.items():
        async with _client(u) as c:
            r = await c.post(f"{API}/invoices/{uuid.uuid4()}/exception", json={"resolution": "accepted", "note": "n"})
            perms = (await c.get(f"{API}/me/permissions")).json()
            got[role] = r.status_code
            print(role, r.status_code, perms.get("permissions", {}).get("epms.invoice.match"))
    allowed = {r for r, s in got.items() if s != 403}
    assert allowed == (holders & set(roles)) | {"system_admin"}
