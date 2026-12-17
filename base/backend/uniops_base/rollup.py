"""A one-level roll-up of a list's records over a tree (phase 2, gap 13): per node under a parent, how many records are
filed at it or anywhere below it, their sums, and how they split by one field — with the parent's total, what is filed
at the parent itself, and what is filed nowhere. A report read one level at a time (a chart, a tree table).

    class ContactsByUnit(RollupService):
        records = ContactService          # whose rows: its read key, its list filters, its data filter, its field access
        tree = OrgUnit                    # a Hierarchical model
        filed = "org_unit_id"             # the records' column naming their node
        tree_read = "identity.org_units.read"   # who sees every node, empty ones too
        split = ("active", (True, False))  # counted apart (a stacked bar)

    router.include_router(rollup_router(ContactsByUnit, uow=get_uow, prefix="/contacts/by-unit"))

The records are read exactly as the list reads them: the list's own query (`Repository._apply`) with the same filters
and search (refused the same way: a hidden field is unknown), inside the session's data filter, so a person counts
only the rows they could open. A node is listed to whoever holds `tree_read`; anyone else sees only the nodes that
hold at least one record they can see (a unit's name is no more than the list already shows beside its rows).

Sums follow field access like the list's totals (P1.4 §4.3): a field hidden from the person is neither summed nor
named; a masked or sensitive one is not summed and `withheld` says so in words. A sum is a plain number: an amount in
several currencies is not added up here (refused at class definition).

Built on tree.rollup_level / rollup_total: a record is counted once per node however many nodes below it hold it.
"""
# No `from __future__ import annotations`: FastAPI must see the route's real parameter types.
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, ClassVar

from fastapi import Depends, Query
from sqlalchemy import Integer, case, func, literal, select, union_all
from sqlalchemy.orm import aliased

from uniops_base.authorization import may
from uniops_base.errors import NotFound
from uniops_base.field_access import hidden, whole_value_only
from uniops_base.query import QuerySpec, query_spec
from uniops_base.repository import TOTAL_WITHHELD
from uniops_base.routes import Router
from uniops_base.services import ReadOnlyService, Service
from uniops_base.tree import rollup_level, rollup_total


