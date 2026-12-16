"""The data filter (platform/data_filter.py): its criterion reaches every ORM statement on a filtered entity — SELECT,
ORM UPDATE and ORM DELETE (shown on the compiled SQL and on the rows) — the Python side agrees with the SQL side, the
identity map cannot hand back a hidden row, a session with no context warns / refuses, and the two ways to turn a filter
off restore what they changed. Throwaway pt_df_ tables, record types of their own registry, a restrictive policy that
exists in the tests only."""
from __future__ import annotations

import asyncio
import logging

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import ForeignKey, String, delete, event, select, update
from sqlalchemy.ext.asyncio import AsyncAttrs, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, aliased, mapped_column, relationship

from uniops_base.db import SESSION_OPTIONS
from uniops_base import data_filter as df
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.uow import UnitOfWorkFactory
from tests.conftest import Note as SoftNote, actor_with, fake_permissions


class Base(AsyncAttrs, DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("data filter test types")


class Item(R, Base, record_type="pt.df_item", label="Item", read="pt.read", write="pt.operate"):
    __tablename__ = "pt_df_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20))


class Part(R, Base, record_type="pt.df_part", label="Part", read="pt.read", parent="pt.df_item", parent_key="item_id"):
    __tablename__ = "pt_df_parts"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("pt_df_items.id"))
    item: Mapped[Item] = relationship(lazy="select")


class Plain(Base):  # not a record type: never scoped
    __tablename__ = "pt_df_plain"
    id: Mapped[int] = mapped_column(primary_key=True)


HIDE = df.Specification("hide_secret", lambda c: c.code != "secret", lambda r: r.code != "secret")


class Restrictive:
    """Test only: a person sees no item coded 'secret' (and so none of its parts, through the parent)."""
    name = "test-restrictive"

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        return HIDE if record_type == "pt.df_item" else None


@pytest.fixture
def restrictive():
    old = df.use_scope_policy(Restrictive())
    yield
    df.use_scope_policy(old)


@pytest.fixture
def mode():
    old = df.MISSING.mode

    def set_(m):
        df.MISSING.mode = m
    yield set_
    df.MISSING.mode = old


@pytest_asyncio.fixture
async def rows(db_engine):
    tables = [Base.metadata.tables[t] for t in ("pt_df_items", "pt_df_parts", "pt_df_plain")]
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))
        await c.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
        await c.execute(sa.insert(Item.__table__), [{"id": 1, "code": "open"}, {"id": 2, "code": "secret"},
                                                    {"id": 3, "code": "spare"}])
        await c.execute(sa.insert(Part.__table__), [{"id": 10, "item_id": 1}, {"id": 20, "item_id": 2}])
        await c.execute(sa.insert(Plain.__table__), [{"id": 1}])
    yield
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))


@pytest.fixture
def uows(db_engine, rows):
    return UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), permissions=fake_permissions)


@pytest.fixture
def sql(db_engine):
    seen: list[str] = []

    def hook(conn, cursor, statement, params, context, executemany):  # noqa: ARG001
        seen.append(statement)
    event.listen(db_engine.sync_engine, "before_cursor_execute", hook)
    yield seen
    event.remove(db_engine.sync_engine, "before_cursor_execute", hook)


def test_every_sales_session_is_the_filter_s():
    assert SESSION_OPTIONS["class_"].sync_session_class is df.DataFilterSession


async def test_a_select_an_orm_update_and_an_orm_delete_all_carry_the_criterion(uows, restrictive, sql):
    async with uows(actor_with("pt.read")) as u:
        assert [i.code for i in (await u.session.execute(select(Item).order_by(Item.id))).scalars()] == ["open", "spare"]
        sql.clear()
        r = await u.session.execute(update(Item).where(Item.id == 2).values(code="changed")
                                    .execution_options(synchronize_session=False))
        assert r.rowcount == 0 and "pt_df_items.code != " in sql[-1], sql[-1]
        r = await u.session.execute(delete(Item).where(Item.id.in_([2, 3])).execution_options(synchronize_session=False))
        assert r.rowcount == 1 and "pt_df_items.code != " in sql[-1], sql[-1]  # only the visible one
        await u.session.rollback()


