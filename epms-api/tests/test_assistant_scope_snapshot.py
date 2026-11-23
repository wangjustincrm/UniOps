"""Assistant scope snapshot — who sees what, before the assistant-api split.

For a fixed set of fake users (every role combination found on the test site
on 2026-11-23, plus the cases it has no user for) this module records, per
user and per document type, exactly which documents the Assistant's query
endpoint returns, and checks it against two things:

1. **Parity** — the same user's list page (GET /pr, /po, /gr, /invoices, /pa,
   /agreements, /freight/shipments) must show the same documents. The
   Assistant must never show more or less than the pages do.

   Recorded as well, with no page to compare against: PR / PO / GR lines,
   invoice allocations and agreement receipts (by the document they hang off),
   budget plans, plan lines and ledger entries (by cost centre), and the list
   of entities the Assistant lets the user query at all (/assistant/schema) —
   which is what decides Finance, MRP, master-data and settings access, those
   entities having no row scope of their own.
2. **Snapshot** — the result must equal the recorded one in
   tests/snapshots/assistant_scope_snapshot.json. Moving the Assistant into its
   own service must not change a single entry. A deliberate scope change
   updates the file in the same commit (regenerate with
   ASSISTANT_SNAPSHOT_PRINT=1 and review the diff).

Known differences between the Assistant and the pages are listed in
KNOWN_PARITY_GAPS with the issue that tracks them; they are checked to still
differ (strict xfail), so a fix shows up as a failure that asks for the entry
to be removed.

Only documents seeded here are compared (their numbers start with "SNP-"),
so other tests' data in the shared test DB does not matter.
"""
import json
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.delegation import local_today
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models.agreement import PurchaseAgreement
from app.models.agreement_receipt import AgreementReceipt
from app.models.cost_center import CostCenter
from app.models.department import Department
from app.models.freight import FreightCarrier, FreightShipment
from app.models.gr import GoodsReceipt, GrLineItem
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PrLineItem, PurchaseRequest
from app.models.task import Task
from app.models.user import User
from app.models.vendor import Vendor

SNAPSHOT_FILE = Path(__file__).parent / "snapshots" / "assistant_scope_snapshot.json"
FISCAL_YEAR = 2099  # budget plans seeded here use a year nothing else uses

# document type -> (assistant entity, number field, list page)
DOCS = {
    "pr": ("purchase_request", "number", "/api/v1/pr"),
    "po": ("purchase_order", "number", "/api/v1/po"),
    "gr": ("goods_receipt", "number", "/api/v1/gr"),
    "invoice": ("invoice", "internal_ref", "/api/v1/invoices"),
    "pa": ("payment_application", "pa_number", "/api/v1/pa"),
    "agreement": ("purchase_agreement", "number", "/api/v1/agreements"),
    "freight": ("freight_shipment", "tracking_no", "/api/v1/freight/shipments"),
}
# Assistant-only entities (no list page of their own): name -> (entity, the
# field reported, the filter that picks out this module's rows). Each one is
# reported by the number of the document it hangs off.
LINES = {
    "pr_line": ("pr_line", "request.number", "request.number", "pr"),
    "po_line": ("po_line", "order.number", "order.number", "po"),
    "gr_line": ("gr_line", "receipt.number", "receipt.number", "gr"),
    "invoice_allocation": ("invoice_allocation", "invoice.internal_ref", "invoice.internal_ref", "invoice"),
    "agreement_receipt": ("agreement_receipt", "agreement.number", "agreement.number", "agreement"),
}
DENIED = "denied"


