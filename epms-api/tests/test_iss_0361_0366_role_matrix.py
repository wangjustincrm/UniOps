"""Who may list, open and export which document — role by role.

ISS-0361: the Report Centre exports checked only that the caller was signed in,
so a requester exported everybody's documents. Each export now gives exactly
the rows of its list page (EPMS.md §1.3: View permission + the same scope).

ISS-0366: an approval task sent to a POST (GM / OPM — no named person) did not
make its document visible, so a GM got a PO with no PR as a task and "PO Not
Found" on opening it (EPMS.md §1.3 "always visible", PL-008).

One data set, every role: `_matrix` collects what each person lists, opens and
exports, the tests compare it with the expected table. Run with -s to see it.
"""
import csv
import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.delegation import local_today
from app.core.security import create_access_token
from app.crud import user as user_crud
from app.main import create_app
from app.models.cost_center import CostCenter
from app.models.department import Department
from app.models.gr import GoodsReceipt
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

API = "/api/v1"
# doc type → list URL, export URL, number column of the CSV, number field of the list
DOCS = {
    "pr": ("pr", "pr", "number", "number"),
    "po": ("po", "po", "number", "number"),
    "gr": ("gr", "gr", "number", "number"),
    "inv": ("invoices", "invoices", "internal_ref", "internal_ref"),
    "pa": ("pa", "pa", "pa_number", "pa_number"),
}


@pytest.fixture(autouse=True)
def _budget_api(monkeypatch):
    """The Budget export now asks budget-api (ISS-0387); not running here."""
    async def _summary(*a, **k):
        return {"accounts": []}
    monkeypatch.setattr("app.services.budget_client.get_actuals_summary", _summary)


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _client(user):
    return AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test",
        headers={"Authorization": f"Bearer {create_access_token(str(user.id), user.role)}"})


async def _user(db, role, dept=None, extra=None):
    u = await user_crud.create(db, RegisterRequest(
        email=f"mx-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
        full_name=f"Mx {role}", role=role, department_id=dept.id if dept else None))
    if extra:
        await db.execute(text("INSERT INTO user_roles(user_id, role_code) VALUES (:u,:r) "
                              "ON CONFLICT DO NOTHING"), {"u": str(u.id), "r": extra})
    return u


def _task(doc_type, doc_id, number, role, *, user_id=None, type_=None, done=False):
    return Task(id=uuid.uuid4(), type=type_ or f"approve_{doc_type}", document_type=doc_type,
                document_id=doc_id, document_number=number, assigned_role=role,
                assigned_user_id=user_id, title="t", is_completed=done)