async def test_the_same_statements_are_untouched_for_the_system_actor_and_today_s_policy(uows, restrictive, sql):
    async with uows(SYSTEM_ACTOR) as u:  # an explicit unrestricted grant
        sql.clear()
        assert len((await u.session.execute(select(Item))).scalars().all()) == 3
        assert "code !=" not in sql[-1]
    df.use_scope_policy(df.Unrestricted())
    async with uows(actor_with("pt.read")) as u:
        sql.clear()
        assert len((await u.session.execute(select(Item))).scalars().all()) == 3
        assert "code !=" not in sql[-1]


async def test_a_join_and_a_subquery_are_filtered_too(uows, restrictive):
    async with uows(actor_with("pt.read")) as u:
        joined = (await u.session.execute(select(Part.id).join(Item, Part.item_id == Item.id).order_by(Part.id))).scalars().all()
        assert joined == [10]
        sub = select(Item.id).scalar_subquery()
        counted = (await u.session.execute(select(sa.func.count()).select_from(Part).where(Part.item_id.in_(sub)))).scalar()
        assert counted == 1
        over = select(Item.id).subquery()  # a count over a subquery (Repository.list's total)
        assert (await u.session.execute(select(sa.func.count()).select_from(over))).scalar() == 2


@pytest.mark.parametrize("statement", [
    lambda: select(Item.__table__.c.code),                                 # a column of the table
    lambda: select(Item.__mapper__.columns["code"]),                       # the mapper's column (the same Core column)
    lambda: select(sa.func.count()).select_from(Item.__table__),           # the table itself
    lambda: select(Part.id).where(Part.item_id.in_(select(Item.__table__.c.id))),  # in a subquery, beside an entity
    lambda: select(Item).with_only_columns(Item.__mapper__.primary_key[0]),  # the entity's name left, its FROM gone
    lambda: select(Item.__table__.c.code).where(Item.id > 0),               # the entity in the WHERE only
    lambda: select(Item.code).union_all(select(Item.__table__.c.code)),     # the entity in the other arm
    lambda: select(Item.__table__.c.code).select_from(aliased(Item)),       # an alias beside the Core table
    lambda: select(Item.__table__.c.code).join_from(Item.__table__, Part, Part.item_id == Item.__table__.c.id),
], ids=["table_column", "mapper_column", "table_count", "subquery", "only_columns", "where_entity", "union_arm",
        "alias_from", "core_join"])
async def test_a_core_read_of_a_restricted_table_is_refused(uows, restrictive, statement):
    """No criterion reaches a Core column or table (it carries no entity): CORE_BYPASS refuses it in the tests (an audit
    log's record titles once came from such a select: every record, the person's or not)."""
    async with uows(actor_with("pt.read")) as u:
        with pytest.raises(df.DataScopeBypass):  # deny
            await u.session.execute(statement())


async def test_the_same_reads_through_the_model_or_said_to_see_every_row_are_admitted(uows, restrictive):
    async with uows(actor_with("pt.read")) as u:  # admit: the model's attributes carry the entity, so the criterion
        assert sorted((await u.session.execute(select(Item.code))).scalars()) == ["open", "spare"]
        assert (await u.session.execute(select(sa.func.count()).select_from(Item))).scalar() == 2
        pk = Item.__mapper__.primary_key[0]  # a Core column FROM the entity (Repository._only): filtered with it
        assert sorted((await u.session.execute(select(Item).with_only_columns(pk).select_from(Item))).scalars()) == [1, 3]
        mixed = select(Item.__table__.c.code, Item.id)  # the class named in the same SELECT's columns: one FROM, filtered
        assert sorted(r[0] for r in (await u.session.execute(mixed)).all()) == ["open", "spare"]
        assert sorted((await u.session.execute(select(sa.func.count(Item.id)))).scalars()) == [2]  # inside a function
        everyone = select(Item.__table__.c.code).execution_options(unscoped="test: a rule's own meaning")
        assert len((await u.session.execute(everyone)).all()) == 3  # admit: said so, with why
    async with uows(SYSTEM_ACTOR) as u:  # admit: an unrestricted grant has nothing to bypass
        assert len((await u.session.execute(select(Item.__table__.c.code))).all()) == 3
    df.use_scope_policy(df.Unrestricted())
    async with uows(actor_with("pt.read")) as u:  # admit: a type nobody restricts
        assert len((await u.session.execute(select(Item.__table__.c.code))).all()) == 3


