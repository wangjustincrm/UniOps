"""Trees (platform/tree.py, design F5.1), proven on the hardest real shape we have: the eMaint asset tree (7,143 assets,
depth 1: 313, 2: 480, 3: 6,333, 4: 17; 52,005 work-order ↔ asset links). The tree is generated with that shape (no
eMaint data in this repository); scripts/ may run the same checks on the real export. Throwaway pt_ tables and a
registry of their own."""
from __future__ import annotations

import asyncio
import random
import time
from collections import Counter, defaultdict

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import ForeignKey, String, func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.session import SESSION_OPTIONS
from app.platform.entities import Deactivatable
from app.platform.actors import SYSTEM_ACTOR
from app.platform.audit import AuditTrail
from app.platform.entities import Audited, Versioned
from app.platform.errors import BusinessError, NotFound
from app.platform.events import HandlerRegistry, RecordEvent
from app.platform.records import Record, finalize_record_types
from app.platform.registry import Registry
from app.platform.uow import UnitOfWorkFactory
from app.platform.tree import (
    Classified, Hierarchical, add, check_can_archive, child_of, move, path_problems, path_text, rebuild_paths, rollup, subtree,
    subtree_of, tree_column, under,
)

SHAPE = {1: 313, 2: 480, 3: 6_333, 4: 17}  # eMaint, 2026-11-30
LINKS = 52_005


class Base(DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("tree test types")


class Place(R, Hierarchical, Deactivatable, Base, record_type="pt.place", label="Place", read="pt.read",
            write="pt.write"):
    __tablename__ = "pt_tree_places"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))


class Asset(R, Hierarchical, Classified, Base, record_type="pt.asset", label="Asset", read="pt.read",
            write="pt.write", classified={"place": "place_id"}):
    """In two trees: its own (system → subsystem → component) and the places."""
    __tablename__ = "pt_tree_assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    compid: Mapped[str] = mapped_column(String(40))
    place_id: Mapped[int | None] = mapped_column(ForeignKey("pt_tree_places.id"), nullable=True)


class WorkOrderAsset(Base):
    """A work order on several assets (eMaint: one WO, many assets)."""
    __tablename__ = "pt_tree_wo_assets"
    wo_id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("pt_tree_assets.id"), primary_key=True)


TYPES = R.__record_registry__
TABLES = [WorkOrderAsset.__table__, Asset.__table__, Place.__table__]
PLACES = [  # id, parent, name
    (1, None, "Canada"), (2, 1, "Ontario"), (3, 2, "Toronto"), (4, 2, "Mississauga"), (5, 1, "Alberta"),
    (6, 5, "Calgary"),
]
LEAF_PLACES = [3, 4, 6]


def generate(seed: int = 7):
    """(assets, links): rows of the eMaint shape — parents chosen at random one level up — and work orders on 1–3
    assets, often siblings (one system's parts)."""
    rng = random.Random(seed)
    rows, by_depth, next_id = [], defaultdict(list), 1
    for depth in sorted(SHAPE):
        for _ in range(SHAPE[depth]):
            parent = rng.choice(by_depth[depth - 1]) if depth > 1 else None
            path = (parent["path"] if parent else "/") + f"{next_id}/"
            row = {"id": next_id, "parent_id": parent["id"] if parent else None, "path": path, "depth": depth,
                   "compid": f"A{next_id:05d}", "place_id": rng.choice(LEAF_PLACES)}
            rows.append(row)
            by_depth[depth].append(row)
            next_id += 1
    siblings = defaultdict(list)
    for r in rows:
        siblings[r["parent_id"]].append(r["id"])
    links, wo = set(), 0
    while len(links) < LINKS:
        wo += 1
        first = rng.choice(rows)
        group = siblings[first["parent_id"]]
        for asset in rng.sample(group, min(len(group), rng.randint(1, 3))):
            links.add((wo, asset))
    return rows, sorted(links)[:LINKS]


ROWS, LINKS_ROWS = generate()