async def _build(engine):
    """Two departments: D routes to GM (no routing row), E to OPM.

    1 = department D, 2 = department E, each with a whole PR→PO→GR/INV/PA chain.
    3 / 4 = a PO with no PR waiting for the GM / the OPM (pool tasks).
    5 = a PO with no PR and no task.
    6 = a PO with no PR whose PA waits for the OPM.
    7 = a service chain of department E whose named owner is the requester of D.
    8 = a PO with no PR and a stray approve task for "dept_manager" with nobody named.
    9 = a PR of department E routed to the GM.
    """
    t = uuid.uuid4().hex[:6].upper()
    async with _factory(engine)() as db:
        d = Department(code=f"D{t}", name=f"Dept D {t}")
        e = Department(code=f"E{t}", name=f"Dept E {t}")
        db.add_all([d, e])
        await db.flush()
        await db.execute(text("INSERT INTO approval_dept_routing (dept_id, gm_or_opm) "
                              "VALUES (:e, 'opm')"), {"e": str(e.id)})
        cc = {"d": CostCenter(code=f"CD{t}", name="D", department_id=d.id),
              "e": CostCenter(code=f"CE{t}", name="E", department_id=e.id)}
        v = Vendor(code=f"V-{t}", name="Mx Vendor", category="Parts",
                   contact_name="C", contact_email="c@mx.test")
        db.add_all([*cc.values(), v])
        await db.flush()
        users = {
            "requester": await _user(db, "requester", d),
            "dept_manager": await _user(db, "dept_manager", d),
            "gm": await _user(db, "gm"),
            "opm": await _user(db, "opm"),
            "warehouse_staff": await _user(db, "warehouse_staff"),
            "procurement_officer": await _user(db, "procurement_officer"),
            "ap_clerk": await _user(db, "ap_clerk"),
            "finance_manager": await _user(db, "finance_manager"),
            "system_admin": await _user(db, "system_admin"),
            # more than one role: primary requester, additional OPM
            "requester+opm": await _user(db, "requester", d, extra="opm"),
        }
        req_e = await _user(db, "requester", e)
        buyer = users["procurement_officer"]
        req_d = users["requester"]
        ids: dict[str, uuid.UUID] = {}

        async def pr(n, dept, by, **kw):
            row = PurchaseRequest(number=f"PR-{t}-{n}", title=f"PR {n}", type=kw.pop("type", 2),
                                  status=kw.pop("status", "approved"), vendor_id=v.id,
                                  vendor_name=v.name, cost_center_id=cc[dept].id,
                                  amount=Decimal("100"), created_by=by.id, **kw)
            db.add(row)
            await db.flush()
            ids[f"PR{n}"] = row.id
            return row

        async def po(n, from_pr=None, status="issued", type_=2):
            row = PurchaseOrder(number=f"PO-{t}-{n}", title=f"PO {n}", type=type_, vendor_id=v.id,
                                vendor_name=v.name, status=status, created_by=buyer.id,
                                pr_id=from_pr.id if from_pr else None,
                                pr_number=from_pr.number if from_pr else None,
                                total=Decimal("100"))
            db.add(row)
            await db.flush()
            ids[f"PO{n}"] = row.id
            return row

        async def rest(n, order):
            gr = GoodsReceipt(number=f"GR-{t}-{n}", title="GR", po_id=order.id, po_number=order.number,
                              pr_id=order.pr_id, vendor_id=v.id, vendor_name=v.name, gr_type="physical",
                              procurement_type=order.type, status="collected", created_by=buyer.id)
            inv = Invoice(internal_ref=f"INV-{t}-{n}", vendor_invoice_number=f"VN-{t}-{n}",
                          vendor_id=v.id, vendor_name=v.name, amount=Decimal("100"),
                          tax_amount=Decimal("0"), total_amount=Decimal("100"),
                          invoice_date=date(2026, 1, 1), due_date=date(2026, 2, 1),
                          po_id=order.id, po_number=order.number, uploaded_by=buyer.id)
            pa = PaymentApplication(pa_number=f"PA-{t}-{n}", title="PA", po_id=order.id,
                                    po_number=order.number, vendor_id=v.id, vendor_name=v.name,
                                    subtotal=Decimal("100"), payment_amount=Decimal("100"),
                                    status="in_review", created_by=buyer.id)
            db.add_all([gr, inv, pa])
            await db.flush()
            ids.update({f"GR{n}": gr.id, f"INV{n}": inv.id, f"PA{n}": pa.id})
            return pa

        await rest(1, await po(1, await pr(1, "d", req_d)))
        await rest(2, await po(2, await pr(2, "e", req_e)))
        po3, po4 = await po(3, status="in_review"), await po(4, status="in_review")
        await po(5, status="in_review")
        pa6 = await rest(6, await po(6))
        await rest(7, await po(7, await pr(7, "e", req_e, type=4, owner_id=req_d.id), type_=4))
        po8 = await po(8, status="in_review")
        pr9 = await pr(9, "e", req_e, status="in_review")
        db.add_all([
            _task("po", po3.id, po3.number, "gm"),
            _task("po", po4.id, po4.number, "opm"),
            _task("pa", pa6.id, pa6.pa_number, "opm"),
            _task("po", po8.id, po8.number, "dept_manager"),
            _task("pr", pr9.id, pr9.number, "gm"),
        ])
        await db.commit()
    return t, users, ids


URL_OF = {"PR": "pr", "PO": "po", "GR": "gr", "INV": "invoices", "PA": "pa"}


