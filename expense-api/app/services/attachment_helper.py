"""Shared helpers for file upload/download via file-api (port 8005)."""
import logging
import uuid

import httpx
from fastapi import HTTPException
from fastapi.responses import Response

from app.core.config import settings
from app.services.service_token import mint_service_token

log = logging.getLogger(__name__)

# PORTAL.md FILE-001. file-api decides (ALLOWED_CONTENT_TYPES); this is the list
# as told to the person whose file was refused.
FILE_TYPE_REFUSED = (
    "This file type is not accepted. Accepted: PDF; images (PNG, JPEG, GIF, WebP, HEIC); "
    "Excel (XLSX, XLS); Word (DOCX, DOC); CSV; plain text; saved emails (.msg, .eml)."
)


class FileTypeRefused(RuntimeError):
    """file-api does not store this kind of file. The message is for the user."""


async def upload_to_file_server(
    data: bytes,
    filename: str,
    content_type: str,
    doc_type: str,
    doc_id: uuid.UUID,
    bearer_token: str,
    service: str = "oa",
) -> uuid.UUID:
    """Upload bytes to file-api. Returns the file UUID (storage_key).

    Raises RuntimeError with a message written for the user (ISS-0404); what
    file-api answered goes to the log.
    """
    url = f"{settings.file_server_url}/files"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            params={"doc_type": doc_type, "doc_id": str(doc_id), "service": service},
            files={"file": (filename, data, content_type)},
            headers={"Authorization": f"Bearer {bearer_token}"},
        )
    if resp.status_code == 415:
        raise FileTypeRefused(FILE_TYPE_REFUSED)
    if not resp.is_success:
        log.error("file-api refused an upload for %s %s: %s %s",
                  doc_type, doc_id, resp.status_code, resp.text[:200])
        raise RuntimeError("The file could not be stored on the file server. Please try again, "
                           "or contact IT if it keeps happening.")
    return uuid.UUID(resp.json()["id"])


async def proxy_download(storage_key: uuid.UUID, bearer_token: str) -> Response:
    """Proxy a file from file-api back to the client.

    The caller has already checked the user may see this document. file-api is
    called with this service's own token (ISS-0312); `bearer_token` is kept in
    the signature for existing callers but is no longer sent.
    """
    url = f"{settings.file_server_url}/files/{storage_key}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {mint_service_token()}"})
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="File not found on storage server")
    if not resp.is_success:
        raise HTTPException(status_code=502, detail=f"File server error {resp.status_code}")
    content_type = resp.headers.get("content-type", "application/octet-stream")
    disposition = resp.headers.get("content-disposition", "")
    return Response(
        content=resp.content,
        media_type=content_type,
        headers={"Content-Disposition": disposition} if disposition else {},
    )


async def delete_from_file_server(storage_key: uuid.UUID, bearer_token: str) -> None:
    """Soft-delete a file from file-api (marks is_deleted=True, removes from disk).

    Called with this service's own token (ISS-0312); file-api only lets the
    service that stored the file ("oa") delete it. `bearer_token` is kept in the
    signature for existing callers but is no longer sent.
    """
    url = f"{settings.file_server_url}/files/{storage_key}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.delete(url, headers={"Authorization": f"Bearer {mint_service_token()}"})