async def test_the_python_side_agrees_with_the_sql_side(uows, restrictive):
    async with uows(SYSTEM_ACTOR) as u:
        every = (await u.session.execute(select(Item))).scalars().all()
    async with uows(actor_with("pt.read")) as u:
        seen = {i.id for i in (await u.session.execute(select(Item))).scalars()}
    assert {i.id for i in every if HIDE.admits(i)} == seen == {1, 3}


async def test_the_identity_map_cannot_hand_back_a_hidden_row(uows, restrictive):
    async with uows(actor_with("pt.read")) as u:
        with df.integrity(u.session, "test: load the hidden row into the identity map"):
            hidden = (await u.session.execute(select(Item).where(Item.id == 2))).scalar_one()
        assert hidden in u.session  # held …
        assert await u.session.get(Item, 2) is None  # … and still not answered
        assert (await u.session.get(Item, 1)).code == "open"
    async with uows(actor_with("pt.read")) as u:
        assert await u.session.get(Item, 2) is None  # not held: the load's own statement is filtered


async def test_a_child_follows_its_parent_in_a_list_a_get_and_a_relationship_load(uows, restrictive, sql):
    """A child type has no rule of its own: its criterion is its parent's (parent_key among the visible parents' keys)."""
    async with uows(actor_with("pt.read")) as u:
        assert [p.id for p in (await u.session.execute(select(Part).order_by(Part.id))).scalars()] == [10]
        assert "pt_df_items" in sql[-1] and "secret" not in str(sql[-1])  # the parent's rule, inside the child's SQL
        assert await u.session.get(Part, 20) is None
        with df.integrity(u.session, "test: the child and its hidden parent into the identity map"):
            part = (await u.session.execute(select(Part).where(Part.id == 20))).scalar_one()
        assert part in u.session  # held …
        assert await u.session.get(Part, 20) is None  # … and not answered: the session asks the database
        assert (await u.session.get(Part, 10)).item_id == 1  # the admission half
    async with uows(actor_with("pt.read")) as u:
        with df.integrity(u.session, "test: a child of a hidden parent, loaded alone"):
            part = (await u.session.execute(select(Part).where(Part.id == 20))).scalar_one()
        assert await part.awaitable_attrs.item is None  # the relationship load carries the criterion
        open_part = (await u.session.execute(select(Part).where(Part.id == 10))).scalar_one()
        assert (await open_part.awaitable_attrs.item).code == "open"  # the admission half


async def test_a_policy_with_a_rule_for_a_child_type_is_refused_by_the_statement_check_too(uows):
    class ChildRule(Restrictive):
        def spec(self, ctx, record_type):  # noqa: ARG002
            return HIDE if record_type in ("pt.df_item", "pt.df_part") else None
    old = df.use_scope_policy(ChildRule())  # pt.df_part is in a registry of its own: the install check passes it
    try:
        async with uows(actor_with("pt.read")) as u:
            assert len((await u.session.execute(select(Item))).scalars().all()) == 2  # the root's rule: admitted
            with pytest.raises(df.ScopePolicyError, match="a child follows its parent"):
                await u.session.execute(select(Part))
    finally:
        df.use_scope_policy(old)


