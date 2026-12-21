"""Trees (design F5.1): a record type whose rows form a tree, and records filed under a tree.

Two capabilities, kept apart from a record type's `parent=` (records.py), which joins two *different* types at a fixed
depth (an order line under its order: its access follows the order's, its changes move the order's version):

- `Hierarchical` — the type is a tree of itself (a channel → an account → a region → a city → a location). Each node
  is its own record; the depth is not fixed; a change under a node never moves the node's version; who may see what is
  given by subtree (later, F5.2: `under {my_ou_tree}`). Columns: `parent_id` (a foreign key to the same table),
  `path` (the ids from the root down, "/1/4/17/"), `depth` (1 for a root).
- `Classified` — a record filed under one or more trees: `classified={"customer": "customer_node_id", "place":
  "place_node_id"}`. Each name maps a column that is a foreign key to a `Hierarchical` type's table.

`path` is a text column (no ltree: PostgreSQL 15 has no '-' in ltree labels and dev2 has no ltree; ids are integers).
A subtree is `path LIKE '/1/4/%'` — the "/" on both sides keeps 1 from matching 14. The `text_pattern_ops` index on
`path` serves a constant prefix; `under`, `child_of` and `rollup` join on a column prefix (`node.path LIKE
top.path || '%'`), which that index does not serve — fine at a few thousand nodes (F5.2, where access filters run on
every list: resolve the tops' paths first and OR constant prefixes). The helpers below keep `path` and
`depth` true: `add` gives a new node both before it is written, `move` rewrites the moved subtree under a lock of the
whole tree (two moves at once could otherwise put A under B and B under A), a Deactivatable tree takes no new or moved
node under an archived one (`tree.parent_inactive`) and archives a node only when nothing active is below it,
`path_problems` finds a row whose path is
not the one its parents give, `rebuild_paths` writes them all again from `parent_id`.

What the tree is for, in SQL: `under(tree, ids)` (a node and everything below it), `child_of(column, tree, ids)` (a
record filed under those subtrees) and `rollup(tree, facts)` (a fact counted once at every node above it, however many
of its nodes share an ancestor — one work order on three assets of one system counts once for that system);
`rollup_level` and `rollup_total` (one level of it — the nodes at a depth under a node — with sums of the records'
own measures, and the total it is a part of: a report read one level at a time).
"""
from __future__ import annotations

import functools
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from sqlalchemy import ARRAY, ForeignKey, Index, Integer, String, and_, any_, cast, false, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Mapped, aliased, declared_attr, mapped_column

from uniops_base.data_filter import integrity
from uniops_base.errors import BusinessError, NotFound
from uniops_base.records import Capability, RecordType

SEP = "/"


class Hierarchical(Capability):
    """The record type is a tree of itself (see the module)."""

    capability = "tree"

    @declared_attr
    def parent_id(cls) -> Mapped[int | None]:  # noqa: N805
        return mapped_column(Integer, ForeignKey(f"{cls.__tablename__}.id", ondelete="RESTRICT"), nullable=True,
                             index=True)

    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)

    @classmethod
    def configure(cls, model: type, **kw: Any) -> Any:  # noqa: ARG003
        columns = model.__mapper__.columns
        pk = list(model.__table__.primary_key.columns)
        if len(pk) != 1 or pk[0].name != "id" or not issubclass(pk[0].type.python_type, int):
            raise TypeError(f"{model.__name__}: a tree's nodes have an integer primary key `id`")
        targets = {(fk.column.table.name, fk.column.name) for fk in columns["parent_id"].foreign_keys}
        if targets != {(model.__table__.name, "id")}:
            raise TypeError(f"{model.__name__}: parent_id must be a foreign key to its own table's id")
        table = model.__table__
        name = f"ix_{table.name}_path"
        if name not in {i.name for i in table.indexes}:  # a subtree is a prefix: LIKE '/1/4/%' uses this index
            Index(name, table.c.path, postgresql_ops={"path": "text_pattern_ops"})
        return MappingProxyType({"table": table.name})


