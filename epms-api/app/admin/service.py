"""Generic CRUD + audit over registered entities."""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import ARRAY, JSON, Enum, String, cast, func, or_, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.po_number import regenerate_and_cascade
from app.admin.recompute import PA_CHARGE_FIELDS, pa_lines_total, recompute_header, recompute_pa_header_only
from app.admin.registry import REGISTRY, EntitySpec
from app.admin.resolvers import get_resolver
from app.crud.agreement_schedule import reassign_open_confirm_tasks
from app.crud.gr import resync_po_received_qty, sync_po_receipt_status
from app.crud.invoice import _apply_gr_selection
from app.crud.pr import reassign_open_receipt_tasks
from app.models.admin_audit_log import AdminAuditLog
from app.models.approval import ApprovalEvent
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.vendor import Vendor
from app.services import approval_client

# Entities whose documents run through the approval engine.
APPROVAL_STATE_ENTITIES = ("pr", "po", "pa", "agreement")

# Fallback engine doc_type when a document has no workflow history yet to read it from.
_DEFAULT_DOC_TYPE = {"pr": "pr", "po": "po", "pa": "pa", "agreement": "agr"}

# The engine only issues approve tasks for documents in these statuses
# (approval-api engine._resync_document); anything else is terminal to it.
_TASK_ISSUING_STATUSES = ("submitted", "in_review")


def _spec(entity: str) -> EntitySpec:
    spec = REGISTRY.get(entity)
    if spec is None:
        raise ValueError(f"Unknown entity '{entity}'")
    return spec


class UnknownSortKey(Exception):
    """?sort= named a column this entity's list does not offer -> HTTP 422."""


def _sort_expr(model, name: str):
    """ORDER BY expression for one list column, or None when it cannot sort.

    Only real mapped columns qualify — list_columns is free text in the
    registry, and this lookup is the SQL-injection boundary for ?sort=.
    Text sorts case-insensitively ("amazon" with "Amazon"); an enum by its
    label (a PG enum would otherwise order by declaration position);
    JSON/array columns are not sortable."""
    col = sa_inspect(model).columns.get(name)
    if col is None:
        return None
    attr = getattr(model, name)
    t = col.type
    if isinstance(t, (JSON, ARRAY)):
        return None
    if isinstance(t, Enum):            # Enum subclasses String: check it first
        return func.lower(cast(attr, String))
    if isinstance(t, String):          # Text is a String too
        return func.lower(func.nullif(func.trim(attr), ""))   # trimmed; blank = empty
    return attr


# entity -> {list column -> ORDER BY expression}. Built once from the registry,
# so the list page can only ever sort by a column it actually shows.
SORTABLE: dict[str, dict] = {
    key: {c: e for c in spec.schema.list_columns
          if (e := _sort_expr(spec.model, c)) is not None}
    for key, spec in REGISTRY.items()
}


def _serialize(spec: EntitySpec, row) -> dict:
    out: dict = {"id": str(getattr(row, "id"))}
    for f in spec.schema.fields:
        if f.name == "source_requester_id":
            continue   # virtual — resolved on demand, not a column
        v = getattr(row, f.name, None)
        if isinstance(v, (datetime, date)):
            v = v.isoformat()
        elif isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, uuid.UUID):
            v = str(v)
        out[f.name] = v
    return out


def _coerce(field_type: str, value):
    if value is None:
        return None
    if field_type == "decimal":
        return Decimal(str(value))
    if field_type == "number":
        return int(value)
    if field_type == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes", "t", "on")
    if field_type == "date":
        return date.fromisoformat(value) if isinstance(value, str) else value
    if field_type == "datetime":
        return datetime.fromisoformat(value) if isinstance(value, str) else value
    return value


