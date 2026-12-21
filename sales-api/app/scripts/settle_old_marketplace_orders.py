"""Marks a marketplace's old shipped orders Settled where the settlement that paid them is not in Sales.

Amazon lists its settlement reports for 90 days only. The user 2026-12-21: take the older orders as settled. The same mark
as Mark settled (`settle_run`: date, reference, note, Activity; Undo settled takes it off), on every order of a MARKETPLACE
partner that is Shipped, dated before --before, has an amount, and no settlement or mark says Settled already.
--before is the day from which every shipped order is in a settlement Sales has; --settled-on the last payout before
those. The amount is left empty: nothing in Sales proves it. Cancelled, Pending and shadow orders are left as they are.
Idempotent; safe beside the automatic runs (it commits in batches and locks only its batch).

    python -m app.scripts.settle_old_marketplace_orders AmazonCA --before 2026-09-10 --settled-on 2026-09-19           # dry run
    python -m app.scripts.settle_old_marketplace_orders AmazonCA --before 2026-09-10 --settled-on 2026-09-19 --apply
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select

from app.domain.order_payment import SETTLED
from app.domain.status import Fulfillment as F
from app.models.config import Partner
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.schemas.orders import SettleIn
from app.scripts.base import ScriptArgs, script_main
from app.services.orders.order_payment import settle_run, settle_validate

BATCH = 500
REFERENCE = "Assumed settled"
NOTE = "Before the first settlement Sales has: taken as settled (user 2026-12-21), not checked against a payout."


async def run(uow_factory, *, partner: str, before: date, settled_on: date, apply: bool) -> dict[str, Any]:
    body = SettleIn(settled_on=settled_on, reference=REFERENCE, note=NOTE)
    settle_validate(body)
    where = (Order.partner_code == partner, Order.order_date < before, Order.fulfillment_status == F.SHIPPED.value,
             Order.shadow.is_(False), Order.settled_on.is_(None), Order.total > 0,
             Order.payment_status_sql.is_distinct_from(SETTLED))
    async with uow_factory(SYSTEM_ACTOR) as u:
        mode = await u.session.scalar(select(Partner.settlement_mode).where(Partner.code == partner))
        if mode != "MARKETPLACE":
            raise SystemExit(f"{partner} is not a marketplace partner (settlement: {mode or 'no such partner'})")
        found, first, last = (await u.session.execute(
            select(func.count(), func.min(Order.order_date), func.max(Order.order_date)).select_from(Order).where(*where))).one()
    done, after = 0, 0
    while apply:
        async with uow_factory(SYSTEM_ACTOR) as u:
            ids = list((await u.session.execute(select(Order.id).where(*where, Order.id > after).order_by(Order.id).limit(BATCH))).scalars())
            if not ids:
                break
            orders = (await u.session.execute(select(Order).where(Order.id.in_(ids)).order_by(Order.id)
                                              .with_for_update(of=Order))).scalars().all()
            for o in orders:
                if o.settled_on is None and o.fulfillment_status == F.SHIPPED.value:  # not changed since it was picked
                    await settle_run(u, o, body)
                    done += 1
            await u.commit()
            after = ids[-1]
    return {"partner": partner, "before": before, "settled_on": settled_on, "found": found,
            "first_order_date": first, "last_order_date": last, "settled": done}


async def main(args: ScriptArgs) -> dict[str, Any]:
    from app.core.deps import uow_factory
    before, on = args.value("before"), args.value("settled-on")
    if len(args.positional) != 1 or not before or not on:
        raise SystemExit("usage: settle_old_marketplace_orders <partner> --before YYYY-MM-DD --settled-on YYYY-MM-DD [--apply]")
    return await run(uow_factory, partner=args.positional[0], before=date.fromisoformat(before),
                     settled_on=date.fromisoformat(on), apply=args.apply)


if __name__ == "__main__":
    script_main(main, takes_values=("before", "settled-on"))
