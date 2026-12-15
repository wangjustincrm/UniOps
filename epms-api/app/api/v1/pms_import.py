"""Admin endpoints for the legacy-PMS → EPMS import (manual trigger only).

All routes require the ``admin_panel`` permission (Access Control Matrix).
The actual work runs in a background task (see services.pms_import_runner);
the UI polls /status and /runs.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.config import settings
from app.core.deps import CurrentUserPayload, SessionDep, require_permission
from app.crud.signatories import resolve_user_names
from app.services import pms_import_runner as runner

router = APIRouter(prefix="/pms-import", tags=["pms-import"])

AdminDep = Annotated[dict, Depends(require_permission("admin_panel"))]


class RunRequest(BaseModel):
    # full = import everything (new docs only); incremental = sync docs changed
    # since the last committed sync (header-level update + new docs).
    phase: Literal["full", "incremental", "attachments"] = "incremental"
    dry_run: bool = True


def _as_user_id(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def _with_operator_names(db, runs: list[dict]) -> list[dict]:
    """UI-USER-001: the operator is shown by full name. Runs started before
    ISS-0420 stored the user's id; those are named here. A name, an email or
    an unknown id is left as it is."""
    ids = [uid for r in runs if (uid := _as_user_id(r.get("triggered_by")))]
    if not ids:
        return runs
    names = await resolve_user_names(db, ids)
    for r in runs:
        uid = _as_user_id(r.get("triggered_by"))
        if uid in names:
            r["triggered_by"] = names[uid]
    return runs


@router.get("/config")
async def get_config(_: AdminDep) -> dict:
    """Surface SharePoint config (no secrets) + last incremental-sync watermark."""
    from scripts.import_pms import state
    return {
        "sharepoint_configured": bool(settings.SP_USER and settings.SP_PASSWORD),
        "site": settings.SP_SITE,
        "user": settings.SP_USER or None,
        "last_sync": state.get_last_sync(),
    }


@router.get("/status")
async def get_status(db: SessionDep, _: AdminDep) -> dict:
    current = runner.current_run()
    if current is not None:
        current = (await _with_operator_names(db, [current]))[0]
    return {"current": current}


@router.get("/runs")
async def list_runs(db: SessionDep, _: AdminDep) -> dict:
    return {"runs": await _with_operator_names(db, runner.list_runs())}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, db: SessionDep, _: AdminDep) -> dict:
    run = runner.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return (await _with_operator_names(db, [run]))[0]


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: RunRequest, payload: CurrentUserPayload, db: SessionDep, _: AdminDep) -> dict:
    # The access token carries the user id, not the name: store the full name
    # so the history needs no lookup (UI-USER-001, ISS-0420).
    uid = _as_user_id(payload.get("sub"))
    name = (await resolve_user_names(db, [uid])).get(uid) if uid else None
    triggered_by = name or payload.get("email") or payload.get("sub") or "admin"
    try:
        return runner.start_run(body.phase, body.dry_run, triggered_by)
    except runner.SyncBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
