"""EPMS's own answers for the assistant — the data side of the port (split step 3.4,
2 of 3, 2026-11-24).

Everything the assistant asks for besides a controlled query: a document's gates
and approval progress, the chain around it, the caller's inbox, a rule with its
current settings ... Each is served by name to `assistant_port`, takes plain
arguments and returns plain data. No wording: that is the brain's.

An answer marked `remote=True` can also be asked over HTTP by any signed-in user
(POST /assistant-data/answer/{name}), so it must be safe by itself: it trusts
nothing in its arguments about who is asking, checks what the caller may see, and
its arguments are type-checked. Without the mark it is only ever called in this
process, by a brain that has already done the checking (or it waits for step 3.7).

What belongs to another module (the production plan, the budget ...) is served
here only until that module serves it itself (step 3.7).
"""
import datetime as dt
import functools
import inspect
import logging
import uuid
from dataclasses import dataclass
from typing import Annotated, Any, Awaitable, Callable, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, create_model
from sqlalchemy import select
import sqlalchemy as sa

from app.core.access_scope import is_pr_visible
from app.models.pr import PurchaseRequest
from app.services import controlled_query as cq
from app.services import document_chain

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Caller:
    """Who is asking, and the session to read with."""
    db: Any
    scope: dict | None = None
    user: dict | None = None
    token: str | None = None

    @property
    def user_id(self) -> uuid.UUID | None:
        sub = (self.user or {}).get("sub")
        return uuid.UUID(str(sub)) if sub else None

    def may(self, key: str) -> bool:
        return bool(((self.scope or {}).get("perms") or {}).get(key, False))


SERVED: dict[str, Callable[..., Awaitable[Any]]] = {}


# What an argument over HTTP may be. Lengths are generous and only there so nobody
# can send a megabyte where a document number belongs.
Number = Annotated[str, Field(max_length=64)]
Text = Annotated[str, Field(max_length=4000)]
Ids = Annotated[list[Annotated[str, Field(max_length=80)]], Field(max_length=100)]
DocType = Annotated[str, Field(max_length=40)]


def arguments(fn) -> type[BaseModel]:
    """The arguments of a served function (all but the caller), as a model that
    refuses anything extra or of another type."""
    fields: dict[str, Any] = {}
    for p in list(inspect.signature(fn).parameters.values())[1:]:
        if p.annotation is inspect.Parameter.empty:
            raise TypeError(f"{fn.__name__}: {p.name} needs a type to be asked remotely")
        fields[p.name] = (p.annotation, ... if p.default is inspect.Parameter.empty else p.default)
    return create_model(f"{fn.__name__}_arguments", __config__=ConfigDict(extra="forbid", strict=False), **fields)


def serves(name: str, scoped: bool = True, remote: bool = False):
    """`scoped=False`: needs nothing of what the caller may see, so it is not worked out.
    `remote=True`: also an endpoint for any signed-in user (see the module docstring)."""
    def register(fn):
        if name in SERVED:
            raise ValueError(f"{name!r} is served twice")
        fn.scoped, fn.remote = scoped, remote
        fn.arguments = arguments(fn) if remote else None
        SERVED[name] = fn
        return fn
    return register


# ── Moved from the brain, unchanged ──────────────────────────────────────────

async def _rows(db, scope, query: dict) -> list[dict]:
    try:
        out = await cq.execute(db, query, scope)
    except cq.QueryRejected:  # pragma: no cover — the queries below are fixed
        log.exception("answer_facts | fixed query rejected | %s", query)
        return []
    return [] if out.get("denied") else out.get("rows") or []


async def _resolve_pr(db, scope, number: str | None, context: dict | None):
    """Find the PR the question is about, honouring visibility.

    A document this caller cannot see resolves to nothing — the same answer as a
    document that does not exist. Telling someone their colleague's PR is
    blocked on a missing vendor leaks both its existence and its state.
    """
    if number:
        pr = (await db.execute(select(PurchaseRequest).where(
            PurchaseRequest.number == number.strip()))).scalar_one_or_none()
    elif context and context.get("doc_type") == "pr" and context.get("doc_id"):
        try:
            pr_id = uuid.UUID(context["doc_id"])
        except ValueError:
            return None
        pr = (await db.execute(select(PurchaseRequest).where(
            PurchaseRequest.id == pr_id))).scalar_one_or_none()
    else:
        return None

    if pr is None or not await is_pr_visible(db, pr.id, scope):
        return None
    return pr


