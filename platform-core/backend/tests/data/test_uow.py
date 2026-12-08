"""UnitOfWork (CORE_DESIGN §4.2): commit algorithm, ranked hooks, items, owner-only commit."""

from __future__ import annotations

import asyncio
from datetime import UTC

import pytest
from sqlalchemy import select

from platform_core.auditing import AuditLog
from platform_core.data import HookBase, JoinedUnitOfWork, UnitOfWorkFactory, default_data_hooks, make_sessionmaker
from platform_core.kernel import Background, BusinessError, PlatformError

from ..conftest import count_rows, make_ctx
from ..models import SpikeDoc, SpikeEvent


class Recorder(HookBase):
    def __init__(self, name, rank, log, consumes=()):
        self.name, self.rank, self.log, self.consumes = name, rank, log, consumes

    def before_flush(self, uow):
        self.log.append(("before_flush", self.rank))

    def after_flush(self, uow):
        self.log.append(("after_flush", self.rank))

    def after_commit(self, uow):
        self.log.append(("after_commit", self.rank))

    def after_rollback(self, uow):
        self.log.append(("after_rollback", self.rank))


class EventAccumulator(Recorder):
    """rank 50: one event per new SpikeDoc/SpikeEvent in this flush."""

    def after_flush(self, uow):
        super().after_flush(uow)
        for obj in uow.session.new:
            uow.items["events"].append(("created", type(obj).__name__, getattr(obj, "name", None)))


class Handler(Recorder):
    """rank 60, consumes events: each created SpikeDoc produces a SpikeEvent row (which itself is an event)
    and an audit entry."""

    async def before_commit(self, uow):
        for ev in uow.unread("events", self):
            self.log.append(("before_commit", self.rank, ev[1]))
            if ev[1] == "SpikeDoc":
                uow.session.add(SpikeEvent(name="doc created"))
                uow.items["audit"].append("doc.create")


class AuditWriter(Recorder):
    """rank 65, consumes audit: writes AuditLog rows in the same transaction (the evidence table)."""

    async def before_commit(self, uow):
        for action in uow.unread("audit", self):
            self.log.append(("before_commit", self.rank, action))
            a = uow.ctx.actor
            uow.session.add(AuditLog(actor_id=a.id, actor_kind=a.kind.value, actor_name=a.name,
                                     correlation_id=uow.ctx.correlation_id, origin=uow.ctx.origin.value,
                                     action=action, result="success", safe_meta={}))


def build(engine, log, **kw):
    hooks = [*default_data_hooks(), Recorder("t.r15", 15, log), EventAccumulator("t.acc", 50, log),
             Handler("t.handler", 60, log, ("events",)), AuditWriter("t.audit", 65, log, ("audit",)),
             Recorder("t.hint", 90, log)]
    return UnitOfWorkFactory(make_sessionmaker(engine), hooks, **kw)


async def test_commit_algorithm_runs_ranked_hooks_in_rounds(engine):
    log: list = []
    factory = build(engine, log)
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="a"))
        await uow.commit()
    assert log == [
        ("before_flush", 15), ("after_flush", 50),               # 1. flush
        ("before_commit", 60, "SpikeDoc"),                        # round 1: handler adds a row + audit entry
        ("before_commit", 65, "doc.create"),                      #          audit writer in the same round
        ("before_flush", 15), ("after_flush", 50),               #          round flush (2 new rows -> 2 events)
        ("before_commit", 60, "SpikeEvent"), ("before_commit", 60, "AuditLog"),   # round 2: consumes them
        ("after_commit", 90),                                     # round 3 had no pending work; COMMIT; hint
    ]
    assert await count_rows(engine, "spike_event") == 1
    async with engine.connect() as conn:
        from sqlalchemy import text
        n = (await conn.execute(text("SELECT count(*) FROM platform_audit_log WHERE action = 'doc.create'"))).scalar()
    assert n == 1


async def test_hook_ranks_are_validated(engine):
    sm = make_sessionmaker(engine)
    with pytest.raises(ValueError):
        UnitOfWorkFactory(sm, [Recorder("bad", 80, [])])
    with pytest.raises(ValueError):
        UnitOfWorkFactory(sm, [Recorder("a", 10, []), Recorder("a", 20, [])])
    with pytest.raises(ValueError):  # a before_commit hook must consume something
        UnitOfWorkFactory(sm, [Recorder("c", 60, [])])


class Looper(HookBase):
    name, rank, consumes = "t.loop", 60, ("loop",)

    async def before_commit(self, uow):
        uow.unread("loop", self)
        uow.items["loop"].append("again")  # always leaves pending work


