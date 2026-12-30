"""Purchase Order endpoints."""
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from sqlalchemy import select

from app.core.authz import require_permission
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.access_scope import build_scope
from app.services import approval_client as approval_client
from app.services.budget_client import ensure_known_budget_code
from app.services.approval_client import delegate_action
from app.crud import po as po_crud
from app.crud._list_order import sort_clauses
from app.crud import vendor as vendor_crud
from app.crud import gr as gr_crud
from app.crud import po_fee as po_fee_crud
from app.crud.current_step import enrich_current_step
from app.crud.pr_owner import get_pr_owner_id
from app.models.admin_audit_log import AdminAuditLog
from app.models.user import User

from app.models.pr import PurchaseRequest
from app.schemas.po import PlaceOrderRequest, PoActionRequest, PoCreate, PoImportedDetailsUpdate, PoListResponse, PoResponse, PoUpdate, ResendPoEmailRequest
from app.schemas.pr import ApprovalEventResponse
from app.schemas.reminder import ReminderResponse
from app.services.manual_reminder import remind_document

router = APIRouter(prefix="/po", tags=["purchase-orders"])

PoWriteDep = Annotated[dict, Depends(require_permission("epms.po.write"))]
PoEditImportedDep = Annotated[dict, Depends(require_permission("epms.po.edit_imported"))]


@router.get("", response_model=PoListResponse)
async def list_pos(
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
    status: str | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    pr_id: uuid.UUID | None = Query(default=None),
    pr_type: int | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    is_prepaid: bool | None = Query(default=None),
    mine: bool = False,
    search: str | None = Query(default=None),
    # Only POs whose vendor email was not sent (ISS-0386).
    email_not_sent: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, le=200),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    sort_clauses(sort, dir, po_crud.SORTABLE, ())   # unknown key → 422, before any work
    scope = await build_scope(db, user)
    # Access Control Matrix gate — return empty when view_po is disabled.
    if not scope["perms"].get("view_po", False):
        return {"items": [], "total": 0}
    po_subq = scope["po_subq"]
    created_by = uuid.UUID(user["sub"]) if mine else None

    items, total = await po_crud.get_all(
        db, status=status, vendor_id=vendor_id, pr_id=pr_id,
        pr_type=pr_type, department_id=department_id, is_prepaid=is_prepaid,
        created_by=created_by, search=search, email_not_sent=email_not_sent,
        po_ids_subq=po_subq,
        page=page, page_size=page_size, sort=sort, dir=dir,
    )
    await enrich_current_step(db, "po", items, token)
    unpaid_invoice_po_ids: set[uuid.UUID] = set()
    # Map each listed PO's linked PR to its requester (PR.created_by) so the
    # frontend can scope actions like PA creation to the requester's own POs.
    # Resolved here in batch because pr_requester_id is not a column on the PO.
    pr_requester_map: dict[uuid.UUID, uuid.UUID] = {}
    pr_department_map: dict[uuid.UUID, uuid.UUID | None] = {}
    fee_status_map: dict[uuid.UUID, str] = {}
    if items:
        listed_ids = [po.id for po in items]
        # "Has an invoice a new payment could actually settle" — unpaid AND not
        # already claimed by a live PA, counting both the invoice header link
        # and line allocations (one invoice can pay several POs). The single
        # definition lives in crud.po so GET /po/{id} below answers identically;
        # the PA create page's PO picker and the PO page's Create PA button both
        # gate on this flag, and they must not be able to disagree.
        unpaid_invoice_po_ids = await po_crud.payable_invoice_po_ids(db, listed_ids)
        claimed_po_ids = await po_crud.all_invoices_claimed_po_ids(db, listed_ids)
        fee_status_map = await po_fee_crud.fee_status_for_pos(db, items)

        pr_ids = [po.pr_id for po in items if po.pr_id is not None]
        if pr_ids:
            pr_rows = await db.execute(
                select(PurchaseRequest.id, PurchaseRequest.created_by,
                       PurchaseRequest.department_id).where(
                    PurchaseRequest.id.in_(pr_ids)
                )
            )
            for pid, cby, dept in pr_rows.all():
                pr_requester_map[pid] = cby
                pr_department_map[pid] = dept
    po_responses = []
    for po in items:
        data = PoResponse.model_validate(po).model_dump()
        data["has_unpaid_invoice"] = po.id in unpaid_invoice_po_ids
        data["invoices_all_claimed"] = po.id in claimed_po_ids
        data["fee_status"] = fee_status_map.get(po.id)
        data["pr_requester_id"] = pr_requester_map.get(po.pr_id) if po.pr_id else None
        data["pr_department_id"] = pr_department_map.get(po.pr_id) if po.pr_id else None
        po_responses.append(data)
    return {"items": po_responses, "total": total}