async def prepayment_cap_facts(db, scope, names: list[str]) -> dict | None:
    """The prepayment cap that applies to each vendor: its own Max Prepayment %
    or, without one, the system cap (app.core.prepayment_cap.effective_cap).
    None when none of the vendors is visible."""
    from app.core.prepayment_cap import effective_cap

    rows = await _rows(db, scope, {"entity": "vendor", "select": ["name", "max_prepayment_pct"],
                                   "where": [{"field": "name", "op": "in", "value": names}]})
    if not rows:
        return None
    from app.api.v1.pa import _get_prepayment_config
    system = (await _get_prepayment_config(db)).max_prepayment_pct
    vendors = []
    for r in rows:
        cap, source = effective_cap(r.get("max_prepayment_pct"), system)
        vendors.append({"name": r.get("name"), "max_prepayment_pct": r.get("max_prepayment_pct"),
                        "effective_cap": str(cap), "source": source})
    return {"system_cap_pct": str(system), "vendors": vendors}


async def payment_facts(db, scope, pa_number: str) -> dict | None:
    """A PA's payment as Finance recorded it: date, account, net paid, and the
    remittance advice sent for it. Account and remittance need View Finance
    (the Finance → Payments pages); without it they are reported as such."""
    from sqlalchemy import select

    from app.core.access_scope import is_pa_visible
    from app.models.pa import PaymentApplication

    pa = (await db.execute(select(PaymentApplication).where(
        PaymentApplication.pa_number == pa_number))).scalar_one_or_none()
    if pa is None or not await is_pa_visible(db, pa, scope):
        return None
    out = {"pa_number": pa.pa_number, "status": pa.status,
           "paid_on": pa.paid_at.date().isoformat() if pa.paid_at else None}
    if pa.status not in ("processed", "paid"):
        return out
    if not (scope.get("perms") or {}).get("view_finance", False):
        out["finance"] = "needs_view_finance"
        return out
    payments = await _rows(db, scope, {
        "entity": "payment_record",
        "select": ["payment_date", "bank_account.name", "bank_account.account_masked",
                   "payment_method", "amount", "credit_applied", "currency"],
        "where": [{"field": "pa_number", "op": "eq", "value": pa.pa_number}]})
    out["payments"] = payments
    out["remittance"] = await _remittance(db, pa.pa_number)
    return out


async def _remittance(db, pa_number: str) -> list[dict] | None:
    """The remittance advice log (finance-api payment_remittance_notifications)
    for this PA's payment records. None when the log cannot be read."""
    import sqlalchemy as sa

    try:
        async with db.begin_nested():
            rows = (await db.execute(sa.text(
                "SELECT n.status, n.email, n.party_name, n.sent_at, n.error"
                "  FROM payment_remittance_notifications n"
                "  JOIN payment_records p ON n.payment_record_ids @> to_jsonb(ARRAY[p.id::text])"
                " WHERE p.pa_number = :pa AND n.recipient_kind = 'vendor'"
                " ORDER BY n.sent_at NULLS LAST"), {"pa": pa_number})).mappings().all()
    except Exception:  # noqa: BLE001 — a missing log is "cannot see it", not an error
        log.info("answer_facts | remittance log not readable", exc_info=True)
        return None
    return [{"status": r["status"], "email": r["email"], "party_name": r["party_name"],
             "sent_at": cq._serialise(r["sent_at"]), "error": r["error"]} for r in rows]


async def placement_facts(db, scope, number: str) -> dict | None:
    """How a PO was placed: its placement record and its latest issue event.
    None when the caller cannot see the PO (or it does not exist)."""
    from sqlalchemy import select

    from app.crud.current_step import role_label
    from app.models.approval import ApprovalEvent
    from app.models.user import User

    po, _why = await document_chain.find(db, scope, "po", number)
    if po is None:
        return None
    event = (await db.execute(
        select(ApprovalEvent, User.full_name)
        .outerjoin(User, User.id == ApprovalEvent.actor_id)
        .where(ApprovalEvent.document_type == "po", ApprovalEvent.document_id == po.id,
               ApprovalEvent.action == "issue")
        .order_by(ApprovalEvent.created_at.desc()).limit(1))).first()
    issuer_name, issuer_role_label, issue_event_at = None, None, None
    if event is not None:
        issuer_name = event[1]
        issuer_role_label = role_label(event[0].actor_role) if event[0].actor_role else None
        issue_event_at = event[0].created_at.isoformat() if event[0].created_at else None
    return {"found": True, "number": po.number, "status": po.status,
            "method": po.place_order_method, "email_to": po.place_order_email_to,
            "reference": po.place_order_reference,
            "placed_at": po.placed_at.isoformat() if po.placed_at else None,
            "issue_event_at": issue_event_at, "issued": event is not None,
            "issuer_name": issuer_name, "issuer_role_label": issuer_role_label}