class Classified(Capability):
    """Records filed under trees: `classified={name: column}` (see the module)."""

    capability = "classified"
    kwargs = ("classified",)

    @classmethod
    def configure(cls, model: type, **kw: Any) -> Any:
        mapping = kw.get("classified")
        if not isinstance(mapping, Mapping) or not mapping:
            raise TypeError(f"{model.__name__}: Classified needs classified={{tree name: column}}")
        for name, column in mapping.items():
            if column not in model.__mapper__.columns:
                raise TypeError(f"{model.__name__}: classified {name!r} names {column!r}, which is not a column")
            if not model.__mapper__.columns[column].foreign_keys:
                raise TypeError(f"{model.__name__}: classified {name!r}: {column!r} is not a foreign key to a tree")
        return MappingProxyType(dict(mapping))

    @classmethod
    def finalize(cls, model: type, record_type: RecordType) -> None:
        registry = model.__record_registry__
        trees = {registry.get(k).model.__table__.name for k in registry.keys() if "tree" in registry.get(k).capabilities}
        for name, column in record_type.capabilities["classified"].items():
            target = {fk.column.table.name for fk in model.__mapper__.columns[column].foreign_keys}
            if not target & trees:
                raise TypeError(f"{model.__name__}: classified {name!r}: {column!r} points at {sorted(target)}, "
                                "which is not a Hierarchical record type")


def tree_column(model: type, name: str):
    """The column a Classified model files under tree `name`."""
    return getattr(model, model.__record_type__.capabilities["classified"][name])


# --- keeping path and depth true -------------------------------------------------------------------------------------

def _path(parent_path: str | None, node_id: int) -> str:
    return f"{parent_path or SEP}{node_id}{SEP}"


def _sees_every_node(reason: str):
    """The tree's own bookkeeping sees every node, whatever the person may see (data_filter.integrity): a path rewrite
    that skipped a hidden descendant would break the tree; an archive check that missed a hidden active child would
    leave it under an archived node; a hidden parent read as missing would be an add's 404 for the wrong reason."""
    def wrap(fn):
        @functools.wraps(fn)
        async def run(session, *args, **kw):
            with integrity(session, reason):
                return await fn(session, *args, **kw)
        return run
    return wrap


async def lock_tree(session, model: type) -> None:
    """One writer of a tree's shape at a time (until the transaction ends): adds and moves read paths under it."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                          {"k": f"tree:{model.__table__.name}"})


async def _node(session, model: type, node_id: int):
    cols = [model.id, model.parent_id, model.path, model.depth]
    if hasattr(model, "active"):
        cols.append(model.active)
    row = (await session.execute(select(*cols).where(model.id == node_id))).first()
    if row is None:
        raise NotFound(model.__name__, node_id)
    return row


def _check_parent_active(model: type, parent) -> None:
    if parent is not None and hasattr(model, "active") and not parent.active:
        raise BusinessError("tree.parent_inactive", "A node cannot be put under an archived node",
                            {"parent_id": parent.id}, status_code=409)


@_sees_every_node("a node's id, path and depth come from its parent")
async def add(session, node: Any, parent_id: int | None = None) -> Any:
    """Add `node` under `parent_id` (None: a root) with its id, path and depth given before it is written. The id is
    taken from the table's id sequence first (the path holds it): the id column must be serial or identity."""
    model = type(node)
    await lock_tree(session, model)
    parent = await _node(session, model, parent_id) if parent_id is not None else None
    _check_parent_active(model, parent)
    table = model.__table__.name
    seq = (await session.execute(select(func.pg_get_serial_sequence(table, "id")))).scalar_one()
    if seq is None:
        raise TypeError(f"{model.__name__}: {table}.id has no sequence (serial or identity): a tree node's id is "
                        "taken before it is written")
    node.id = (await session.execute(select(func.nextval(seq)))).scalar_one()
    node.parent_id = parent_id
    node.path = _path(parent.path if parent else None, node.id)
    node.depth = (parent.depth if parent else 0) + 1
    session.add(node)
    await session.flush()
    return node


@_sees_every_node("a move rewrites every node below, the hidden ones too")
async def move(session, model: type, node_id: int, new_parent_id: int | None) -> None:
    """Put a node (and everything below it) under `new_parent_id` (None: make it a root). Refused when the new parent
    is the node or below it. Paths are read again under the tree's lock, so a move that raced another sees its result."""
    await lock_tree(session, model)
    current = await _node(session, model, node_id)
    if current.parent_id == new_parent_id:
        return  # already there: nothing moves (no event, no new version)
    old, old_depth = current.path, current.depth
    parent = await _node(session, model, new_parent_id) if new_parent_id is not None else None
    _check_parent_active(model, parent)
    if parent is not None and parent.path.startswith(old):
        raise BusinessError("tree.cycle", "A node cannot be moved under itself or below itself",
                            {"id": node_id, "parent_id": new_parent_id})
    new = _path(parent.path if parent else None, node_id)
    node = await session.get(model, node_id, populate_existing=True)
    node.parent_id = new_parent_id  # through the unit of work: the moved node raises its record event
    await session.flush()
    delta = (parent.depth if parent else 0) + 1 - old_depth
    # The subtree's bookkeeping, one statement (no record events: path and depth are derived, like a root's version).
    await session.execute(
        update(model).where(model.path.startswith(old, autoescape=True))
        .values(path=func.concat(new, func.substr(model.path, len(old) + 1)), depth=model.depth + delta)
        .execution_options(synchronize_session=False))
    for obj in list(session.identity_map.values()):
        if isinstance(obj, model):
            session.expire(obj, ["path", "depth"])


