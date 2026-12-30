"""HTTP client — expense-api → Approval Engine delegation."""
import logging
import time

import httpx
from app.core.config import settings

_log = logging.getLogger(__name__)


async def effective_workflow(key: str, bearer_token: str) -> list[dict]:
    """The chain the engine walks for `key` (GET /workflows/{key}): the stored
    one, or the engine's built-in default when Approval Workflows was never
    saved for it (ISS-0420). [] when the engine cannot answer — callers then
    keep their old behaviour."""
    url = f"{settings.approval_engine_url}/workflows/{key}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {bearer_token}"})
    except httpx.HTTPError as exc:
        _log.warning("outbound | service=approval-api | workflows/%s | error=%s", key, exc)
        return []
    if not resp.is_success:
        _log.info("outbound | service=approval-api | workflows/%s | status=%d", key, resp.status_code)
        return []
    try:
        return list(resp.json().get("steps") or [])
    except (ValueError, AttributeError):
        return []


async def delegate_action(
    doc_type: str,
    doc_id: str,
    action: str,
    comment: str | None,
    bearer_token: str,
    expected_step: int | None = None,
) -> dict:
    url = f"{settings.approval_engine_url}/approvals/{doc_type}/{doc_id}/action"
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={"action": action, "comment": comment, "expected_step": expected_step},
                headers={"Authorization": f"Bearer {bearer_token}"},
            )
    except httpx.ConnectError:
        dur = int((time.monotonic() - t0) * 1000)
        _log.error(
            "outbound | service=approval-api | doc_type=%s | doc_id=%s | action=%s | status=CONN_ERROR | dur=%dms"
            " — Is approval-api running on %s?",
            doc_type, doc_id, action, dur, settings.approval_engine_url,
        )
        raise RuntimeError(
            f"Approval Engine unreachable at {settings.approval_engine_url}. "
            "Is approval-api running? Run: ./check-health.sh"
        )

    dur = int((time.monotonic() - t0) * 1000)
    _log.info(
        "outbound | service=approval-api | doc_type=%s | doc_id=%s | action=%s | status=%d | dur=%dms",
        doc_type, doc_id, action, resp.status_code, dur,
    )

    if resp.status_code in (409, 422):
        detail = resp.json().get("detail", "Conflict" if resp.status_code == 409 else "Validation error")
        raise ValueError(detail)
    if resp.status_code == 404:
        raise LookupError(resp.json().get("detail", "Not found"))
    if not resp.is_success:
        _log.error(
            "outbound | service=approval-api | doc_type=%s | doc_id=%s | status=%d | body=%s",
            doc_type, doc_id, resp.status_code, resp.text[:200],
        )
        raise RuntimeError(f"Approval Engine error {resp.status_code}: {resp.text[:200]}")

    return resp.json()