@pytest_asyncio.fixture
async def tree(db_engine):
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=TABLES))
        await c.run_sync(lambda sc: Base.metadata.create_all(sc, tables=list(reversed(TABLES))))
        await c.execute(sa.insert(Place.__table__), [
            {"id": i, "parent_id": p, "name": n, "path": "", "depth": 0, "active": True} for i, p, n in PLACES])
        for i in range(0, len(ROWS), 2000):
            await c.execute(sa.insert(Asset.__table__), ROWS[i:i + 2000])
        for i in range(0, len(LINKS_ROWS), 10000):
            await c.execute(sa.insert(WorkOrderAsset.__table__),
                            [{"wo_id": w, "asset_id": a} for w, a in LINKS_ROWS[i:i + 10000]])
        for t in ("pt_tree_places", "pt_tree_assets"):
            await c.execute(text(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT max(id) FROM {t}))"))
    sessions = async_sessionmaker(db_engine, **SESSION_OPTIONS)
    async with sessions() as s:
        await rebuild_paths(s, Place)  # the places were written without paths: the rebuild gives them
        await s.commit()
    yield sessions
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=TABLES))


def test_the_types_declare_their_trees():
    finalize_record_types(TYPES)
    assert dict(TYPES.get("pt.asset").capabilities["classified"]) == {"place": "place_id"}
    assert "tree" in TYPES.get("pt.asset").capabilities and "tree" in TYPES.get("pt.place").capabilities
    assert "classified" not in TYPES.get("pt.place").capabilities
    assert tree_column(Asset, "place") is Asset.place_id
    index = {i.name: i for i in Asset.__table__.indexes}["ix_pt_tree_assets_path"]
    assert index.dialect_options["postgresql"]["ops"] == {"path": "text_pattern_ops"}


async def test_the_generated_tree_has_emaint_s_shape_and_true_paths(tree):
    async with tree() as s:
        depths = dict((await s.execute(select(Asset.depth, func.count()).group_by(Asset.depth))).all())
        assert depths == SHAPE
        assert await path_problems(s, Asset) == []
        assert await path_problems(s, Place) == []


async def test_a_wrong_path_is_found_and_the_rebuild_mends_it(tree):
    async with tree() as s:
        await s.execute(sa.update(Asset.__table__).where(Asset.__table__.c.id.in_([5, 400, 7000]))
                        .values(path="/9/", depth=9))
        assert await path_problems(s, Asset) == [5, 400, 7000]
        start = time.perf_counter()
        assert await rebuild_paths(s, Asset) == 3
        assert time.perf_counter() - start < 10
        assert await path_problems(s, Asset) == []


async def test_a_cycle_in_parent_ids_is_found(tree):
    async with tree() as s:
        a, b = ROWS[-1]["id"], ROWS[-1]["parent_id"]  # a leaf and its parent: make the parent the leaf's child
        await s.execute(sa.update(Asset.__table__).where(Asset.__table__.c.id == b).values(parent_id=a))
        problems = await path_problems(s, Asset)
        assert a in problems and b in problems


async def test_add_gives_a_node_its_path_and_depth_before_it_is_written(tree):
    async with tree() as s:
        root = await add(s, Place(name="Quebec"), 1)
        city = await add(s, Place(name="Montreal"), root.id)
        top = await add(s, Place(name="United States"))
        assert (root.path, root.depth) == (f"/1/{root.id}/", 2)
        assert (city.path, city.depth) == (f"/1/{root.id}/{city.id}/", 3)
        assert (top.path, top.depth, top.parent_id) == (f"/{top.id}/", 1, None)
        assert await path_problems(s, Place) == []
        with pytest.raises(NotFound) as e:
            await add(s, Place(name="Nowhere"), 999_999)
        assert e.value.code == "entity.not_found" and e.value.details == {"entity": "Place", "id": "999999"}


def _subtree(node_id: int) -> set[int]:
    out, todo = set(), [node_id]
    kids = defaultdict(list)
    for r in ROWS:
        kids[r["parent_id"]].append(r["id"])
    while todo:
        n = todo.pop()
        out.add(n)
        todo.extend(kids[n])
    return out