async def vendor_names_in_facts(db, message: str) -> list[str]:
    """Vendor names written in the message: a credit's vendor first, else one
    of the vendor master. Longest first, so "Amazon Canada" beats "Amazon".
    A facts function: names only."""
    text = (message or "").lower()
    found: list[str] = []
    for sql in ("SELECT DISTINCT vendor_name AS n FROM vendor_credits",
                "SELECT name AS n FROM business_partners WHERE is_supplier"):
        try:
            async with db.begin_nested():
                names = (await db.execute(sa.text(
                    f"SELECT n FROM ({sql}) s WHERE length(n) >= 3 "
                    "AND strpos(:m, lower(n)) > 0 ORDER BY length(n) DESC"),
                    {"m": text})).scalars().all()
        except Exception:  # noqa: BLE001 — a table finance owns may be absent
            log.info("fact_replies | vendor names not readable", exc_info=True)
            continue
        if names:
            found = list(names)
            break
    return found[:1]


async def pa_brief_facts(db, scope, number: str) -> dict | None:
    """The PA in a credit question: who, how much, and whether it is paid.
    None when the caller cannot see it (or it does not exist)."""
    pa, _why = await document_chain.find(db, scope, "pa", number)
    if pa is None:
        return None
    return {"found": True, "pa_number": pa.pa_number, "vendor_name": pa.vendor_name,
            "currency": pa.currency,
            "payment_amount": None if pa.payment_amount is None else str(pa.payment_amount),
            "status": pa.status,
            "status_label": document_chain.STATUS_LABELS.get("pa", {}).get(pa.status) or pa.status,
            "paid": pa.status in ("processed", "paid") or pa.paid_at is not None}


async def unmatch_facts(db, scope: dict, number: str) -> dict:
    """What decides whether this invoice can be unmatched: the two checks the
    Unmatch button runs (invoices._guard_unmatch → crud gr_unlink_blocker),
    the payment checks Unmatch Agreement runs, and the PA that holds it."""
    from app.crud import invoice as invoice_crud

    inv, _why = await document_chain.find(db, scope, "invoice", number)
    if inv is None:
        return {"found": False, "number": number}
    blocker = await invoice_crud.gr_unlink_blocker(db, inv)
    holding = await invoice_crud._invoice_referenced_by_active_pa(db, inv.id)
    holding_pa = None
    if holding is not None:
        seen = await document_chain.summary(db, scope, "pa", holding.pa_number)
        # That a PA holds it is said; which one, only to those who may see it.
        holding_pa = {"number": holding.pa_number if seen else None,
                      "status_label": document_chain._label("pa", holding.status) if seen else None,
                      "visible": seen is not None}
    pay = None
    if blocker is not None and blocker.code == "agreement":
        # Only Unmatch Agreement runs payment_blocker; read it only then.
        pay = await invoice_crud.payment_blocker(db, inv)
    return {
        "found": True, "number": number, "ref": inv.internal_ref,
        "status": inv.status, "status_label": document_chain._label("invoice", inv.status),
        "match_route": inv.match_route, "agreement_number": inv.agreement_number,
        "po_number": inv.po_number, "has_po": inv.po_id is not None,
        "gr_unlink_blocked": blocker is not None,
        "gr_unlink_blocker": blocker.code if blocker is not None else None,
        "payment_blocked": pay is not None,
        "payment_blocker": pay.code if pay is not None else None,
        "holding_pa": holding_pa,
    }


async def due_date_facts(db, scope: dict, number: str) -> dict:
    """The invoice's two dates and the days between them."""
    inv, _why = await document_chain.find(db, scope, "invoice", number)
    if inv is None:
        return {"found": False, "number": number}
    return {"found": True, "number": number, "ref": inv.internal_ref,
            "invoice_date": inv.invoice_date.isoformat(), "due_date": inv.due_date.isoformat(),
            "days": (inv.due_date - inv.invoice_date).days}


# ── Served ───────────────────────────────────────────────────────────────────

@serves("schema", scoped=False)
async def _schema(c: Caller):
    from app.api.v1.assistant_query import assistant_schema

    return await assistant_schema(c.db, c.user)


