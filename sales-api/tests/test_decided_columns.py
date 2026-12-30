"""The four columns the user decided on (2026-12-01: "all of them"): Transfers From and To, Notification history
Delivery sort and filter by the same value the row shows (the SQL expression and enrich agree, row by row); Items'
Units filters by "has unit X" (an active unit), never sorts."""
import sqlalchemy as sa

from app.models.config import Item, ItemUnit, Warehouse
from app.models.records import TASK_WRITTEN, NotificationRecord, OutboxRecord
from app.models.transfers import Transfer
from app.platform.query import Filter, QuerySpec, SortKey
from app.services.inventory.items import ItemRepository, ItemService
from app.services.config.notifications import NotificationRepository, NotificationService
from app.services.inventory.transfer_views import TransferRepository, TransferService


def meta(repo, svc, name):
    return {f["name"]: f for f in repo.field_meta(svc.read_schema)}[name]


def test_the_four_are_offered_as_decided():
    for repo, svc, name in ((TransferRepository, TransferService, "from_warehouse"), (TransferRepository, TransferService, "to_warehouse"),
                            (NotificationRepository, NotificationService, "delivery")):
        f = meta(repo, svc, name)
        assert f["sortable"] and f["filterable"], name
    assert meta(NotificationRepository, NotificationService, "delivery")["type"] == "enum"
    units = meta(ItemRepository, ItemService, "units")
    assert units["filterable"] and not units["sortable"] and set(units["operators"]) == {"eq", "in"}


# ── values: the SQL expression is what the row shows ────────────────────────
from tests.test_notifications import n, raise_, rule  # noqa: E402, F401 — n is a fixture
from tests.test_orders import env  # noqa: E402, F401 — a fixture
from tests.test_outbound import edi as p4_edi  # noqa: E402, F401 — a fixture
from tests.test_transfers import OP, create, p7  # noqa: E402, F401 — p7 is a fixture
from app.platform.actors import SYSTEM_ACTOR  # noqa: E402


async def test_transfers_from_and_to_sort_filter_and_search_by_the_codes_the_rows_show(p7):  # noqa: F811
    await create(p7)
    await create(p7, lines=(("CF0092", 100),))
    async with p7.factory(OP) as u:
        svc = TransferService(u)
        rows = (await svc.list(QuerySpec(page_size=100))).items
        assert rows and all(r.from_warehouse and r.to_warehouse for r in rows)
        sql = {i: (a, b) for i, a, b in (await u.session.execute(sa.select(Transfer.id, Transfer.from_warehouse_sql, Transfer.to_warehouse_sql))).all()}
        assert {r.id: (r.from_warehouse, r.to_warehouse) for r in rows} == sql
        code = rows[0].from_warehouse
        assert {r.id for r in (await svc.list(QuerySpec(filters=[Filter(field="from_warehouse", op="eq", value=code)]))).items} == \
            {r.id for r in rows if r.from_warehouse == code}
        assert (await svc.list(QuerySpec(filters=[Filter(field="to_warehouse", op="eq", value="NO-SUCH")]))).total == 0
        assert (await svc.list(QuerySpec(search=rows[0].to_warehouse))).total >= 1
        assert (await svc.list(QuerySpec(sort=[SortKey(field="to_warehouse", desc=True)]))).total == len(rows)


async def test_notification_delivery_sorts_and_filters_by_what_each_row_shows(n):  # noqa: F811
    await rule(n, "cancel_after_940", "BOTH", emails=["ops@radiant.example"])
    await raise_(n, "cancel_after_940", 9)
    await raise_(n, "order_review", 7)
    async with n.f(OP) as u:
        svc = NotificationService(u)
        rows = (await svc.list(QuerySpec(page_size=100))).items
        sql = dict((await u.session.execute(sa.select(NotificationRecord.id, NotificationRecord.delivery_sql))).all())
        assert {r.id: r.delivery for r in rows} == sql and TASK_WRITTEN in sql.values() and "PENDING" in sql.values()
        tasks = (await svc.list(QuerySpec(filters=[Filter(field="delivery", op="eq", value=TASK_WRITTEN)]))).items
        assert tasks and {r.id for r in tasks} == {r.id for r in rows if r.delivery == TASK_WRITTEN}
        assert (await svc.list(QuerySpec(sort=[SortKey(field="delivery")]))).total == len(rows)
        assert set(sql.values()) <= set(NotificationRepository.enums["delivery"])
        # An email whose outbox row was pruned shows no delivery, in the row and in the expression alike.
        await u.session.execute(sa.delete(OutboxRecord))
        await u.session.flush()
        rows = (await svc.list(QuerySpec(page_size=100))).items
        assert {r.delivery for r in rows if r.outbox_id} == {None}
        assert (await svc.list(QuerySpec(filters=[Filter(field="delivery", op="is_null")]))).total == sum(1 for r in rows if r.delivery is None)


async def test_items_filter_by_an_active_unit_they_have(env):  # noqa: F811
    async with env.factory(SYSTEM_ACTOR) as u:
        u.session.add_all([Item(item_code="U1", description="one", warehouse_held=False, active=True),
                           Item(item_code="U2", description="two", warehouse_held=False, active=True)])
        await u.session.flush()
        u.session.add_all([ItemUnit(item_code="U1", unit="EA", factor_ea=1, active=True, version=1),
                           ItemUnit(item_code="U1", unit="CASE", factor_ea=6, active=True, version=1),
                           ItemUnit(item_code="U2", unit="EA", factor_ea=1, active=True, version=1),
                           ItemUnit(item_code="U2", unit="CASE", factor_ea=12, active=False, version=1)])  # an old unit: not "has"
        await u.commit()
    async with env.factory(OP) as u:
        svc = ItemService(u)
        has = lambda *v: svc.list(QuerySpec(filters=[Filter(field="units", op="in" if len(v) > 1 else "eq", value=list(v) if len(v) > 1 else v[0])]))
        mine = lambda page: sorted(i.item_code for i in page.items if i.item_code in ("U1", "U2"))  # the seeded items aside
        assert mine(await has("CASE")) == ["U1"]  # U2's CASE is inactive: not a unit it has
        assert mine(await has("EA")) == ["U1", "U2"]
        assert mine(await has("CASE", "EA")) == ["U1", "U2"]
        assert all("CASE" in {x.unit for x in i.units} for i in (await has("CASE")).items)  # every item found has it
        assert (await has("NO-SUCH")).total == 0