async def test_a_moved_node_takes_its_subtree_along(tree):
    node = max((r for r in ROWS if r["depth"] == 2), key=lambda r: len(_subtree(r["id"])))
    moved = _subtree(node["id"])
    target = next(r["id"] for r in ROWS if r["depth"] == 1 and r["id"] != node["parent_id"])
    async with tree() as s:
        start = time.perf_counter()
        await move(s, Asset, node["id"], target)
        assert time.perf_counter() - start < 5
        await s.commit()
    async with tree() as s:
        assert await path_problems(s, Asset) == []
        got = set((await s.execute(select(Asset.id).where(under(Asset, [target])))).scalars())
        assert moved <= got
        assert set((await s.execute(select(Asset.id).where(under(Asset, [node["parent_id"]])))).scalars()) & moved == set()
        depth = (await s.execute(select(Asset.depth).where(Asset.id == node["id"]))).scalar_one()
        assert depth == 2  # under another root: the same level
        await move(s, Asset, node["id"], None)  # made a root
        assert (await s.execute(select(Asset.depth).where(Asset.id == node["id"]))).scalar_one() == 1
        assert await path_problems(s, Asset) == []


async def test_a_move_raises_one_record_event_for_the_moved_node_only(tree, db_engine):
    seen: list[RecordEvent] = []
    handlers = HandlerRegistry()

    async def note(event, uow):  # noqa: ARG001
        seen.append(event)

    handlers.on(RecordEvent, note)
    uows = UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), handlers=handlers)
    async with uows(SYSTEM_ACTOR) as u:
        await move(u.session, Place, 2, 5)  # Ontario (with Toronto and Mississauga) under Alberta
        await u.commit()
    assert [(type(e).__name__, e.record_type, str(e.record_id), list(e.fields)) for e in seen] == [
        ("RecordUpdated", "pt.place", "2", ["parent_id"])]
    async with uows(SYSTEM_ACTOR) as u:
        node = await add(u.session, Place(name="Red Deer"), 5)
        await u.commit()
    assert [(type(e).__name__, e.record_type, str(e.record_id)) for e in seen[1:]] == [
        ("RecordCreated", "pt.place", str(node.id))]
    async with tree() as s:
        assert await path_problems(s, Place) == []


async def test_a_node_moved_under_itself_or_below_is_refused_and_beside_is_admitted(tree):
    node = next(r for r in ROWS if r["depth"] == 2 and len(_subtree(r["id"])) > 2)
    below = next(i for i in _subtree(node["id"]) if i != node["id"])
    async with tree() as s:
        for bad in (node["id"], below):
            with pytest.raises(BusinessError) as e:
                await move(s, Asset, node["id"], bad)
            assert e.value.code == "tree.cycle"
        sibling = next(r["id"] for r in ROWS if r["depth"] == 2 and r["id"] != node["id"])
        await move(s, Asset, node["id"], sibling)  # beside: fine
        assert await path_problems(s, Asset) == []


async def test_two_moves_at_once_cannot_make_a_cycle(tree):
    a, b = (r["id"] for r in ROWS[:2])  # two roots
    s1, s2 = tree(), tree()
    try:
        await move(s1, Asset, a, b)  # A under B: holds the tree's lock until it commits
        second = asyncio.ensure_future(move(s2, Asset, b, a))  # B under A: waits for the lock
        await asyncio.sleep(0.3)
        assert not second.done()
        await s1.commit()
        with pytest.raises(BusinessError) as e:
            await second  # it reads the paths again under the lock: A is under B now
        assert e.value.code == "tree.cycle"
        await s2.rollback()
    finally:
        await s1.close()
        await s2.close()
    async with tree() as s:
        assert await path_problems(s, Asset) == []


async def test_a_node_with_active_children_is_not_archived_and_a_leaf_is(tree):
    async with tree() as s:
        with pytest.raises(BusinessError) as e:
            await check_can_archive(s, Place, 2)  # Ontario: Toronto and Mississauga under it
        assert e.value.code == "tree.has_children" and e.value.details["children"] == 2
        await check_can_archive(s, Place, 3)  # Toronto: a leaf
        await s.execute(sa.update(Place.__table__).where(Place.__table__.c.parent_id == 2).values(active=False))
        await check_can_archive(s, Place, 2)  # its children archived first: now it may be


async def test_an_archived_child_does_not_hide_an_active_grandchild(tree):
    """Canada → Alberta → Calgary: Alberta archived first, Calgary still active — Canada stays unarchivable."""
    async with tree() as s:
        await s.execute(sa.update(Place.__table__).where(Place.__table__.c.id.in_([2, 3, 4, 5])).values(active=False))
        with pytest.raises(BusinessError) as e:
            await check_can_archive(s, Place, 1)
        assert e.value.details["children"] == 1  # Calgary, two levels down
        await s.execute(sa.update(Place.__table__).where(Place.__table__.c.id == 6).values(active=False))
        await check_can_archive(s, Place, 1)  # nothing active below: admitted