# ── The people ────────────────────────────────────────────────────────────────
# name -> (primary role, additional roles, department key or None, notes)
# Departments: A routed to GM (row), B routed to OPM, C has no routing row
# (counts as GM), D routed to GM and directed by the "director" profiles.
PROFILES: dict[str, tuple[str, tuple[str, ...], str | None]] = {
    # A. combinations that exist on the test site (2026-11-23)
    "requester": ("requester", (), "A"),
    "requester+dept_admin": ("requester", ("dept_admin",), "A"),
    "requester+erp_pa_officer": ("requester", ("erp_pa_officer",), "A"),
    "requester+payment_officer": ("requester", ("payment_officer",), "A"),
    "requester+ap_clerk": ("requester", ("ap_clerk",), "A"),
    "requester+finance_bp": ("requester", ("finance_bp",), "A"),
    "requester+vendor_manager": ("requester", ("vendor_manager",), "A"),
    "requester+warehouse_staff": ("requester", ("warehouse_staff",), "A"),
    "dept_manager": ("dept_manager", (), "A"),
    "dept_manager+gm": ("dept_manager", ("gm",), "A"),
    "dept_manager+opm": ("dept_manager", ("opm",), "A"),
    "dept_manager+director(D)": ("dept_manager", ("director",), "A"),
    "dept_manager+finance_manager": ("dept_manager", ("finance_manager",), "A"),
    "dept_manager+procurement_manager": ("dept_manager", ("procurement_manager",), "A"),
    "director(D)+finance_director": ("director", ("finance_director",), "B"),
    "ap_clerk": ("ap_clerk", (), "A"),
    "ap_clerk(no dept)": ("ap_clerk", (), None),
    "system_admin": ("system_admin", (), "A"),
    "system_admin(no dept)": ("system_admin", (), None),
    "procurement_officer": ("procurement_officer", (), "A"),
    "finance_bp": ("finance_bp", (), "A"),
    "warehouse_staff": ("warehouse_staff", (), "A"),
    # B. cases the test site has no user for
    "supervisor(of C requester)": ("requester", (), "A"),
    "delegate(today, of B manager)": ("requester", (), "A"),
    "delegate(expired+revoked)": ("requester", (), "A"),
    "auditor": ("auditor", (), "A"),
    "cfo": ("cfo", (), "A"),
    "requester+hr": ("requester", ("hr",), "A"),
    "gm(primary)": ("gm", (), "A"),
    "opm(primary)": ("opm", (), "A"),
    "dept_manager+requester(C)": ("dept_manager", ("requester",), "C"),
    "ap_clerk+requester": ("ap_clerk", ("requester",), "A"),
    "requester+dept_admin+payment_officer": ("requester", ("dept_admin", "payment_officer"), "A"),
    "no department requester": ("requester", (), None),
    "inactive requester": ("requester", (), "A"),
}

# (profile, doc type) -> why the Assistant and the page are known to differ.
KNOWN_PARITY_GAPS: dict[tuple[str, str], str] = {}

# The view / budget part of the permission matrix as configured on the test
# site (dev4, read 2026-11-23). conftest's seed predates Payment Officer, ERP PA
# Officer, Finance Director and HR and gives GM / Auditor / Procurement no
# budget keys, so the snapshot uses the real configuration for the keys these
# checks depend on. Swapped in only while looking, then restored.
MATRIX_KEYS = ("view_pr", "view_po", "view_gr", "view_invoice", "view_pa",
               "finance.budget.view_all", "finance.budget.view_dept",
               "epms.agreement.read", "epms.freight.register", "epms.freight.manage",
               "epms.freight.admin", "invoice_upload", "view_finance", "mrp.report.view",
               "view_system_settings")
_ALL6 = ("view_pr", "view_po", "view_gr", "view_invoice", "view_pa")
SITE_MATRIX: dict[str, tuple[str, ...]] = {
    "ap_clerk": (*_ALL6, "finance.budget.view_all"),
    "auditor": (*_ALL6, "finance.budget.view_all"),
    "cfo": (*_ALL6, "finance.budget.view_all", "finance.budget.view_dept"),
    "dept_admin": (*_ALL6, "finance.budget.view_dept"),
    "dept_manager": (*_ALL6, "finance.budget.view_dept"),
    "director": (*_ALL6, "finance.budget.view_dept"),
    "erp_pa_officer": (*_ALL6, "finance.budget.view_dept"),
    "finance_bp": (*_ALL6, "finance.budget.view_all"),
    "finance_director": (*_ALL6, "finance.budget.view_all"),
    "finance_manager": (*_ALL6, "finance.budget.view_all"),
    "gm": (*_ALL6, "finance.budget.view_all"),
    "opm": (*_ALL6, "finance.budget.view_dept"),
    "payment_officer": ("view_po", "view_invoice", "view_pa",
                        "finance.budget.view_all", "finance.budget.view_dept"),
    "procurement_manager": (*_ALL6, "finance.budget.view_dept"),
    "procurement_officer": (*_ALL6, "finance.budget.view_dept"),
    "requester": (*_ALL6, "finance.budget.view_dept"),
    "supervisor": ("view_pr", "finance.budget.view_dept"),
    "system_admin": (*_ALL6, "finance.budget.view_all"),
    "vendor_manager": ("finance.budget.view_dept",),
    "warehouse_staff": (*_ALL6, "finance.budget.view_dept"),
    # hr: nothing in these keys.
}
# The rest of the keys the assistant's entities gate on, as on the test site.
_SITE_MORE: dict[str, tuple[str, ...]] = {
    "ap_clerk": ("epms.agreement.read", "invoice_upload", "view_finance"),
    "auditor": ("epms.agreement.read",),
    "cfo": ("epms.agreement.read", "view_finance"),
    "dept_admin": ("epms.agreement.read",),
    "dept_manager": ("epms.agreement.read",),
    "director": ("epms.agreement.read",),
    "erp_pa_officer": ("epms.agreement.read", "mrp.report.view"),
    "finance_bp": ("epms.agreement.read", "view_finance"),
    "finance_director": ("epms.agreement.read", "mrp.report.view", "view_finance"),
    "finance_manager": ("epms.agreement.read", "mrp.report.view", "view_finance"),
    "gm": ("epms.agreement.read", "mrp.report.view"),
    "opm": ("epms.agreement.read", "mrp.report.view"),
    "payment_officer": ("view_finance",),
    "procurement_manager": ("epms.agreement.read", "epms.freight.register", "mrp.report.view"),
    "procurement_officer": ("epms.agreement.read", "epms.freight.admin", "epms.freight.manage",
                            "epms.freight.register", "invoice_upload"),
    "requester": ("epms.agreement.read", "invoice_upload"),
    "system_admin": ("epms.agreement.read", "epms.freight.admin", "epms.freight.manage",
                     "epms.freight.register", "invoice_upload", "mrp.report.view", "view_finance",
                     "view_system_settings"),
    "warehouse_staff": ("invoice_upload",),
}
for _r, _keys in _SITE_MORE.items():
    SITE_MATRIX[_r] = (*SITE_MATRIX.get(_r, ()), *_keys)