def _refuse_inactive_vendor(vendor) -> None:
    """VND-002 / PO-006: an Inactive vendor cannot be chosen on a new PO, and a
    PO cannot be submitted while its vendor is Inactive (ISS-0267). The PR's
    Create PO pre-fills whatever vendor the PR had, even one deactivated while
    the PR was in approval, so the form alone cannot keep it out."""
    if vendor is not None and not vendor.is_active:
        raise HTTPException(
            status_code=409,
            detail=f"Vendor {vendor.name} is inactive. Choose another vendor.",
        )


@router.post("", response_model=PoResponse, status_code=status.HTTP_201_CREATED)
async def create_po(body: PoCreate, db: SessionDep, user: PoWriteDep, token: BearerToken):
    vendor = await vendor_crud.get_by_id(db, body.vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    _refuse_inactive_vendor(vendor)
    await ensure_known_budget_code(token, body.budget_code)
    return await po_crud.create(
        db, body,
        vendor_code=vendor.code,
        vendor_name=vendor.name,
        created_by=uuid.UUID(user["sub"]),
        vendor_payment_terms=vendor.payment_terms,
    )


@router.get("/{po_id}", response_model=PoResponse)
async def get_po(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload, token: BearerToken):
    from app.core.access_scope import is_po_visible
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    scope = await build_scope(db, user)
    if not await is_po_visible(db, po_id, scope):
        raise HTTPException(status_code=404, detail="PO not found")
    # Who the current approval step is waiting on — see get_pr (ISS-0085).
    await enrich_current_step(db, "po", [po], token)
    # Resolve the linked PR's requester so the frontend can gate GR creation on the
    # actual requester identity (not the PO creator / not a generic role).
    data = PoResponse.model_validate(po).model_dump()
    # A PO without its own terms (older, NC-mirrored) shows the vendor's.
    if po.payment_terms is None:
        vendor = await vendor_crud.get_by_id(db, po.vendor_id)
        data["vendor_payment_terms"] = vendor.payment_terms if vendor else None
    data["pr_requester_id"] = await gr_crud.get_pr_requester_id(db, po.pr_id)
    # And its service OWNER — the identity POST /gr actually admits on a
    # service/project PO. The two are the same person unless a service PR named
    # someone else, and the PO page's Create GR button must follow the gate, not
    # the requester label (an owner shown no button is an owner who received the
    # reminder and cannot act on it).
    data["pr_owner_id"] = await get_pr_owner_id(db, po.pr_id)
    data["pr_department_id"] = await po_crud.pr_department_id(db, po.pr_id)
    # Computed here too, not just on the list: the PO page's Create PA button
    # gates on it, and it used to re-derive its own version client-side from the
    # PO's invoices — which drifted the moment the list-side rule changed.
    data["has_unpaid_invoice"] = po_id in await po_crud.payable_invoice_po_ids(db, [po_id])
    data["invoices_all_claimed"] = po_id in await po_crud.all_invoices_claimed_po_ids(db, [po_id])
    data["has_invoice"] = await po_crud.has_any_invoice(db, po_id)
    data["fee_status"] = (await po_fee_crud.fee_status_for_pos(db, [po])).get(po_id)
    return data


@router.get("/{po_id}/fee-status")
async def get_po_fee_status(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """The Freight & Customs panel: per arrival, which freight / customs
    invoices are linked, against what the PO's Incoterms say is expected."""
    from app.core.access_scope import is_po_visible
    po = await po_crud.get_by_id(db, po_id)
    if po is None or not await is_po_visible(db, po_id, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="PO not found")
    return await po_fee_crud.fee_detail_for_po(db, po)


@router.patch("/{po_id}", response_model=PoResponse)
async def update_po(po_id: uuid.UUID, body: PoUpdate, db: SessionDep, user: PoWriteDep, token: BearerToken):
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    if po.status not in ("draft", "returned"):
        raise HTTPException(status_code=409, detail=f"Cannot edit PO in status '{po.status}'")
    # PoUpdate is a partial: None means "not sent", so an unrelated PATCH is not
    # forced to re-prove a code it never touched.
    if body.budget_code is not None:
        await ensure_known_budget_code(token, body.budget_code)

    vendor_code = vendor_name = None
    if body.vendor_id is not None:
        vendor = await vendor_crud.get_by_id(db, body.vendor_id)
        if vendor is None:
            raise HTTPException(status_code=404, detail="Vendor not found")
        # The edit form re-sends the current vendor on every save: only a
        # CHANGE to an Inactive vendor is refused here (VND-002); keeping one
        # is caught at submit (PO-006).
        if vendor.id != po.vendor_id:
            _refuse_inactive_vendor(vendor)
        vendor_code = vendor.code
        vendor_name = vendor.name

    return await po_crud.update(db, po, body, vendor_code=vendor_code, vendor_name=vendor_name)


@router.patch("/{po_id}/imported-details", response_model=PoResponse)
async def update_imported_details(
    po_id: uuid.UUID, body: PoImportedDetailsUpdate, db: SessionDep, user: PoEditImportedDep,
):
    """Fill in buyer-supplied detail on an NC-imported PO.

    Deliberately separate from PATCH /po/{po_id}. That endpoint accepts a new
    vendor_id, a new currency and a full replacement line_items list (crud.update
    deletes and rebuilds the lines), so relaxing its draft/returned status gate
    for NC POs would hand anyone holding epms.po.write the ability to rewrite the
    money on an order already in the invoice/payment flow. Here the request model
    itself makes those fields unreachable.
    """
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    if po.source != "nc":
        raise HTTPException(
            status_code=409, detail="Only NC-imported POs can be edited here")
    # No status gate. Everything this endpoint writes is detail the ERP has no
    # column for, and the sync will not overwrite it (writer.upsert drops those
    # columns once buyer_edited_at is set), so a later NC change cannot collide
    # with it — and a closed or in-approval order gets asked about its Incoterms
    # just as often as an open one.
    #
    # tax_rate is the exception, and is guarded on evidence rather than status:
    # changing it re-derives tax_amount and total off the same subtotal, which
    # on a PO an invoice already points at moves the very figure the 3-way
    # variance was measured against. Guarded on the VALUE changing, not on the
    # key being present — the edit form re-sends the current rate on every CAD
    # save, so rejecting on presence would make an invoiced CAD order unsavable.
    _fields = body.model_fields_set
    rate_moves = ("tax_rate" in _fields and body.tax_rate is not None
                  and body.tax_rate != po.tax_rate)
    # Buyer-added lines carry money too — adding, editing or removing one moves
    # the same subtotal the rate does, and also changes which lines an invoice
    # could be allocated across. Same evidence, same refusal. Compared by
    # CONTENT for the same reason as the rate: the form re-sends the whole
    # manual set on every save.
    lines_move = ("manual_lines" in _fields and body.manual_lines is not None
                  and po_crud.manual_lines_changed(po, body.manual_lines))
    if (rate_moves or lines_move) and await po_crud.has_any_invoice(db, po_id):
        what = "Tax rate" if rate_moves else "Added line items"
        raise HTTPException(
            status_code=409,
            detail=f"{what} cannot be changed once an invoice has been raised "
                   "against this PO. Every other field is still editable.",
        )

    # Incoterms: a code must exist in Incoterms Settings and be active (an
    # inactive one may stay on a PO that already has it), and a raw-material
    # order cannot be saved without one — it decides whether the PO expects
    # freight / customs invoices (crud.po_fee).
    if "incoterms_code" in _fields:
        body.incoterms_code = (body.incoterms_code or "").strip().upper() or None
        if body.incoterms_code is not None and body.incoterms_code != po.incoterms_code:
            from app.crud import config as config_crud
            term = po_fee_crud.term_for(
                body.incoterms_code,
                po_fee_crud.effective_terms(await config_crud.get_or_create(db)))
            if term is None or not term.get("active", True):
                raise HTTPException(
                    status_code=422,
                    detail=f"Incoterms {body.incoterms_code} is not an active code in Incoterms Settings.")
    final_code = body.incoterms_code if "incoterms_code" in _fields else po.incoterms_code
    if final_code is None and po_fee_crud.is_raw_material_po(po):
        raise HTTPException(
            status_code=422,
            detail="Incoterms is required on a raw-material / packaging order — it decides "
                   "whether freight and customs invoices are expected.")

    try:
        po, before, after = await po_crud.update_imported_details(db, po, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if after:
        # The token carries no email, so the entry named nobody (ISS-0384).
        actor_id = uuid.UUID(user["sub"])
        actor_email = (await db.execute(
            select(User.email).where(User.id == actor_id))).scalar_one_or_none() or ""
        db.add(AdminAuditLog(
            actor_id=actor_id,
            actor_email=actor_email,
            action="edit",
            system="epms",
            entity="po",
            record_id=po.id,
            record_number=po.number,
            before=before,
            after=after,
        ))
        await db.flush()
    return po


async def _generate_po_pdf_background(
    po_id: uuid.UUID, po_number: str, token: str, *, replace: bool = False,
) -> None:
    """Generate and attach the approved-PO PDF using a fresh DB session (PRD §3.4).

    `replace=True` re-renders over an existing attachment. Used when a sign-off
    completes: the PDF has to be rebuilt to carry the signatures, and the
    default skip-if-present would otherwise leave the signed PO showing the
    unsigned document forever.
    """
    import asyncio
    import logging
    from app.services.pdf_po import generate_po_pdf, po_pdf_date
    from app.models.po import PurchaseOrder
    from app.models.po_attachment import PoAttachment
    from app.models.config import CompanyConfig
    from app.models.user import User
    from app.core.access_scope import role_holder_ids
    from app.services.attachment_helper import upload_to_file_server
    from app.db.session import AsyncSessionLocal
    from sqlalchemy import select as sa_select

    log = logging.getLogger(__name__)
    try:
        async with AsyncSessionLocal() as fresh_db:
            po_row = (await fresh_db.execute(
                sa_select(PurchaseOrder).where(PurchaseOrder.id == po_id)
            )).scalar_one_or_none()
            if po_row is None:
                return
            cfg = (await fresh_db.execute(sa_select(CompanyConfig).limit(1))).scalar_one_or_none()
            company_name = cfg.name if cfg else "EPMS"

            existing = (await fresh_db.execute(
                sa_select(PoAttachment).where(
                    PoAttachment.po_id == po_id,
                    PoAttachment.filename == f"{po_number}.pdf",
                )
            )).scalar_one_or_none()
            if existing and not replace:
                return

            # Type 1 POs carry a signature block naming the OPM as our
            # company's signatory. role_holder_ids counts a PRIMARY (users.role)
            # or ADDITIONAL (identity's user_roles) "opm" role, active users
            # only. Leave the name blank unless exactly one holder is found —
            # never print an arbitrarily-chosen name on a vendor-facing document.
            signatory_name = None
            if po_row.type == 1:
                opm_holders = (await role_holder_ids(fresh_db, codes=("opm",))).get("opm", set())
                if len(opm_holders) == 1:
                    signatory_name = (await fresh_db.execute(
                        sa_select(User.full_name).where(User.id == next(iter(opm_holders)))
                    )).scalar_one_or_none()

            # Signatures captured during sign-off, resolved here because
            # generate_po_pdf runs in an executor with no DB session (same
            # reason signatory_name is passed in — see crud/signatories.py).
            signatures = [
                {"sig_slot": sig.sig_slot, "signer_name": sig.signer_name,
                 "signature_image": sig.signature_image}
                for sig in sorted(po_row.signoff_signatures, key=lambda s: s.step_idx)
            ]

            # ISS-0236: the PO's own date, resolved here for the same reason.
            po_date = await po_pdf_date(fresh_db, po_row)

            loop = asyncio.get_event_loop()
            pdf_bytes = await loop.run_in_executor(
                None, generate_po_pdf, po_row, company_name,
                cfg.pdf_templates if cfg else None,
                cfg.logo_data_url if cfg else None,
                signatory_name,
                signatures,
                cfg.delivery_address if cfg else None,
                po_date,
            )
            storage_key = await upload_to_file_server(
                pdf_bytes, f"{po_number}.pdf", "application/pdf", "po", po_id, token,
            )
            if existing is not None:
                await fresh_db.delete(existing)
                await fresh_db.flush()
            fresh_db.add(PoAttachment(
                po_id=po_id, filename=f"{po_number}.pdf",
                content_type="application/pdf", file_size=len(pdf_bytes),
                storage_key=storage_key,
            ))
            await fresh_db.commit()
            log.info("PO PDF uploaded to file server for %s (key=%s)", po_number, storage_key)
    except Exception:
        log.warning("PO PDF generation failed for %s", po_id, exc_info=True)


@router.post("/{po_id}/action", response_model=PoResponse)
async def po_action(
    po_id: uuid.UUID,
    body: PoActionRequest,
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
):
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    if body.action.lower() == "submit" and po.vendor_id is not None:
        _refuse_inactive_vendor(await vendor_crud.get_by_id(db, po.vendor_id))
    try:
        await delegate_action("po", str(po_id), body.action, body.comment, token,
                              expected_step=body.expected_step)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    await db.refresh(po)
    if po.status == "approved":
        from app.core.background import spawn
        spawn(_generate_po_pdf_background(po_id, po.number, token), name=f"po_pdf:{po.number}")

    # New tasks need no notify call: app/tasks/task_notifier.py picks up every
    # un-notified task and applies the admin's per-type policy.
    return po


# Why a vendor email did not go out when its PO PDF is missing (ISS-0386).
PO_PDF_NOT_ATTACHED = "PO PDF could not be attached"


async def _send_po_email(db, po, to: str, cc: str | None, subject: str, body: str) -> str | None:
    """Send the PO email to the vendor with the PO PDF attached (PT-004).

    Returns None when it went out, else why not. Never sent without the PDF:
    PT-004 says the PDF is always attached, so a PO whose PDF cannot be found
    or read is "not sent" (PO_PDF_NOT_ATTACHED) and can be resent once the PDF
    is there (ISS-0386). Shared by Place Order and Resend Email."""
    from app.crud import config as config_crud
    from app.models.po_attachment import PoAttachment
    from app.services.email import send_email
    import logging as _logging
    cfg = await config_crud.get_or_create(db)
    # PO-to-vendor SMTP profile (po_smtp_*) with per-field fallback to
    # the internal task-notification profile (smtp_*). Allows an admin
    # to override only the From address while still relaying through
    # the same server, if desired.
    smtp = {
        "smtp_host":     cfg.po_smtp_host     if cfg.po_smtp_host     is not None else cfg.smtp_host,
        "smtp_port":     cfg.po_smtp_port     if cfg.po_smtp_port     is not None else cfg.smtp_port,
        "smtp_user":     cfg.po_smtp_user     if cfg.po_smtp_user     is not None else cfg.smtp_user,
        "smtp_password": cfg.po_smtp_password if cfg.po_smtp_password is not None else cfg.smtp_password,
        "smtp_use_tls":  cfg.po_smtp_use_tls  if cfg.po_smtp_use_tls  is not None else cfg.smtp_use_tls,
        "smtp_from":     cfg.po_smtp_from     if cfg.po_smtp_from     is not None else cfg.smtp_from,
    }
    # Fetch the PO PDF attachment and include it in the email
    attachments: list[tuple[str, bytes, str]] = []
    pdf_filename = f"{po.number}.pdf"
    pdf_row = (await db.execute(
        select(PoAttachment).where(
            PoAttachment.po_id == po.id,
            PoAttachment.filename == pdf_filename,
        )
    )).scalar_one_or_none()
    if pdf_row:
        try:
            if pdf_row.storage_key:
                import httpx
                from app.core.config import settings as _settings
                from app.services.service_token import mint_service_token
                # file-api serves files to a service token only (ISS-0312).
                async with httpx.AsyncClient(timeout=20.0) as _client:
                    _resp = await _client.get(
                        f"{_settings.FILE_SERVER_URL}/files/{pdf_row.storage_key}",
                        headers={"Authorization": f"Bearer {mint_service_token()}"},
                    )
                if _resp.is_success:
                    attachments.append((pdf_filename, _resp.content, "application/pdf"))
            elif pdf_row.file_data:
                attachments.append((pdf_filename, pdf_row.file_data, "application/pdf"))
        except Exception as _exc:
            _logging.getLogger(__name__).warning(
                "Could not fetch PO PDF for email attachment (%s): %s", po.number, _exc
            )
    if not attachments:
        _logging.getLogger(__name__).warning("PO email not sent for %s: no PO PDF to attach", po.number)
        return PO_PDF_NOT_ATTACHED
    try:
        html_body = body.replace("\n", "<br>")
        await send_email(to, subject, html_body, cc=cc or None, **smtp, attachments=attachments)
    except Exception as exc:
        _logging.getLogger(__name__).warning("PO email send failed for %s: %s", po.number, exc)
        return f"The mail server did not send it: {str(exc) or type(exc).__name__}"[:255]
    return None


async def _lock_po(db, po) -> None:
    """Lock the PO row and re-read its state before an email can go out
    (ISS-0436): a second Place Order / Resend for the same PO waits here and
    then sees the first one's result, so a refused request never contacts the
    vendor."""
    from app.models.po import PurchaseOrder
    await db.execute(select(PurchaseOrder.id).where(PurchaseOrder.id == po.id).with_for_update())
    await db.refresh(po, attribute_names=["status", "place_order_method", "vendor_email_failed_at"])


@router.post("/{po_id}/place-order", response_model=PoResponse)
async def place_order(
    po_id: uuid.UUID,
    body: PlaceOrderRequest,
    db: SessionDep,
    user: PoWriteDep,
    token: BearerToken,
):
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    # ISS-0436: checked BEFORE the email, not only in po_crud.place_order after it.
    await _lock_po(db, po)
    if po.status != "approved":
        raise HTTPException(status_code=409, detail=f"Cannot place order for PO in status '{po.status}'")

    # Fetch vendor contact email for the audit trail / email send
    vendor = await vendor_crud.get_by_id(db, po.vendor_id)
    vendor_email = vendor.contact_email if vendor else None

    # Whether the PO email went out; None for an online order (ISS-0386).
    email_sent: bool | None = None
    email_error: str | None = None
    if body.method == "email":
        if not body.to and not vendor_email:
            raise HTTPException(
                status_code=422,
                detail="Vendor has no contact email. Add one in Vendor Master before using email placement.",
            )
        # Send the email using the body provided by the frontend (already rendered from template)
        if body.to and body.subject and body.body:
            email_error = await _send_po_email(db, po, body.to, body.cc, body.subject, body.body)
        else:
            email_error = "The email had no subject or text"
        # Non-blocking: still mark as issued even if the email did not go out
        # (PT-005); the PO keeps the reason and the page offers Resend Email.
        email_sent = email_error is None

    try:
        po = await po_crud.place_order(
            db, po, body,
            actor_id=uuid.UUID(user["sub"]),
            actor_role=user.get("role", ""),
            vendor_email=vendor_email,
            email_sent=email_sent,
            email_error=email_error,
        )
        po.place_order_email_sent = email_sent   # transient, read by PoResponse
        return po
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{po_id}/resend-email", response_model=PoResponse)
async def resend_po_email(
    po_id: uuid.UUID,
    body: ResendPoEmailRequest,
    db: SessionDep,
    user: PoWriteDep,
):
    """Resend Email (ISS-0386): the PO email again, with the PO PDF, on an order
    placed by email that is not cancelled or closed. Same permission as Place
    Order. Sent: the "not sent" mark is cleared and History says so. Not sent:
    the mark stays with the new reason, and the answer says so
    (place_order_email_sent False) — the try is not an error."""
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    await _lock_po(db, po)   # ISS-0436: a double click cannot mail twice
    if po.place_order_method != "email" or po.status in po_crud.RESEND_EMAIL_CLOSED_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Resend Email is only for an order placed by email that is not cancelled or closed",
        )
    if po.vendor_email_failed_at is None:
        # Only a PO whose vendor email did not go out (ISS-0386, Cassie
        # 15/12/2026): no second copy of a sent PO by mistake.
        raise HTTPException(
            status_code=409,
            detail="The PO email was already sent to the vendor; Resend Email is only for an email that was not sent",
        )
    email_error = await _send_po_email(db, po, body.to, body.cc, body.subject, body.body)
    po = await po_crud.record_resent_email(
        db, po, body.to, email_error,
        actor_id=uuid.UUID(user["sub"]),
        actor_role=user.get("role", ""),
    )
    po.place_order_email_sent = email_error is None   # transient, read by PoResponse
    return po


@router.post("/{po_id}/remind", response_model=ReminderResponse)
async def remind_po_approver(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """Nudge whoever holds this PO's open approval task.

    Backs the "Send reminder" link under the current step of the Approval
    Timeline — see remind_pr_approver in pr.py for why there is no role gate.
    """
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found")
    return await remind_document(
        db, document_type="po", document_id=po_id, actor_id=uuid.UUID(user["sub"]),
    )


async def _require_po_in_scope(db, user: dict, po_id: uuid.UUID) -> None:
    """404 unless the PO exists and the caller may open it — the same two
    checks as GET /po/{id} (ISS-0311, EPMS.md §1.3: outside the scope 404,
    never 403)."""
    from app.core.access_scope import is_po_visible
    if await po_crud.get_by_id(db, po_id) is None:
        raise HTTPException(status_code=404, detail="PO not found")
    if not await is_po_visible(db, po_id, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="PO not found")


@router.get("/{po_id}/events", response_model=list[ApprovalEventResponse])
async def po_approval_events(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    # The approval history (with its comments) belongs to the PO (ISS-0311).
    await _require_po_in_scope(db, user, po_id)
    return await po_crud.get_approval_events(db, po_id)


@router.get("/{po_id}/workflow-steps")
async def po_workflow_steps(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload,
                            token: BearerToken):
    # Checked before asking the approval engine (ISS-0311).
    await _require_po_in_scope(db, user, po_id)
    try:
        return await approval_client.get_workflow_steps("po", str(po_id), token)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