async def test_nothing_is_added_or_moved_under_an_archived_node(tree):
    async with tree() as s:
        await s.execute(sa.update(Place.__table__).where(Place.__table__.c.id == 5).values(active=False))  # Alberta
        with pytest.raises(BusinessError) as e:
            await add(s, Place(name="Red Deer"), 5)
        assert (e.value.code, e.value.status_code) == ("tree.parent_inactive", 409)
        with pytest.raises(BusinessError) as e:
            await move(s, Place, 2, 5)  # Ontario with its cities under the archived Alberta
        assert e.value.code == "tree.parent_inactive"
        # Under an active node: both admitted.
        assert (await add(s, Place(name="Ottawa"), 2)).depth == 3
        await move(s, Place, 6, 2)  # Calgary under Ontario (an active node)
        assert await path_problems(s, Place) == []


async def test_child_of_finds_records_filed_under_a_subtree(tree):
    expected = Counter(r["place_id"] for r in ROWS)
    async with tree() as s:
        async def count(*nodes):
            return (await s.execute(select(func.count()).select_from(Asset)
                                    .where(child_of(tree_column(Asset, "place"), Place, nodes)))).scalar_one()
        assert await count(2) == expected[3] + expected[4]  # Ontario: Toronto and Mississauga
        assert await count(1) == len(ROWS)  # Canada: everything
        assert await count(6) == expected[6]
        assert await count(3, 6) == expected[3] + expected[6]


async def test_rollup_counts_a_work_order_once_at_every_node_above_it(tree):
    parent = {r["id"]: r["parent_id"] for r in ROWS}
    want: dict[int, set[int]] = defaultdict(set)
    for wo, asset in LINKS_ROWS:
        n = asset
        while n is not None:
            want[n].add(wo)
            n = parent[n]
    links = select(WorkOrderAsset.asset_id.label("node_id"), WorkOrderAsset.wo_id.label("record_id"))
    async with tree() as s:
        start = time.perf_counter()
        got = dict((await s.execute(rollup(Asset, links))).all())
        assert time.perf_counter() - start < 20
    assert got == {n: len(w) for n, w in want.items()}
    naive = Counter()  # what a plain join would say: a WO on three parts of one system counted three times
    for wo, asset in LINKS_ROWS:
        n = asset
        while n is not None:
            naive[n] += 1
            n = parent[n]
    assert any(naive[n] > got[n] for n in got)


def test_a_record_type_cannot_be_its_own_parent_and_is_told_of_hierarchical():
    class Base2(DeclarativeBase):
        pass

    with pytest.raises(ValueError, match="Hierarchical"):
        class Loop(R, Base2, record_type="pt.loop", label="Loop", read="pt.read", parent="pt.loop"):
            __tablename__ = "pt_tree_loop"
            id: Mapped[int] = mapped_column(primary_key=True)


def test_classified_needs_a_foreign_key_column_to_a_tree():
    class Base2(DeclarativeBase):
        pass

    class R2(Record):
        __record_registry__ = Registry("tree declaration test types")

    with pytest.raises(TypeError, match="not a column"):
        class NoColumn(R2, Classified, Base2, record_type="pt.nocol", label="X", read="pt.read",
                       classified={"place": "place_id"}):
            __tablename__ = "pt_tree_nocol"
            id: Mapped[int] = mapped_column(primary_key=True)

    with pytest.raises(TypeError, match="not a foreign key"):
        class NoKey(R2, Classified, Base2, record_type="pt.nokey", label="X", read="pt.read",
                    classified={"place": "place_id"}):
            __tablename__ = "pt_tree_nokey"
            id: Mapped[int] = mapped_column(primary_key=True)
            place_id: Mapped[int] = mapped_column()

    class Plain(R2, Base2, record_type="pt.plain", label="X", read="pt.read"):
        __tablename__ = "pt_tree_plain"
        id: Mapped[int] = mapped_column(primary_key=True)

    class NotATree(R2, Classified, Base2, record_type="pt.notatree", label="X", read="pt.read",
                   classified={"plain": "plain_id"}):
        __tablename__ = "pt_tree_notatree"
        id: Mapped[int] = mapped_column(primary_key=True)
        plain_id: Mapped[int] = mapped_column(ForeignKey("pt_tree_plain.id"))

    with pytest.raises(TypeError, match="not a Hierarchical record type"):
        finalize_record_types(R2.__record_registry__)

    class Node(R2, Hierarchical, Base2, record_type="pt.node", label="X", read="pt.read"):
        __tablename__ = "pt_tree_node"
        id: Mapped[int] = mapped_column(primary_key=True)

    class Filed(R2, Classified, Base2, record_type="pt.filed", label="X", read="pt.read",
                classified={"node": "node_id"}):
        __tablename__ = "pt_tree_filed"
        id: Mapped[int] = mapped_column(primary_key=True)
        node_id: Mapped[int] = mapped_column(ForeignKey("pt_tree_node.id"))

    assert Filed.__record_type__.capabilities["classified"] == {"node": "node_id"}
    assert "tree" in Node.__record_type__.capabilities


