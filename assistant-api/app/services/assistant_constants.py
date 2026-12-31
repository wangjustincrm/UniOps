"""The fixed values the Assistant's brain reads from EPMS (split step 3.3).

Role names, task and process labels, document kinds, status words: each is
defined in the EPMS module that uses it, and the brain used to import it from
there. Gathered here, the brain needs none of those modules for a plain value,
so it can leave epms-api with this file instead of with EPMS code.

This module imports nothing from the app on purpose.

Not here:
  * cq.MAX_ROWS_DETAIL, _OPS_BY_KIND, doc_numbers — the shared package
    (uniops_assistant_query); the brain imports them from it directly.
    MAX_ROWS_DETAIL is read at call time (a test changes it), so a copy would
    be wrong.
  * REGISTRY — built from the ontology, not a fixed value.
  * anything read from the database or settings (rule_facts, the prepayment
    cap, ...) — that comes through the data endpoints.
"""

# ── app/crud/current_step.py ─────────────────────────────────────────────────

ROLE_LABELS: dict[str, str] = {
    "supervisor": "Supervisor",
    "ap_clerk": "AP Clerk",
    "dept_manager": "Dept Manager",
    "director": "Director",
    "procurement_manager": "Procurement Manager",
    "gm_or_opm": "GM / OPM",
    "finance_bp": "Finance BP",
    "finance_manager": "Finance Manager",
    "finance_director": "Finance Director",
    "vendor_manager": "Vendor Manager",
    "payment_officer": "Payment Officer",
}


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role) or role.replace("_", " ").title()


# ── app/services/guide_view.py ───────────────────────────────────────────────

PROCESS_LABELS = {
    "pr": "Purchase Request",
    "po": "Purchase Order",
    "posign": "PO sign-off",
    "agr": "Purchase Agreement",
    "pa": "Payment Application",
    "pa_frt": "Freight Payment Application",
    "pa_dir": "Direct Payment Application",
    "exp": "Expense Claim",
    "mil": "Mileage Claim",
    "trv": "Travel Expense",
    "tra": "Travel Application",
    "budget_plan": "Budget Plan",
    "vms_visit": "Visitor Request",
}
SUPPORTED_PROCESSES = tuple(PROCESS_LABELS)

TASK_TYPE_LABELS: dict[str, str] = {
    "create_pr": "Create Purchase Request",
    "create_po": "Create Purchase Order",
    "create_pa": "Create Payment Application",
    "create_prepayment_pa": "Create Prepayment PA",
    "approve_pr": "Approve Purchase Request",
    "approve_po": "Approve Purchase Order",
    "approve_pa": "Approve Payment Application",
    "place_order": "Place Order",
    "confirm_settlement": "Confirm Settlement",
    "review_match": "Confirm Invoice Match",
    "match_invoice": "Match Invoice",
    "resolve_exception": "Resolve Match Exception",
    "attach_receipts": "Attach Invoice Receipts",
    "process_pa": "Process Payment Application",
    "approve_agr": "Approve Agreement",
    "revise_agr": "Revise Agreement",
    "confirm_period": "Confirm Service Period",
    "chase_agreement_invoice": "Chase Missing Invoice",
    "confirm_receipt": "Confirm Goods Receipt",
    "check_out_visitor": "Check Out Visitor",
    "prepare_ppe": "Prepare PPE",
    "revise_pr": "Revise Purchase Request",
    "revise_po": "Revise Purchase Order",
    "revise_pa": "Revise Payment Application",
    "acknowledge_gr": "Acknowledge Goods Receipt",
    "collect_goods": "Collect Goods",
    "confirm_service_gr": "Confirm Service Receipt",
    "gr_damage_report": "Report Goods Damage",
    "approve_budget_plan": "Approve Budget Plan",
    "revise_budget_plan": "Revise Budget Plan",
    "sign_po": "Sign Purchase Order",
    "revise_po_signoff": "Revise PO Sign-off",
    "import_erp_vendor": "Import ERP Vendor",
    "resolve_nc_sync_error": "Resolve NC Sync Error",
    "resolve_nc_person_todos": "NC Person Updates",
    "resolve_jv_validation": "Resolve JV Validation Findings",
    "resolve_ap_duplicate_invoice": "Resolve Duplicate NC Invoices",
    "resolve_ap_prepayment": "Check Prepaid Order Invoices",
}


def task_type_label(task_type: str) -> str:
    """guide_view.task_type_label."""
    if task_type in TASK_TYPE_LABELS:
        return TASK_TYPE_LABELS[task_type]
    verb, _, rest = (task_type or "").partition("_")
    if rest in PROCESS_LABELS:
        return f"{verb.capitalize()} {PROCESS_LABELS[rest]}"
    return " ".join(w.capitalize() for w in (task_type or "").split("_") if w) or "Task"


