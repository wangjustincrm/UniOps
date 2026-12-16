"""Shared helpers for attachment upload/download via file server."""
import uuid
import httpx
from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse
from app.core.config import settings
from app.services.service_token import mint_service_token


async def upload_to_file_server(
    data: bytes,
    filename: str,
    content_type: str,
    doc_type: str,
    doc_id: uuid.UUID,
    bearer_token: str,
) -> uuid.UUID:
    """Upload bytes to file server. Returns storage_key UUID."""
    url = f"{settings.FILE_SERVER_URL}/files"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            params={"doc_type": doc_type, "doc_id": str(doc_id), "service": "epms"},
            files={"file": (filename, data, content_type)},
            headers={"Authorization": f"Bearer {bearer_token}"},
        )
    if resp.status_code in (413, 415):
        # Too large / type not accepted (PORTAL.md FILE-001): the user's file,
        # so the user gets file-api's reason instead of "Internal server
        # error" (ISS-0410).
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        raise HTTPException(status_code=resp.status_code,
                            detail=detail if isinstance(detail, str) and detail
                            else f"{filename} could not be stored.")
    if not resp.is_success:
        raise RuntimeError(f"File server error {resp.status_code}: {resp.text[:200]}")
    return uuid.UUID(resp.json()["id"])


async def proxy_download(storage_key: uuid.UUID, bearer_token: str) -> StreamingResponse:
    """Stream file from file server back to client.

    The caller has already checked the user's permission. file-api only
    serves files to a service token (ISS-0312); `bearer_token` is kept so the
    signature (and the test fakes) stay the same, but is no longer sent.
    """
    url = f"{settings.FILE_SERVER_URL}/files/{storage_key}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {mint_service_token()}"})
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="File not found on storage server")
    if not resp.is_success:
        raise HTTPException(status_code=502, detail="File server error")
    content_type = resp.headers.get("content-type", "application/octet-stream")
    disposition = resp.headers.get("content-disposition", "")
    return Response(
        content=resp.content,
        media_type=content_type,
        headers={"Content-Disposition": disposition} if disposition else {},
    )


async def delete_from_file_server(storage_key: uuid.UUID, bearer_token: str) -> None:
    # Service token, as for proxy_download (ISS-0312); bearer_token kept, unused.
    url = f"{settings.FILE_SERVER_URL}/files/{storage_key}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.delete(url, headers={"Authorization": f"Bearer {mint_service_token()}"})