@serves("page_document", remote=True)
async def _page_document(c: Caller, doc_type: DocType | None, doc_id: Number | None):
    from app.services import page_document

    return await page_document.resolve(c.db, c.scope, doc_type, doc_id)


@serves("caller", scoped=False, remote=True)
async def _caller(c: Caller):
    from app.services import caller_view

    return await caller_view.describe(c.db, c.user)


@serves("marked", scoped=False)
async def _marked(c: Caller):
    """The caller's own marked questions. Never someone else's: no argument."""
    from app.services import marked_view

    return await marked_view.my_marked(c.db, c.user_id) if c.user_id else []


@serves("gate", remote=True)
async def _gate(c: Caller, number: Number | None, context: dict | None):
    """The PR the question is about and what its gates say. None: no such PR
    for this caller."""
    from app.api.v1.assistant_preflight import preflight

    pr = await _resolve_pr(c.db, c.scope, number, context)
    if pr is None:
        return None
    # The same endpoint the UI would call: both halves of the gates, all of them
    # evaluated rather than stopping at the first.
    result = await preflight(doc_type="pr", doc_id=str(pr.id), db=c.db, user=c.user,
                             token=c.token, action="submit")
    return {"number": pr.number, "result": result}


@serves("workflow", remote=True)
async def _workflow(c: Caller, doc_type: DocType, number: Number | None, ctx_id: Number | None,
                    number_only: bool):
    """The document and, unless only its number is wanted, its chain and
    history. None: no such document for this caller."""
    from app.services import workflow_view

    doc = await workflow_view.resolve(c.db, c.scope, doc_type, number, ctx_id)
    if doc is None:
        return None
    if number_only:
        return {"number": getattr(doc, "pa_number", None) or getattr(doc, "number")}
    return {"view": await workflow_view.build(c.db, doc_type, doc, c.token)}


@serves("po_check", remote=True)
async def _po_check(c: Caller, number: Number | None, ctx_id: Number | None, action: DocType):
    """The PO and what its checks say. None: no such PO for this caller."""
    from app.services import po_action_check, workflow_view

    po = await workflow_view.resolve(c.db, c.scope, "po", number, ctx_id)
    if po is None:
        return None
    return {"number": po.number,
            "result": await po_action_check.check(c.db, c.user, po, action, c.token)}


@serves("chain", remote=True)
async def _chain(c: Caller, doc_type: DocType, number: Number):
    """The chain around one document, how many documents are in it, and the open
    tasks on exactly those documents — the ones the caller may see."""
    if doc_type not in document_chain.SUPPORTED:
        raise LookupError(f"no chain for {doc_type!r}")
    chain = await document_chain.build(c.db, c.scope, doc_type, number)
    if not chain["found"]:
        return {"chain": chain, "documents": 0, "tasks": []}
    return {"chain": chain, "documents": document_chain.count_documents(chain),
            "tasks": await _open_tasks(c.db, _chain_numbers(chain))}


@serves("summary", remote=True)
async def _summary(c: Caller, doc_type: DocType, number: Number):
    if doc_type not in document_chain.SUPPORTED:
        raise LookupError(f"no summary for {doc_type!r}")
    return await document_chain.summary(c.db, c.scope, doc_type, number)


def _chain_numbers(chain: dict) -> list[str]:
    """The numbers of the documents in a chain the caller was shown."""
    out = []
    pr = chain.get("purchase_request") or {}
    if pr.get("number"):
        out.append(pr["number"])
    for branch in (chain.get("orders") or []) + (chain.get("agreements") or []):
        for key in ("purchase_order", "agreement"):
            if (branch.get(key) or {}).get("number"):
                out.append(branch[key]["number"])
        for layer in ("goods_receipts", "invoices", "payment_applications"):
            out += [i["number"] for i in (branch.get(layer) or {}).get("items") or []
                    if i.get("number")]
    return out


async def _open_tasks(db, numbers: list[str]) -> list[dict]:
    """Open tasks on these documents: type, document, role, who holds it. Not
    served by itself: it would answer for any document number."""
    from app.models.task import Task
    from app.models.user import User

    if not numbers:
        return []
    rows = (await db.execute(
        select(Task, User.full_name)
        .outerjoin(User, User.id == Task.assigned_user_id)
        .where(Task.document_number.in_(numbers), Task.is_completed.is_(False))
        .order_by(Task.created_at))).all()
    return [{"type": task.type, "document": task.document_number,
             "assigned_role": task.assigned_role, "name": name} for task, name in rows]


