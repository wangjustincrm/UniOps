"""Regression tests for the M0 independent review (findings R1-R19).

Each test was ported from the reviewer's probe (which passed while the hole existed); each asserts the fixed
behaviour and keeps a positive control beside the negative one.
"""

from __future__ import annotations

import asyncio
import textwrap
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, delete, extract, func, insert, select, text, update

from platform_core.auditing import AuditLog
from platform_core.data import (HookBase, UnitOfWorkFactory, admits, compile_criteria, default_data_hooks,
                                make_sessionmaker)
from platform_core.kernel import BusinessError, Finding, PlatformError, Severity, SystemClock
from platform_core.records import Condition, Criteria

from ..conftest import count_rows, make_ctx
from ..models import CritRow, SpikeDoc, SpikeEntry, SpikeLine, SpikeNote
from .test_spike1_uow_filter import ffactory, flt, seeded  # noqa: F401  (fixtures)


def code_of(exc_info) -> str:
    return exc_info.value.code


class AuditHook(HookBase):
    name, rank, consumes = "t.audit", 65, ("audit",)

    def __init__(self):
        self.runs = 0

    async def before_commit(self, uow):
        uow.unread("audit", self)
        self.runs += 1


# ── R1 owner-only commit ──────────────────────────────────────────────────────────────────────────
async def test_r1_session_commit_outside_uow_commit_is_refused(engine):
    hook = AuditHook()
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), hook])
    async with factory(make_ctx()) as uow:
        joined = factory(make_ctx(), join="join")
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="x"))
        uow.items["audit"].append("must be written")
        for commit in (joined.session.commit, uow.session.commit):
            with pytest.raises(PlatformError) as e:
                await commit()
            assert code_of(e) == "uow.not_owner"
        assert await count_rows(engine, "spike_doc") == 0
        await uow.commit()  # positive control: the owner's commit runs the rounds
    assert hook.runs == 1 and await count_rows(engine, "spike_doc") == 1


async def test_r1_begin_nested_outside_savepoint_is_refused(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with factory(make_ctx()) as uow:
        for begin in (uow.session.begin_nested, lambda: uow.session.sync_session.begin_nested()):
            with pytest.raises(PlatformError) as e:
                r = begin()
                if asyncio.iscoroutine(r) or hasattr(r, "__await__"):
                    await r
            assert code_of(e) == "uow.savepoint_outside"
        async with uow.savepoint():  # positive control
            uow.session.add(SpikeDoc(id=1, unit_id=1, title="sp"))
        await uow.commit()
    assert await count_rows(engine, "spike_doc") == 1


# ── R2 forged bypass options ──────────────────────────────────────────────────────────────────────
async def test_r2_forged_integrity_and_unscoped_options_are_refused(ffactory, seeded):
    from platform_core.data import unscoped
    async with ffactory(make_ctx("unit:1")) as uow:
        with pytest.raises(PlatformError) as e:
            await uow.session.scalars(select(SpikeDoc).execution_options(platform_integrity="forged"))
        assert code_of(e) == "data.integrity_forged"
        with pytest.raises(PlatformError) as e:
            await uow.session.execute(text("SELECT count(*) FROM spike_doc").execution_options(platform_unscoped="x"))
        assert code_of(e) == "data.unscoped_forged"
        # positive controls: the sanctioned paths
        assert await uow.integrity("unique").exists(select(SpikeDoc.id).where(SpikeDoc.id == 3)) is True
        assert await uow.session.scalar(unscoped(text("SELECT count(*) FROM spike_doc"), "test: reviewed")) == 4


# ── R3 raw connections ────────────────────────────────────────────────────────────────────────────
async def test_r3_raw_connection_reads_are_refused(ffactory, seeded):
    async with ffactory(make_ctx("unit:1")) as uow:
        conn = await uow.session.connection()
        for stmt in (select(SpikeDoc.__table__.c.id), text("SELECT count(*) FROM spike_doc"),
                     update(SpikeDoc.__table__).values(title="raw")):
            with pytest.raises(PlatformError) as e:
                await conn.execute(stmt)
            assert code_of(e) == "data.raw_connection_refused"
        with pytest.raises(PlatformError) as e:
            await conn.exec_driver_sql("SELECT 1")
        assert code_of(e) == "data.raw_connection_refused"
        # positive controls: session reads and flush DML still pass
        assert (await uow.session.scalars(select(SpikeDoc.id).order_by(SpikeDoc.id))).all() == [1, 2]
        uow.session.add(SpikeDoc(id=9, unit_id=1, title="flushed"))
        await uow.flush()
        await uow.commit()


# ── R4 extra FROMs of DML ─────────────────────────────────────────────────────────────────────────
async def test_r4_update_from_and_delete_using_are_scoped(ffactory, seeded):
    async with ffactory(make_ctx("unit:2")) as uow:  # doc1 (unit 1) hidden; notes 2, 3 (unit 2) visible
        opts = {"synchronize_session": False}

        def via(title):
            return (update(SpikeNote).where(SpikeNote.doc_id == SpikeDoc.id).where(SpikeDoc.title == title)
                    .values(body="via doc"),
                    delete(SpikeNote).where(SpikeNote.doc_id == SpikeDoc.id).where(SpikeDoc.title == title))

        up, de = via("doc1")
        assert (await uow.session.execute(up, execution_options=opts)).rowcount == 0
        assert (await uow.session.execute(de, execution_options=opts)).rowcount == 0
        up, de = via("doc3")  # positive control: a visible doc
        assert (await uow.session.execute(up, execution_options=opts)).rowcount == 1
        assert (await uow.session.execute(de, execution_options=opts)).rowcount == 1


# ── R5 schema-qualified tables ────────────────────────────────────────────────────────────────────
async def test_r5_schema_qualified_tables_are_scoped_or_refused(ffactory, seeded):
    md = MetaData()
    qualified = Table("spike_doc", md, Column("id", Integer), Column("unit_id", Integer), schema="public")
    unknown = Table("spike_entry", md, Column("id", Integer), schema="public")
    async with ffactory(make_ctx("unit:1")) as uow:
        assert sorted((await uow.session.scalars(select(qualified.c.id))).all()) == [1, 2]
        with pytest.raises(PlatformError) as e:
            await uow.session.execute(select(unknown.c.id))
        assert code_of(e) == "data.schema_refused"
        plain = Table("spike_entry", MetaData(), Column("id", Integer))  # positive control: unqualified, unscoped
        assert (await uow.session.scalars(select(plain.c.id))).all() == []


# ── R6 bulk DML on AppendOnly ─────────────────────────────────────────────────────────────────────
async def test_r6_bulk_dml_on_append_only_is_refused(factory, engine):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeEntry(id=1, amount=10))
        await uow.commit()
    opts = {"synchronize_session": False}
    for stmt in (update(SpikeEntry).values(amount=99), delete(SpikeEntry),
                 update(SpikeEntry.__table__).values(amount=98), delete(SpikeEntry.__table__)):
        async with factory(make_ctx()) as uow:
            with pytest.raises(BusinessError) as e:
                await uow.session.execute(stmt, execution_options=opts)
            assert code_of(e) == "record.append_only"
    async with factory(make_ctx()) as uow:  # positive control: the mutable allowlist
        await uow.session.execute(update(SpikeEntry).values(note="ok"), execution_options=opts)
        await uow.commit()
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT amount, note FROM spike_entry"))).all() == [(10, "ok")]