SITE_EXTRA_ROLES = ("erp_pa_officer", "payment_officer", "finance_director", "hr")
SITE_LOCKS: dict[str, tuple[str, ...]] = {
    "ap_clerk": ("view_invoice", "view_pa"),
    "erp_pa_officer": ("view_pa", "view_po"),
    "finance_bp": ("view_pa",),
    "finance_director": ("view_pa",),
    "finance_manager": ("view_pa",),
    "payment_officer": ("view_pa",),
    "procurement_manager": ("view_gr", "view_po", "view_pr"),
    "procurement_officer": ("view_gr", "view_po", "view_pr"),
    "requester": ("view_pr",),
    "warehouse_staff": ("view_gr",),
}


# ── The world ─────────────────────────────────────────────────────────────────

_WORLD: dict = {}


def _sf(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


def _user(name, role, dept_id, *, active=True, supervisor_id=None):
    slug = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    return User(id=uuid.uuid4(), email=f"snp-{slug}@example.com", hashed_password=hash_password("x"),
                full_name=f"SNP {name}", role=role, is_active=active, department_id=dept_id,
                supervisor_id=supervisor_id)


async def _seed(test_engine) -> dict:
    """One shared world, built once per test session."""
    if _WORLD:
        return _WORLD
    sf = _sf(test_engine)
    w: dict = {"users": {}, "numbers": {k: [] for k in DOCS}}
    async with sf() as db:
        depts = {k: Department(code=f"SNP-{k}", name=f"SNP Dept {k}", is_active=True) for k in "ABCD"}
        db.add_all(depts.values())
        await db.flush()
        ccs = {
            "A1": CostCenter(code="SNP-A1", name="SNP A1", is_active=True, department_id=depts["A"].id),
            "A0": CostCenter(code="SNP-A0", name="SNP A0 (inactive)", is_active=False,
                             department_id=depts["A"].id),
            "B1": CostCenter(code="SNP-B1", name="SNP B1", is_active=True, department_id=depts["B"].id),
            "C1": CostCenter(code="SNP-C1", name="SNP C1", is_active=True, department_id=depts["C"].id),
            "D1": CostCenter(code="SNP-D1", name="SNP D1", is_active=True, department_id=depts["D"].id),
        }
        db.add_all(ccs.values())
        await db.flush()

        # Document owners: one requester per department, plus helpers.
        owners = {k: _user(f"owner {k}", "requester", depts[k].id) for k in "ABCD"}
        buyer = _user("buyer", "procurement_officer", depts["A"].id)
        ap = _user("ap uploader", "ap_clerk", depts["A"].id)
        b_manager = _user("B manager (delegator)", "dept_manager", depts["B"].id)
        d_manager = _user("D manager (old delegator)", "dept_manager", depts["D"].id)
        db.add_all([*owners.values(), buyer, ap, b_manager, d_manager])
        await db.flush()

        # The profiles.
        for name, (role, _extra, dkey) in PROFILES.items():
            u = _user(name, role, depts[dkey].id if dkey else None,
                      active=(name != "inactive requester"))
            db.add(u)
            w["users"][name] = u
        await db.flush()
        for name, (_role, extra, _d) in PROFILES.items():
            for code in extra:
                await db.execute(sa.text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, :r)"),
                                 {"u": str(w["users"][name].id), "r": code})

        # Supervisor: the C owner reports to the supervisor profile.
        owners["C"].supervisor_id = w["users"]["supervisor(of C requester)"].id

        # Approval routing. C deliberately has no row.
        director_ids = {"D": w["users"]["dept_manager+director(D)"].id}
        for dkey, route, director in (("A", "gm", None), ("B", "opm", None), ("D", "gm", director_ids["D"])):
            await db.execute(sa.text(
                "INSERT INTO approval_dept_routing (dept_id, gm_or_opm, director_user_id) "
                "VALUES (:d, :r, :u)"), {"d": depts[dkey].id, "r": route, "u": director})
        # The primary-role Director directs B (and sits in B).
        await db.execute(sa.text("UPDATE approval_dept_routing SET director_user_id = :u WHERE dept_id = :d"),
                         {"u": w["users"]["director(D)+finance_director"].id, "d": depts["B"].id})

        vendor = Vendor(id=uuid.uuid4(), code="SNP-V", name="SNP Vendor", category="supplier",
                        contact_name="A", contact_email="snp-vendor@example.com")
        db.add(vendor)
        await db.flush()
        await db.commit()

    cc_of = {"A": ccs["A1"], "B": ccs["B1"], "C": ccs["C1"], "D": ccs["D1"]}

    async def chain(key, pr_creator, dkey, *, owner_id=None, with_pr=True, po_creator=None,
                    inv_uploader=None, pa_creator=None):
        """PR → PO → GR → invoice → PA, numbered SNP-<key>."""
        pr_id = uuid.uuid4() if with_pr else None
        po_id, gr_id, inv_id, pa_id = (uuid.uuid4() for _ in range(4))
        d, cc = depts[dkey], cc_of[dkey]
        async with sf() as db:
            if with_pr:
                db.add(PurchaseRequest(id=pr_id, number=f"PR-SNP-{key}", title=key, type=1,
                                       status="approved", currency="CAD", amount=Decimal("10"),
                                       created_by=pr_creator, owner_id=owner_id,
                                       department_id=d.id, department_name=d.name,
                                       cost_center_id=cc.id, cost_center_name=cc.name))
                await db.flush()
                db.add(PrLineItem(pr_id=pr_id, description=key, qty=Decimal("1"), unit="EA",
                                  unit_price=Decimal("10"), line_total=Decimal("10")))
                w["numbers"]["pr"].append(f"PR-SNP-{key}")
            await db.commit()
        async with sf() as db:
            db.add(PurchaseOrder(id=po_id, number=f"PO-SNP-{key}", title=key, type=1, status="approved",
                                 currency="CAD", subtotal=Decimal("10"), tax_rate=Decimal("0"),
                                 tax_amount=Decimal("0"), total=Decimal("10"), vendor_id=vendor.id,
                                 vendor_name=vendor.name, pr_id=pr_id,
                                 pr_number=f"PR-SNP-{key}" if with_pr else None,
                                 created_by=po_creator or buyer.id))
            await db.flush()
            db.add(PoLineItem(po_id=po_id, description=key, qty=Decimal("1"), unit="EA",
                              unit_price=Decimal("10"), line_total=Decimal("10")))
            await db.commit()
        async with sf() as db:
            db.add(GoodsReceipt(id=gr_id, number=f"GR-SNP-{key}", title=key, status="confirmed",
                                po_id=po_id, po_number=f"PO-SNP-{key}", pr_id=pr_id,
                                pr_number=f"PR-SNP-{key}" if with_pr else None, vendor_id=vendor.id,
                                vendor_name=vendor.name, gr_type="physical", procurement_type=1,
                                currency="CAD", created_by=buyer.id))
            await db.flush()
            db.add(GrLineItem(gr_id=gr_id, description=key, qty_ordered=Decimal("1"),
                              qty_received=Decimal("1"), unit="EA", unit_price=Decimal("10"),
                              line_total=Decimal("10")))
            await db.commit()
        async with sf() as db:
            db.add(Invoice(id=inv_id, internal_ref=f"INV-SNP-{key}", vendor_invoice_number=f"V-{key}",
                           vendor_id=vendor.id, vendor_name=vendor.name, amount=Decimal("10"),
                           tax_amount=Decimal("0"), total_amount=Decimal("10"),
                           invoice_date=date(2026, 10, 1), due_date=date(2026, 11, 1), status="matched",
                           line_items=[], uploaded_by=inv_uploader or ap.id, po_id=po_id,
                           po_number=f"PO-SNP-{key}", gr_id=gr_id, gr_ids=[str(gr_id)]))
            await db.flush()
            db.add(InvoicePoAllocation(invoice_id=inv_id, invoice_line_id=uuid.uuid4(), po_id=po_id,
                                       allocated_amount=Decimal("10"), allocated_total=Decimal("10")))
            await db.commit()
        async with sf() as db:
            db.add(PaymentApplication(id=pa_id, pa_number=f"PA-SNP-{key}", title=key, po_id=po_id,
                                      po_number=f"PO-SNP-{key}", vendor_id=vendor.id,
                                      vendor_name=vendor.name, invoice_ids=[str(inv_id)],
                                      gr_ids=[str(gr_id)], subtotal=Decimal("10"),
                                      payment_amount=Decimal("10"), status="approved",
                                      department_id=d.id, cost_center_id=cc.id,
                                      created_by=pa_creator or ap.id))
            await db.flush()
            db.add(PaPoLink(pa_id=pa_id, po_id=po_id, po_number=f"PO-SNP-{key}"))
            await db.commit()
        for t, n in (("po", "PO"), ("gr", "GR"), ("invoice", "INV"), ("pa", "PA")):
            w["numbers"][t].append(f"{n}-SNP-{key}")
        return po_id

    # One purchase per department, raised by that department's owner.
    po_ids = {k: await chain(k, owners[k].id, k) for k in "ABCD"}
    # A PR in C owned (Service/Project Owner) by the plain requester profile.
    await chain("OWNED", owners["C"].id, "C", owner_id=w["users"]["requester"].id)
    # The "dept_manager+requester(C)" profile's own direct PO (no PR), an invoice
    # they uploaded and a PA they raised — all on department B's money, so only
    # the Requester "own" rules can make them visible to them (PRD §1.3 chain).
    me = w["users"]["dept_manager+requester(C)"].id
    await chain("DMREQ", None, "B", with_pr=False, po_creator=me, inv_uploader=me, pa_creator=me)
    # Same three for the plain requester profile, as the admission counterpart.
    req = w["users"]["requester"].id
    await chain("REQOWN", None, "B", with_pr=False, po_creator=req, inv_uploader=req, pa_creator=req)
    # The inactive user's own purchase: visible to them only if their token
    # still works after deactivation.
    await chain("INACT", w["users"]["inactive requester"].id, "A")

    async with sf() as db:
        # B manager holds an open approval on C's PO and delegates today.
        db.add(Task(id=uuid.uuid4(), type="approve_po", document_type="po", document_id=po_ids["C"],
                    document_number="PO-SNP-C", assigned_role="dept_manager",
                    assigned_user_id=b_manager.id, title="Approve PO", is_completed=False))
        today = local_today()
        await db.execute(sa.text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date,"
            " end_date, created_by) VALUES (:id, :a, :b, :s, :e, :a)"),
            {"id": uuid.uuid4(), "a": b_manager.id, "b": w["users"]["delegate(today, of B manager)"].id,
             "s": today, "e": today})
        # D manager holds an open approval on D's PO; one delegation ended
        # yesterday and one covering today was revoked — neither counts.
        db.add(Task(id=uuid.uuid4(), type="approve_po", document_type="po", document_id=po_ids["D"],
                    document_number="PO-SNP-D", assigned_role="dept_manager",
                    assigned_user_id=d_manager.id, title="Approve PO", is_completed=False))
        old = w["users"]["delegate(expired+revoked)"].id
        await db.execute(sa.text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date,"
            " end_date, created_by) VALUES (:id, :a, :b, :s, :e, :a)"),
            {"id": uuid.uuid4(), "a": d_manager.id, "b": old,
             "s": today - timedelta(days=5), "e": today - timedelta(days=1)})
        await db.execute(sa.text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date,"
            " end_date, created_by, revoked_at, revoked_by) VALUES (:id, :a, :b, :s, :e, :a, now(), :a)"),
            {"id": uuid.uuid4(), "a": d_manager.id, "b": old, "s": today, "e": today})

        # Budget: one current plan per cost centre (A0 being inactive), one
        # monthly line per plan and one ledger entry per cost centre.
        for code, cc in ccs.items():
            plan_id = uuid.uuid4()
            await db.execute(sa.text(
                "INSERT INTO budget_plans (id, cost_center_id, fiscal_year, status, version, is_current,"
                " created_at) VALUES (:id, :cc, :y, 'approved', 1, true, now())"),
                {"id": plan_id, "cc": cc.id, "y": FISCAL_YEAR})
            await db.execute(sa.text(
                "INSERT INTO budget_plan_lines (id, plan_id, account_id, month, amount, created_at)"
                " VALUES (:id, :p, :a, 1, 10, now())"),
                {"id": uuid.uuid4(), "p": plan_id, "a": uuid.uuid4()})
            await db.execute(sa.text(
                "INSERT INTO budget_ledger (id, cost_center_id, account_id, fiscal_year, month, amount,"
                " operation, source_service, source_doc_type, created_at)"
                " VALUES (:id, :cc, :a, :y, 1, 10, 'commit', 'epms', 'po', now())"),
                {"id": uuid.uuid4(), "cc": cc.id, "a": uuid.uuid4(), "y": FISCAL_YEAR})

        # Agreements: one per department (raised by its owner) and one in C
        # owned by the plain requester profile, each with one receipt.
        agr_rows = [(k, owners[k].id, k, None) for k in "ABCD"]
        agr_rows.append(("OWNED", owners["C"].id, "C", w["users"]["requester"].id))
        for key, creator, dkey, owner in agr_rows:
            agr = PurchaseAgreement(number=f"AGR-SNP-{key}", title=key, agreement_type="house_account",
                                    vendor_id=vendor.id, vendor_name=vendor.name,
                                    valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31),
                                    status="active", created_by=creator, owner_id=owner,
                                    department_id=depts[dkey].id, cost_center_id=cc_of[dkey].id)
            db.add(agr)
            await db.flush()
            db.add(AgreementReceipt(agreement_id=agr.id, receipt_date=date(2026, 8, 4),
                                    receipt_ref=f"SNP-R-{key}", amount=Decimal("10"),
                                    tax_amount=Decimal("0"), total_amount=Decimal("10"),
                                    received_by=creator, created_by=creator, status="open"))
            w["numbers"]["agreement"].append(f"AGR-SNP-{key}")

        # Freight: one shipment registered by the plain requester, one by the buyer.
        carrier = FreightCarrier(code="SNP-C", name="SNP Carrier", vendor_id=vendor.id)
        db.add(carrier)
        await db.flush()
        for key, creator in (("REQ", w["users"]["requester"].id), ("BUY", buyer.id)):
            db.add(FreightShipment(carrier_id=carrier.id, tracking_no=f"SNP-T-{key}",
                                   ship_date=date(2026, 10, 1), created_by=creator,
                                   department_id=depts["A"].id, cost_center_id=ccs["A1"].id))
            w["numbers"]["freight"].append(f"SNP-T-{key}")
        await db.commit()

    _WORLD.update(w)
    return _WORLD


