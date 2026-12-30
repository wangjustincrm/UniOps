"""Once per database, after sales37: every order filed under the customer tree and the geography tree, and its online
buyer (user 2026-12-01; app/services/customer_tree.py) — as a new order is filed when it is written. An order a person
filed is left. Idempotent. Counts only are printed (no name, email or address: customers are personal data).

dev2: only after sales37 (and identity 0028) are applied and the code is merged, each run with the user's OK.

    python -m app.scripts.classify_orders            # dry run: what would be filed and made (nothing kept)
    python -m app.scripts.classify_orders --apply    # in batches of 500 orders, each committed
"""
from __future__ import annotations

import collections

from sqlalchemy import func, select

from app.core.deps import uow_factory
from app.models.customers import Customer, CustomerNode, Place
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.scripts.base import ScriptArgs, script_main
from app.services.system import oplog
from app.services.config.customer_tree import file_order

BATCH = 500


async def _counts(s) -> dict[str, int]:
    nodes = dict((await s.execute(select(CustomerNode.kind, func.count()).group_by(CustomerNode.kind))).all())
    places = dict((await s.execute(select(Place.kind, func.count()).group_by(Place.kind))).all())
    customers = (await s.execute(select(func.count()).select_from(Customer))).scalar_one()
    return {**{f"customer tree: {k}": v for k, v in nodes.items()}, **{f"places: {k}": v for k, v in places.items()},
            "customers": customers}


async def _file(s, orders, n: collections.Counter) -> None:
    for o in orders:
        if o.classified_by == "person":
            n["left: filed by a person"] += 1
            continue
        filing = await file_order(s, o)
        n["orders filed"] += 1
        n["with a place" if filing.place_id else "no place (province unknown, missing or abroad)"] += 1
        n["no customer group (partner has no channel)" if filing.customer_node_id is None else "with a customer group"] += 1
        if filing.customer_id:
            n["with an online buyer"] += 1


async def main(args: ScriptArgs) -> dict:
    n: collections.Counter = collections.Counter()
    todo = select(Order).order_by(Order.id)  # every order: one a person filed is counted and left (_file)
    if not args.apply:  # one transaction, rolled back: what a run would do
        async with uow_factory(SYSTEM_ACTOR) as u:
            before = await _counts(u.session)
            await _file(u.session, list((await u.session.execute(todo)).scalars()), n)
            await u.session.flush()
            after = await _counts(u.session)
        made = {k: after.get(k, 0) - before.get(k, 0) for k in after if after.get(k, 0) != before.get(k, 0)}
        return {"orders": dict(n), "would make": made}
    last = 0
    before = None
    while True:
        async with uow_factory(SYSTEM_ACTOR, reason="classify orders (sales37 backfill)") as u:
            if before is None:
                before = await _counts(u.session)
            batch = list((await u.session.execute(todo.where(Order.id > last).limit(BATCH))).scalars())
            if not batch:
                after = await _counts(u.session)
                break
            await _file(u.session, batch, n)
            last = batch[-1].id
            await u.commit()
    made = {k: after.get(k, 0) - before.get(k, 0) for k in after if after.get(k, 0) != before.get(k, 0)}
    async with uow_factory(SYSTEM_ACTOR) as u:
        await oplog.write(u.session, "INFO", "repair", "Orders filed under the customer and geography trees",
                          context={**dict(n), **{f"made {k}": v for k, v in made.items()}})
        await u.commit()
    return {"orders": dict(n), "made": made}


if __name__ == "__main__":
    script_main(main)