# ── R7 joins from other tasks ─────────────────────────────────────────────────────────────────────
async def test_r7_other_tasks_cannot_join_the_uow(factory):
    async with factory(make_ctx()) as uow:
        async def svc_join():
            try:
                factory(make_ctx(), join="join")
                return "joined"
            except PlatformError as e:
                return e.code

        async def svc_new():
            async with factory(make_ctx()) as own:
                return own is not uow and own.session is not uow.session

        res = await asyncio.gather(asyncio.create_task(svc_join()), asyncio.create_task(svc_join()))
        assert res == ["uow.foreign_task"] * 2
        assert await asyncio.create_task(svc_new()) is True        # positive: a child opens its own UoW
        assert factory(make_ctx(), join="join").session is uow.session   # positive: the owner task joins


# ── R8 operand types ──────────────────────────────────────────────────────────────────────────────
ROW = SimpleNamespace(id=1, i=1, d=Decimal("0.1"), s="a", dt=date(2026, 1, 5), b=True, amount=Decimal("1"),
                      currency="CAD")


@pytest.mark.parametrize("cond,code", [
    (Condition("d", "=", 0.1), "criteria.value_type"),                     # float
    (Condition("i", "in", (1, 2.0)), "criteria.value_type"),
    (Condition("i", "=", "1"), "criteria.value_type"),                     # str on INT
    (Condition("i", "=", True), "criteria.value_type"),                    # bool is not an int
    (Condition("dt", "=", datetime(2026, 1, 5, tzinfo=UTC)), "criteria.value_type"),
    (Condition("b", "=", 1), "criteria.value_type"),
    (Condition("s", "=", 5), "criteria.value_type"),
    (Condition("d", "=", Decimal("0.10004")), "criteria.value_scale"),     # NUMERIC(19, 4)
    (Condition("amount", ">", __import__("platform_core.kernel", fromlist=["Money"]).Money(Decimal("1.00001"), "CAD")),
     "criteria.value_scale"),
    (Condition("s", "<", "b"), "criteria.op_not_allowed"),                 # text ordering (note 5)
    (Condition("s", "between", ("a", "b")), "criteria.op_not_allowed"),
    (Condition("b", ">", False), "criteria.op_not_allowed"),
])
def test_r8_operand_types_are_enforced(cond, code):
    c = Criteria((cond,))
    with pytest.raises(BusinessError) as e:
        compile_criteria(c, CritRow, None, {})
    assert code_of(e) == code
    with pytest.raises(BusinessError) as e:
        admits(c, ROW, None, {}, model=CritRow)
    assert code_of(e) == code


