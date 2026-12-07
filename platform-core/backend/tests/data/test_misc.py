"""Check -> Finding, ConstraintCodes and the time guard (CORE_DESIGN §4.2, §4.1 Time model)."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import Column, Date, DateTime, Integer, MetaData, Table, cast, func, select
from sqlalchemy.exc import IntegrityError

from platform_core.auditing import PlatformBase
from platform_core.data import (Ack, ConstraintCode, ConstraintCodes, bind_digest, naive_timestamp_columns,
                                run_checks, unresolved)
from platform_core.kernel import BusinessError, Conflict, Finding, PlatformError, Severity

from ..conftest import make_ctx
from ..models import SpikeBase, SpikeDoc


class TitleNotReserved:
    code = "spike.title_reserved"

    def __init__(self, severity):
        self.severity = severity

    async def __call__(self, uow, entity, change):
        if change.get("title") == "admin":
            return Finding(self.code, self.severity, {}, field="title")
        return None


class TitleTaken:
    """A uniqueness Check through an integrity read: sees every row, returns no rows."""

    code = "spike.title_taken"

    async def __call__(self, uow, entity, change):
        stmt = select(SpikeDoc.id).where(SpikeDoc.title == change["title"])
        return Finding(self.code, Severity.CONFIRM, {}, field="title") \
            if await uow.integrity("spike.unique_title").exists(stmt) else None


async def test_checks_produce_findings_and_acks_bind_to_target(factory):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="taken"))
        await uow.flush()
        found = await run_checks([TitleNotReserved(Severity.REASON), TitleTaken()], uow, None,
                                 {"title": "taken"})
        assert [f.code for f in found] == ["spike.title_taken"]
        found = await run_checks([TitleNotReserved(Severity.REASON)], uow, None, {"title": "admin"})
        f = found[0]
        target = "spike.doc:1@1"
        assert unresolved(found, None, target=target) == found
        assert unresolved(found, Ack(frozenset({bind_digest(f, target=target)})), target=target) == found  # no reason
        assert unresolved(found, Ack(frozenset({bind_digest(f, target=target)}), "approved"), target=target) == ()
        assert unresolved(found, Ack(frozenset({bind_digest(f, target="spike.doc:1@2")}), "x"), target=target) == found
        block = Finding("x", Severity.BLOCK)
        assert unresolved([block], Ack(frozenset({bind_digest(block, target=target)}), "r"), target=target) == (block,)
        assert unresolved([Finding("w", Severity.WARN)], None, target=target) == ()


async def test_constraint_codes_map_by_name(factory):
    codes = ConstraintCodes([ConstraintCode("spike.doc.title_taken", "uq_spike_doc_title")])
    assert codes.code_for("uq_spike_doc_title") == "spike.doc.title_taken"
    with pytest.raises(ValueError):
        ConstraintCodes([ConstraintCode("a.b", "c"), ConstraintCode("a.d", "c")])
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeDoc(id=1, unit_id=1, title="x"), SpikeDoc(id=2, unit_id=1, title="x")])
        with pytest.raises(IntegrityError) as e:
            await uow.flush()
    err = codes.translate(e.value)
    assert isinstance(err, Conflict) and err.code == "spike.doc.title_taken" and err.status == 409
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=3, unit_id=1, title="neg", amount=-1))
        with pytest.raises(IntegrityError) as e:
            await uow.flush()
    err = codes.translate(e.value)
    assert err.code == "db.constraint_unmapped" and err.status == 500 and dict(err.params) == {}
    mapped = ConstraintCodes([ConstraintCode("spike.doc.amount_negative", "ck_spike_doc_amount_positive")])
    err = mapped.translate(e.value)
    assert isinstance(err, BusinessError) and err.code == "spike.doc.amount_negative"


def test_naive_timestamp_columns_refused():
    md = MetaData()
    Table("t_naive", md, Column("id", Integer, primary_key=True), Column("at", DateTime()),
          Column("wall", DateTime()), Column("ok", DateTime(timezone=True)))
    assert naive_timestamp_columns(md, local_datetime={"t_naive.wall"}) == ["field.naive_timestamp: t_naive.at"]
    assert naive_timestamp_columns(PlatformBase.metadata) == []
    assert naive_timestamp_columns(SpikeBase.metadata) == []


async def test_zone_less_date_casts_are_refused(factory):
    async with factory(make_ctx()) as uow:
        s = uow.session
        for bad in (select(cast(SpikeDoc.created_at, Date)), select(func.date(SpikeDoc.created_at)),
                    select(func.date_trunc("day", SpikeDoc.created_at))):
            with pytest.raises(PlatformError) as e:
                await s.execute(bad)
            assert e.value.code == "time.zone_less_date_cast"
        # zone-aware forms pass
        await s.execute(select(func.date_trunc("day", SpikeDoc.created_at, "America/Toronto")))
        await s.execute(select(cast(func.timezone("America/Toronto", SpikeDoc.created_at), Date)))
        assert isinstance(datetime.now(), datetime)