# ── Looking ───────────────────────────────────────────────────────────────────

def _client(user: User) -> AsyncClient:
    token = create_access_token(str(user.id), user.role)
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _page_numbers(c: AsyncClient, url: str, field: str, wanted: set[str]):
    found: set[str] = set()
    page = 1
    while True:
        r = await c.get(url, params={"page": page, "page_size": 200})
        if r.status_code != 200:
            return DENIED
        body = r.json()
        found |= {i.get(field) for i in body["items"]} & wanted
        if page * 200 >= body["total"] or not body["items"]:
            return sorted(found)
        page += 1


async def _assistant_numbers(c: AsyncClient, entity: str, field: str, wanted: list[str]):
    r = await c.post("/api/v1/assistant/query", json={
        "entity": entity, "select": [field], "limit": 100,
        "where": [{"field": field, "op": "in", "value": wanted}]})
    if r.status_code != 200 or r.json().get("denied"):
        return DENIED
    return sorted({row[field] for row in r.json()["rows"]})


async def _assistant_values(c: AsyncClient, entity: str, field: str, where: list,
                            url: str = "/api/v1/assistant/query"):
    r = await c.post(url, json={
        "entity": entity, "select": [field], "limit": 100, "where": where})
    if r.status_code != 200 or r.json().get("denied"):
        return DENIED
    return sorted({row[field] for row in r.json()["rows"]})