async def list_records(db: AsyncSession, entity: str, *, page: int, page_size: int,
                       search: str | None, sort: str | None = None,
                       dir: str = "asc") -> tuple[list[dict], int]:
    spec = _spec(entity)
    model = spec.model
    if sort is not None and sort not in SORTABLE[entity]:
        raise UnknownSortKey(f"'{entity}' cannot be sorted by {sort!r}")
    stmt = select(model)
    if search and spec.schema.search_fields:
        clauses = [getattr(model, f).ilike(f"%{search}%") for f in spec.schema.search_fields]
        stmt = stmt.where(or_(*clauses))
    total = int((await db.execute(
        select(func.count()).select_from(stmt.subquery())
    )).scalar_one())
    if sort is None:
        col, _, direction = spec.schema.order_by.partition(" ")
        order = getattr(model, col)
        stmt = stmt.order_by(order.desc() if direction.lower() == "desc" else order.asc())
    else:
        expr = SORTABLE[entity][sort]
        expr = expr.asc() if dir == "asc" else expr.desc()
        # NULLs last both ways (PG DESC puts them first); id keeps pages stable.
        stmt = stmt.order_by(expr.nulls_last(), model.id.asc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize(spec, r) for r in rows], total


def _serialize_child(child, li) -> dict:
    out = {"id": str(getattr(li, "id"))}
    for f in child.fields:
        v = getattr(li, f.name, None)
        if isinstance(v, (datetime, date)):
            v = v.isoformat()
        elif isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, uuid.UUID):
            v = str(v)
        out[f.name] = v
    return out


async def get_record(db: AsyncSession, entity: str, record_id: uuid.UUID) -> dict | None:
    spec = _spec(entity)
    row = (await db.execute(select(spec.model).where(spec.model.id == record_id))).scalar_one_or_none()
    if row is None:
        return None
    rec = _serialize(spec, row)
    child = spec.schema.child
    if child is not None:
        lis = (await db.execute(
            select(child.model).where(getattr(child.model, child.fk_field) == row.id)
            .order_by(child.model.sort_order.asc()))).scalars().all()
        rec["line_items"] = [_serialize_child(child, li) for li in lis]
    rec["_ref_list_labels"] = await _ref_list_labels(db, spec, rec)
    rec["_ref_labels"] = await _ref_labels(db, spec, rec)
    return rec


