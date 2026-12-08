"""Keys and column mixins (CORE_DESIGN §4.2): IntKey/UuidKey/natural key, Versioned, Deactivatable,
PartOf, AppendOnly, make_base."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import DateTime, select
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from platform_core.data import NAMING, Entity, make_base, uuid7
from platform_core.kernel import BusinessError, Conflict, PlatformError

from ..conftest import make_ctx
from ..models import NaturalThing, SpikeDoc, SpikeEntry, SpikeLine, UuidThing


def test_make_base_naming_and_timestamptz():
    Base = make_base("t_schema")

    class T(Entity[int], Base):
        __tablename__ = "t_x"
        at: Mapped[datetime]

    assert all(Base.metadata.naming_convention[k] == v for k, v in NAMING.items())
    assert isinstance(T.__table__.c.at.type, DateTime) and T.__table__.c.at.type.timezone
    assert T.__table__.primary_key.name == "pk_t_x"
    assert make_base("t_schema").metadata is not Base.metadata  # one per application; tests make their own


def test_no_base_declares_a_key():
    from platform_core.data import Audited, Deactivatable, Entity, HasCreationTime, Versioned
    for mixin in (Entity, HasCreationTime, Audited, Versioned, Deactivatable):
        assert not hasattr(mixin, "id")


def test_uuid7_shape():
    a, b = uuid7(), uuid7()
    assert a.version == 7 and a.variant == "specified in RFC 4122" and a != b
    assert a.int >> 80 <= b.int >> 80  # time-ordered prefix


async def test_int_uuid_and_natural_keys(factory):
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeDoc(id=7, unit_id=1, title="int"), UuidThing(name="u"),
                             NaturalThing(code="EA", name="each")])
        await uow.commit()
    async with factory(make_ctx()) as uow:
        assert (await uow.session.get(SpikeDoc, 7)).title == "int"
        u = (await uow.session.scalars(select(UuidThing))).one()
        assert u.id.version == 7 and (await uow.session.get(UuidThing, u.id)).name == "u"
        assert (await uow.session.get(NaturalThing, "EA")).name == "each"


async def test_versioned_explicit_compare_and_race(factory):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="v"))
        await uow.commit()
    async with factory(make_ctx()) as uow:
        doc = await uow.session.get(SpikeDoc, 1)
        assert doc.version == 1
        with pytest.raises(Conflict) as e:
            doc.check_version(0)
        assert e.value.code == "record.stale_version"
        doc.check_version(1)
        async with factory.sessionmaker() as other:  # a concurrent writer wins the race
            d2 = await other.get(SpikeDoc, 1)
            d2.title = "other"
            await other.commit()
        doc.title = "mine"
        with pytest.raises(StaleDataError):
            await uow.flush()  # version_id_col guards the race between read and write


async def test_deactivatable(factory):
    async with factory(make_ctx()) as uow:
        doc = SpikeDoc(id=1, unit_id=1, title="d")
        uow.session.add(doc)
        await uow.flush()
        assert doc.active
        doc.deactivate(uow)
        assert (doc.active, doc.deactivated_by, doc.deactivated_by_kind, doc.deactivated_at) == (False, "u1", "user", uow.now)
        with pytest.raises(Conflict) as e:
            doc.deactivate(uow)
        assert e.value.code == "record.not_active"
        doc.reactivate(uow)
        assert doc.active and doc.deactivated_at is None
        await uow.commit()


async def test_part_write_bumps_root_version_once_per_flush(factory):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="root"))
        await uow.commit()
    async with factory(make_ctx()) as uow:
        uow.session.add_all([SpikeLine(doc_id=1, qty=1), SpikeLine(doc_id=1, qty=2)])
        await uow.flush()
        root = await uow.session.get(SpikeDoc, 1)
        assert root.version == 2  # two lines, one bump
        line = (await uow.session.scalars(select(SpikeLine).where(SpikeLine.qty == 1))).one()
        line.qty = 5
        await uow.flush()
        assert root.version == 3
        await uow.session.delete(line)
        await uow.flush()
        assert root.version == 4
        await uow.commit()


async def test_append_only_refuses_update_and_delete(factory):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeEntry(id=1, amount=10))
        await uow.commit()
    async with factory(make_ctx()) as uow:
        e = await uow.session.get(SpikeEntry, 1)
        e.note = "allowed: in the mutable allowlist"
        await uow.flush()
        e.amount = 11
        with pytest.raises(BusinessError) as err:
            await uow.flush()
        assert err.value.code == "record.append_only" and err.value.params["op"] == "update"
        assert uow.poisoned  # a refusal raised during flush poisons the UoW
        with pytest.raises(PlatformError):
            await uow.commit()
    async with factory(make_ctx()) as uow:
        await uow.session.delete(await uow.session.get(SpikeEntry, 1))
        with pytest.raises(BusinessError) as err:
            await uow.flush()
        assert err.value.params["op"] == "delete"