async def _assistant_budget(c: AsyncClient):
    return await _assistant_values(c, "budget_plan", "cost_centre.code",
                                   [{"field": "fiscal_year", "op": "eq", "value": FISCAL_YEAR}])


async def _assistant_entities(c: AsyncClient):
    """Every kind of data the Assistant lets this person query."""
    r = await c.get("/api/v1/assistant/schema")
    if r.status_code != 200:
        return DENIED
    return sorted(e["name"] for e in r.json()["entities"])


_RESULTS: dict[str, dict] = {}


async def _swap_matrix(db, perms: dict, locks: dict) -> tuple[list, list]:
    """Replace the rows for MATRIX_KEYS; return the rows that were there."""
    keys = list(MATRIX_KEYS)
    old_p = (await db.execute(sa.text(
        "SELECT role_code, permission_key FROM role_permissions WHERE permission_key = ANY(:k)"),
        {"k": keys})).all()
    old_l = (await db.execute(sa.text(
        "SELECT role_code, permission_key FROM role_permission_locks WHERE permission_key = ANY(:k)"),
        {"k": keys})).all()
    await db.execute(sa.text("DELETE FROM role_permissions WHERE permission_key = ANY(:k)"), {"k": keys})
    await db.execute(sa.text("DELETE FROM role_permission_locks WHERE permission_key = ANY(:k)"), {"k": keys})
    for table, rows in (("role_permissions", perms), ("role_permission_locks", locks)):
        for role, granted in rows.items():
            for key in granted:
                await db.execute(sa.text(
                    f"INSERT INTO {table} (role_code, permission_key) VALUES (:r, :k) ON CONFLICT DO NOTHING"),
                    {"r": role, "k": key})
    await db.commit()
    return old_p, old_l