async def _ref_labels(db: AsyncSession, spec: EntitySpec, rec: dict) -> dict:
    """{field: label} for every single reference field that has no denormalized
    name column (the user references: Requester, PA Creator, Agreement Owner…),
    so the editor names the person instead of showing their uuid (UI-USER-001,
    ISS-0183). Display only. An id that resolves to nothing is left out and the
    editor falls back to the raw value, as before."""
    out: dict[str, str] = {}
    for f in spec.schema.fields:
        if f.type != "reference" or not f.ref_source or f.ref_name_field:
            continue
        raw = rec.get(f.name)
        if not raw:
            continue
        try:
            hit = await get_resolver(f.ref_source).fetch_by_id(db, uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            hit = None
        if hit is not None:
            out[f.name] = hit.label
    return out


async def _ref_list_labels(db: AsyncSession, spec: EntitySpec, rec: dict) -> dict:
    """{field: [{id, label}]} for every reference_list field, so the editor can
    show what is linked instead of a row of raw uuids.

    An id that resolves to nothing is labelled rather than dropped or raised on.
    That case is real and not always an error: an OA Direct PA's invoice_ids
    hold expense_invoices ids, which the `invoices` resolver cannot find by
    design (different table, different id space — see
    finance-api crud/payment_batch.py::vendor_inv_no_map). Showing it as
    unresolved tells the operator what they are looking at; hiding it would let
    a Save silently drop a link that other services still read.
    """
    out: dict[str, list[dict]] = {}
    for f in spec.schema.fields:
        if f.type != "reference_list" or not f.ref_source:
            continue
        resolver = get_resolver(f.ref_source)
        labels: list[dict] = []
        for raw in (rec.get(f.name) or []):
            hit = None
            try:
                hit = await resolver.fetch_by_id(db, uuid.UUID(str(raw)))
            except (ValueError, TypeError):
                pass
            labels.append({"id": str(raw),
                           "label": hit.label if hit else f"{raw} — not found in {f.ref_source}"})
        out[f.name] = labels
    return out


async def _load(db: AsyncSession, spec: EntitySpec, record_id: uuid.UUID):
    row = (await db.execute(select(spec.model).where(spec.model.id == record_id))).scalar_one_or_none()
    if row is None:
        raise ValueError("Record not found")
    return row


async def _apply_reference(db, spec, row, field, value):
    """Set an FK reference field + sync its denormalized name column. Returns the
    resolved label (for audit) or raises ValueError if the id is unknown."""
    if value in (None, ""):
        raise ValueError(f"Field '{field.name}' is a required reference and cannot be cleared")
    rid = uuid.UUID(str(value))
    hit = await get_resolver(field.ref_source).fetch_by_id(db, rid)
    if hit is None:
        raise ValueError(f"{field.ref_source} reference '{rid}' not found")
    setattr(row, field.name, rid)
    if field.ref_name_field:
        setattr(row, field.ref_name_field, hit.label)
    return hit.label


async def _apply_reference_list(db, field, row, value) -> list[str]:
    """Set a JSONB array-of-ids field from a list of ids, verifying every one of
    them resolves. Stored as a list of STRING uuids because that is what the rest
    of the codebase reads back (`for i in pa.invoice_ids: uuid.UUID(str(i))`) —
    writing raw UUID objects here would serialize differently and silently break
    those consumers. Order is preserved and duplicates collapse."""
    if value in (None, ""):
        value = []
    if isinstance(value, str):
        # A client that stringified the array (the generic text input path) still
        # has to work — the picker sends a real list.
        value = json.loads(value) if value.strip() else []
    if not isinstance(value, list):
        raise ValueError(f"Field '{field.name}' must be a list of ids")
    resolver = get_resolver(field.ref_source)
    out: list[str] = []
    for v in value:
        try:
            rid = uuid.UUID(str(v))
        except (ValueError, TypeError):
            raise ValueError(f"'{v}' is not a valid {field.ref_source} id")
        if await resolver.fetch_by_id(db, rid) is None:
            raise ValueError(f"{field.ref_source} reference '{rid}' not found")
        if str(rid) not in out:
            out.append(str(rid))
    setattr(row, field.name, out)
    return out


async def _validate_pa_invoice_links(db, pa, invoice_ids: list[str]) -> None:
    """Guard the two ways a hand-typed invoice link goes wrong.

    Both are refusals rather than warnings: this screen exists to REPAIR the
    link, and a repair that attaches the wrong invoice is worse than the empty
    array it replaced — paying the PA would then close an invoice nobody paid.

    Direct (OA) PAs are exempt from the PO check: their invoice_ids hold
    expense_invoices ids, a different table in a different id space (see
    crud/payment_batch.py::vendor_inv_no_map), so `Invoice` will not find them
    and a po_id comparison is meaningless.
    """
    if not invoice_ids:
        return
    rows = (await db.execute(
        select(Invoice).where(Invoice.id.in_([uuid.UUID(i) for i in invoice_ids]))
    )).scalars().all()
    by_id = {str(r.id): r for r in rows}

    if pa.po_id is not None:
        wrong = [f"{r.internal_ref} (on {r.po_number or 'no PO'})"
                 for r in rows if r.po_id is not None and r.po_id != pa.po_id]
        if wrong:
            raise ValueError(
                f"These invoices belong to a different PO than {pa.po_number}: "
                + ", ".join(wrong)
                + ". Correct the invoice's PO first — attaching it here would let this "
                  "PA close an invoice it does not pay."
            )

    for iid in invoice_ids:
        claimed = (await db.execute(
            select(PaymentApplication.pa_number).where(
                PaymentApplication.id != pa.id,
                PaymentApplication.status.not_in(("cancelled", "rejected")),
                PaymentApplication.invoice_ids.contains([iid]),
            )
        )).scalars().all()
        if claimed:
            ref = by_id[iid].internal_ref if iid in by_id else iid
            raise ValueError(
                f"Invoice {ref} is already linked to {', '.join(claimed)}. "
                "Two live PAs pointing at one invoice is how it gets paid twice — "
                "detach it there first if this PA is the right owner."
            )


def _line_total(qty, unit_price) -> Decimal:
    return (Decimal(str(qty)) * Decimal(str(unit_price))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _refuse_negative_qty(child, line_no: int, item: dict) -> None:
    """ISS-0381: the quantities the document's own page refuses below 0."""
    for name in child.non_negative:
        value = item.get(name)
        if value in (None, ""):
            continue
        qty = Decimal(str(value))
        if qty.is_nan() or qty < 0:
            label = next((f.label for f in child.fields if f.name == name), None) or name
            what = f" ({item['description']})" if item.get("description") else ""
            raise ValueError(f"Line {line_no}{what}: {label} must be 0 or more")


async def _apply_line_items(db, spec, row, items: list[dict]):
    """Diff the submitted line-item array against DB rows: update (has id), insert
    (no id), delete (existing id absent). line_total is recomputed server-side.
    Then recompute the header. Returns the list of resulting line dicts (for recompute)."""
    child = spec.schema.child
    if child is None:
        raise ValueError(f"'{spec.schema.key}' has no line items")
    Model = child.model
    editable = child.editable_field_names()
    existing = {li.id: li for li in (await db.execute(
        select(Model).where(getattr(Model, child.fk_field) == row.id))).scalars().all()}

    columns = Model.__table__.c
    seen: set = set()
    for idx, item in enumerate(items):
        raw_id = item.get("id")
        if not raw_id and not child.allow_add:
            raise ValueError("New line items cannot be added here — only existing lines can be edited or removed")
        qty = item.get(child.qty_field); price = item.get(child.price_field)
        if qty in (None, "") or price in (None, ""):
            raise ValueError("Each line item needs a quantity and unit price")
        _refuse_negative_qty(child, idx + 1, item)
        payload = {}
        for k, v in item.items():
            if k not in editable or k == "line_total":
                continue
            if v == "":
                # A cleared input arrives as "". On an existing line that is the
                # operator emptying the field — store NULL where the column allows
                # it (GR actual_qty: NULL is what hands the PO count back to
                # qty_received). Dropping it instead kept the old value, so a
                # nullable field could be set here but never cleared.
                if raw_id and columns[k].nullable:
                    payload[k] = None
                continue
            payload[k] = v
        payload.setdefault("sort_order", idx)
        lt = _line_total(qty, price)
        if raw_id:
            li = existing.get(uuid.UUID(str(raw_id)))
            if li is None:
                raise ValueError(f"Line item '{raw_id}' does not belong to this record")
            for k, v in payload.items():
                setattr(li, k, _coerce(child.field_type(k), v))
            li.line_total = lt
            seen.add(li.id)
        else:
            coerced = {k: _coerce(child.field_type(k), v) for k, v in payload.items()}
            db.add(Model(**{child.fk_field: row.id}, line_total=lt, **coerced))

    # delete existing rows the payload dropped
    for lid, li in existing.items():
        if lid not in seen:
            await db.delete(li)

    await db.flush()
    lines = (await db.execute(
        select(Model).where(getattr(Model, child.fk_field) == row.id))).scalars().all()
    line_dicts = [{"line_total": l.line_total} for l in lines]
    for hk, hv in recompute_header(spec.schema.key, row, line_dicts).items():
        setattr(row, hk, hv)


async def _recompute_pa_from_stored_lines(db, spec, row, *, rate_changed: bool):
    """Header recompute for a PA edit that did not touch the lines.

    With lines that add up to the stored subtotal: the same full recompute a
    line edit gets — tax is lines × rate, shipping and other charges untaxed.
    Without lines, or with lines that do not add up: the stored subtotal stands
    in (see recompute_pa_header_only). An empty array would zero 91 production
    PAs; lines that disagree with the header — a fifth of PO-route PAs, most
    often every PO line ticked on a partial payment — would silently replace
    what the PA pays with the PO's full value when only a shipping fee changed."""
    Model = spec.schema.child.model
    lines = (await db.execute(
        select(Model).where(getattr(Model, spec.schema.child.fk_field) == row.id))).scalars().all()
    line_dicts = [{"line_total": l.line_total} for l in lines]
    if lines and pa_lines_total(line_dicts) == Decimal(str(row.subtotal or 0)):
        totals = recompute_header("pa", row, line_dicts)
    else:
        totals = recompute_pa_header_only(row, rate_changed=rate_changed)
    for hk, hv in totals.items():
        setattr(row, hk, hv)


async def _refresh_invoice_gr_value(db, gr) -> int:
    """Re-derive gr_value on every invoice matched to this GR. Returns how many
    actually changed."""
    # The GR's line_items relationship was loaded before the edit; reload it so
    # _apply_gr_selection sums the lines as they are now.
    await db.refresh(gr, ["line_items"])
    invoices = (await db.execute(select(Invoice).where(or_(
        Invoice.gr_id == gr.id,
        Invoice.gr_ids.contains([str(gr.id)]),
    )))).scalars().all()
    changed = 0
    for inv in invoices:
        ids = [uuid.UUID(str(x)) for x in (inv.gr_ids or [])] or [inv.gr_id]
        old = inv.gr_value
        await _apply_gr_selection(db, inv, ids)
        if inv.gr_value != old:
            changed += 1
    return changed


async def edit_record(db: AsyncSession, entity: str, record_id: uuid.UUID, patch: dict,
                      *, actor_id: uuid.UUID, actor_email: str,
                      regenerate_po_number: bool = False,
                      accept_line_total: bool = False,
                      bearer_token: str | None = None) -> dict:
    spec = _spec(entity)
    if not spec.schema.allow_edit:
        raise ValueError(f"'{entity}' is delete-only and cannot be edited")
    row = await _load(db, spec, record_id)
    old_vendor_id = getattr(row, "vendor_id", None)
    patch = dict(patch)
    line_items = patch.pop("line_items", None)
    editable = spec.schema.editable_field_names()
    before = _serialize(spec, row)
    routing_requester_changed = False
    invoice_links_changed = False
    if entity == "pa":
        src_req = patch.pop("source_requester_id", None)
        if src_req not in (None, ""):
            po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == row.po_id))).scalar_one_or_none()
            if po is None or po.pr_id is None:
                raise ValueError("This PA has no linked source PR; source Requester cannot be changed")
            src_pr = (await db.execute(select(PurchaseRequest).where(PurchaseRequest.id == po.pr_id))).scalar_one()
            hit = await get_resolver("users").fetch_by_id(db, uuid.UUID(str(src_req)))
            if hit is None:
                raise ValueError(f"users reference '{src_req}' not found")
            src_pr.created_by = hit.id
            routing_requester_changed = True
    charges_before = {f: getattr(row, f, None) for f in PA_CHARGE_FIELDS} if entity == "pa" else {}
    for key, value in patch.items():
        if key not in editable:
            raise ValueError(f"Field '{key}' is not editable")
        fspec = spec.schema.field_spec(key)
        if fspec is not None and fspec.type == "reference":
            await _apply_reference(db, spec, row, fspec, value)
            if entity == "pr" and fspec.name == "created_by":
                routing_requester_changed = True
        elif fspec is not None and fspec.type == "reference_list":
            ids = await _apply_reference_list(db, fspec, row, value)
            if entity == "pa" and fspec.name == "invoice_ids":
                await _validate_pa_invoice_links(db, row, ids)
                # Only a PA that has already been PAID needs the writeback
                # replayed: payment ran the loops once over an array that was
                # then wrong. An unpaid PA needs nothing — its own payment will
                # do the writeback later, over the corrected array.
                invoice_links_changed = row.status in ("processed", "paid")
        else:
            setattr(row, key, _coerce(spec.schema.field_type(key), value))
    if entity == "pa" and line_items is None:
        changed = {f for f, v in charges_before.items() if getattr(row, f, None) != v}
        if changed:
            # A line edit recomputes the whole header below; a charge or rate
            # edit alone used to recompute nothing, so a shipping fee added here
            # was stored but never reached payment_amount.
            await _recompute_pa_from_stored_lines(db, spec, row, rate_changed="tax_rate" in changed)
    received_qty_resynced = 0
    if line_items is not None:
        subtotal_before = getattr(row, "subtotal", None)
        await _apply_line_items(db, spec, row, line_items)
        if entity == "pa" and row.subtotal != subtotal_before and not accept_line_total:
            # subtotal is not editable here — the lines are its only input, so a
            # line edit is a payment change. Make that explicit: fixing a typo
            # in one description on a PA whose lines never matched its header
            # would otherwise move the payment by the whole difference.
            raise ValueError(
                f"These lines total {row.subtotal}, but this PA's pre-tax amount is "
                f"{subtotal_before}. Saving would change the pre-tax amount to {row.subtotal} "
                f"and the payment to {row.payment_amount}. Adjust the lines to total "
                f"{subtotal_before}, or confirm that the line total should become the "
                "pre-tax amount."
            )
        if entity == "po":
            # received_qty is hand-editable on PO lines; the PO's receipt status is
            # derived from it, so a corrected quantity has to drag the status with
            # it or the PO advertises a receipt state its own lines contradict.
            await sync_po_receipt_status(db, row.id)
    invoices_gr_value_refreshed = 0
    if entity == "gr" and (line_items is not None
                           or before.get("status") != getattr(row, "status", None)):
        # Editing a GR here can move it into or out of crud.gr.COUNTED_GR_STATUSES,
        # but the accumulator that originally added its quantities to the PO only
        # runs on the GR workflow actions and never again. Without this, cancelling
        # a confirmed GR leaves the PO crediting itself for goods the GR no longer
        # claims — the same hole as deleting one. A line edit (qty_received /
        # actual_qty / a deleted line) moves the same sum, so it resyncs too.
        await db.flush()
        received_qty_resynced = await resync_po_received_qty(db, row.po_id)
    if entity == "gr" and line_items is not None:
        # invoices.gr_value is a snapshot of the matched GRs' line totals, taken
        # when the GR was selected (crud.invoice._apply_gr_selection) and never
        # revisited. Re-take it from the edited lines, or 3-Way Match keeps
        # comparing the invoice against the receipt as it was before the fix.
        invoices_gr_value_refreshed = await _refresh_invoice_gr_value(db, row)

    receipt_tasks_reassigned = 0
    if entity == "pr" and before.get("owner_id") != (
            str(row.owner_id) if row.owner_id is not None else None):
        # Mirrors the agreement block below, for the same reason and with the
        # same blind spot: the three creators of a receipt task resolve the PR
        # owner once, when the task is raised, and never revisit it. A service
        # PO's completion date is usually months after the PR was approved, so
        # this edit — the only write path that reaches a non-draft PR's owner —
        # is where "the owner left, give it to someone else" actually happens.
        await db.flush()
        receipt_tasks_reassigned = await reassign_open_receipt_tasks(db, row)

    confirm_tasks_reassigned = 0
    if entity == "agreement" and before.get("owner_id") != (
            str(row.owner_id) if row.owner_id is not None else None):
        # This is the ONLY write path that reaches a live agreement's owner
        # (the EPMS PATCH endpoint is fenced to draft/returned), and it is the
        # one an admin uses to fix an agreement whose periods landed on the
        # wrong person. Changing owner_id alone would not move the tasks:
        # create_confirm_task resolves the assignee once, when the period is
        # claimed, and never revisits it — so the new owner would still see no
        # Confirm button and the old assignee would keep the to-do.
        await db.flush()
        confirm_tasks_reassigned = await reassign_open_confirm_tasks(db, row)
        # Same reason for the house-account receipt hand-off.
        from app.crud import attach_receipts_task
        await attach_receipts_task.reassign_for_agreement(db, row)

    cascade = None
    if entity == "po" and regenerate_po_number:
        new_vendor_id = getattr(row, "vendor_id", None)
        if new_vendor_id is not None and str(new_vendor_id) != str(old_vendor_id):
            vendor = (await db.execute(
                select(Vendor).where(Vendor.id == new_vendor_id))).scalar_one_or_none()
            if vendor is None:
                raise ValueError("New vendor not found for PO number regeneration")
            cascade = await regenerate_and_cascade(db, row, vendor.code)

    await db.flush()
    after = _serialize(spec, row)
    if line_items is not None:
        after["_line_items_count"] = len(line_items)
    if received_qty_resynced:
        after["po_lines_received_qty_resynced"] = received_qty_resynced
    if invoices_gr_value_refreshed:
        after["invoices_gr_value_refreshed"] = invoices_gr_value_refreshed
    if confirm_tasks_reassigned:
        after["confirm_tasks_reassigned"] = confirm_tasks_reassigned
    if receipt_tasks_reassigned:
        after["receipt_tasks_reassigned"] = receipt_tasks_reassigned
    after["_routing_requester_changed"] = routing_requester_changed
    after["_invoice_links_changed"] = invoice_links_changed
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email, action="edit", system=spec.system,
        entity=entity, record_id=record_id,
        record_number=str(getattr(row, spec.schema.number_field, None)),
        before=before,
        after=after,
        cascade_summary=cascade,
    ))
    await db.flush()
    return after