class RollupService(Service):
    """One level of `tree`, measured over `records`' rows: `level(parent_id, spec)`."""

    records: ClassVar[type[ReadOnlyService]]
    tree: ClassVar[type]
    filed: ClassVar[str]
    # The tree's read key: its holders see every node of the level, the empty ones too. None: only nodes with records.
    tree_read: ClassVar[str | None] = None
    # Numeric fields of the records summed per node (the list's `summable`, with no currency).
    sums: ClassVar[tuple[str, ...]] = ()
    # One field whose values are counted apart, and those values in order (e.g. ("active", (True, False))).
    split: ClassVar[tuple[str, Sequence[Any]] | None] = None

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if "records" not in cls.__dict__:
            return
        repo = cls.records.repo_cls
        if not hasattr(repo.model, cls.filed):
            raise TypeError(f"{cls.__name__}.filed: {repo.model.__name__} has no column {cls.filed!r}")
        for attr in ("parent_id", "path", "depth"):
            if not hasattr(cls.tree, attr):
                raise TypeError(f"{cls.__name__}.tree: {cls.tree.__name__} is not Hierarchical (no {attr})")
        bad = [f for f in cls.sums if f not in repo.summable or f in repo.money_fields]
        if bad or (cls.sums and repo.sum_currency):
            raise TypeError(f"{cls.__name__}.sums: not summable without a currency on {repo.__name__}: {bad or list(cls.sums)}")
        if cls.split and cls.split[0] not in repo.filterable:
            raise TypeError(f"{cls.__name__}.split: {cls.split[0]!r} is not a field of {repo.__name__}")

    def _measures(self, repo: Any) -> tuple[list[str], dict[str, str], bool]:
        """The sums this person gets, those withheld from them (with the words), and whether the split is theirs."""
        plan = repo._plan()
        gone, whole = hidden(plan), whole_value_only(repo.model, plan)
        kept = [f for f in self.sums if f not in gone and f not in whole]
        withheld = {f: TOTAL_WITHHELD for f in self.sums if f in whole and f not in gone}
        split = self.split is not None and self.split[0] not in gone and self.split[0] not in whole
        return kept, withheld, split

    async def level(self, parent_id: int | None, spec: QuerySpec | None = None) -> dict[str, Any]:
        records = self.records(self.uow)
        await records._authorize(records.read_permission)
        repo = records.repo
        spec = spec or QuerySpec()
        await repo._admit(spec)
        every_node = self.tree_read is not None and await may(self.uow, self.tree_read)
        model, tree = repo.model, self.tree
        parent = None
        if parent_id is not None:
            parent = await self.s.get(tree, parent_id) if 0 < parent_id < 2**31 else None
            if parent is None:
                raise NotFound(tree.__name__, parent_id)
        kept, withheld, split = self._measures(repo)
        values = list(self.split[1]) if split and self.split else []
        col = repo.filterable[self.split[0]].column if split and self.split else None
        parts = [*(getattr(model, f).label(f) for f in kept),
                 *(case((col == v, literal(1, Integer)), else_=0).label(f"s{i}") for i, v in enumerate(values))]
        q = repo._apply(repo.base_query(), spec, open_work=False)
        facts = repo._only(q, model.id.label("record_id"), getattr(model, self.filed).label("node_id"), *parts).order_by(None).subquery()
        measured = (*kept, *(f"s{i}" for i in range(len(values))))
        under = parent.path if parent is not None else None
        level = rollup_level(tree, facts, depth=(parent.depth if parent else 0) + 1, under_path=under, sums=measured).subquery()
        total = rollup_total(tree, facts, under_path=under, sums=measured).subquery()
        plain = [func.count(func.distinct(facts.c.record_id)).label("n"), *(func.coalesce(func.sum(facts.c[m]), 0).label(m) for m in measured)]
        none = literal(None, Integer)

        def part(name: str, q: Any, node: Any = none):
            return select(literal(name).label("part"), node.label("node_id"), q.c.n, *(q.c[m] for m in measured))
        at = select(facts.c.node_id, *plain).group_by(facts.c.node_id).subquery()
        got = (await self.s.execute(union_all(
            part("row", level, level.c.node_id), part("total", total), part("at", at, at.c.node_id),
            part("unfiled", select(*plain).where(facts.c.node_id.is_(None)).subquery())))).all()
        rows_by = {r.node_id: r for r in got if r.part == "row"}
        at_by = {r.node_id: r.n for r in got if r.part == "at"}
        total_row = next(r for r in got if r.part == "total")
        unfiled = next(r for r in got if r.part == "unfiled")
        if parent is not None and not every_node and not total_row.n:
            raise NotFound(tree.__name__, parent_id)  # a node they see nothing under is not theirs to name

        def measures(r: Any | None) -> dict[str, Any]:
            n = int(r.n) if r is not None else 0
            out: dict[str, Any] = {"count": n, "sums": {f: str(getattr(r, f) if r is not None else 0) for f in kept}}
            if split and self.split:
                out["split"] = [{"value": v, "count": int(getattr(r, f"s{i}")) if r is not None else 0} for i, v in enumerate(values)]
            return out

        kid = aliased(tree)
        children = select(func.count()).select_from(kid).where(kid.parent_id == tree.id).correlate(tree).scalar_subquery()
        q_nodes = select(tree, children).where(tree.parent_id.is_(None) if parent is None else tree.parent_id == parent.id)
        rows = []
        for node, kids in (await self.s.execute(q_nodes)).all():
            r = rows_by.get(node.id)
            if r is None and not every_node:
                continue
            m = measures(r)
            rows.append({"id": node.id, "name": getattr(node, "name", str(node.id)), "kind": getattr(node, "kind", None),
                         # whether a level below has anything: the tree's own children for its readers, else records
                         "more": bool(kids) if every_node else m["count"] > at_by.get(node.id, 0), **m})
        rows.sort(key=lambda x: str(x["name"]).casefold())
        return {"parent": {"id": parent.id, "name": getattr(parent, "name", str(parent.id))} if parent else None,
                "every_node": every_node, "rows": rows, "total": measures(total_row),
                "here": measures(next((r for r in got if r.part == "at" and r.node_id == parent.id), None)) if parent else None,
                "unfiled": measures(unfiled), "withheld": withheld or None,
                "split_field": self.split[0] if split and self.split else None}


def rollup_router(service: type[RollupService], *, uow: Any, prefix: str, tags: list[str] | None = None) -> Router:
    """`GET {prefix}?parent=&search=&filter=…`: one level (the list's own query parameters filter the records)."""
    r = Router(prefix=prefix, tags=tags or [prefix.strip("/")])
    dep = Depends(uow)

    @r.get("")
    async def level(spec: Annotated[QuerySpec, Depends(query_spec)], u: Any = dep,
                    parent: Annotated[int | None, Query()] = None) -> Mapping[str, Any]:
        return await service(u).level(parent, spec)

    return r