@serves("inbox", scoped=False, remote=True)
async def _inbox(c: Caller):
    """The caller's open tasks: what the EPMS Task Inbox lists, by its own
    filter, other modules' tasks apart (ISS-0011), and their counts."""
    from app.services import guide_view

    mine = await guide_view.my_tasks((c.user or {}).get("role", ""), c.user_id) if c.user_id else []
    tasks, elsewhere = guide_view.split_epms_inbox(mine)
    return {"tasks": tasks, "elsewhere": elsewhere,
            "summary": guide_view.task_summary(tasks, elsewhere)}


@serves("plan")
async def _plan(c: Caller, material, month, week):
    """The plan lines asked about, each with its derivation.

    Gated on the same permission as every other MRP entity — this reads plan
    rows, and reaching them through an explanation rather than a query does not
    make them less restricted.
    """
    from app.services import plan_view

    if not c.may("mrp.report.view"):
        return {"denied": True}
    lines = await plan_view.find_lines(c.db, material=material, month=month, week=week)
    return {"explained": [plan_view.explain(row) for row in lines]}


@serves("producible")
async def _producible(c: Caller, product, exclude):
    """How many of a product the material on hand would support.

    Gated on mrp.report.view — the same permission as every other MRP entity.
    This reads recipes and warehouse stock, and reaching them through a
    calculation rather than a query does not make them less restricted.
    """
    from app.services import producible_view

    if not c.may("mrp.report.view"):
        return {"denied": True}
    if not product:
        return {"no_product": True}
    try:
        result = await producible_view.how_many_can_we_make(c.db, product, set(exclude))
    except producible_view.AmbiguousRecipe as exc:
        # Refused rather than resolved — see the exception's own docstring.
        return {"ambiguous": {"product": exc.product, "options": list(exc.options)}}
    return {"result": result}


@serves("receiving", remote=True)
async def _receiving(c: Caller, date_from: Number | None, date_to: Number | None):
    """The Receiving Report's window totals, from its own crud, and how many
    lines it lists."""
    from app.crud import gr_report as gr_report_crud

    if not c.may("view_gr"):
        return {"denied": True}
    frm = dt.date.fromisoformat(date_from) if date_from else None
    to = dt.date.fromisoformat(date_to) if date_to else None
    _, total, summary, _ = await gr_report_crud.receiving_rows(
        c.db, date_from=frm, date_to=to, po_ids_subq=c.scope["gr_po_subq"],
        page=1, page_size=1)
    return {"total": total,
            "result": {"period": {"from": frm.isoformat() if frm else None,
                                  "to": to.isoformat() if to else None},
                       "lines": summary.lines, "receipts": summary.receipts,
                       "orders": summary.orders, "avg_lead_days": summary.avg_lead_days}}


@serves("dashboard", scoped=False, remote=True)
async def _dashboard(c: Caller):
    """The asker's own dashboard cards, from the Dashboard page's own code, and
    what some of them really are (a fixed label, always 0, not FY)."""
    from app.crud import dashboard as dash_crud
    from app.services import rule_registry

    board = await dash_crud.build(c.db, c.user.get("role", "requester"), c.user_id,
                                  user=c.user, token=c.token)
    return {
        "role": board.role,
        "kpis": [{"title": k.title, "value": k.value,
                  **({"subtitle": k.subtitle} if k.subtitle else {})} for k in board.kpis],
        **({"users_by_role": [{"role": r.role, "count": r.count} for r in board.users_by_role]}
           if board.users_by_role else {}),
        "rules": rule_registry.static_rules("dashboard") + [
            r for r in rule_registry.static_rules("tasks") if r["id"] == "tasks_have_no_due_date"],
    }


@serves("budget_variance")
async def _budget_variance(c: Caller, fiscal_year, through_month):
    from app.services import budget_variance

    return await budget_variance.build(c.db, c.scope, fiscal_year=fiscal_year,
                                       through_month=through_month, token=c.token)


@serves("account_balance")
async def _account_balance(c: Caller, fiscal_year, cost_center, account_code):
    from app.services import budget_variance

    return await budget_variance.account_balance(
        c.db, c.scope, fiscal_year=fiscal_year, cost_center=cost_center,
        account_code=account_code, token=c.token)


@serves("report_lineage")
async def _report_lineage(c: Caller, report):
    from app.services import report_lineage

    return await report_lineage.build(c.db, report, (c.scope or {}).get("perms", {}), c.token)


@serves("modules", scoped=False, remote=True)
async def _modules(c: Caller):
    from app.services import doc_type_guide

    return doc_type_guide.modules()