# ── app/models/assistant_saved_question.py, app/core/po_facts.py ─────────────

MAX_SAVED_QUESTIONS = 10
PASSED_MATCHING = ("matched", "paid", "partially_paid")

# ── app/api/v1/gr.py ─────────────────────────────────────────────────────────

SERVICE_GR_PO_STATUSES = ("approved", "issued", "partially_received")
PHYSICAL_GR_PO_STATUSES = ("issued", "partially_received")

# ── app/services/document_chain.py ───────────────────────────────────────────

CHAIN_DOC_TYPES = ("pr", "po", "gr", "invoice", "pa", "agreement")

DOC_TYPE_ENTITY = {
    "pr": "purchase_request", "po": "purchase_order", "gr": "goods_receipt",
    "invoice": "invoice", "pa": "payment_application", "agreement": "purchase_agreement",
}

PREFIX_TYPES = {
    "PR": "pr", "PO": "po", "GR": "gr", "INV": "invoice", "PA": "pa",
    "AGR": "agreement",
}

STATUS_LABELS: dict[str, dict[str, str]] = {
    "gr": {
        "pending_ack": "Pending Ack.",
        "collection_pending": "Collection Pending",
        "collected": "Collected",
        "confirmed": "Confirmed",
        "discrepancy": "Discrepancy",
        "rejected": "Rejected",
        "cancelled": "Cancelled",
    },
    "invoice": {
        "unmatched": "Unmatched",
        "matched": "Matched",
        "exception": "Exception",
        "match_review": "Pending Review",
        "approved": "Approved",
        "partially_paid": "Partially Paid",
        "paid": "Paid",
    },
    "pa": {
        "draft": "Draft",
        "submitted": "Submitted",
        "in_review": "In Review",
        "approved": "Approved",
        "processed": "Processed",
        "returned": "Returned",
        "rejected": "Rejected",
        "cancelled": "Cancelled",
    },
    "po": {
        "draft": "Draft",
        "submitted": "Submitted",
        "pending_approval": "Pending Approval",
        "approved": "Approved",
        "issued": "Issued",
        "partially_received": "Partially Received",
        "fully_received": "Fully Received",
        "cancelled": "Cancelled",
        "closed": "Closed",
        "nc_milk": "Milk / NC",
        "nc_pending": "NC Pending Approval",
    },
}


def status_label(doc_type: str, status: str | None) -> str | None:
    if status is None:
        return None
    return STATUS_LABELS.get(doc_type, {}).get(status) or status.replace("_", " ").title()


# ── app/services/workflow_view.py ────────────────────────────────────────────

WORKFLOW_DOC_TYPES = ("pr", "po", "pa")
WORKFLOW_NUMBER_ATTR = {"pr": "number", "po": "number", "pa": "pa_number"}

# ── app/services/report_lineage.py, doc_type_guide.py, po_action_check.py ────

REPORT_LINEAGE_REPORTS = ("budget_plan_vs_actual",)
DOC_TYPE_GUIDE_KINDS = ("pr", "po", "gr", "pa", "invoice", "agreement")
PO_ACTIONS = ("create_pa", "create_gr", "submit_signoff")

# ── app/services/rule_facts.py ───────────────────────────────────────────────
# Sentences a reply may not carry once the prepayment caps say the opposite.

CANNOT_PREPAY_PATTERNS = (
    r"不(可以|能|支持|允许)\S{0,6}(预付|建)", r"无法\S{0,6}(预付|建)",
    # "不需要先设置" says the opposite, and 应该? also took the 应 of 供应商 (found 26/11).
    r"(?<![不无])(?<!不用)(?<!不是)(?<!并非)(?<!不一定)(?<!未必)(需要|必须|得先|应该|应当)先?\S{0,12}(设置|设定|配置|填写?)",
    r"没有\S{0,6}预付(款)?(政策|策略|条款)",
    r"\b(cannot|can't|can not|not be able to|not allowed to)\b[^.]{0,30}\bprepa",
    r"(?<!not )(?<!n't )(?<!no )\b(must|needs? to|has to|have to)\b[^.]{0,20}\bset\b",
    r"\bno prepayment (policy|terms)\b",
)
CAN_PREPAY_PATTERNS = (
    r"(?<!不)(?<!不能)(可以|能够?)\S{0,6}(预付|建)", r"\bcan be (prepaid|created)\b",
)