def test_r8_positive_controls():
    for cond in (Condition("d", "=", Decimal("0.1")), Condition("d", "=", Decimal("0.1000")), Condition("i", "=", 1),
                 Condition("s", "in", ("a",)), Condition("dt", "in", ("{today}", date(2026, 1, 1)))):
        c = Criteria((cond,))
        compile_criteria(c, CritRow, None, {"{today}": date(2026, 1, 5)})
        assert admits(c, ROW, None, {"{today}": date(2026, 1, 5)}, model=CritRow) is True


# ── R9 dynamic imports in the layer guard ─────────────────────────────────────────────────────────
def test_r9_layer_guard_flags_dynamic_imports(tmp_path):
    from platform_core import _layers

    from ..architecture.layer_guard import Table as LTable
    from ..architecture.layer_guard import check_layers
    files = {
        "platform_core/__init__.py": "", "platform_core/_layers.py": "",
        "platform_core/kernel/__init__.py": "",
        "platform_core/kernel/x.py": "import importlib\nm = importlib.import_module('platform_core.data')\n"
                                     "n = __import__('platform_core.auditing')\n",
        "platform_core/kernel/ok.py": "import json\n",
        "platform_core/data/__init__.py": "", "platform_core/auditing/__init__.py": "",
        "platform_core/records/__init__.py": "",
    }
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body))
    table = LTable(root="platform_core", layers=_layers.LAYERS, api_rank="8.2", bootstrap="platform_core.bootstrap",
                   unranked=frozenset({"platform_core", "platform_core._layers"}), rank_key=_layers.rank_key)
    problems = check_layers(tmp_path, table)
    assert any("x.py:2: dynamic import" in p for p in problems), problems
    assert any("x.py:3: dynamic import" in p for p in problems), problems
    assert not any("ok.py" in p for p in problems)  # positive control


# ── R10 max_rounds ────────────────────────────────────────────────────────────────────────────────
class Looper(HookBase):
    name, rank, consumes = "t.loop", 60, ("loop",)

    def __init__(self):
        self.runs = 0

    async def before_commit(self, uow):
        self.runs += 1
        uow.unread("loop", self)
        if self.runs < self.stop_after:
            uow.items["loop"].append("again")


@pytest.mark.parametrize("stop_after,ok", [(3, True), (4, False)])
async def test_r10_max_rounds_is_exact(engine, stop_after, ok):
    looper = Looper()
    looper.stop_after = stop_after
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [looper], max_rounds=3)
    async with factory(make_ctx()) as uow:
        uow.items["loop"].append("start")
        if ok:  # positive control: exactly max_rounds rounds of work is allowed
            await uow.commit()
        else:
            with pytest.raises(PlatformError) as e:
                await uow.commit()
            assert code_of(e) == "uow.event_loop"
    assert looper.runs == min(stop_after, 3)


# ── R11 created_at is always uow.now ──────────────────────────────────────────────────────────────
async def test_r11_created_at_cannot_be_backdated(factory):
    async with factory(make_ctx()) as uow:
        forged = AuditLog(actor_id="u1", actor_kind="user", actor_name="U", correlation_id="c", origin="test",
                          action="backdate.probe", result="success", created_at=datetime(2020, 1, 1, tzinfo=UTC))
        honest = SpikeDoc(id=1, unit_id=1, title="h")
        uow.session.add_all([forged, honest])
        await uow.commit()
        assert forged.created_at == uow.now and honest.created_at == uow.now


# ── R12 part root bump never skipped ──────────────────────────────────────────────────────────────
async def test_r12_root_bump_reads_root_unfiltered_or_refuses(ffactory, seeded, engine):
    async with ffactory(make_ctx("unit:1")) as uow:  # doc 3 is in unit 2, hidden from this actor
        uow.session.add_all([SpikeLine(doc_id=3, qty=1), SpikeLine(doc_id=1, qty=1)])
        await uow.commit()
    async with engine.connect() as conn:
        versions = dict((await conn.execute(text("SELECT id, version FROM spike_doc WHERE id IN (1, 3)"))).all())
    assert versions == {1: 2, 3: 2}  # hidden root bumped too; visible root as positive control
    async with ffactory(make_ctx("unit:1")) as uow:
        uow.session.add(SpikeLine(doc_id=999, qty=1))
        with pytest.raises(BusinessError) as e:
            await uow.flush()
        assert code_of(e) == "record.part_root_missing"