@_sees_every_node("an archive is refused by any active node below, a hidden one too")
async def active_below(session, model: type, node_id: int) -> int:
    """Nodes still active anywhere below the node (a Deactivatable tree; any tree: every node below it). An archived
    child does not hide an active grandchild."""
    node = await _node(session, model, node_id)
    q = select(func.count()).select_from(model).where(model.path.startswith(node.path, autoescape=True),
                                                      model.id != node_id)
    if hasattr(model, "active"):
        q = q.where(model.active.is_(True))
    return (await session.execute(q)).scalar_one()


async def check_can_archive(session, model: type, node_id: int) -> None:
    n = await active_below(session, model, node_id)
    if n:
        raise BusinessError("tree.has_children", f"This node has {n} active node(s) under it: move or archive them first",
                            {"id": node_id, "children": n})


def _expected(model: type):
    """A recursive CTE: every node reachable from a root, with the path and depth its parents give."""
    t = model.__table__
    base = select(t.c.id, (literal(SEP) + t.c.id.cast(String) + literal(SEP)).label("p"), literal(1).label("d")) \
        .where(t.c.parent_id.is_(None)).cte("tree_expected", recursive=True)
    child = aliased(t)
    return base.union_all(
        select(child.c.id, (base.c.p + child.c.id.cast(String) + literal(SEP)).label("p"), (base.c.d + 1).label("d"))
        .join(base, child.c.parent_id == base.c.id))


@_sees_every_node("every node's path is checked")
async def path_problems(session, model: type) -> list[int]:
    """Ids whose path or depth is not what their parents give, and ids no root reaches (a cycle in parent_id)."""
    t, exp = model.__table__, _expected(model)
    wrong = select(t.c.id).outerjoin(exp, exp.c.id == t.c.id).where(
        (exp.c.id.is_(None)) | (exp.c.p != t.c.path) | (exp.c.d != t.c.depth)).order_by(t.c.id)
    return list((await session.execute(wrong)).scalars())


@_sees_every_node("every node's path is written again")
async def rebuild_paths(session, model: type) -> int:
    """Write every reachable node's path and depth again from parent_id; the number of rows changed."""
    await lock_tree(session, model)
    t, exp = model.__table__, _expected(model)
    res = await session.execute(
        update(t).where(and_(t.c.id == exp.c.id, (t.c.path != exp.c.p) | (t.c.depth != exp.c.d)))
        .values(path=exp.c.p, depth=exp.c.d).execution_options(synchronize_session=False))
    return res.rowcount


# --- using the tree --------------------------------------------------------------------------------------------------

def under(model: type, node_ids: Iterable[int]):
    """A condition on the tree's own rows: the nodes `node_ids` and every node below them."""
    return model.id.in_(_subtree_ids(model, node_ids))


def _subtree_ids(model: type, node_ids: Iterable[int]):
    top = aliased(model)
    node = aliased(model)
    return select(node.id).join(top, node.path.startswith(top.path)).where(top.id.in_(list(node_ids)))


def child_of(column, model: type, node_ids: Iterable[int]):
    """A condition on records filed under tree `model` by `column`: filed at `node_ids` or anywhere below them."""
    return column.in_(_subtree_ids(model, node_ids))


async def subtree(session, model: type, node_ids: Iterable[int]):
    """A condition on the tree's own rows — the nodes `node_ids` and everything below them — as constant prefixes:
    `path LIKE '/1/4/%' OR …`, which the path's text_pattern_ops index answers (`under` joins on the path, a pattern
    the planner cannot use the index for). The top nodes' paths are read first (one statement, every node: the paths
    are bookkeeping); no node → a condition that holds for nothing. For data scope (F5.2): a person's subtrees."""
    ids = list(node_ids)
    if not ids:
        return false()
    with integrity(session, "a subtree's top paths are bookkeeping"):
        tops = list((await session.execute(select(model.path).where(model.id.in_(ids)))).scalars())
    return or_(false(), *(model.path.like(f"{_like_escape(p)}%", escape="\\") for p in _outermost(tops)))