async def approval_doc_type(db: AsyncSession, entity: str, record_id: uuid.UUID) -> str:
    """The engine doc_type for this document.

    NOT simply the entity key. Direct PAs share the payment_applications table with
    PO-based PAs but run a different, shorter chain under doc_type "pa_dir" — asking
    the engine about "pa" would fetch the wrong workflow and stamp any new task with
    a document_type the OA inbox never queries. The workflow history is the
    authority on which chain a document is actually running; the entity default is
    only for documents that have none yet.
    """
    for model in (Task, ApprovalEvent):
        found = (await db.execute(
            select(model.document_type).where(model.document_id == record_id).limit(1)
        )).scalar_one_or_none()
        if found:
            return found
    return _DEFAULT_DOC_TYPE[entity]


async def edit_approval_state(db: AsyncSession, entity: str, record_id: uuid.UUID, patch: dict,
                              *, actor_id: uuid.UUID, actor_email: str,
                              bearer_token: str | None = None) -> dict:
    """Manually correct a document's live approval position.

    Setting `approval_step_idx` REBUILDS the approval task at that step (the caller
    completes the rebuild by calling the engine's resync after the commit — see
    `resync_doc_type` in the result). This used to only reassign tasks that already
    existed, which meant a document with no open approve task got a new step number,
    a detail page that rendered it, and still no approval button anywhere — the
    approval UI is gated on the tasks table, not on approval_step_idx. Every one of
    those ended in a hand-written script.

    Two guards exist because the engine fails SILENTLY in both cases (it returns
    None and the panel used to report success): a step past the end of the chain,
    and a document in a status the engine will not issue tasks for.

    Passing only `assigned_role` / `assigned_user_id` keeps the original behaviour:
    reassign the open approve tasks, touch nothing else.
    """
    spec = _spec(entity)
    if entity not in APPROVAL_STATE_ENTITIES:
        raise ValueError(f"'{entity}' has no approval state")
    row = await _load(db, spec, record_id)
    before = {"approval_step_idx": getattr(row, "approval_step_idx", None),
              "status": getattr(row, "status", None)}

    resync_doc_type: str | None = None
    closed_stale = 0
    new_idx = patch.get("approval_step_idx")
    if new_idx is not None:
        new_idx = int(new_idx)
        # Status first: it is the cheaper check and needs no round trip.
        status = getattr(row, "status", None)
        if status not in _TASK_ISSUING_STATUSES:
            raise ValueError(
                f"Approval tasks are only issued for documents in "
                f"{' or '.join(_TASK_ISSUING_STATUSES)} — this one is '{status}'. "
                "Set the status on the Edit tab first, then set the step."
            )
        resync_doc_type = await approval_doc_type(db, entity, record_id)
        steps = await approval_client.get_workflow_steps(
            resync_doc_type, str(record_id), bearer_token)
        if not 0 <= new_idx < len(steps):
            chain = ", ".join(f"{i}={s.get('label') or s.get('role')}"
                              for i, s in enumerate(steps))
            raise ValueError(
                f"Step {new_idx} is out of range for this document's "
                f"{len(steps)}-step workflow. Valid steps: {chain}."
            )
        row.approval_step_idx = new_idx
        # The engine derives the true step from any OPEN approve task in preference
        # to the stored index (engine._resync_document), so leaving a stale one open
        # makes the resync "realign" the admin's new step straight back to the old
        # one. Close them so the index is the only signal left — the same thing the
        # engine itself does before reissuing (_complete_tasks → _create_approve_task).
        # Only approve% tasks: place_order / create_pa / process_pa are legitimate
        # next-step work and must survive.
        stale = (await db.execute(select(Task).where(
            Task.document_id == record_id, Task.type.like("approve%"),
            Task.is_completed.is_(False)))).scalars().all()
        now = datetime.now(timezone.utc)
        for t in stale:
            t.is_completed = True
            t.completed_at = now
        closed_stale = len(stale)

    new_role = patch.get("assigned_role")
    new_user = patch.get("assigned_user_id")
    reassigned = 0
    if (new_role is not None or new_user is not None) and resync_doc_type is None:
        reassigned = await apply_task_override(db, record_id, new_role, new_user)

    await db.flush()
    after = {"approval_step_idx": getattr(row, "approval_step_idx", None),
             "reassigned_open_tasks": reassigned,
             "closed_stale_tasks": closed_stale,
             "resync_doc_type": resync_doc_type,
             "assigned_role": new_role, "assigned_user_id": new_user}
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email, action="edit_approval_state",
        system=spec.system, entity=entity, record_id=record_id,
        record_number=str(getattr(row, spec.schema.number_field, None)),
        before=before, after=after))
    await db.flush()
    return after


