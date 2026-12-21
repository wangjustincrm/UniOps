"""GR attachment endpoints."""
import uuid

from fastapi import APIRouter, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.core.access_scope import build_scope, is_gr_visible
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.crud.gr import _attach_gr_pdf, get_by_id as get_gr
from app.models.config import CompanyConfig
from app.models.gr_attachment import GrAttachment
from app.services.attachment_helper import delete_from_file_server, proxy_download, upload_to_file_server

router = APIRouter(prefix="/gr/{gr_id}/attachments", tags=["gr-attachments"])

MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB

# Statuses at/after which the acknowledge/confirm GR PDF is meaningful
# (regenerate-able) — everything past acknowledge, short of a dead end.
_PDF_STATUSES = {"collection_pending", "collected", "confirmed", "discrepancy"}


class AttachmentMeta(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    file_size: int
    created_at: str
    download_url: str | None = None

    model_config = {"from_attributes": True}


def _meta(att: GrAttachment) -> AttachmentMeta:
    dl_url = f"{settings.FILE_SERVER_URL}/files/{att.storage_key}" if att.storage_key else None
    return AttachmentMeta(
        id=att.id, filename=att.filename,
        content_type=att.content_type, file_size=att.file_size,
        created_at=att.created_at.isoformat(), download_url=dl_url,
    )


async def _gr_in_scope(db, user: dict, gr_id: uuid.UUID):
    """The GR, when the caller may open it — the row scope GET /gr/{id} applies
    (is_gr_visible over build_scope). EPMS.md §1.3: outside it is 404, never
    403, so existence cannot be inferred (ISS-0309). Nobody who can open the GR
    loses anything. (New GR sends its files inside POST /gr, not here.)"""
    gr = await get_gr(db, gr_id)
    if gr is None or not await is_gr_visible(db, gr, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="GR not found")
    return gr


@router.get("", response_model=list[AttachmentMeta])
async def list_attachments(gr_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    await _gr_in_scope(db, user, gr_id)
    result = await db.execute(
        select(GrAttachment).where(GrAttachment.gr_id == gr_id).order_by(GrAttachment.created_at)
    )
    return [_meta(r) for r in result.scalars().all()]


@router.post("", response_model=AttachmentMeta, status_code=status.HTTP_201_CREATED)
async def upload_attachment(
    gr_id: uuid.UUID, file: UploadFile,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _gr_in_scope(db, user, gr_id)
    data = await file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")

    storage_key = await upload_to_file_server(
        data, file.filename or "attachment",
        file.content_type or "application/octet-stream",
        "gr", gr_id, token,
    )
    att = GrAttachment(
        gr_id=gr_id,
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
    gr_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    """(Re)generate the GR PDF and (re)attach it.

    Used to backfill the PDF on documents that reached ``collected``/``confirmed``
    without generating one at acknowledge/confirm time — the large majority of
    existing GRs (confirm collapsing acknowledge+confirm never called
    ``_attach_gr_pdf`` before this fix; 20/20 service and 719/771 physical GRs
    took that path) — or to refresh it after a template/logo change. Reuses
    ``_attach_gr_pdf``, which replaces any existing ``<number>.pdf`` attachment
    so there is exactly one auto-PDF.
    """
    gr = await _gr_in_scope(db, user, gr_id)
    if gr.status not in _PDF_STATUSES:
        raise HTTPException(status_code=409, detail="PDF is only available once the GR has been acknowledged")

    cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
    company_name = cfg.name if cfg else "EPMS"
    filename = f"{gr.number}.pdf"

    await _attach_gr_pdf(db, gr, company_name, token=token, cfg=cfg)
    await db.flush()

    att = (await db.execute(
        select(GrAttachment)
        .where(GrAttachment.gr_id == gr_id, GrAttachment.filename == filename)
        .order_by(GrAttachment.created_at.desc())
    )).scalars().first()
    if att is None:
        raise HTTPException(status_code=500, detail="PDF generation did not produce an attachment")
    await db.refresh(att)
    return _meta(att)


@router.get("/{att_id}/download")
async def download_attachment(
    gr_id: uuid.UUID, att_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _gr_in_scope(db, user, gr_id)
    result = await db.execute(
        select(GrAttachment).where(GrAttachment.id == att_id, GrAttachment.gr_id == gr_id)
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
    gr_id: uuid.UUID, att_id: uuid.UUID,
    db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    await _gr_in_scope(db, user, gr_id)
    result = await db.execute(
        select(GrAttachment).where(GrAttachment.id == att_id, GrAttachment.gr_id == gr_id)
    )
    att = result.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if att.storage_key:
        await delete_from_file_server(att.storage_key, token)
    await db.delete(att)
    await db.flush()