async def _observe(test_engine, profile: str) -> dict:
    """Look at every profile once, under the test site's matrix."""
    if _RESULTS:
        return _RESULTS[profile]
    w = await _seed(test_engine)
    sf = _sf(test_engine)
    async with sf() as db:
        # conftest's role_defs has only the 17 original roles, and an additional
        # role counts only when role_defs knows it (uniops_authz joins it). The
        # test site has all 21.
        added = []
        for code in SITE_EXTRA_ROLES:
            r = await db.execute(sa.text(
                "INSERT INTO role_defs (code, label, sort, is_active) VALUES (:c, :c, 99, true) "
                "ON CONFLICT (code) DO NOTHING RETURNING code"), {"c": code})
            added += r.scalars().all()
        # Likewise permission_defs: the assistant reads only keys it knows, and
        # conftest's list predates the agreement and freight keys.
        added_keys = []
        for i, key in enumerate(MATRIX_KEYS):
            r = await db.execute(sa.text(
                "INSERT INTO permission_defs (key, module, label, sort) VALUES (:k, :m, :k, :s) "
                "ON CONFLICT (key) DO NOTHING RETURNING key"),
                {"k": key, "m": key.split(".")[0] if "." in key else "epms", "s": 900 + i})
            added_keys += r.scalars().all()
        old_p, old_l = await _swap_matrix(db, SITE_MATRIX, SITE_LOCKS)
    try:
        for name, user in w["users"].items():
            out: dict = {"assistant": {}, "page": {}}
            async with _client(user) as c:
                for t, (entity, field, url) in DOCS.items():
                    wanted = w["numbers"][t]
                    out["assistant"][t] = await _assistant_numbers(c, entity, field, wanted)
                    out["page"][t] = await _page_numbers(c, url, field, set(wanted))
                out["assistant"]["budget"] = await _assistant_budget(c)
                for key, (entity, field, filt, parent) in LINES.items():
                    out["assistant"][key] = await _assistant_values(
                        c, entity, field, [{"field": filt, "op": "in", "value": w["numbers"][parent]}])
                year = [{"field": "fiscal_year", "op": "eq", "value": FISCAL_YEAR}]
                out["assistant"]["budget_line"] = await _assistant_values(
                    c, "budget_plan_line", "plan.cost_centre.code",
                    [{"field": "plan.fiscal_year", "op": "eq", "value": FISCAL_YEAR}])
                out["assistant"]["budget_ledger"] = await _assistant_values(
                    c, "budget_ledger_entry", "cost_centre.code", year)
                out["assistant"]["entities"] = await _assistant_entities(c)
                # The same questions through EPMS's /assistant-data (step 2 of
                # the split): for EPMS's own entities it must answer exactly
                # what /assistant does.
                out["data"] = {}
                for t, (entity, field, _url) in DOCS.items():
                    out["data"][t] = await _assistant_values(
                        c, entity, field, [{"field": field, "op": "in", "value": w["numbers"][t]}],
                        url="/api/v1/assistant-data/query")
                for key, (entity, field, filt, parent) in LINES.items():
                    out["data"][key] = await _assistant_values(
                        c, entity, field, [{"field": filt, "op": "in", "value": w["numbers"][parent]}],
                        url="/api/v1/assistant-data/query")
                r = await c.get("/api/v1/assistant-data/schema")
                out["data"]["entities"] = (sorted(e["name"] for e in r.json()["entities"])
                                           if r.status_code == 200 else DENIED)
            _RESULTS[name] = out
    finally:
        def _back(rows):
            out: dict = {}
            for role, key in rows:
                out.setdefault(role, []).append(key)
            return out
        async with sf() as db:
            await _swap_matrix(db, _back(old_p), _back(old_l))
            if added:
                await db.execute(sa.text("DELETE FROM role_defs WHERE code = ANY(:c)"), {"c": added})
            if added_keys:
                await db.execute(sa.text("DELETE FROM permission_defs WHERE key = ANY(:k)"),
                                 {"k": added_keys})
            await db.commit()
    return _RESULTS[profile]