async def count_open_approve_tasks(db: AsyncSession, record_id: uuid.UUID) -> int:
    """Positive evidence for the panel: an approval button exists iff this is > 0."""
    return int((await db.execute(
        select(func.count()).select_from(Task).where(
            Task.document_id == record_id, Task.type.like("approve%"),
            Task.is_completed.is_(False))
    )).scalar_one())


async def apply_task_override(db: AsyncSession, record_id: uuid.UUID,
                              role: str | None, user_id) -> int:
    """Force the open approve tasks onto a specific role / user.

    When a step change is in play this runs AFTER the engine has reissued the task,
    not before: the pre-resync tasks are the stale ones being closed, so overriding
    them there would write the admin's choice onto rows nobody will ever see.
    """
    open_tasks = (await db.execute(select(Task).where(
        Task.document_id == record_id, Task.type.like("approve%"),
        Task.is_completed.is_(False)))).scalars().all()
    for t in open_tasks:
        if role is not None:
            t.assigned_role = role
        if user_id is not None:
            t.assigned_user_id = uuid.UUID(str(user_id)) if user_id else None
    await db.flush()
    return len(open_tasks)


async def delete_preview(db: AsyncSession, entity: str, record_id: uuid.UUID) -> dict[str, int]:
    spec = _spec(entity)
    row = await _load(db, spec, record_id)
    return await spec.cascade_preview(db, row)


