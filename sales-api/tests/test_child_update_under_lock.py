"""An update reads the row its lock answers (platform/services.py update/deactivate, Repository.get(for_update=True)):
another transaction that changed the row while this one waited on its lock is not taken for a conflict. The risk: an
object of that row already in the session (the scope walk, `_see`, loaded it before the lock) answers the locked read
from the identity map with the old version, and the flush fails as a spurious 409 entity.stale. The walk now runs
after the lock, and a locked read populates the existing object.

The identity map holds objects weakly, so through the API the walk's object is usually gone by the lock (the end-to-end
test passes on the old order too); the repository test holds it, as any caller may, and fails without the fix."""
from __future__ import annotations

import asyncio

import sqlalchemy as sa

from app.platform.actors import SYSTEM_ACTOR
from app.services.inventory.items import DcRoutingRepository
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture


async def _waiting_on_a_lock(engine, timeout=10.0):
    for _ in range(int(timeout / 0.05)):
        async with engine.connect() as c:  # a connection each time: pg_stat_activity is one snapshot per transaction
            n = (await c.execute(sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                         "AND datname = current_database()"))).scalar_one()
        if n:
            return True
        await asyncio.sleep(0.05)
    return False


async def test_a_locked_read_answers_the_row_as_it_is_not_the_object_the_session_held(api, db_engine):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301)]
    await api.env.pull()
    async with api.env.factory(SYSTEM_ACTOR) as u:
        repo = DcRoutingRepository(u)
        rid = (await u.session.execute(sa.text("SELECT min(id) FROM sales_dc_routing"))).scalar_one()
        held = await repo.get(rid)  # held, as the scope walk's object may be
        before = held.version
        async with db_engine.begin() as other:
            await other.execute(sa.text("UPDATE sales_dc_routing SET version = version + 1, notes = 'other' WHERE id = :i"),
                                {"i": rid})
        locked = await repo.get(rid, for_update=True)
        assert locked is held and (locked.version, locked.notes) == (before + 1, "other")
        locked.active = False
        await u.session.flush()  # no StaleDataError: the UPDATE names the version the row has


async def test_a_child_s_deactivate_waits_on_the_lock_and_succeeds_on_the_row_as_it_is_then(api, db_engine, monkeypatch):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    async with db_engine.connect() as c:
        rid, version = (await c.execute(sa.text("SELECT id, version FROM sales_dc_routing ORDER BY id LIMIT 1"))).one()
    async with db_engine.connect() as other:
        tx = await other.begin()
        await other.execute(sa.text("SELECT 1 FROM sales_dc_routing WHERE id = :i FOR UPDATE"), {"i": rid})
        first = asyncio.create_task(api.post(f"/api/v1/config/dc-routing/{rid}/deactivate", headers=who))
        if not await _waiting_on_a_lock(db_engine):
            await tx.rollback()
            r = await asyncio.wait_for(first, 30)
            raise AssertionError(f"the request never waited on the row's lock: {r.status_code} {r.text}")
        await other.execute(sa.text("UPDATE sales_dc_routing SET version = version + 1 WHERE id = :i"), {"i": rid})
        await tx.commit()
    r = await asyncio.wait_for(first, 30)
    assert r.status_code == 200, r.text
    async with db_engine.connect() as c:
        active, now = (await c.execute(sa.text("SELECT active, version FROM sales_dc_routing WHERE id = :i"), {"i": rid})).one()
    assert (active, now) == (False, version + 2)  # the other's change, then this one: nothing lost