def _as_set(v):
    """For parity a refusal and an empty list both mean "sees none of them"."""
    return frozenset() if v == DENIED else frozenset(v)


# ── The checks ────────────────────────────────────────────────────────────────

_PARITY_CASES = []
for _p in PROFILES:
    for _t in DOCS:
        gap = KNOWN_PARITY_GAPS.get((_p, _t))
        marks = [pytest.mark.xfail(strict=True, reason=gap)] if gap else []
        _PARITY_CASES.append(pytest.param(_p, _t, marks=marks, id=f"{_p}|{_t}"))


@pytest.mark.parametrize("profile,doc", _PARITY_CASES)
async def test_assistant_shows_what_the_page_shows(test_engine, profile, doc):
    got = await _observe(test_engine, profile)
    a, p = _as_set(got["assistant"][doc]), _as_set(got["page"][doc])
    assert a == p, (f"{profile} / {doc}: assistant only {sorted(a - p)}, page only {sorted(p - a)}")


def _load_snapshot() -> dict:
    if not SNAPSHOT_FILE.exists():
        return {}
    return json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("profile", list(PROFILES))
async def test_assistant_scope_matches_snapshot(test_engine, profile):
    got = (await _observe(test_engine, profile))["assistant"]
    if os.getenv("ASSISTANT_SNAPSHOT_PRINT"):
        print("SNAPSHOT " + json.dumps({profile: got}, ensure_ascii=False, sort_keys=True))
        print("PAGE " + json.dumps({profile: _RESULTS[profile]["page"]}, ensure_ascii=False,
                                   sort_keys=True))
    snap = _load_snapshot()
    if profile not in snap:
        pytest.fail(f"no snapshot recorded for {profile!r}: run with ASSISTANT_SNAPSHOT_PRINT=1, "
                    f"review, and add it to {SNAPSHOT_FILE.name}")
    assert got == snap[profile], f"{profile}: scope changed"