async def delete_record(db: AsyncSession, entity: str, record_id: uuid.UUID,
                        *, actor_id: uuid.UUID, actor_email: str) -> dict[str, int]:
    spec = _spec(entity)
    row = await _load(db, spec, record_id)
    snapshot = _serialize(spec, row)
    number = str(getattr(row, spec.schema.number_field, None))
    summary = await spec.cascade_delete(db, row)
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email, action="delete", system=spec.system,
        entity=entity, record_id=record_id, record_number=number,
        before=snapshot, after=None, cascade_summary=summary,
    ))
    await db.flush()
    return summary


async def bulk_delete(db: AsyncSession, entity: str, record_ids: list[uuid.UUID],
                      *, actor_id: uuid.UUID, actor_email: str) -> dict[str, int]:
    total: dict[str, int] = {}
    for rid in record_ids:
        summary = await delete_record(db, entity, rid, actor_id=actor_id, actor_email=actor_email)
        for k, v in summary.items():
            total[k] = total.get(k, 0) + v
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email, action="bulk_delete", system=_spec(entity).system,
        entity=entity, record_id=record_ids[0] if record_ids else uuid.uuid4(),
        record_number=f"{len(record_ids)} records", before=None, after=None, cascade_summary=total,
    ))
    await db.flush()
    return total
