"""The RecordChild read contract (platform/record_access.py, design F0.4): a record's type read and its parents' read
(403 when missing), the row and its parents there and visible (one 404, the same bytes for hidden and missing), a virtual
type as the set of its rows, the chain bounded. Throwaway pt_ tables and a registry of their own."""
from __future__ import annotations

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.session import SESSION_OPTIONS
from app.platform.authorization import PermissionDenied
from app.platform.errors import NotFound
from app.platform.record_access import RecordAccess, unrestricted
from app.platform.records import Record, validate_record_types
from app.platform.registry import Registry
from app.platform.uow import UnitOfWorkFactory
from tests.platform.conftest import actor_with, fake_permissions


class Base(DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("record access test types")


class Head(R, Base, record_type="pt.head", label="Head", read="pt.read", write="pt.operate", key_field="code"):
    __tablename__ = "pt_ra_heads"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)


class Line(R, Base, record_type="pt.line", label="Line", read="pt.read", write="pt.operate", parent="pt.head",
           parent_key="head_code"):
    __tablename__ = "pt_ra_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    head_code: Mapped[str | None] = mapped_column(ForeignKey("pt_ra_heads.code"), nullable=True)
    tag: Mapped[str] = mapped_column(String(20))


class Note(R, Base, record_type="pt.note", label="Note", read="pt.notes", parent="pt.line", parent_key="line_id"):
    __tablename__ = "pt_ra_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("pt_ra_lines.id"))


_TAGS = select(Line.__table__.c.id, Line.__table__.c.tag).subquery("pt_ra_tags")


class Tag(R, Base, record_type="pt.tag", label="Tag", read="pt.read", key_field="tag"):
    """Virtual: one tag names every line that carries it."""
    __table__ = _TAGS
    __mapper_args__ = {"primary_key": [_TAGS.c.id]}


TYPES = R.__record_registry__


@pytest_asyncio.fixture
async def rows(db_engine):
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=[Note.__table__, Line.__table__, Head.__table__]))
        await c.run_sync(lambda sc: Base.metadata.create_all(sc, tables=[Head.__table__, Line.__table__, Note.__table__]))
        await c.execute(sa.insert(Head.__table__), [{"id": 1, "code": "H1"}, {"id": 2, "code": "H2"}])
        await c.execute(sa.insert(Line.__table__), [{"id": 10, "head_code": "H1", "tag": "red"},
                                                    {"id": 11, "head_code": "H2", "tag": "red"},
                                                    {"id": 12, "head_code": "H2", "tag": "blue"},
                                                    {"id": 13, "head_code": None, "tag": "lost"}])
        await c.execute(sa.insert(Note.__table__), [{"id": 100, "line_id": 10}, {"id": 101, "line_id": 12}])
    yield
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=[Note.__table__, Line.__table__, Head.__table__]))


@pytest.fixture
def uows(db_engine, rows):
    return UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), permissions=fake_permissions)


def hiding(*hidden: tuple[str, object]):
    async def visible(uow, rt, keys):  # noqa: ARG001
        return {k for k in keys if (rt.key, k) not in hidden}
    return visible


ALL = ("pt.read", "pt.notes", "pt.operate")


def test_the_test_types_are_sound():
    assert validate_record_types([TYPES.get(k) for k in TYPES.keys()], set(ALL)) == []
    assert TYPES.get("pt.tag").virtual and not TYPES.get("pt.line").virtual


async def test_a_child_is_read_through_its_parents_and_answers_its_root(uows):
    async with uows(actor_with(*ALL)) as u:
        rt, root = await RecordAccess(TYPES).may_read(u, "pt.note", 100)
        assert (rt.key, root.code) == ("pt.head", "H1")
        rt, root = await RecordAccess(TYPES).may_read(u, "pt.line", 12)
        assert (rt.key, root.id) == ("pt.head", 2)


@pytest.mark.parametrize("missing", ["pt.notes", "pt.read"])
async def test_without_the_type_s_read_or_a_parent_s_read_it_is_403(uows, missing):
    """The note's own read (pt.notes) and its parents' (pt.read): each one is needed."""
    async with uows(actor_with(*(k for k in ALL if k != missing))) as u:
        with pytest.raises(PermissionDenied):
            await RecordAccess(TYPES).may_read(u, "pt.note", 100)
    async with uows(actor_with(*ALL)) as u:  # the admission half
        assert (await RecordAccess(TYPES).may_read(u, "pt.note", 100))[0].key == "pt.head"