# ── R13 TRUNCATE and partition runway ─────────────────────────────────────────────────────────────
async def test_r13_truncate_is_refused_without_the_purge_flag(engine):
    from sqlalchemy.exc import DBAPIError

    from platform_core.auditing import months_from, partition_name
    future = partition_name("platform_audit_log", months_from(datetime.now(UTC).date(), 3)[-1])
    for target in ("platform_audit_log", future, "platform_security_event"):
        with pytest.raises(DBAPIError) as e:
            async with engine.begin() as conn:
                await conn.execute(text(f"TRUNCATE {target}"))
        assert "evidence." in str(e.value.orig)
    async with engine.begin() as conn:  # positive control: retention's purge flag
        await conn.execute(text("SET LOCAL platform.purge = 'on'"))
        await conn.execute(text(f"TRUNCATE {future}"))


# ── R14 integrity execute takes no text() ─────────────────────────────────────────────────────────
async def test_r14_integrity_execute_refuses_text(factory):
    async with factory(make_ctx()) as uow:
        with pytest.raises(PlatformError) as e:
            await uow.integrity("x").execute(text("UPDATE spike_doc SET title = title"))
        assert code_of(e) == "uow.integrity_statement"
        assert await uow.integrity("x").execute(update(SpikeDoc).values(amount=0)) == 0  # positive control


# ── R16 Finding params immutable ──────────────────────────────────────────────────────────────────
def test_r16_finding_params_are_immutable_and_hashable():
    src = {"n": 1}
    f = Finding("a.b", Severity.WARN, src)
    src["n"] = 2
    assert f.params["n"] == 1
    with pytest.raises(TypeError):
        f.params["n"] = 3  # type: ignore[index]
    g = Finding("a.b", Severity.WARN, {"n": 1})
    assert f == g and hash(f) == hash(g) and len({f, g}) == 1 and f.digest() == g.digest()
    err = PlatformError("x.y", {"a": 1})
    with pytest.raises(TypeError):
        err.params["a"] = 2  # type: ignore[index]


# ── R17 fixed-offset zones ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("zone", ["Etc/GMT+5", "Etc/GMT-14", "EST", "MST", "HST", "UTC+3", "GMT-5", "Etc/GMT+0"])
def test_r17_fixed_offset_zones_are_refused(zone):
    with pytest.raises(BusinessError) as e:
        SystemClock(zone)
    assert code_of(e) == "time.zone_invalid"


@pytest.mark.parametrize("zone", ["UTC", "Etc/UTC", "America/Toronto", "Asia/Shanghai"])
def test_r17_positive_control(zone):
    SystemClock(zone)


# ── R18 extract / date_part / to_char ─────────────────────────────────────────────────────────────
async def test_r18_more_zone_less_functions_are_refused(factory):
    col = SpikeDoc.created_at
    async with factory(make_ctx()) as uow:
        for bad in (select(extract("day", col)), select(func.date_part("month", col)),
                    select(func.to_char(col, "YYYY-MM"))):
            with pytest.raises(PlatformError) as e:
                await uow.session.execute(bad)
            assert code_of(e) == "time.zone_less_date_cast"
        # positive controls
        await uow.session.execute(select(extract("epoch", col)))
        await uow.session.execute(select(extract("day", func.timezone("America/Toronto", col))))
        await uow.session.execute(select(func.to_char(func.timezone("America/Toronto", col), "YYYY")))


# ── R19 a failing commit under cancellation ───────────────────────────────────────────────────────
class SlowFailingHook(HookBase):
    name, rank, consumes = "t.slowfail", 65, ("audit",)

    def __init__(self):
        self.started = asyncio.Event()

    async def before_commit(self, uow):
        uow.unread("audit", self)
        self.started.set()
        await asyncio.sleep(0.2)
        raise RuntimeError("commit-time failure")


async def test_r19_cancellation_is_not_swallowed_by_a_commit_failure(engine):
    from platform_core.data import commit_shielded
    hook = SlowFailingHook()
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), hook])

    async def owner():
        async with factory(make_ctx()) as uow:
            uow.session.add(SpikeDoc(id=1, unit_id=1, title="x"))
            uow.items["audit"].append("a")
            await commit_shielded(uow)

    t = asyncio.ensure_future(owner())
    await hook.started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError) as e:
        await t
    chain, exc = [], e.value
    while exc is not None and len(chain) < 10:
        chain.append(exc)
        exc = exc.__cause__ or exc.__context__
    assert any(isinstance(x, RuntimeError) for x in chain)  # the commit failure travels with the cancellation
    assert await count_rows(engine, "spike_doc") == 0
    t2 = asyncio.ensure_future(owner())  # positive control: without a cancel the failure itself surfaces
    with pytest.raises(RuntimeError):
        await t2
