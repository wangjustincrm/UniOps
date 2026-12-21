"""PR attachment endpoints."""
import asyncio
import uuid

from fastapi import APIRouter, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.core.access_scope import build_scope, is_pr_visible
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.crud.pr import get_by_id as get_pr
from app.crud.signatories import approval_signatories
from app.models.config import CompanyConfig
from app.models.pr_attachment import PrAttachment
from app.services.attachment_helper import delete_from_file_server, proxy_download, upload_to_file_server
from app.services import budget_client
from app.services.pdf_pr import generate_pr_pdf

router = APIRouter(prefix="/pr/{pr_id}/attachments", tags=["pr-attachments"])

MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB

# Statuses at/after which an approved-document PDF is meaningful (regenerate-able).
_PDF_STATUSES = {"approved"}


class AttachmentMeta(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    file_size: int
    created_at: str
    download_url: str | None = None

    model_config = {"from_attributes": True}


def _meta(att: PrAttachment) -> AttachmentMeta:
    dl_url = f"{settings.FILE_SERVER_URL}/files/{att.storage_key}" if att.storage_key else None
    return AttachmentMeta(
        id=att.id, filename=att.filename,
        content_type=att.content_type, file_size=att.file_size,
        created_at=att.created_at.isoformat(), download_url=dl_url,
    )


async def _pr_in_scope(db, user: dict, pr_id: uuid.UUID, *, creator_too: bool = False):
    """The PR, when the caller may open it — the row scope GET /pr/{id} applies
    (is_pr_visible over build_scope). EPMS.md §1.3: outside it is 404, never
    403, so existence cannot be inferred (ISS-0309). Nobody who can open the PR
    loses anything.

    ``creator_too`` (upload only) keeps the PR's own creator able to add files
    to it as before: New PR saves the PR, then uploads the files picked on the
    form, then submits. A creator whose roles do not show them their own PR
    would otherwise lose the files and the submit, which work today."""
    pr = await get_pr(db, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="PR not found")
    if creator_too and pr.created_by == uuid.UUID(user["sub"]):
        return pr
    if not await is_pr_visible(db, pr_id, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="PR not found")
    return pr


@router.get("", response_model=list[AttachmentMeta])
async def list_attachments(pr_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    await _pr_in_scope(db, user, pr_id)
    result = await db.execute(
        select(PrAttachment).where(PrAttachment.pr_id == pr_id).order_by(PrAttachment.created_at)
    )
    return [_meta(r) for r in result.scalars().all()]


@router.post("", response_model=AttachmentMeta, status_code=status.HTTP_201_CREATED)
async def upload_attachment(
    pr_id: uuid.UUID, file: UploadFile,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _pr_in_scope(db, user, pr_id, creator_too=True)
    data = await file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")

    storage_key = await upload_to_file_server(
        data, file.filename or "attachment",
        file.content_type or "application/octet-stream",
        "pr", pr_id, token,
    )
    att = PrAttachment(
        pr_id=pr_id,
        filename=file.filename or "attachment",
        content_type=file.content_type or "application/octet-stream",
        file_size=len(data),
        storage_key=storage_key,
    )
    db.add(att)
    await db.flush()
    await db.refresh(att)
    return _meta(att)


@router.post("/regenerate-pdf", response_model=AttachmentMeta)
async def regenerate_pdf(
    pr_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    """(Re)generate the approved-PR PDF and (re)attach it.

    Used to backfill the PDF on documents that reached ``approved`` without
    passing through the live approval action (e.g. PMS-imported PRs), or to
    refresh it after a template/logo change. Replaces any existing
    ``<number>.pdf`` attachment so there is exactly one auto-PDF.
    """
    pr = await _pr_in_scope(db, user, pr_id)
    if pr.status not in _PDF_STATUSES:
        raise HTTPException(status_code=409, detail="PDF is only available once the PR is approved")

    cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
    company_name = cfg.name if cfg else "EPMS"
    filename = f"{pr.number}.pdf"
    requester_name, approvals = await approval_signatories(db, "pr", pr_id, pr.created_by, token=token)
    budget_account_name = await budget_client.get_account_name(token, pr.budget_code)
    # Same resolution the approval-time generator uses, so Regenerate cannot
    # print a different owner than the original PDF did.
    from app.api.v1.pr import _owner_display_name
    owner_name = await _owner_display_name(db, pr, requester_name)
    loop = asyncio.get_event_loop()
    pdf_bytes = await loop.run_in_executor(
        None, generate_pr_pdf, pr, company_name,
        cfg.pdf_templates if cfg else None,
        cfg.logo_data_url if cfg else None,
        requester_name, approvals, budget_account_name, owner_name,
    )

    # Replace any prior auto-PDF of the same name (row + backing file).
    existing = (await db.execute(
        select(PrAttachment).where(
            PrAttachment.pr_id == pr_id,
            PrAttachment.filename == filename,
        )
    )).scalars().all()
    for att in existing:
        if att.storage_key:
            await delete_from_file_server(att.storage_key, token)
        await db.delete(att)
    await db.flush()

    storage_key = await upload_to_file_server(
        pdf_bytes, filename, "application/pdf", "pr", pr_id, token,
    )
    att = PrAttachment(
        pr_id=pr_id, filename=filename,
        content_type="application/pdf", file_size=len(pdf_bytes),
        storage_key=storage_key,
    )
    db.add(att)
    await db.flush()
    await db.refresh(att)
    return _meta(att)


@router.get("/{att_id}/download")
async def download_attachment(
    pr_id: uuid.UUID, att_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _pr_in_scope(db, user, pr_id)
    result = await db.execute(
        select(PrAttachment).where(PrAttachment.id == att_id, PrAttachment.pr_id == pr_id)
    )
    att = result.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if att.storage_key:
        return await proxy_download(att.storage_key, token)
    if att.file_data:
        return Response(
            content=att.file_data, media_type=att.content_type,
            headers={"Content-Disposition": f'attachment; filename="{att.filename}"'},
        )
    raise HTTPException(status_code=410, detail="File data unavailable")


@router.delete("/{att_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attachment(
    pr_id: uuid.UUID, att_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _pr_in_scope(db, user, pr_id)
    result = await db.execute(
        select(PrAttachment).where(PrAttachment.id == att_id, PrAttachment.pr_id == pr_id)
    )
    att = result.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if att.storage_key:
        await delete_from_file_server(att.storage_key, token)
    await db.delete(att)
    await db.flush()