async def test_with_no_context_a_scoped_statement_warns_once_per_site_and_runs(db_engine, rows, mode, caplog):
    mode(df.WARN)
    before = df.MISSING.count
    sessions = async_sessionmaker(db_engine, **SESSION_OPTIONS)
    async def caller():  # its own task, as a request or a job is: the site is found on the task's stack
        async with sessions() as s:
            for _ in range(3):
                assert len((await s.execute(select(Item))).scalars().all()) == 3  # unrestricted
            await s.execute(select(Plain))  # not scoped: nothing to say
    with caplog.at_level(logging.WARNING, logger="uniops_base.data_filter"):
        await asyncio.create_task(caller())
    assert df.MISSING.count - before == 3
    lines = [r.getMessage() for r in caplog.records if "data scope missing" in r.getMessage()]
    assert len(lines) == 1 and "Item" in lines[0] and "test_data_filter.py" in lines[0]


async def test_with_no_context_refuse_refuses_a_scoped_statement_and_admits_another(db_engine, rows, mode):
    mode(df.REFUSE)
    async with async_sessionmaker(db_engine, **SESSION_OPTIONS)() as s:
        assert (await s.execute(select(Plain))).scalars().all()
        with pytest.raises(df.DataScopeMissing):
            await s.execute(select(Item))
        df.grant_system(s, "test: an app-side session that reads every row")
        assert len((await s.execute(select(Item))).scalars().all()) == 3


async def test_soft_deleted_rows_are_left_out_of_a_plain_select(clean, session_factory):
    async with session_factory() as s:
        df.grant_system(s, "test")
        s.add_all([SoftNote(title="live"), SoftNote(title="gone", deleted_at=sa.func.now())])
        await s.commit()
    async with session_factory() as s:
        df.grant_system(s, "test")
        assert [n.title for n in (await s.execute(select(SoftNote))).scalars()] == ["live"]
        with df.integrity(s, "test: integrity lifts the scoped filter only"):
            assert [n.title for n in (await s.execute(select(SoftNote))).scalars()] == ["live"]  # soft-deleted: still out
        async def listener(actor, name, reason):  # noqa: ARG001 — a bypass needs one (the security log, in the app)
            pass
        df.on_filter_disabled(listener)
        try:
            async with df.disabled(s, "soft_deleted", reason="test: the bin"):  # the admission half: its own bypass
                assert len((await s.execute(select(SoftNote))).scalars().all()) == 2
        finally:
            df._disabled_listeners.remove(listener)


async def test_disabled_needs_a_reason_tells_the_listeners_and_restores(uows, restrictive):
    told = []

    async def listener(actor, name, reason):
        told.append((actor.name if actor else None, name, reason))
    df.on_filter_disabled(listener)
    try:
        async with uows(actor_with("pt.read", name="Ann")) as u:
            with pytest.raises(ValueError):
                async with df.disabled(u.session, "scoped", reason=" "):
                    pass
            with pytest.raises(RuntimeError):
                async with df.disabled(u.session, "scoped", reason="support case 12"):
                    assert len((await u.session.execute(select(Item))).scalars().all()) == 3
                    raise RuntimeError("boom")
            assert len((await u.session.execute(select(Item))).scalars().all()) == 2  # back on
        assert told == [("Ann", "scoped", "support case 12")]
    finally:
        df._disabled_listeners.remove(listener)



async def test_disabled_with_no_listener_is_refused(uows, restrictive):
    saved = list(df._disabled_listeners)
    df._disabled_listeners.clear()
    try:
        async with uows(actor_with("pt.read")) as u:
            with pytest.raises(RuntimeError, match="no listener"):
                async with df.disabled(u.session, "scoped", reason="support case 12"):
                    pass
            assert len((await u.session.execute(select(Item))).scalars().all()) == 2  # nothing was turned off
    finally:
        df._disabled_listeners[:] = saved


async def test_integrity_turns_the_scoped_filter_off_for_the_block_and_nests(uows, restrictive):
    async with uows(actor_with("pt.read")) as u:
        with df.integrity(u.session, "outer"):
            with df.integrity(u.session, "inner"):
                pass
            assert len((await u.session.execute(select(Item))).scalars().all()) == 3
        assert len((await u.session.execute(select(Item))).scalars().all()) == 2
        with pytest.raises(ValueError):
            with df.integrity(u.session, ""):
                pass


def test_inactive_hidden_is_declared_and_off():
    assert df.FILTERS["inactive_hidden"].on is False