async def _matrix(engine):
    """role → {"list": {doc: set}, "export": {doc: set | int status}, "open": set}."""
    t, users, ids = await _build(engine)
    out = {}
    for role, user in users.items():
        row = {"list": {}, "export": {}, "open": set()}
        async with _client(user) as c:
            for doc, (url, rep, csv_col, field) in DOCS.items():
                r = await c.get(f"{API}/{url}", params={"page_size": 200, "search": t})
                assert r.status_code == 200, f"{role} {doc}: {r.text}"
                row["list"][doc] = {i[field].rsplit("-", 1)[-1] for i in r.json()["items"]
                                    if t in i[field]}
                r = await c.get(f"{API}/reports/{rep}")
                if r.status_code != 200:
                    row["export"][doc] = r.status_code
                else:
                    row["export"][doc] = {x[csv_col].rsplit("-", 1)[-1]
                                          for x in csv.DictReader(io.StringIO(r.text))
                                          if t in x[csv_col]}
            for rep in ("budget", "vendors"):
                row["export"][rep] = (await c.get(f"{API}/reports/{rep}")).status_code
            for name, doc_id in ids.items():
                url = URL_OF[name.rstrip("0123456789")]
                r = await c.get(f"{API}/{url}/{doc_id}")
                assert r.status_code in (200, 404), f"{role} {name}: {r.text}"
                if r.status_code == 200:
                    row["open"].add(name)
        out[role] = row

    def show(v):
        return str(v) if isinstance(v, int) else (",".join(sorted(v)) or "none")
    for role, row in out.items():
        print(f"\nMATRIX {role}")
        print("  list  ", " | ".join(f"{k}: {show(x)}" for k, x in row["list"].items()))
        print("  export", " | ".join(f"{k}: {show(x)}" for k, x in row["export"].items()))
        print("  open  ", ",".join(sorted(row["open"])))
    return out


def _s(txt):
    return set(txt.split())


CHAIN = "PO{0} GR{0} INV{0} PA{0}"
ALL_PO = "PO1 PO2 PO3 PO4 PO5 PO6 PO7 PO8 "
ALL_LINKED = " ".join(f"GR{n} INV{n} PA{n}" for n in (1, 2, 6, 7))
EVERYTHING = "PR1 PR2 PR7 PR9 " + ALL_PO + ALL_LINKED
_OWN = "PR1 " + CHAIN.format(1) + " PR7 " + CHAIN.format(7)
_E = "PR2 PR7 PR9 " + CHAIN.format(2) + " " + CHAIN.format(7)

# Who opens what. The documents marked NEW are the ones ISS-0366 adds; every
# other entry is what the person could already open before.
OPENS = {
    "requester": _s(_OWN),
    "dept_manager": _s("PR1 " + CHAIN.format(1)),
    "gm": _s("PR1 " + CHAIN.format(1)) | _s("PO3 PR9"),                      # NEW: PO3 PR9
    "opm": _s(_E) | _s("PO4") | _s(CHAIN.format(6)),                        # NEW: PO4 + chain 6
    "warehouse_staff": _s("GR1 GR2 GR6 GR7"),
    "procurement_officer": _s(EVERYTHING),
    "ap_clerk": _s(EVERYTHING),
    "finance_manager": _s(EVERYTHING),
    "system_admin": _s(EVERYTHING),
    "requester+opm": _s(_E) | _s("PO4") | _s(CHAIN.format(6)),              # NEW: PO4 + chain 6
}
NEW = {"gm": _s("PO3 PR9"), "opm": _s("PO4") | _s(CHAIN.format(6)),
       "requester+opm": _s("PO4") | _s(CHAIN.format(6))}


async def test_every_role_lists_opens_and_exports_the_same_documents(test_engine):
    """The whole table at once, so one run shows every difference."""
    got = await _matrix(test_engine)
    wrong = []
    for role, row in got.items():
        if row["open"] != OPENS[role]:
            wrong.append(f"{role} opens: extra {sorted(row['open'] - OPENS[role])}, "
                         f"missing {sorted(OPENS[role] - row['open'])}")
        for doc, listed in row["list"].items():
            opened = {n.lstrip("PROGINVA") for n in row["open"]
                      if n.rstrip("0123456789") == doc.upper()}
            if listed != opened:
                wrong.append(f"{role} {doc}: lists {sorted(listed)}, opens {sorted(opened)}")
            exported = row["export"][doc]
            if role == "warehouse_staff" and doc != "gr":      # no View permission
                if exported != 403:
                    wrong.append(f"{role} {doc} export: {exported}, expected 403")
            elif exported != listed:
                wrong.append(f"{role} {doc}: exports {exported}, lists {sorted(listed)}")
        # Vendors stay open to every EPMS user (§3.10); Budget follows the
        # Budget Dashboard's own permission (§3.8).
        if row["export"]["vendors"] != 200:
            wrong.append(f"{role} vendors export: {row['export']['vendors']}")
        budget = 200 if role in ("dept_manager", "ap_clerk", "finance_manager", "system_admin") else 403
        if row["export"]["budget"] != budget:
            wrong.append(f"{role} budget export: {row['export']['budget']}, expected {budget}")
    assert not wrong, "\n".join(wrong)