def test_a_tree_needs_an_integer_id():
    class Base2(DeclarativeBase):
        pass

    class R2(Record):
        __record_registry__ = Registry("tree id test types")

    with pytest.raises(TypeError, match="integer primary key"):
        class Coded(R2, Hierarchical, Base2, record_type="pt.coded", label="X", read="pt.read", key_field="code"):
            __tablename__ = "pt_tree_coded"
            code: Mapped[str] = mapped_column(String(10), primary_key=True)
            id: Mapped[int] = mapped_column()


# A tree whose nodes are Audited and Versioned (as Sales' will be), on the platform tests' audit table.

class Unit(R, Hierarchical, Audited, Versioned, Base, record_type="pt.unit", label="Unit", read="pt.read",
           write="pt.write"):
    __tablename__ = "pt_tree_units"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))


class NoSequence(R, Hierarchical, Base, record_type="pt.no_sequence", label="No sequence", read="pt.read"):
    __tablename__ = "pt_tree_no_sequence"
    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=False)


@pytest_asyncio.fixture
async def units(db_engine, clean):  # noqa: ARG001 — clean: the platform tests' audit table, emptied
    from tests.platform.conftest import AuditRow
    tables = [Unit.__table__, NoSequence.__table__]
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))
        await c.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
    seen: list[RecordEvent] = []
    handlers = HandlerRegistry()

    async def note(event, uow):  # noqa: ARG001
        seen.append(event)

    handlers.on(RecordEvent, note)
    factory = UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), handlers=handlers,
                                audit=AuditTrail(AuditRow))
    factory.seen, factory.audit_model = seen, AuditRow
    yield factory
    async with db_engine.begin() as c:
        await c.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))


async def test_a_move_is_audited_on_the_moved_node_and_a_move_to_where_it_is_does_nothing(units):
    async with units(SYSTEM_ACTOR) as u:
        a = await add(u.session, Unit(name="A"))
        b = await add(u.session, Unit(name="B"))
        c = await add(u.session, Unit(name="C"), a.id)
        await u.commit()
    units.seen.clear()
    async with units(SYSTEM_ACTOR) as u:
        await move(u.session, Unit, c.id, b.id)
        await u.commit()
    assert [(type(e).__name__, list(e.fields)) for e in units.seen] == [("RecordUpdated", ["parent_id"])]
    AuditRow = units.audit_model
    async with units(SYSTEM_ACTOR) as u:
        rows = (await u.session.execute(select(AuditRow).where(AuditRow.entity == "pt_tree_units",
                                                               AuditRow.entity_id == str(c.id),
                                                               AuditRow.action == "update"))).scalars().all()
        assert [(r.before.get("parent_id"), r.after.get("parent_id")) for r in rows] == [(a.id, b.id)]
        version = (await u.session.execute(select(Unit.version).where(Unit.id == c.id))).scalar_one()
    units.seen.clear()
    async with units(SYSTEM_ACTOR) as u:
        await move(u.session, Unit, c.id, b.id)  # already there
        await u.commit()
    async with units(SYSTEM_ACTOR) as u:
        assert (await u.session.execute(select(Unit.version).where(Unit.id == c.id))).scalar_one() == version
    assert units.seen == []


