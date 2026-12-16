"""Load and validate the ontology fragment this service owns.

The definitions live in app/ontology/epms.yaml rather than in Python so they are
data, not logic: portable to another execution engine later, readable by someone
who is not going to open a .py file, and diffable as a thing in its own right.
What stays in Python is everything YAML cannot safely hold — the ORM classes and
the row-scope callables — which this module resolves by name.

Resolution is strict on purpose. A field naming a column the model does not
have, a metric over an undeclared field, a link pointing at nothing: all of them
raise at import time. The alternative is a confusing 422 the first time someone
happens to ask a question that touches the mistake, which could be months later.
raise at import time. The alternative is a confusing 422 the first time someone
happens to ask a question that touches the mistake, which could be months later.

The machinery itself — field kinds, entity shapes, the loader, may_view and the
registry the engine reads — lives in packages/assistant-query
(uniops_assistant_query.ontology) since 2026-11-23, so every service that answers
the assistant shares one copy. This module keeps what only EPMS knows: its ORM
classes, its row scopes and the list of YAML files, and installs the registry.
"""
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Callable

import uuid

import sqlalchemy as sa
import yaml
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import column_property, declarative_base
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.core import doc_numbers
from app.models.gr import GoodsReceipt, GrLineItem
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.agreement import PurchaseAgreement
from app.models.agreement_receipt import AgreementReceipt
from app.models.agreement_schedule import AgreementPaymentSchedule
from app.models.freight import FreightCarrier, FreightShipment
from app.models.pa import PaymentApplication
from app.models.user import User
from app.models.department import Department
from app.models.cost_center import CostCenter
from app.models.po import PoLineItem, PurchaseOrder
from app.models.part import Part
from app.models.project import Project
from app.models.pr import PrLineItem, PurchaseRequest
from app.models.vendor import Vendor

# The shared machinery. Re-exported under the old names: callers and tests
# import these from here, and must keep finding the very same objects.
from uniops_assistant_query.ontology import (  # noqa: F401
    BOOL, DATE, DATETIME, ENUM, INT, MONEY, SIGNED_IN, TEXT, REGISTRY,
    Entity, Field, Link, Metric, OntologyError,
    _AGG_FNS, _CARDINALITIES, _ExternalBase, _KINDS, _SA_TYPES, _TABLE_MODELS,
    _model_for_table, _require, build as _build, get_entity, install as _install,
    may_view,
)
_ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
ONTOLOGY_PATH = _ONTOLOGY_DIR / "epms.yaml"

# One file per owning service rather than one big file. The ontology is meant to
# grow past this codebase — the same registry will eventually carry WMS and MES —
# and a fragment per service keeps each one reviewable by the people who know
# that data, with its own traps documented next to its own tables.
ONTOLOGY_FILES = (
    ONTOLOGY_PATH,
    _ONTOLOGY_DIR / "finance.yaml",
    _ONTOLOGY_DIR / "mrp.yaml",
    _ONTOLOGY_DIR / "mdm.yaml",
    _ONTOLOGY_DIR / "settings.yaml",
    _ONTOLOGY_DIR / "budget.yaml",
)

# YAML names a model; only these are addressable. Adding an entity means adding
# its class here as well, which keeps "what the ontology can reach" explicit.
#
# An entity may instead name a `table`. Finance and MRP keep their tables in this
# same database but their ORM classes live in other services' code, and copying
# 76 model definitions over here would be a second description of those tables
# that starts drifting the moment either side changes — a mistake this codebase
# has made three times already. For those, the YAML field list IS the model: the
# columns declared there are built into a read-only mapped class below, and
# test_ontology_matches_the_database checks every one against information_schema
# so a drift fails a test instead of a user's question.
_MODELS: dict[str, type] = {
    "PurchaseRequest": PurchaseRequest,
    "PrLineItem": PrLineItem,
    "PurchaseOrder": PurchaseOrder,
    "PoLineItem": PoLineItem,
    "GoodsReceipt": GoodsReceipt,
    "GrLineItem": GrLineItem,
    "InvoicePoAllocation": InvoicePoAllocation,
    "Vendor": Vendor,
    "Part": Part,
    "AgreementReceipt": AgreementReceipt,
    "AgreementPaymentSchedule": AgreementPaymentSchedule,
    "FreightShipment": FreightShipment,
    "FreightCarrier": FreightCarrier,
    "Project": Project,
    "Invoice": Invoice,
    "PaymentApplication": PaymentApplication,
    "PurchaseAgreement": PurchaseAgreement,
    "User": User,
    "Department": Department,
    "CostCenter": CostCenter,
}

