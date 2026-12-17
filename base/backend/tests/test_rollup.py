"""The one-level roll-up over a tree (uniops_base/rollup.py, phase 2 gap 13): per node under a parent, the records filed
at it or below it — through the list's own query, inside the data filter, with field access on its sums. Throwaway
pt_ru_ tables of their own registry. Each rule has a deny and an admit."""
from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Boolean, Integer, Numeric, String
from sqlalchemy.ext.asyncio import AsyncAttrs, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base.db import SESSION_OPTIONS
from uniops_base.errors import NotFound
from uniops_base.query import QuerySpec, parse_filter
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.rollup import RollupService
from uniops_base.services import ReadOnlyService
from uniops_base.tree import Hierarchical
from uniops_base.uow import UnitOfWorkFactory
from tests.conftest import actor_with, fake_permissions


class Base(AsyncAttrs, DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("roll-up test types")


class Place(R, Hierarchical, Base, record_type="pt.ru_place", label="Place", read="pt.places", write="pt.places"):
    __tablename__ = "pt_ru_places"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


class Job(R, Base, record_type="pt.ru_job", label="Job", read="pt.jobs", write="pt.jobs"):
    __tablename__ = "pt_ru_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20))
    place_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hours: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    open: Mapped[bool] = mapped_column(Boolean)


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str


class JobRepository(Repository[Job]):
    model = Job
    list_fields = ("code", "hours", "open", "place_id")
    summable = ("hours",)


class Jobs(ReadOnlyService[Job, JobRead]):
    repo_cls = JobRepository
    read_schema = JobRead
    read_permission = "pt.jobs"


class JobsByPlace(RollupService):
    records = Jobs
    tree = Place
    filed = "place_id"
    tree_read = "pt.places"
    sums = ("hours",)
    split = ("open", (True, False))


HIDE = df.Specification("hide_secret", lambda c: c.code != "secret", lambda r: r.code != "secret")


class Restrictive:
    """Test only: a person sees no job coded 'secret'."""
    name = "test-rollup"

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        return HIDE if record_type == "pt.ru_job" else None


@pytest.fixture
def restrictive():
    old = df.use_scope_policy(Restrictive())
    yield
    df.use_scope_policy(old)


@pytest_asyncio.fixture
async def uows(db_engine):
    tables = [Base.metadata.tables[t] for t in ("pt_ru_places", "pt_ru_jobs")]
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))
        await c.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
        # North (1) › Toronto (2) › Dock (4); North › Ottawa (3); South (5), empty
        await c.execute(sa.insert(Place.__table__), [
            {"id": 1, "parent_id": None, "path": "/1/", "depth": 1, "name": "North"},
            {"id": 2, "parent_id": 1, "path": "/1/2/", "depth": 2, "name": "Toronto"},
            {"id": 3, "parent_id": 1, "path": "/1/3/", "depth": 2, "name": "Ottawa"},
            {"id": 4, "parent_id": 2, "path": "/1/2/4/", "depth": 3, "name": "Dock"},
            {"id": 5, "parent_id": None, "path": "/5/", "depth": 1, "name": "South"}])
        await c.execute(sa.insert(Job.__table__), [
            {"id": 1, "code": "a", "place_id": 2, "hours": Decimal("1.50"), "open": True},
            {"id": 2, "code": "b", "place_id": 4, "hours": Decimal("2.00"), "open": False},
            {"id": 3, "code": "secret", "place_id": 3, "hours": Decimal("9.00"), "open": True},
            {"id": 4, "code": "c", "place_id": 1, "hours": Decimal("0.25"), "open": True},
            {"id": 5, "code": "d", "place_id": None, "hours": Decimal("4.00"), "open": False}])
    yield UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), permissions=fake_permissions)
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))


async def level(uows, actor, parent=None, spec=None):
    async with uows(actor) as uow:
        return await JobsByPlace(uow).level(parent, spec)


def counts(out) -> dict[str, int]:
    return {r["name"]: r["count"] for r in out["rows"]}