async def test_a_tree_whose_id_has_no_sequence_is_told_so(units):
    async with units(SYSTEM_ACTOR) as u:
        with pytest.raises(TypeError, match="has no sequence"):
            await add(u.session, NoSequence())
        assert (await add(u.session, Unit(name="with a sequence"))).depth == 1  # admitted where there is one


async def test_path_text_names_a_node_from_the_root_down_and_none_for_no_node(tree):
    async with tree() as s:
        assert (await s.execute(select(path_text(Place, sa.literal(3))))).scalar() == "Canada › Ontario › Toronto"
        assert (await s.execute(select(path_text(Place, sa.literal(1), sep="/")))).scalar() == "Canada"
        assert (await s.execute(select(path_text(Place, sa.null())))).scalar() is None


async def test_path_text_follows_depth_not_ids_and_shows_an_archived_ancestor(tree):
    """A node moved under one made after it: its ancestors' ids do not grow downward; the path still reads root first.
    An archived ancestor is still named (the path is where the node is, not what is active)."""
    async with tree() as s:
        newer = await add(s, Place(name="Prairies"), 1)  # an id larger than Ontario's and Toronto's
        await move(s, Place, 2, newer.id)  # Ontario (id 2, with Toronto id 3) under it
        await s.execute(sa.update(Place.__table__).where(Place.__table__.c.id == newer.id).values(active=False))
        assert (await s.execute(select(path_text(Place, sa.literal(3))))).scalar() == "Canada › Prairies › Ontario › Toronto"


async def test_subtree_is_under_with_constant_prefixes_the_index_can_answer(tree):
    async with tree() as s:
        tops = [r["id"] for r in ROWS if r["depth"] == 2][:3]
        want = set((await s.execute(select(Asset.id).where(under(Asset, tops)))).scalars())
        cond = await subtree(s, Asset, tops)
        assert set((await s.execute(select(Asset.id).where(cond))).scalars()) == want and want
        assert (await s.execute(select(func.count()).select_from(Asset).where(await subtree(s, Asset, [])))).scalar() == 0
        sql = str(select(Asset.id).where(cond).compile(compile_kwargs={"literal_binds": True}))
        assert "LIKE '/" in sql and "pt_tree_assets_1" not in sql  # constants, no self-join
        await s.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join((await s.execute(text("EXPLAIN " + sql))).scalars())
        assert "pt_tree_assets_path" in plan, plan  # the text_pattern_ops index answers the prefixes
        paths = list((await s.execute(select(Asset.path).where(Asset.id.in_(tops)))).scalars())
        filed = select(func.count()).select_from(Asset).where(subtree_of(Asset.id, Asset, paths))
        assert (await s.execute(filed)).scalar() == len(want)


class _HideBelow:
    """Test only: a person sees no place below Ontario (Toronto, Mississauga) and no asset."""
    name = "test-hide-below"

    def grant(self, actor):  # noqa: ARG002
        from app.platform.data_filter import POLICY
        return POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        from app.platform.data_filter import Specification
        if record_type == "pt.place":
            return Specification("no_city", lambda c: c.id.not_in([3, 4]), lambda r: r.id not in (3, 4))
        return None


async def test_the_tree_s_bookkeeping_sees_nodes_the_person_may_not(tree):
    """A move rewrites hidden descendants; an archive is refused by a hidden active child (data_filter.integrity)."""
    from app.platform import data_filter as df
    from tests.platform.conftest import actor_with, fake_permissions
    uows = UnitOfWorkFactory(tree, permissions=fake_permissions)
    old = df.use_scope_policy(_HideBelow())
    try:
        async with uows(actor_with("pt.read", "pt.write")) as u:
            assert {p.id for p in (await u.session.execute(select(Place))).scalars()} == {1, 2, 5, 6}  # hidden: 3, 4
            with pytest.raises(BusinessError) as e:
                await check_can_archive(u.session, Place, 2)  # Ontario: its cities are hidden, and still active
            assert e.value.details["children"] == 2
            await move(u.session, Place, 2, 5)  # Ontario under Alberta: Toronto and Mississauga go with it
            assert await path_problems(u.session, Place) == []
            await u.commit()
        async with uows(SYSTEM_ACTOR) as u:
            paths = dict((await u.session.execute(select(Place.id, Place.path))).all())
        assert paths[3] == "/1/5/2/3/" and paths[4] == "/1/5/2/4/"
    finally:
        df.use_scope_policy(old)