@pytest.mark.parametrize("profile", list(PROFILES))
async def test_assistant_data_answers_what_assistant_answers(test_engine, profile):
    """EPMS's /assistant-data serves its own entities exactly as /assistant
    does, and lists exactly /assistant's entities that EPMS owns."""
    from app.api.v1.assistant_data import OWN_ENTITIES
    got = await _observe(test_engine, profile)
    for key, value in got["data"].items():
        if key == "entities":
            expected = got["assistant"]["entities"]
            if expected != DENIED:
                expected = [e for e in expected if e in OWN_ENTITIES]
            assert value == expected, f"{profile}: schema differs"
        else:
            assert value == got["assistant"][key], f"{profile} / {key}"


async def test_assistant_data_refuses_other_modules_entities(admin_client):
    r = await admin_client.post("/api/v1/assistant-data/query", json={
        "entity": "budget_plan", "select": ["fiscal_year"]})
    assert r.status_code == 422 and "not EPMS data" in r.json()["detail"]
    names = {e["name"] for e in (await admin_client.get("/api/v1/assistant-data/schema")).json()["entities"]}
    assert "purchase_order" in names and "user" in names
    assert not names & {"budget_plan", "journal_voucher", "bom", "mrp_mps_line"}


def test_every_profile_in_the_snapshot_still_exists():
    """A profile dropped from PROFILES must be dropped from the file too."""
    stale = set(_load_snapshot()) - set(PROFILES)
    assert not stale, f"snapshot has profiles no longer tested: {sorted(stale)}"