async def test_a_record_counts_once_at_every_node_above_it_with_its_sums_and_split(uows):
    out = await level(uows, actor_with("pt.jobs", "pt.places"))
    assert counts(out) == {"North": 4, "South": 0}                                 # a, b, secret, c under North
    north = out["rows"][0]
    assert north["sums"] == {"hours": "12.75"} and north["more"] is True
    assert north["split"] == [{"value": True, "count": 3}, {"value": False, "count": 1}]
    assert out["total"]["count"] == 4 and out["unfiled"]["count"] == 1           # d is filed nowhere
    down = await level(uows, actor_with("pt.jobs", "pt.places"), parent=1)
    assert counts(down) == {"Ottawa": 1, "Toronto": 2} and down["here"]["count"] == 1  # c is filed at North itself
    assert down["parent"] == {"id": 1, "name": "North"}


async def test_a_person_counts_only_the_rows_they_could_open(uows, restrictive):
    out = await level(uows, actor_with("pt.jobs", "pt.places"))                  # deny: the secret job is not counted
    assert counts(out) == {"North": 3, "South": 0} and out["rows"][0]["sums"] == {"hours": "3.75"}
    down = await level(uows, actor_with("pt.jobs", "pt.places"), parent=1)
    assert counts(down) == {"Ottawa": 0, "Toronto": 2}
    df.use_scope_policy(df.Unrestricted())                                         # admit: the same person, no rule
    assert counts(await level(uows, actor_with("pt.jobs", "pt.places"))) == {"North": 4, "South": 0}


async def test_without_the_trees_key_only_nodes_with_records_are_named(uows, restrictive):
    out = await level(uows, actor_with("pt.jobs"))                                 # deny: South and Ottawa unnamed
    assert counts(out) == {"North": 3} and out["every_node"] is False
    assert counts(await level(uows, actor_with("pt.jobs"), parent=1)) == {"Toronto": 2}
    with pytest.raises(NotFound):                                                  # nothing visible under Ottawa
        await level(uows, actor_with("pt.jobs"), parent=3)
    assert counts(await level(uows, actor_with("pt.jobs"), parent=2)) == {"Dock": 1}  # admit: a node with records
    toronto = next(r for r in (await level(uows, actor_with("pt.jobs"), parent=1))["rows"] if r["name"] == "Toronto")
    assert toronto["more"] is True                                                 # b is below Toronto


async def test_the_lists_read_key_and_its_filters_apply(uows):
    from uniops_base.errors import BusinessError
    with pytest.raises(BusinessError):                                             # deny: no read key for the jobs
        await level(uows, actor_with("pt.places"))
    out = await level(uows, actor_with("pt.jobs", "pt.places"), spec=QuerySpec(filters=[parse_filter("open:eq:true")]))
    assert counts(out) == {"North": 3, "South": 0}                                 # admit: the list's own filter
    with pytest.raises(BusinessError):                                             # a field the list does not have
        await level(uows, actor_with("pt.jobs"), spec=QuerySpec(filters=[parse_filter("nope:eq:1")]))


async def test_a_sum_or_split_over_a_field_you_cannot_see_whole_is_withheld(uows, monkeypatch):
    monkeypatch.setattr(JobRepository, "_plan", lambda self: {"hours": "hidden", "open": "hidden"})
    out = await level(uows, actor_with("pt.jobs", "pt.places"))                    # deny: hidden, not named
    assert out["rows"][0]["sums"] == {} and "split" not in out["rows"][0] and out["withheld"] is None
    monkeypatch.setattr(JobRepository, "_plan", lambda self: {"hours": "masked"})
    out = await level(uows, actor_with("pt.jobs", "pt.places"))                    # deny: masked, said in words
    assert out["rows"][0]["sums"] == {} and out["withheld"] == {"hours": "Not totalled: you see this field only in part"}
    monkeypatch.setattr(JobRepository, "_plan", lambda self: {})
    assert (await level(uows, actor_with("pt.jobs", "pt.places")))["rows"][0]["sums"] == {"hours": "12.75"}  # admit


def test_a_rollup_is_checked_when_it_is_declared():
    with pytest.raises(TypeError, match="filed"):
        type("Bad", (RollupService,), {"records": Jobs, "tree": Place, "filed": "nowhere"})
    with pytest.raises(TypeError, match="Hierarchical"):
        type("Bad", (RollupService,), {"records": Jobs, "tree": Job, "filed": "place_id"})
    with pytest.raises(TypeError, match="sums"):
        type("Bad", (RollupService,), {"records": Jobs, "tree": Place, "filed": "place_id", "sums": ("code",)})
    type("Good", (RollupService,), {"records": Jobs, "tree": Place, "filed": "place_id", "sums": ("hours",)})