def subtree_of(column, model: type, prefixes: Iterable[str]):
    """A condition on records filed under tree `model` by `column`, from the top paths themselves (already read):
    `column IN (SELECT id FROM tree WHERE path LIKE '/1/4/%' OR …)`."""
    conds = [model.path.like(f"{_like_escape(p)}%", escape="\\") for p in _outermost(prefixes)]
    return column.in_(select(model.id).where(or_(false(), *conds)))


def _outermost(paths: Iterable[str]) -> list[str]:
    """Paths with none below another kept once: /1/ covers /1/4/."""
    out: list[str] = []
    for p in sorted(set(paths), key=len):
        if not any(p.startswith(q) for q in out):
            out.append(p)
    return out


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def path_text(model: type, node_id_column, sep: str = " › ", label: str = "name"):
    """A correlated subquery: the names from the root down to the node `node_id_column` names ("Retail EDI › Loblaws ›
    Ontario"), for a list's cell, its sort and its export; NULL where it names none. The ancestors are read by id (the
    ids are in the node's path), by the primary key: measured on 9.7k orders, a page of 50 with two such columns costs
    ~5 ms, a sort by one ~0.2 s (a join by path prefix scanned every node per row: 3.7 s)."""
    node = aliased(model)
    anc = aliased(model)
    ancestors = cast(func.string_to_array(func.btrim(node.path, SEP), SEP), ARRAY(Integer))
    return (select(func.string_agg(getattr(anc, label), aggregate_order_by(literal(sep), anc.depth)))
            .select_from(node).join(anc, anc.id == any_(ancestors))
            .where(node.id == node_id_column).correlate_except(node, anc).scalar_subquery())


def rollup(model: type, facts, *, node: str = "node_id", record: str = "record_id"):
    """Per node, the number of distinct facts filed at it or below it. `facts` is a select (or subquery) with a node
    column and a record column; a fact filed at several nodes of one subtree counts once there."""
    f = facts.subquery() if hasattr(facts, "subquery") else facts
    leaf = aliased(model)
    top = aliased(model)
    return (select(top.id.label("node_id"), func.count(func.distinct(f.c[record])).label("n"))
            .select_from(f).join(leaf, leaf.id == f.c[node]).join(top, leaf.path.startswith(top.path))
            .group_by(top.id))


def _measured(per, sums: Sequence[str], key: str | None):
    """Per `key` (None: one row), the distinct records and their sums (a missing sum is 0)."""
    cols = [func.count().label("n"), *[func.coalesce(func.sum(per.c[m]), 0).label(m) for m in sums]]
    return select(per.c[key], *cols).group_by(per.c[key]) if key else select(*cols).select_from(per)


def rollup_level(model: type, facts, *, depth: int, under_path: str | None = None, node: str = "node_id",
                 record: str = "record_id", sums: Sequence[str] = ()):
    """One level of a roll-up: per node at `depth` (1: the roots) — below the node whose path is `under_path` (None:
    the whole tree) — the distinct records filed at it or anywhere below it (`n`) and the sums of the columns `sums`
    over those records. A record is counted once per node however many of its facts are under it; a sum's column is
    the record's own value (the same on each of its facts), so it is summed once per node too.

    The node a fact rolls up to is read from its filed node's own path (its `depth`-th id), not by joining every
    ancestor: one pass over the facts, for a level of a report read one level at a time (a tree table)."""
    f = facts.subquery() if hasattr(facts, "subquery") else facts
    leaf = aliased(model)
    at = cast(func.split_part(leaf.path, SEP, depth + 1), Integer).label("node_id")
    conds = [leaf.depth >= depth, *([leaf.path.startswith(under_path, autoescape=True)] if under_path else [])]
    per = (select(at, f.c[record].label("record_id"), *[f.c[m] for m in sums]).select_from(f)
           .join(leaf, leaf.id == f.c[node]).where(*conds).distinct().subquery())
    return _measured(per, sums, "node_id")


def rollup_total(model: type, facts, *, under_path: str | None = None, node: str = "node_id",
                 record: str = "record_id", sums: Sequence[str] = ()):
    """One row: the distinct records filed at the node whose path is `under_path` or below it (None: anywhere in the
    tree), and their sums — the total a level of `rollup_level` is a part of."""
    f = facts.subquery() if hasattr(facts, "subquery") else facts
    leaf = aliased(model)
    conds = [leaf.path.startswith(under_path, autoescape=True)] if under_path else []
    per = (select(f.c[record].label("record_id"), *[f.c[m] for m in sums]).select_from(f)
           .join(leaf, leaf.id == f.c[node]).where(*conds).distinct().subquery())
    return _measured(per, sums, None)