async def test_403_comes_before_the_row_so_it_says_nothing_of_one(uows):
    async with uows(actor_with()) as u:
        for rid in (100, 99_999):
            with pytest.raises(PermissionDenied):
                await RecordAccess(TYPES).may_read(u, "pt.note", rid)


@pytest.mark.parametrize(("hidden", "why"), [
    ((("pt.note", 100),), "the record itself hidden"),
    ((("pt.line", 10),), "its parent hidden"),
    ((("pt.head", "H1"),), "its root hidden"),
])
async def test_a_hidden_record_or_parent_is_the_same_404_as_a_missing_one(uows, hidden, why):  # noqa: ARG001
    async with uows(actor_with(*ALL)) as u:
        access = RecordAccess(TYPES, visible=hiding(*hidden))
        with pytest.raises(NotFound) as hid:
            await access.may_read(u, "pt.note", 100)
    # The missing one: the same id, its row gone (deleted in this unit, never committed).
    async with uows(actor_with(*ALL)) as u:
        await u.session.execute(sa.delete(Note.__table__).where(Note.__table__.c.id == 100))
        with pytest.raises(NotFound) as missing:
            await RecordAccess(TYPES).may_read(u, "pt.note", 100)
    assert hid.value.to_body() == missing.value.to_body()
    assert hid.value.status_code == missing.value.status_code == 404


async def test_with_nothing_hidden_the_same_record_is_admitted(uows):
    async with uows(actor_with(*ALL)) as u:
        access = RecordAccess(TYPES, visible=hiding(("pt.note", 101)))  # another record hidden: no effect
        assert (await access.may_read(u, "pt.note", 100))[1].code == "H1"


async def test_by_pk_reads_a_record_by_its_primary_key_where_its_key_field_is_another(uows):
    """A route's /{id} is the primary key; a head is named by its code (key_field) — the scope hook still sees the code."""
    async with uows(actor_with(*ALL)) as u:
        assert (await RecordAccess(TYPES).may_read(u, "pt.head", 1, by_pk=True))[1].code == "H1"
        with pytest.raises(NotFound):
            await RecordAccess(TYPES).may_read(u, "pt.head", 99, by_pk=True)
        with pytest.raises(NotFound):  # by key, 1 is no code
            await RecordAccess(TYPES).may_read(u, "pt.head", 1)
        with pytest.raises(NotFound):
            await RecordAccess(TYPES, visible=hiding(("pt.head", "H1"))).may_read(u, "pt.head", 1, by_pk=True)


async def test_a_broken_chain_is_a_404(uows):
    """A line whose head is not named: its parent cannot be reached, so it is not there for anyone."""
    async with uows(actor_with(*ALL)) as u:
        with pytest.raises(NotFound):
            await RecordAccess(TYPES).may_read(u, "pt.line", 13)
        assert (await RecordAccess(TYPES).may_read(u, "pt.line", 10))[1].code == "H1"


async def test_a_chain_longer_than_max_depth_is_a_mistake_not_a_404(uows):
    deep = Registry("deep")
    for i in range(7):
        deep.register(f"pt.d{i}", TYPES.get("pt.head").__class__(key=f"pt.d{i}", model=Head, label="D", read="pt.read",
                                                                 write=None, parent=f"pt.d{i + 1}" if i < 6 else None))
    async with uows(actor_with(*ALL)) as u:
        with pytest.raises(ValueError, match="longer than"):
            await RecordAccess(deep).may_read(u, "pt.d0", 1)


async def test_an_undeclared_hop_fails_closed_never_a_500(uows):
    """A child whose parent_key is no foreign key to its parent (startup validation refuses one; here built by hand)."""
    from dataclasses import replace
    broken = Registry("broken")
    broken.register("pt.head", TYPES.get("pt.head"))
    broken.register("pt.line", replace(TYPES.get("pt.line"), parent_key="tag"))
    async with uows(actor_with(*ALL)) as u:
        with pytest.raises(NotFound):
            await RecordAccess(broken).may_read(u, "pt.line", 10)
        assert (await RecordAccess(TYPES).may_read(u, "pt.line", 10))[1].code == "H1"  # declared: admitted