# ── Row scope ─────────────────────────────────────────────────────────────────
# A None subquery means unrestricted (this user sees everything of this kind);
# that is build_scope's contract, not an absent value. Each helper mirrors one
# line that used to live inline in the matching crud.get_all().


# All five are async and take a session even though three of them need neither:
# invoice and pa genuinely have to await, and one uniform signature is worth more
# than saving an await on the simple ones.


async def scope_pr(q: Select, scope: dict, db: AsyncSession) -> Select:
    subq = scope.get("pr_subq")
    return q if subq is None else q.where(PurchaseRequest.id.in_(subq))


async def scope_po(q: Select, scope: dict, db: AsyncSession) -> Select:
    subq = scope.get("po_subq")
    return q if subq is None else q.where(PurchaseOrder.id.in_(subq))


async def scope_gr(q: Select, scope: dict, db: AsyncSession) -> Select:
    # Scoped through the PO, not by a GR subquery of its own — the GR view of
    # the PO chain (gr_po_subq), which can be narrower than po_subq (ISS-0155).
    subq = scope.get("gr_po_subq", scope.get("po_subq"))
    return q if subq is None else q.where(GoodsReceipt.po_id.in_(subq))


async def scope_po_line(q: Select, scope: dict, db: AsyncSession) -> Select:
    """A line is exactly as visible as the order it belongs to.

    Scoped through the PO's subquery rather than getting one of its own. A line
    entity with a scope of its own would be a second opinion about who may see
    an order, and the two would drift; this way there is one answer and the
    lines inherit it.
    """
    subq = scope.get("po_subq")
    return q if subq is None else q.where(PoLineItem.po_id.in_(subq))


async def scope_gr_line(q: Select, scope: dict, db: AsyncSession) -> Select:
    """A receipt line is exactly as visible as its receipt (through the PO)."""
    subq = scope.get("gr_po_subq", scope.get("po_subq"))
    if subq is None:
        return q
    return q.where(GrLineItem.gr_id.in_(
        select(GoodsReceipt.id).where(GoodsReceipt.po_id.in_(subq))))


