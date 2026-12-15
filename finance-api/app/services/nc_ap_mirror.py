"""When the NC payables mirror last synced, and whether it tied out (FIN-SYNC-34).

Shared by every page built on the AP mirror (AP Reconciliation, AP Subledger
Health, AP Duplicate Invoices), so the freshness and the tie-out travel WITH
the numbers rather than living on a separate admin screen nobody opens.
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.nc_ap import NcApSyncRun


async def mirror_state(db: AsyncSession) -> dict:
    """The newest successful run. `synced_at` None = never synced."""
    run = (await db.execute(
        select(NcApSyncRun).where(NcApSyncRun.status == "success")
        .order_by(NcApSyncRun.started_at.desc()).limit(1))).scalars().first()
    if run is None:
        return {"synced_at": None, "tie_out_ok": None, "stale": True}
    return {
        "synced_at": run.finished_at.isoformat() if run.finished_at else None,
        "tie_out_ok": run.tie_out_ok,
        "tie_out": run.tie_out,
        "stale": run.tie_out_ok is not True,
    }
