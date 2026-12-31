"""Every 10 minutes: prepayment credits on open AP rows, and the AP tasks for
prepaid orders invoiced in full (app/services/ap_prepayment.py).

EPMS already asks for the credit when a settlement PA is approved, but that
call fails open; this sweep is what catches a missed one. It reads only our own
tables, so it does not depend on the NC sync switches.
"""
import asyncio
import logging

from app.db.base import AsyncSessionLocal
from app.services import ap_prepayment

logger = logging.getLogger(__name__)
TICK_SECONDS = 600


async def run_tick() -> dict | None:
    async with AsyncSessionLocal() as db:
        result = await ap_prepayment.run(db)
        await db.commit()
    if result and any(result.values()):
        logger.info("AP prepayment sweep: %s", result)
    return result


async def ap_prepayment_loop() -> None:
    while True:
        try:
            await run_tick()
        except Exception:  # noqa: BLE001 — one bad tick must not end the loop
            logger.exception("AP prepayment sweep failed")
        await asyncio.sleep(TICK_SECONDS)
