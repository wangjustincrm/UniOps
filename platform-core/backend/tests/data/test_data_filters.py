"""Data filters (M1 §2.6 K30, §2.7 disable contract): soft delete hides, and turning a filter off is explicit."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from platform_core.data import DataFilterDef, SoftDelete, UnitOfWorkFactory, default_data_hooks, make_sessionmaker
from platform_core.domain import Repository, data_filter
from platform_core.kernel import BusinessError, NotFound, PermissionDenied, PlatformError
from tests.conftest import make_ctx
from tests.models import SoftThing


class Grants:
    """A PermissionCheck that holds exactly the given keys."""

    def __init__(self, *keys: str):
        self.keys = set(keys)
        self.refused: list[tuple[str, dict]] = []

    async def has(self, uow, key: str) -> bool:
        return key in self.keys

    async def denied(self, uow, action: str, safe) -> None:
        self.refused.append((action, dict(safe)))


def uows(engine, *keys: str, filters=()) -> UnitOfWorkFactory:
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks(), permissions=Grants(*keys),
                             data_filters=filters)


async def seed(f: UnitOfWorkFactory, *names: str) -> list[int]:
    async with f(make_ctx()) as uow:
        rows = [SoftThing(name=n) for n in names]
        uow.session.add_all(rows)
        await uow.commit()
        return [r.id for r in rows]


async def names(uow) -> list[str]:
    return sorted((await uow.session.scalars(select(SoftThing.name))).all())


async def test_a_soft_deleted_row_is_gone_for_every_read_and_stamped(engine):
    f = uows(engine)
    a, b = await seed(f, "keep", "drop")
    ctx = make_ctx(actor_id="u7")
    async with f(ctx) as uow:
        repo = Repository[SoftThing, int](uow)
        row = await repo.get_for(b, "delete", version=1)
        await repo.delete(row)
        await uow.commit()
    async with f(make_ctx()) as uow:
        repo = Repository[SoftThing, int](uow)
        assert await names(uow) == ["keep"]
        assert await repo.find(b) is None
        with pytest.raises(NotFound):
            await repo.get(b)
        assert (await uow.session.scalar(select(func.count()).select_from(SoftThing))) == 1
        assert (await repo.get(a)).name == "keep"  # admission: the other row is still read
        stamped = await uow.integrity("test").count(select(SoftThing).where(
            SoftThing.id == b, SoftThing.deleted_by == "u7", SoftThing.deleted_by_kind == "user",
            SoftThing.deleted_at.is_not(None)))
        assert stamped == 1


async def test_a_soft_delete_row_is_never_deleted_with_a_delete(engine):
    f = uows(engine)
    (a,) = await seed(f, "x")
    async with f(make_ctx()) as uow:
        row = await Repository[SoftThing, int](uow).get(a)
        await uow.session.delete(row)
        with pytest.raises(BusinessError) as e:
            await uow.commit()
    assert e.value.code == "record.hard_delete_refused"


async def test_disable_shows_deleted_rows_in_the_block_only_and_is_audited(engine):
    f = uows(engine, "things.restore")
    a, b = await seed(f, "keep", "drop")
    async with f(make_ctx()) as uow:
        await Repository[SoftThing, int](uow).delete(await Repository[SoftThing, int](uow).get_for(b, version=1))
        await uow.commit()
    async with f(make_ctx()) as uow:
        assert data_filter.is_enabled(uow, SoftDelete)
        async with data_filter.disable(uow, SoftDelete, reason="restore screen", require="things.restore"):
            assert not data_filter.is_enabled(uow, SoftDelete)
            assert await names(uow) == ["drop", "keep"]
            async with data_filter.disable(uow, SoftDelete, reason="nested", require="things.restore"):
                pass
            assert await names(uow) == ["drop", "keep"]  # nesting: the outer block is still open
        assert await names(uow) == ["keep"]
        audit = list(uow.items["audit"])
    assert [(e.action, e.result, e.safe["filters"], e.safe["reason"]) for e in audit] == [
        ("data_filter.disable", "success", "platform.soft_delete", "restore screen"),
        ("data_filter.disable", "success", "platform.soft_delete", "nested")]


async def test_disable_needs_a_reason_a_permission_and_the_actor_holding_it(engine):
    f = uows(engine)  # holds nothing
    grants = f.permissions
    async with f(make_ctx()) as uow:
        with pytest.raises(BusinessError) as e:
            async with data_filter.disable(uow, SoftDelete, reason="  ", require="things.restore"):
                pass
        assert e.value.code == "filter.reason_required"
        with pytest.raises(PlatformError) as e:
            async with data_filter.disable(uow, SoftDelete, reason="why"):
                pass
        assert e.value.code == "filter.permission_required"
        with pytest.raises(PermissionDenied) as e:
            async with data_filter.disable(uow, SoftDelete, reason="why", require="things.restore"):
                pass
        assert e.value.code == "filter.disable_denied"
        # the refusal goes where a rollback cannot remove it, and never into this transaction
        assert grants.refused == [("data_filter.disable", {"filters": "platform.soft_delete"})]
        assert list(uow.items["audit"]) == []
        with pytest.raises(BusinessError) as e:
            async with data_filter.disable(uow, "nope.filter", reason="why", require="x"):
                pass
        assert e.value.code == "filter.unknown"
        assert data_filter.is_enabled(uow, SoftDelete)


async def test_only_the_token_suspends_a_filter(engine):
    async with uows(engine)(make_ctx()) as uow:
        with pytest.raises(PlatformError) as e:
            uow.filter_state.suspend(["platform.soft_delete"], token=object())
    assert e.value.code == "data.filter_forged"


async def test_a_module_filter_hides_its_rows_and_an_unaudited_one_needs_only_a_reason(engine):
    drafts = DataFilterDef("things.no_drafts", SoftThing, lambda t: ~t.c.name.like("draft%"), audited=False)
    f = uows(engine, filters=[drafts])
    await seed(f, "draft one", "final")
    async with f(make_ctx()) as uow:
        assert await names(uow) == ["final"]
        async with data_filter.disable(uow, "things.no_drafts", reason="show drafts"):
            assert await names(uow) == ["draft one", "final"]
        assert list(uow.items["audit"]) == []


def test_filter_names_are_checked_when_the_factory_is_made(engine):
    sm = make_sessionmaker(engine)
    with pytest.raises(PlatformError) as e:
        UnitOfWorkFactory(sm, data_filters=[DataFilterDef("platform.mine", SoftThing, lambda t: t.c.id > 0)])
    assert e.value.code == "filter.name_reserved"
    twice = DataFilterDef("things.x", SoftThing, lambda t: t.c.id > 0)
    with pytest.raises(PlatformError) as e:
        UnitOfWorkFactory(sm, data_filters=[twice, twice])
    assert e.value.code == "filter.duplicate"
