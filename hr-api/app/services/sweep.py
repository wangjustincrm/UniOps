"""Periodic checks that no request triggers (design §5):
- PR-ORG-05: open reviews of employees marked Left in Staff are withdrawn;
- tasks are recomputed for open reviews, so a task follows changes made
  elsewhere (e.g. an employee who gets a sign-in moves from paper to the system).
"""
import asyncio
import logging

from sqlalchemy import select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.performance import HrReview
from app.services import reviews

logger = logging.getLogger(__name__)


async def run_once(db) -> dict:
    withdrawn = await reviews.withdraw_leavers(db)
    open_reviews = (await db.execute(select(HrReview).where(
        HrReview.status.in_(("open", "awaiting_hr"))))).scalars().all()
    for review in open_reviews:
        await reviews.refresh_tasks(db, review, cycle_too=False)
    from app.models.performance import HrCycle
    from app.services import tasks
    for cycle_id in (await db.execute(select(HrCycle.id).where(HrCycle.status == "launched"))).scalars():
        await tasks.sync_cycle(db, cycle_id)
    return {"withdrawn": withdrawn, "resynced": len(open_reviews)}


async def loop() -> None:
    while True:
        try:
            async with AsyncSessionLocal() as db:
                result = await run_once(db)
                await db.commit()
                if result["withdrawn"]:
                    logger.info("HR sweep: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the loop must survive one bad tick
            logger.exception("HR sweep failed")
        await asyncio.sleep(settings.HR_SWEEP_SECONDS)