async def test_event_loop_is_bounded_and_rolls_back(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), Looper()], max_rounds=5)
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="a"))
        uow.items["loop"].append("start")
        with pytest.raises(PlatformError) as e:
            await uow.commit()
        assert e.value.code == "uow.event_loop" and e.value.status == 500 and uow.state == "rolled_back"
    assert await count_rows(engine, "spike_doc") == 0


async def test_too_many_events(engine):
    log: list = []
    factory = build(engine, log, max_events=3)
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeDoc(id=i, unit_id=1, title=f"t{i}") for i in range(1, 6)])
        with pytest.raises(BusinessError) as e:
            await uow.commit()
        assert e.value.code == "uow.too_many_events" and e.value.status == 422
    assert ("after_rollback", 90) in log and await count_rows(engine, "spike_doc") == 0


async def test_items_are_append_only_lists():
    from platform_core.data import Items
    items = Items()
    items["events"].append(1)
    items["events"] += [2]
    assert items["events"] == [1, 2]
    for bad in (lambda: items.__setitem__("x", "not a list"), lambda: items.__setitem__("events", [9]),
                lambda: items["events"].pop(), lambda: items["events"].__setitem__(0, 5),
                lambda: items["events"].clear(), lambda: items.pop("events"), lambda: items.__delitem__("events")):
        with pytest.raises(PlatformError) as e:
            bad()
        assert e.value.code in ("uow.item_not_list", "uow.items_append_only")


async def test_owner_only_commit_and_nested_units(factory, engine):
    async with factory(make_ctx()) as outer:
        with pytest.raises(PlatformError) as e:
            factory(make_ctx())  # require_new inside an open UoW
        assert e.value.code == "uow.nested"
        inner = factory(make_ctx(), join="join")
        assert isinstance(inner, JoinedUnitOfWork) and not inner.is_owner and inner.session is outer.session
        async with inner:
            inner.session.add(SpikeDoc(id=1, unit_id=1, title="joined"))
            for op in (inner.commit(), inner.rollback()):
                with pytest.raises(PlatformError) as e:
                    await op
                assert e.value.code == "uow.not_owner"
        assert outer.is_open
        await outer.commit()
    assert await count_rows(engine, "spike_doc") == 1
    async with factory(make_ctx()):  # a closed UoW no longer counts as open
        pass


async def test_exit_without_commit_rolls_back(factory, engine):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="x"))
        await uow.flush()
    assert uow.state == "closed" and await count_rows(engine, "spike_doc") == 0
    with pytest.raises(PlatformError) as e:
        await uow.commit()
    assert e.value.code == "uow.closed"


async def test_spawned_task_never_joins_the_callers_uow(factory):
    bg = Background()
    result = {}

    async def background_work():
        uow = factory(make_ctx())  # a fresh Context: no open UoW, so a new owner, not uow.nested
        result["type"] = type(uow).__name__

    async with factory(make_ctx()) as uow:
        await bg.spawn(background_work(), name="bg", ctx=uow.ctx)
    assert result == {"type": "UnitOfWork"}


async def test_one_now_per_uow_and_provenance(factory, fixed_ctx):
    async with factory(fixed_ctx) as uow:
        assert uow.now.tzinfo is UTC
        uow.session.add_all([SpikeDoc(id=1, unit_id=1, title="a"), SpikeDoc(id=2, unit_id=1, title="b")])
        await uow.commit()
    async with factory(fixed_ctx) as uow:
        docs = (await uow.session.scalars(select(SpikeDoc).order_by(SpikeDoc.id))).all()
        assert {d.created_at for d in docs} == {fixed_ctx.clock.now()}
        assert (docs[0].created_by, docs[0].created_by_kind, docs[0].updated_at) == ("u1", "user", None)
        docs[0].title = "changed"
        await uow.commit()
    async with factory(make_ctx(actor_id="u2")) as uow:
        d = await uow.session.get(SpikeDoc, 1)
        assert (d.updated_by, d.updated_by_kind) == ("u1", "user") and d.updated_at == fixed_ctx.clock.now() and d.version == 2


async def test_after_rollback_hook_runs(engine):
    log: list = []
    factory = build(engine, log)
    async with factory(make_ctx()) as uow:
        await uow.rollback()
    assert log == [("after_rollback", 15), ("after_rollback", 50), ("after_rollback", 60), ("after_rollback", 65),
                   ("after_rollback", 90)]


async def test_cancellation_before_commit_rolls_back(factory, engine):
    started = asyncio.Event()

    async def owner():
        async with factory(make_ctx()) as uow:
            uow.session.add(SpikeDoc(id=1, unit_id=1, title="x"))
            await uow.flush()
            started.set()
            await asyncio.sleep(10)
            await uow.commit()

    t = asyncio.ensure_future(owner())
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert await count_rows(engine, "spike_doc") == 0
