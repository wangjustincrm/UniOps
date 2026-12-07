"""Spike 1 (CORE_DESIGN §7.3): UoW + statement filter on async SQLAlchemy with asyncpg, two tables.

The filter applies to ORM, Core, selectinload (and joinedload) and count subqueries; text() is refused;
integrity reads skip the filter; a savepoint rollback truncates items and cursors; the UoW is poisoned
after a flush error; a commit shielded from cancellation commits exactly once.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import column, delete, func, literal_column, select, table, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, joinedload, selectinload

from platform_core.data import (HookBase, TextRefused, unscoped, UnitOfWorkFactory, commit_shielded, default_data_hooks,
                                make_sessionmaker)
from platform_core.kernel import PlatformError

from ..conftest import count_rows, make_ctx
from ..models import SpikeDoc, SpikeNote
from .unit_filter import UnitFilter


@pytest.fixture
def flt():
    return UnitFilter()


@pytest.fixture
def ffactory(engine, flt):
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks(), statement_filters=(flt,))


@pytest.fixture
async def seeded(ffactory):
    """docs 1..4 in units 1,1,2,2; doc 1 has notes in units 1 and 2. Seeded under an all-units actor."""
    async with ffactory(make_ctx("unit:1", "unit:2")) as uow:
        docs = [SpikeDoc(id=i, unit_id=u, title=f"doc{i}") for i, u in ((1, 1), (2, 1), (3, 2), (4, 2))]
        uow.session.add_all(docs)
        await uow.flush()
        uow.session.add_all([SpikeNote(id=1, doc_id=1, unit_id=1, body="visible"),
                             SpikeNote(id=2, doc_id=1, unit_id=2, body="hidden"),
                             SpikeNote(id=3, doc_id=3, unit_id=2, body="hidden doc")])
        await uow.commit()


async def test_filter_applies_to_orm_select(ffactory, seeded, flt):
    async with ffactory(make_ctx("unit:1")) as uow:
        ids = (await uow.session.scalars(select(SpikeDoc.id).order_by(SpikeDoc.id))).all()
        assert ids == [1, 2]
        docs = (await uow.session.scalars(select(SpikeDoc))).all()
        assert sorted(d.unit_id for d in docs) == [1, 1]
        assert await uow.session.get(SpikeDoc, 3) is None  # by-id read of a hidden row: not found
        assert flt.calls >= 3
    async with ffactory(make_ctx()) as uow:  # no units: nothing
        assert (await uow.session.scalars(select(SpikeDoc))).all() == []


async def test_filter_applies_to_core_select(ffactory, seeded):
    async with ffactory(make_ctx("unit:2")) as uow:
        t = SpikeDoc.__table__
        rows = (await uow.session.execute(select(t.c.id).order_by(t.c.id))).all()
        assert [r.id for r in rows] == [3, 4]
        light = table("spike_doc", column("id"), column("unit_id"))  # a lightweight table() by name
        assert sorted((await uow.session.scalars(select(light.c.id))).all()) == [3, 4]
        joined = select(t.c.id, SpikeNote.__table__.c.id).join_from(t, SpikeNote.__table__)
        assert sorted(tuple(r) for r in (await uow.session.execute(joined)).all()) == [(3, 3)]
        a = aliased(SpikeDoc)
        assert sorted((await uow.session.scalars(select(a.id))).all()) == [3, 4]


async def test_filter_applies_to_selectinload_and_joinedload(ffactory, seeded):
    async with ffactory(make_ctx("unit:1")) as uow:
        doc = (await uow.session.scalars(select(SpikeDoc).where(SpikeDoc.id == 1)
                                         .options(selectinload(SpikeDoc.notes)))).one()
        assert [n.body for n in doc.notes] == ["visible"]
    async with ffactory(make_ctx("unit:1")) as uow:
        doc = (await uow.session.scalars(select(SpikeDoc).where(SpikeDoc.id == 1)
                                         .options(joinedload(SpikeDoc.notes)))).unique().one()
        assert [n.body for n in doc.notes] == ["visible"]
    async with ffactory(make_ctx("unit:1")) as uow:  # reverse direction: a visible note never yields a hidden doc
        notes = (await uow.session.scalars(select(SpikeNote).options(selectinload(SpikeNote.doc)))).all()
        assert [(n.id, n.doc.id) for n in notes] == [(1, 1)]


async def test_filter_applies_to_count_subqueries(ffactory, seeded):
    async with ffactory(make_ctx("unit:1")) as uow:
        s = uow.session
        assert await s.scalar(select(func.count()).select_from(select(SpikeDoc).subquery())) == 2
        assert await s.scalar(select(func.count()).select_from(SpikeDoc.__table__)) == 2
        assert await s.scalar(select(func.count(SpikeDoc.id))) == 2
        inner = select(func.count(SpikeNote.id)).where(SpikeNote.doc_id == SpikeDoc.id).scalar_subquery()
        assert (await s.execute(select(SpikeDoc.id, inner).order_by(SpikeDoc.id))).all() == [(1, 1), (2, 0)]
        hidden_in_where = select(SpikeDoc.id).where(SpikeDoc.id.in_(select(SpikeNote.doc_id)))
        assert (await s.scalars(hidden_in_where)).all() == [1]
        cte = select(SpikeNote.id).cte("n")
        assert await s.scalar(select(func.count()).select_from(cte)) == 1
        assert await s.scalar(select(select(SpikeDoc.id).where(SpikeDoc.id == 3).exists())) is False


async def test_filter_applies_to_bulk_update_and_delete(ffactory, seeded, engine):
    async with ffactory(make_ctx("unit:1")) as uow:
        await uow.session.execute(update(SpikeDoc).values(title=SpikeDoc.title + "!"),
                                  execution_options={"synchronize_session": False})
        await uow.session.execute(delete(SpikeNote), execution_options={"synchronize_session": False})
        await uow.commit()
    async with engine.connect() as conn:
        titles = (await conn.execute(text("SELECT title FROM spike_doc ORDER BY id"))).scalars().all()
        notes = (await conn.execute(text("SELECT id FROM spike_note ORDER BY id"))).scalars().all()
    assert titles == ["doc1!", "doc2!", "doc3", "doc4"] and notes == [2, 3]


async def test_text_is_refused_fail_closed(ffactory, seeded):
    async with ffactory(make_ctx("unit:1")) as uow:
        for stmt in (text("SELECT * FROM spike_doc"), text("SELECT id FROM spike_doc").columns(column("id")),
                     select(SpikeDoc).where(text("1 = 1")),
                     select(literal_column("(SELECT count(*) FROM spike_doc)")),
                     select(column("id")).select_from(text("spike_doc"))):
            with pytest.raises(TextRefused, match="data.text_refused"):
                await uow.session.execute(stmt)
        # an explicit, reviewable opt-out is the only way through
        n = await uow.session.scalar(unscoped(text("SELECT count(*) FROM spike_doc"),
                                              "test: listed in the architecture test"))
        assert n == 4


async def test_integrity_reads_skip_the_filter_and_return_no_rows(ffactory, seeded, flt):
    async with ffactory(make_ctx("unit:1")) as uow:
        calls = flt.calls
        hidden = select(SpikeDoc).where(SpikeDoc.title == "doc3")
        assert (await uow.session.scalars(hidden)).all() == []  # filtered read: nothing
        assert await uow.integrity("unique title").exists(hidden) is True  # integrity: sees every row
        assert await uow.integrity("count").count(select(SpikeDoc.id)) == 4
        assert await uow.integrity("count").count(select(SpikeNote.id)) == 3
        assert flt.calls == calls + 1  # only the filtered read reached the filter
        n = await uow.integrity("rewrite").execute(update(SpikeDoc).values(amount=1)
                                                    .execution_options(synchronize_session=False))
        assert n == 4
        for bad in (select(SpikeDoc), update(SpikeDoc).values(amount=2).returning(SpikeDoc.id)):
            with pytest.raises(PlatformError) as e:
                await uow.integrity("rows").execute(bad)
            assert e.value.code == "uow.integrity_statement"


class Reader(HookBase):
    name, rank, consumes = "test.reader", 60, ("events",)

    def __init__(self) -> None:
        self.seen: list = []

    async def before_commit(self, uow):
        self.seen.extend(uow.unread("events", self))


async def test_savepoint_rollback_truncates_items_and_cursors(engine):
    reader = Reader()
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), reader])
    async with factory(make_ctx("unit:1")) as uow:
        uow.items["events"].append("e1")
        uow.items["audit"].append("a1")
        assert uow.unread("events", reader) == ["e1"]  # cursor at 1
        with pytest.raises(RuntimeError):
            async with uow.savepoint():
                uow.session.add(SpikeDoc(id=10, unit_id=1, title="inside"))
                uow.items["events"].append("e2")
                uow.items["outbox"].append("o1")
                uow.items["jobs"].append("j1")
                assert uow.unread("events", reader) == ["e2"]  # cursor moved to 2 inside
                await uow.flush()
                raise RuntimeError("nested step failed")
        assert dict(uow.items) == {"events": ["e1"], "audit": ["a1"], "outbox": [], "jobs": []}
        assert uow._cursors[("test.reader", "events")] == 1  # cursor restored
        assert not uow.poisoned
        async with uow.savepoint():  # a successful savepoint keeps its entries
            uow.items["events"].append("e3")
            uow.session.add(SpikeDoc(id=11, unit_id=1, title="kept"))
        await uow.commit()
    assert reader.seen == ["e3"]
    assert await count_rows(engine, "spike_doc") == 1


async def test_flush_error_inside_savepoint_is_contained(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="a"))
        await uow.flush()
        with pytest.raises(IntegrityError):
            async with uow.savepoint():
                uow.items["events"].append("lost")
                uow.session.add(SpikeDoc(id=2, unit_id=1, title="a"))  # unique title violated
        assert not uow.poisoned and uow.items["events"] == []
        await uow.commit()
    assert await count_rows(engine, "spike_doc") == 1


async def test_uow_poisoned_after_flush_error(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeDoc(id=1, unit_id=1, title="same"), SpikeDoc(id=2, unit_id=1, title="same")])
        with pytest.raises(IntegrityError):
            await uow.flush()
        assert uow.poisoned
        for call in (uow.commit(), uow.flush(), uow.session.execute(select(SpikeDoc))):
            with pytest.raises(PlatformError) as e:
                await call
            assert e.value.code == "uow.poisoned"
        with pytest.raises(PlatformError):
            uow.integrity("x")
        with pytest.raises(PlatformError):
            async with uow.savepoint():
                pass
        await uow.rollback()  # rollback and exit stay allowed
    assert await count_rows(engine, "spike_doc") == 0


async def test_uow_poisoned_after_autoflush_error(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeDoc(id=1, unit_id=1, title="same"), SpikeDoc(id=2, unit_id=1, title="same")])
        with pytest.raises(IntegrityError):
            await uow.session.execute(select(SpikeDoc))  # autoflush fails
        assert uow.poisoned
        with pytest.raises(PlatformError):
            await uow.commit()


class SlowCommitHook(HookBase):
    name, rank, consumes = "test.slow", 65, ("audit",)

    def __init__(self) -> None:
        self.runs = 0
        self.started = asyncio.Event()

    async def before_commit(self, uow):
        uow.unread("audit", self)
        self.runs += 1
        self.started.set()
        await asyncio.sleep(0.3)  # the caller is cancelled while the commit is in progress


async def test_shielded_commit_survives_cancellation_and_commits_once(engine):
    hook = SlowCommitHook()
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), hook])
    states = []

    async def owner():
        async with factory(make_ctx()) as uow:
            uow.session.add(SpikeDoc(id=1, unit_id=1, title="once"))
            uow.items["audit"].append("x")
            try:
                await commit_shielded(uow)
            finally:
                states.append(uow.state)

    task = asyncio.ensure_future(owner())
    await hook.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert states == ["committed"] and hook.runs == 1
    assert await count_rows(engine, "spike_doc") == 1


async def test_unshielded_commit_cancelled_rolls_back(engine):
    hook = SlowCommitHook()
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), hook])

    async def owner():
        async with factory(make_ctx()) as uow:
            uow.session.add(SpikeDoc(id=1, unit_id=1, title="never"))
            uow.items["audit"].append("x")
            await uow.commit()

    task = asyncio.ensure_future(owner())
    await hook.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await count_rows(engine, "spike_doc") == 0  # the control: without the shield nothing commits