async def test_an_unknown_type_is_a_404(uows):
    async with uows(actor_with(*ALL)) as u:
        with pytest.raises(NotFound):
            await RecordAccess(TYPES).may_read(u, "pt.ghost", 1)


async def test_a_virtual_type_is_every_row_with_its_key_and_visible_when_one_is(uows):
    async with uows(actor_with(*ALL)) as u:
        rt, rows = await RecordAccess(TYPES).may_read(u, "pt.tag", "red")
        assert rt.key == "pt.tag" and sorted(r.id for r in rows) == [10, 11]
        with pytest.raises(NotFound):
            await RecordAccess(TYPES).may_read(u, "pt.tag", "green")
        with pytest.raises(NotFound):  # hidden: the same as none
            await RecordAccess(TYPES, visible=hiding(("pt.tag", "red"))).may_read(u, "pt.tag", "red")


async def test_may_write_needs_the_type_s_write_and_the_parents_read(uows):
    async with uows(actor_with("pt.read")) as u:
        with pytest.raises(PermissionDenied):
            await RecordAccess(TYPES).may_write(u, "pt.line", 10)
    async with uows(actor_with("pt.read", "pt.operate")) as u:
        assert (await RecordAccess(TYPES).may_write(u, "pt.line", 10))[1].code == "H1"
    async with uows(actor_with(*ALL)) as u:  # a read-only type is written by nobody: a function refusal
        with pytest.raises(PermissionDenied):
            await RecordAccess(TYPES).may_write(u, "pt.note", 100)


async def test_visible_ids_asks_the_scope_hook_only(uows):
    async with uows(actor_with(*ALL)) as u:
        assert await RecordAccess(TYPES).visible_ids(u, "pt.head", ["H1", "H2"]) == {"H1", "H2"}
        assert await RecordAccess(TYPES, visible=hiding(("pt.head", "H2"))).visible_ids(u, "pt.head", ["H1", "H2"]) == {"H1"}
        assert await unrestricted(u, TYPES.get("pt.head"), [1]) == {1}


async def test_may_see_checks_no_function_permission_and_hides_as_may_read_does(uows):
    """For a route guarded by its own permission: no 403 from the contract, the same 404 for hidden and missing."""
    async with uows(actor_with()) as u:  # no permission at all: the route's own guard is what refuses, not this
        rt, root = await RecordAccess(TYPES).may_see(u, "pt.note", 100)
        assert (rt.key, root.code) == ("pt.head", "H1")
        for access, rid in ((RecordAccess(TYPES, visible=hiding(("pt.head", "H1"))), 100), (RecordAccess(TYPES), 99_999)):
            with pytest.raises(NotFound) as e:
                await access.may_see(u, "pt.note", rid, for_write=True)
            assert e.value.code == "entity.not_found"


class _HideH2:
    """Test only: a person sees no head H2 (nor, through it, its lines and notes)."""
    name = "test-hide-h2"

    def grant(self, actor):  # noqa: ARG002
        from app.platform.data_filter import POLICY
        return POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        from app.platform.data_filter import Specification
        if record_type == "pt.head":
            return Specification("not_h2", lambda c: c.code != "H2", lambda r: r.code != "H2")
        return None


async def test_the_default_hook_is_the_data_filter_s_scope(uows):
    from app.platform import data_filter as df
    old = df.use_scope_policy(_HideH2())
    try:
        async with uows(actor_with(*ALL)) as u:
            assert await RecordAccess(TYPES).visible_ids(u, "pt.head", ["H1", "H2"]) == {"H1"}
            assert (await RecordAccess(TYPES).may_read(u, "pt.line", 10))[1].code == "H1"  # the allow half
            for key, rid in (("pt.head", "H2"), ("pt.line", 12), ("pt.line", 99_999)):
                with pytest.raises(NotFound):
                    await RecordAccess(TYPES).may_read(u, key, rid)
        from app.platform.actors import SYSTEM_ACTOR
        async with uows(SYSTEM_ACTOR) as u:  # the system's explicit grant
            assert await RecordAccess(TYPES).visible_ids(u, "pt.head", ["H1", "H2"]) == {"H1", "H2"}
    finally:
        df.use_scope_policy(old)