async def test_nobody_loses_a_document_they_could_open_before(test_engine):
    """The same table without the ISS-0366 additions: passes before and after."""
    got = await _matrix(test_engine)
    for role, row in got.items():
        assert OPENS[role] - NEW.get(role, set()) <= row["open"], role


# ── ISS-0366: what a role task does and does not open ─────────────────────────

async def _one_po(engine, *, task_role, task_type="approve_po", done=False, viewer_role="gm",
                  extra=None, delegate_from=None):
    """A PO with no PR carrying one pool task; returns the status GET /po/{id}
    gives the viewer."""
    async with _factory(engine)() as db:
        v = Vendor(code=f"V-{uuid.uuid4().hex[:8]}", name="One", category="Parts",
                   contact_name="C", contact_email="c@one.test")
        db.add(v)
        await db.flush()
        buyer = await _user(db, "procurement_officer")
        viewer = await _user(db, viewer_role, extra=extra)
        po = PurchaseOrder(number=f"PO-{uuid.uuid4().hex[:8]}", title="One", type=2, vendor_id=v.id,
                           vendor_name=v.name, status="in_review", created_by=buyer.id)
        db.add(po)
        await db.flush()
        db.add(_task("po", po.id, po.number, task_role, type_=task_type, done=done))
        if delegate_from:
            boss = await _user(db, delegate_from)
            await db.execute(text(
                "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id,"
                " start_date, end_date, created_by) VALUES (:i,:a,:b,:t,:t,:a)"),
                {"i": uuid.uuid4(), "a": boss.id, "b": viewer.id, "t": local_today()})
        await db.commit()
    async with _client(viewer) as c:
        return (await c.get(f"{API}/po/{po.id}")).status_code


async def test_gm_opens_the_po_waiting_for_the_gm(test_engine):
    assert await _one_po(test_engine, task_role="gm") == 200


async def test_gm_held_as_an_additional_role_counts(test_engine):
    assert await _one_po(test_engine, task_role="gm", viewer_role="dept_manager", extra="gm") == 200


async def test_gm_does_not_gain_the_opms_document_nor_the_other_way(test_engine):
    assert await _one_po(test_engine, task_role="opm", viewer_role="gm") == 404
    assert await _one_po(test_engine, task_role="gm", viewer_role="opm") == 404


async def test_a_finished_role_task_opens_nothing(test_engine):
    assert await _one_po(test_engine, task_role="gm", done=True) == 404


async def test_only_approval_tasks_count(test_engine):
    """create_po, create_pa … are pools too (assigned_role "requester" with no
    person): they must not open the document to every holder."""
    assert await _one_po(test_engine, task_role="requester", task_type="create_pa",
                         viewer_role="requester") == 404


async def test_a_task_for_a_personal_post_with_nobody_named_opens_nothing(test_engine):
    """Department Manager / Director / Supervisor steps always name a person
    (approval-api engine resolve_step_assignment); a row with no name is an
    anomaly, not a pool."""
    assert await _one_po(test_engine, task_role="dept_manager", viewer_role="dept_manager") == 404


async def test_delegation_still_opens_exactly_the_delegators_approvals(test_engine):
    """ABS-004, unchanged: the delegate opens what waits for the delegator's
    post — and an ordinary requester without a delegation does not."""
    assert await _one_po(test_engine, task_role="gm", viewer_role="requester",
                         delegate_from="gm") == 200
    assert await _one_po(test_engine, task_role="opm", viewer_role="requester",
                         delegate_from="gm") == 404
    assert await _one_po(test_engine, task_role="gm", viewer_role="requester") == 404


# ── ISS-0369: one date alone is an open range ─────────────────────────────────

async def test_one_date_or_none_is_an_open_range(admin_client):
    for rep in ("pr", "po", "gr", "invoices", "pa"):
        for q in ("", "?date_from=2026-01-01", "?date_to=2099-12-31"):
            r = await admin_client.get(f"{API}/reports/{rep}{q}")
            assert r.status_code == 200, f"{rep}{q}: {r.text}"