async def scope_vendor(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Suppliers only, as the Vendors page lists them (crud.vendor): the same
    table holds customer-only business partners, which are not vendors."""
    return q.where(Vendor.is_supplier.is_(True))


async def scope_pr_line(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Same reasoning as scope_po_line, through the requisition."""
    subq = scope.get("pr_subq")
    return q if subq is None else q.where(PrLineItem.pr_id.in_(subq))


async def invoice_scope_conditions(db: AsyncSession, po_ids_subq,
                                   own_uploads_user_id: uuid.UUID | None,
                                   task_user_id: uuid.UUID | None,
                                   freight_visible: bool = False,
                                   agreement_visible: bool = False,
                                   agr_ids_subq=None,
                                   direct_subq=None) -> list:
    """The OR-ed reasons a restricted caller may see an invoice.

    Six of them, and the breadth is the point: an invoice reaches people
    through more routes than the PO it hangs off. Shared with
    crud/invoice.get_all so the list endpoint and the assistant admit exactly
    the same rows.
    """
    from app.core.access_scope import _open_task_doc_ids
    from app.core.delegation import active_delegator_ids

    conds: list = []
    if po_ids_subq is not None:
        # Both routes: the invoice's own po_id, and any allocation line pointing
        # at a visible PO — one invoice can be split across several POs, and
        # matching po_id alone would hide it from the owner of the second one.
        conds.append(Invoice.po_id.in_(po_ids_subq))
        conds.append(Invoice.id.in_(select(InvoicePoAllocation.invoice_id).where(
            InvoicePoAllocation.po_id.in_(po_ids_subq))))
    if own_uploads_user_id is not None:
        conds.append(Invoice.uploaded_by == own_uploads_user_id)
    if task_user_id is not None:
        # Widen with anyone currently delegating approvals to this user: a
        # delegate who can approve a PA must be able to open its invoice.
        task_user_ids = {task_user_id} | await active_delegator_ids(db, task_user_id)
        conds.append(Invoice.id.in_(
            await _open_task_doc_ids(db, task_user_id, task_user_ids, "invoice")))
        # Matcher retention: invoices this user matched stay visible.
        conds.append(Invoice.matched_by == task_user_id)
    if freight_visible:
        # Courier invoices hang off no PO, so no PO scope reaches them; whoever
        # holds epms.freight.manage works them (the caller decides that).
        conds.append(Invoice.match_route == "freight")
    if agreement_visible:
        # An agreement invoice has po_id NULL, so no PO scope reaches it. It is
        # part of the agreement's record: whoever may open the agreement (its
        # owner, its department, ...) may find it here too — the same rule the
        # invoice detail gate (api/v1/invoices._can_read_invoice) already
        # applies. Without it the owner opens the invoice from the agreement
        # page but cannot find it by searching the Invoices list.
        conds.append(Invoice.agreement_id.in_(agr_ids_subq) if agr_ids_subq is not None
                     else Invoice.agreement_id.is_not(None))
    if direct_subq is not None:
        # A Direct invoice hangs off no PO either: whoever may open the Direct
        # PA paying it (its department's manager, an approver) may open it.
        conds.append(direct_pa_invoice_cond(direct_subq))
    return conds


def direct_pa_invoice_cond(direct_subq):
    """Invoice is listed on one of the Direct PAs in `direct_subq`.

    invoice_ids is a JSONB array of uuid strings with no FK — compare as text."""
    from sqlalchemy import String, cast, func
    return cast(Invoice.id, String).in_(
        select(func.jsonb_array_elements_text(PaymentApplication.invoice_ids))
        .where(PaymentApplication.id.in_(direct_subq)))


async def scope_invoice(q: Select, scope: dict, db: AsyncSession) -> Select:
    po_subq = scope.get("po_subq")
    from app.core.access_scope import scope_is_requester
    restricted = bool(scope.get("restrict"))
    # These two derivations used to live in the list endpoint. They belong with
    # the conditions they feed, or the assistant and the list would each decide
    # for themselves who counts as an uploader.
    own_uploads = scope.get("user_id") if (restricted and scope_is_requester(scope)) else None
    task_uid = scope.get("user_id") if restricted else None
    if po_subq is None and own_uploads is None and task_uid is None:
        return q  # unrestricted
    conds = await invoice_scope_conditions(
        db, po_subq, own_uploads, task_uid,
        freight_visible=restricted and await sees_freight_invoices(db, scope),
        agreement_visible=restricted and await sees_agreement_invoices(db, scope),
        agr_ids_subq=scope.get("agr_subq"),
        direct_subq=scope.get("direct_subq") if restricted else None)
    return q.where(or_(*conds)) if conds else q


async def scope_invoice_allocation(q: Select, scope: dict, db: AsyncSession) -> Select:
    """An allocation line is exactly as visible as its invoice."""
    visible = await scope_invoice(select(Invoice.id), scope, db)
    return q.where(InvoicePoAllocation.invoice_id.in_(visible))


async def sees_freight_invoices(db: AsyncSession, scope: dict) -> bool:
    """Does this caller hold epms.freight.manage? Restricted callers see courier
    invoices only through it — who else may is granted in the Access Control
    Matrix, never keyed on role codes here."""
    from uniops_authz import has_permission
    return await has_permission(db, scope.get("user_id"), scope.get("role") or "",
                                "epms.freight.manage")


async def sees_agreement_invoices(db: AsyncSession, scope: dict) -> bool:
    """Does this caller hold epms.agreement.read? WHETHER they work with
    agreements at all; WHICH agreements is scope["agr_subq"]. Both halves are
    required — the permission alone would hand every agreement's invoices to
    any requester (the default matrix grants them epms.agreement.read)."""
    from uniops_authz import has_permission
    return await has_permission(db, scope.get("user_id"), scope.get("role") or "",
                                "epms.agreement.read")


def pa_scope_conditions(po_ids_subq, agr_ids_subq, created_by,
                        freight_all: bool = False, viewer_id=None,
                        direct_subq=None) -> list:
    """The OR-ed reasons a restricted caller may see a payment application.

    Each branch stands on its own rather than leaning on po/agr subqueries being
    set together, in case that coupling ever changes.
    """
    from app.crud.pa_links import pa_ids_for_pos

    conds = [
        # ANY of the PA's POs inside the caller's scope admits it — matching
        # po_id alone would hide a multi-PO PA from the owner of its second PO,
        # and they are paying for it.
        PaymentApplication.id.in_(pa_ids_for_pos(po_ids_subq))
        if po_ids_subq is not None else PaymentApplication.po_id.is_not(None),
        PaymentApplication.agreement_id.in_(agr_ids_subq)
        if agr_ids_subq is not None else PaymentApplication.agreement_id.is_not(None),
    ]
    if created_by:
        conds.append(PaymentApplication.created_by == created_by)
    # Freight PAs have no PO/agreement to scope by (access_scope.sees_all_freight_pas).
    if freight_all:
        conds.append(PaymentApplication.source == "freight")
    elif viewer_id is not None:
        conds.append(and_(PaymentApplication.source == "freight",
                          PaymentApplication.created_by == viewer_id))
    # Direct PAs scope off their own department (access_scope.visible_direct_pa_subquery).
    if direct_subq is not None:
        conds.append(PaymentApplication.id.in_(direct_subq))
    elif viewer_id is not None:
        conds.append(and_(PaymentApplication.source == "direct",
                          PaymentApplication.created_by == viewer_id))
    return conds


def epms_owned_pa():
    """EPMS's rows of the shared payment_applications table: PO, agreement,
    Freight and Direct PAs. OA's retired Direct PAs (no PO, no agreement,
    source 'oa_direct') are not EPMS's at all. An ownership filter, not a
    visibility one."""
    from app.models.pa import EPMS_PO_LESS_SOURCES
    return or_(PaymentApplication.po_id.is_not(None),
               PaymentApplication.agreement_id.is_not(None),
               PaymentApplication.source.in_(EPMS_PO_LESS_SOURCES))


async def scope_pa(q: Select, scope: dict, db: AsyncSession) -> Select:
    # Ownership filter first: OA's Direct PAs (source 'oa_direct') are not
    # EPMS's rows at all. This is separate from visibility and applies to
    # everyone, unrestricted callers included.
    q = q.where(epms_owned_pa())

    po_subq, agr_subq = scope.get("po_subq"), scope.get("agr_subq")
    from app.core.access_scope import scope_is_requester
    restricted = bool(scope.get("restrict"))
    created_by = scope.get("user_id") if (restricted and scope_is_requester(scope)) else None
    if po_subq is None and agr_subq is None:
        return q.where(PaymentApplication.created_by == created_by) if created_by else q
    from app.core.access_scope import sees_all_freight_pas
    freight_all = await sees_all_freight_pas(db, scope)
    return q.where(or_(*pa_scope_conditions(po_subq, agr_subq, created_by,
                                            freight_all, scope.get("user_id"),
                                            scope.get("direct_subq"))))


async def scope_agreement(q: Select, scope: dict, db: AsyncSession) -> Select:
    """The agreements this caller sees on the Agreements page — the same
    visible_agreement_subquery build_scope already computed. None means
    unrestricted."""
    agr_subq = scope.get("agr_subq")
    return q if agr_subq is None else q.where(PurchaseAgreement.id.in_(agr_subq))


async def scope_agreement_receipt(q: Select, scope: dict, db: AsyncSession) -> Select:
    """A receipt is exactly as visible as its agreement."""
    agr_subq = scope.get("agr_subq")
    return q if agr_subq is None else q.where(AgreementReceipt.agreement_id.in_(agr_subq))


async def scope_agreement_period(q: Select, scope: dict, db: AsyncSession) -> Select:
    """A billing period is exactly as visible as its agreement."""
    agr_subq = scope.get("agr_subq")
    return q if agr_subq is None else q.where(AgreementPaymentSchedule.agreement_id.in_(agr_subq))


async def scope_freight_shipment(q: Select, scope: dict, db: AsyncSession) -> Select:
    """As Freight → Shipments lists them (api/v1/freight.list_shipments):
    a freight manager sees every shipment, a registrar only their own."""
    if (scope.get("perms") or {}).get("epms.freight.manage"):
        return q
    return q.where(FreightShipment.created_by == scope["user_id"])


# ── Scopes for tables this service reads but does not own ─────────────────────


async def scope_permission_only(q: Select, scope: dict, db: AsyncSession) -> Select:
    """No row filter: perm_key is the whole access decision for this entity.

    Used by the finance and MRP entities. Their rows have no per-person
    dimension to filter on — a voucher is not "yours" the way a requisition is —
    so the question is whether someone may see the books, or the plan, at all.

    Named for what it means rather than "unrestricted", because the thing to
    notice when reading it is that widening the permission widens the data with
    nothing else in the way.
    """
    return q


# The three below are not access control. They are correctness: these tables
# accumulate one set of rows per planning run, and a query that does not pick a
# run sums every run that ever happened. Two released MPS runs hold 96 and 92
# lines; asked for planned quantity, the honest answer comes from one of them
# and the arithmetic mean of that mistake is a near-exact doubling — the kind of
# wrong number that looks entirely reasonable.
#
# They live in the scope slot deliberately: a scope is stapled into the WHERE
# and cannot be switched off by a planner that did not think to filter.


def _latest(table: str, where: str = "", order: str = "created_at DESC"):
    return sa.text(f"SELECT id FROM {table} {where} ORDER BY {order} LIMIT 1")


async def scope_mps_in_force(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the plan in force.

    is_default is mrp-api's own marker for THE plan currently in force (see its
    mps.py and purchase.py, which select on exactly this); following it keeps the
    assistant's answer and the MRP screens describing the same plan.
    """
    model = _TABLE_MODELS["mrp_mps_lines"]
    return q.where(model.run_id.in_(
        _latest("mrp_mps_runs", "WHERE is_default IS TRUE")))


async def scope_forecast_current(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the newest confirmed forecast version.

    Four versions exist and they are not increments of each other — the newest
    holds 100 lines where an older one holds 1. There is no is_default here, so
    newest-confirmed is the closest thing to "the forecast" this table offers.
    """
    model = _TABLE_MODELS["mrp_forecast_lines"]
    return q.where(model.version_id.in_(
        _latest("mrp_forecast_versions", "WHERE status = 'confirmed'")))


async def _own_department_cost_centres(scope: dict):
    """Cost centres of the asker's own department, as a subquery.

    Their department comes off the users row rather than the token: a token is
    minted at sign-in and a transfer since then would leave it stale, and this
    decides what someone may see. 20 of 112 users have no department at all —
    for them this is empty, which correctly shows them nothing rather than
    everything.
    """
    dept = (sa.select(User.department_id)
            .where(User.id == scope.get("user_id")).scalar_subquery())
    return sa.select(CostCenter.id).where(CostCenter.department_id == dept)


async def scope_budget_by_cost_centre(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Whole company, or just your own department's cost centres.

    The matrix already draws this line and nothing was reading it:
    finance.budget.view_all goes to finance and the GM; finance.budget.view_dept
    goes to nearly everyone else — requesters, department managers, procurement.
    A department manager may see their own department's budget and not the
    company's, which is the distinction those two keys exist to make.
    """
    if (scope.get("perms") or {}).get("finance.budget.view_all"):
        return q
    model = _TABLE_MODELS["budget_plans"]
    return q.where(model.cost_center_id.in_(await _own_department_cost_centres(scope)))


async def scope_budget_ledger_by_cost_centre(
        q: Select, scope: dict, db: AsyncSession) -> Select:
    """Same rule, on the ledger's own cost-centre column."""
    if (scope.get("perms") or {}).get("finance.budget.view_all"):
        return q
    model = _TABLE_MODELS["budget_ledger"]
    return q.where(model.cost_center_id.in_(await _own_department_cost_centres(scope)))


async def scope_budget_line_by_plan(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Budget lines carry no cost centre; they inherit their plan's.

    Reached through plan_id rather than by joining, so the restriction holds
    whatever else the query does with its joins.
    """
    if (scope.get("perms") or {}).get("finance.budget.view_all"):
        return q
    model = _TABLE_MODELS["budget_plan_lines"]
    plans = _TABLE_MODELS["budget_plans"]
    visible = sa.select(plans.id).where(
        plans.cost_center_id.in_(await _own_department_cost_centres(scope)))
    return q.where(model.plan_id.in_(visible))


async def scope_bom_default(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the default BOM for each product.

    A product carries several BOMs — six for CF0063, versions 1.0 to 1.5, five of
    them approved — and exactly one is marked default in NC. They are not
    variants of a common quantity: v1.2 is built in batches of 1000 and v1.4 in
    batches of 660, so adding their lines together produces a number with no
    meaning at all.

    The marker lives on the NC mirror as hbdefault, not on `boms` — the sync
    never carried the column across — so this reaches back through nc_source_pk,
    which is populated on all 286 rows. If `boms` ever gains its own flag, this
    is the one place that has to change.

    Not universally unique: 159 of 164 (product, bom_type) pairs have exactly one
    default, five have more. Those return more than one BOM rather than an
    arbitrary pick, because choosing silently is how the wrong recipe gets
    reported as the recipe.
    """
    model = _TABLE_MODELS["boms"]
    return q.where(model.nc_source_pk.in_(
        sa.text("SELECT nc_source_pk FROM nc_bom WHERE hbdefault = 'Y'")))


async def scope_bom_line_default(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Lines of the default BOMs only — same reasoning, one level down.

    Without this, "what goes into CF0063" answers with all six versions' lines
    interleaved: the same component appearing repeatedly at quantities that
    belong to different batch sizes.
    """
    model = _TABLE_MODELS["bom_lines"]
    return q.where(model.bom_id.in_(sa.text(
        "SELECT b.id FROM boms b JOIN nc_bom n ON n.nc_source_pk = b.nc_source_pk "
        "WHERE n.hbdefault = 'Y'")))


async def scope_purchase_latest_run(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the newest purchase-suggestion run.

    This table has neither a status nor an is_default, so newest is all there is
    to go on. A run does carry source_plan_run_id back to the MPS run it came
    from; if suggestions ever need to track the plan in force rather than the
    latest run, that is the column to follow.
    """
    model = _TABLE_MODELS["mrp_purchase_lines"]
    return q.where(model.run_id.in_(_latest("mrp_purchase_runs")))


_SCOPES: dict[str, Callable] = {
    "pr": scope_pr,
    "po": scope_po,
    "gr": scope_gr,
    "po_line": scope_po_line,
    "gr_line": scope_gr_line,
    "invoice_allocation": scope_invoice_allocation,
    "vendor": scope_vendor,
    "agreement_receipt": scope_agreement_receipt,
    "agreement_period": scope_agreement_period,
    "freight_shipment": scope_freight_shipment,
    "pr_line": scope_pr_line,
    "invoice": scope_invoice,
    "pa": scope_pa,
    "agreement": scope_agreement,
    "permission_only": scope_permission_only,
    "mps_in_force": scope_mps_in_force,
    "forecast_current": scope_forecast_current,
    "purchase_latest_run": scope_purchase_latest_run,
    "bom_default": scope_bom_default,
    "bom_line_default": scope_bom_line_default,
    "budget_by_cost_centre": scope_budget_by_cost_centre,
    "budget_ledger_by_cost_centre": scope_budget_ledger_by_cost_centre,
    "budget_line_by_plan": scope_budget_line_by_plan,
}

def load(paths: Path | tuple[Path, ...] = ONTOLOGY_FILES) -> dict[str, Entity]:
    """EPMS's entities: the shared loader, with EPMS's models and scopes."""
    if isinstance(paths, Path):
        paths = (paths,)
    return _build(paths, _MODELS, _SCOPES)


# Same dict object as uniops_assistant_query.ontology.REGISTRY — the engine
# reads that one.
_install(load())