@serves("doc_types", scoped=False, remote=True)
async def _doc_types(c: Caller, doc_type: DocType):
    """The guide to one kind of document, its derived rules filled."""
    from app.services import doc_type_guide, rule_registry

    guide = doc_type_guide.build(doc_type)
    # Derived rules carry {placeholders} until filled from the live system.
    guide["rules"], missing = await rule_registry.resolve(guide["rules"], c.db)
    if missing:
        guide["unavailable"] = missing
    return guide


@serves("process", scoped=False, remote=True)
async def _process(c: Caller, doc_type: DocType):
    from app.services import guide_view

    # It becomes part of a URL of the approval engine. cfm: an OA custom form.
    if doc_type not in (*guide_view.SUPPORTED_PROCESSES, "cfm"):
        raise LookupError(f"no approval process {doc_type!r}")
    return await guide_view.process_steps(doc_type, c.token)


@serves("rules", scoped=False, remote=True)
async def _rules(c: Caller, areas: Ids):
    from app.services import rule_registry

    return await rule_registry.build(areas, c.db, c.token)


@serves("rule_says", scoped=False, remote=True)
async def _rule_says(c: Caller, rule_ids: Ids, lang: Literal["en", "zh"]):
    from app.services import rule_registry

    return await rule_registry.say(rule_ids, lang, c.db)


@functools.lru_cache(maxsize=None)
def derivable() -> frozenset[str]:
    """The facts a rule card or a verdict names (`derive:`) — and nothing else in
    rule_facts, which also holds the helper that reads the whole company config."""
    from app.services import rule_registry

    out: set[str] = set()
    for path in sorted(rule_registry.RULES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in (*(doc.get("rules") or ()), *(doc.get("verdicts") or ())):
            if item.get("derive"):
                out.add(item["derive"])
    return frozenset(out)


@serves("rule_values", scoped=False, remote=True)
async def _rule_values(c: Caller, name: DocType):
    from app.services import rule_registry

    if name not in derivable():
        raise LookupError(f"no rule derives {name!r}")
    return await rule_registry._derived_values(name, c.db)


@serves("rules_filled", scoped=False, remote=True)
async def _rules_filled(c: Caller, ids: Ids):
    """These cards' answers with their settings filled in, and the ids whose
    settings could not be read. The text is the card's own, never the caller's."""
    from app.services import rule_registry

    return await rule_registry.resolve(
        [{"id": i, "answer": " ".join(rule_registry.card(i)["answer"].split())} for i in ids], c.db)


@serves("po_match", remote=True)
async def _po_match(c: Caller, number: Number):
    from app.services import po_match_view

    return await po_match_view.compare(c.db, c.scope, number)


@serves("prepayment_caps", remote=True)
async def _prepayment_caps(c: Caller, names: Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=100)]):
    return await prepayment_cap_facts(c.db, c.scope, names)


@serves("payment")
async def _payment(c: Caller, number):
    return await payment_facts(c.db, c.scope, number)


@serves("placement", remote=True)
async def _placement(c: Caller, number: Number):
    return await placement_facts(c.db, c.scope, number)


@serves("vendor_names", scoped=False, remote=True)
async def _vendor_names(c: Caller, message: Text):
    return await vendor_names_in_facts(c.db, message)


@serves("pa_brief", remote=True)
async def _pa_brief(c: Caller, number: Number):
    return await pa_brief_facts(c.db, c.scope, number)


@serves("unmatch", remote=True)
async def _unmatch(c: Caller, number: Number):
    return await unmatch_facts(c.db, c.scope, number)


@serves("due_date", remote=True)
async def _due_date(c: Caller, number: Number):
    return await due_date_facts(c.db, c.scope, number)


@serves("record_usage", scoped=False)
async def _record_usage(c: Caller, user_id, stage, model, usage):
    """What one model call cost, on a session of its own (see
    assistant_llm.record_usage for why). Never remote: it writes."""
    from app.db.session import AsyncSessionLocal
    from app.models.assistant_usage import AssistantUsage

    async with AsyncSessionLocal() as own:
        own.add(AssistantUsage(
            user_id=uuid.UUID(user_id) if user_id else None, stage=stage, model=model,
            input_tokens=usage.get("input_tokens", 0) or 0,
            output_tokens=usage.get("output_tokens", 0) or 0,
            cache_read_tokens=usage.get("cache_read_input_tokens", 0) or 0,
        ))
        await own.commit()
