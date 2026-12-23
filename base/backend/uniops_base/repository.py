"""Repository (design §13.3).

    class PartnerRepository(Repository[Partner]):
        model = Partner
        search_fields = ("code", "name")
        list_fields = ("code", "name", "channel", "active")   # sortable + filterable columns
        sortable = {...}; filterable = {...}                   # extra or special keys, if any
        labels = {"code": "Partner code"}                      # else humanised from the name
        enums = {"channel": CHANNELS}                          # an enum field and its values
        groupable = ("channel", "active")                      # fields rows can be grouped by
        summable = ("total",); sum_currency = "currency"       # list totals, per currency
        money_fields = ("total",)                              # amounts: shown with the row's currency

The same declaration drives the list query and `/meta` (field_meta), from
which the client builds its column menus and search panel, and offers every
field the rows carry (`in_row`) as a column.

There is deliberately no `delete`: config rows are deactivated, documents are
never removed. Models that opt in to SoftDeletable get `soft_delete`.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import UnionType
from dataclasses import dataclass
from typing import Any, ClassVar, Generic, Literal, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel
from sqlalchemy import Select, and_, false, func, not_, or_, select, true

from uniops_base.record_types import Ref
from uniops_base.authorization import may
from uniops_base.clock import clock
from uniops_base.relative_dates import is_relative, period
from uniops_base.data_filter import admitted
from uniops_base.entities import SoftDeletable
from uniops_base.errors import InvalidInput, NotFound
from uniops_base.field_access import WHOLE_VALUE_OPS, hidden, plan_of, whole_value_only
from uniops_base.views import Preset
from uniops_base.records import record_type_of
from uniops_base.tree import child_of
from uniops_base.query import (  # noqa: F401 — FilterRule, parse_bool re-exported
    MAX_GROUPS, NO_VALUE_OPS, OPS_BY_KIND, RANGE_OPS, Filter, FilterRule, Group, Page, QuerySpec, Total, kind_for,
    parse_bool, parse_sort,
)

T = TypeVar("T")
MAX_SUGGESTIONS = 20
OTHER = "Other"
# A total withheld from a person who sees the field masked (P1.4 §4.3), as the footer says it.
TOTAL_WITHHELD = "Not totalled: you see this field only in part"
TOTAL_NO_CURRENCY = "Not totalled: you do not see the currency of these amounts"


def _tree_key(model: type) -> str:
    """The record type key of a tree a field is filed under (a client asks that tree's endpoints)."""
    rt = record_type_of(model)
    return rt.key if rt is not None else model.__tablename__


@dataclass(frozen=True)
class SearchVia:
    """A searched label the row only points at (UX round 4 H1): `owner_name` through `owner_id` → User.user_id →
    User.display_name. The search matches the rows whose `local` key is one of the target rows the text is in."""
    local: str
    key: Any  # the target's key column
    label: Any  # the target's label column


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Repository(Generic[T]):
    model: ClassVar[type]
    search_fields: ClassVar[tuple[str, ...]] = ()
    # Labels of another table the search also looks in, by the field name the rows carry (e.g. an owner's name).
    search_related: ClassVar[Mapping[str, SearchVia]] = {}
    # Columns only the page has (computed in the client, e.g. a Detail or a Ship to cell): the system
    # views may name them beside the fields. Anything else a view names is a typo (2026-11-10).
    client_columns: ClassVar[tuple[str, ...]] = ()
    # Integer columns a search of digits only matches exactly (an internal number).
    search_numbers: ClassVar[tuple[str, ...]] = ()
    sortable: ClassVar[Mapping[str, Any]] = {}
    filterable: ClassVar[Mapping[str, FilterRule]] = {}
    # Model columns that are both sortable and filterable (merged into the two
    # maps above when the class is defined; an explicit entry there wins).
    list_fields: ClassVar[tuple[str, ...]] = ()
    # In the read schema but never offered to a client as a column or a field (/meta).
    meta_hidden: ClassVar[tuple[str, ...]] = ()
    # A read model whose rows ARE another model's records, by the same key (a settlement's figures over its batch): the
    # record type its list shows is that model's (platform/record_types.py; the guard compares it). Unset: `model`.
    record_model: ClassVar[type | None] = None
    # A field a client shows that is neither sorted nor filtered by: on purpose, and why (field -> reason).
    display_only: ClassVar[Mapping[str, str]] = {}
    labels: ClassVar[Mapping[str, str]] = {}
    # The search panel's groups (#32, user 2026-11-26): (label, fields), one level, in order. Declared, every field /meta
    # offers for a filter is in exactly one group — "Other" named on purpose (tests/test_field_groups.py). Not declared:
    # every field is in "Other".
    field_groups: ClassVar[tuple[tuple[str, tuple[str, ...]], ...]] = ()
    # Fields that name a record with a page of its own (platform/record_types.py): sent in /meta as `ref`, so the client
    # links them. Declared, never guessed from a name (tests/test_record_refs.py makes sure none is forgotten).
    refs: ClassVar[Mapping[str, Ref]] = {}
    # Record types the record's own detail names beyond its list fields (an order's lines name items, its packing lots):
    # /meta says whether this person may read them, so the detail links them by the same one key.
    detail_refs: ClassVar[tuple[str, ...]] = ()
    # An enum field's values; as a mapping (value -> label), a client shows the labels (/meta `enum_labels`).
    enums: ClassVar[Mapping[str, Sequence[str] | Mapping[str, str]]] = {}
    # Fields the list can be grouped by (sortable or filterable keys): the
    # values that repeat — a status, a partner, a flag — not free text.
    groupable: ClassVar[tuple[str, ...]] = ()
    # Filterable text fields whose existing values are offered while typing (/suggest). Opt in, field by
    # field: never a person's name, email, phone or address, or anyone could read them out letter by letter.
    suggestable: ClassVar[tuple[str, ...]] = ()
    # Numeric fields (sortable keys) summed over the whole filtered result —
    # the list footer and the group headers — per value of `sum_currency`.
    summable: ClassVar[tuple[str, ...]] = ()
    sum_currency: ClassVar[str | None] = None
    # Fields that are amounts of money, shown with the currency in `money_currency` (else
    # `sum_currency`) of the same row. Declared, never guessed from the column's type: a
    # weight, a quantity or a factor can have two decimals too.
    money_fields: ClassVar[tuple[str, ...]] = ()
    money_currency: ClassVar[str | None] = None
    # Amounts are totalled too (footer and group headers, per currency), like `summable` — except these:
    # a value repeated on each row (e.g. an order's total on each of its payments) would add up wrong.
    unsummed: ClassVar[tuple[str, ...]] = ()
    totalled: ClassVar[tuple[str, ...]] = ()  # set at class definition: summable + the amounts
    # System views (design §13.19): named partial view states, in /meta.
    presets: ClassVar[tuple[Preset, ...]] = ()
    default_sort: ClassVar[tuple[str, ...]] = ()  # sortable keys, "-" for descending
    # A boolean column marking rows imported as history (e.g. from the system
    # being replaced). Lists show them like any other row (user 2026-11-12: the
    # difference lives on the record, not in the tables); only open-work lists
    # (`open_work=True`) leave them out. Jobs keep their own guard (FR-OB-17).
    historical_column: ClassVar[str | None] = None
    # A field only some may use (field -> its permission), e.g. a key naming a person's record: to anyone else it does
    # not exist — /meta leaves it out, and a query naming it (filter, scope, sort, group) is refused as an unknown
    # field, as one that is not there. Its holders use it as any other. Never for the system actor (`may`).
    gated: ClassVar[Mapping[str, str]] = {}
    # The list's table settings in code (table_settings.py): e.g. which rows are "in progress", so a page showing them
    # reads itself again until the work ends. None: nothing live. An administrator's saved override wins.
    table_settings: ClassVar[Mapping[str, Any] | None] = None

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if cls.list_fields:
            cols = {n: getattr(cls.model, n) for n in cls.list_fields}
            cls.sortable = {**cols, **cls.sortable}
            cls.filterable = {**{n: FilterRule(c) for n, c in cols.items()}, **cls.filterable}
        stray = [n for n in cls.gated if (n not in cls.filterable and n not in cls.sortable) or n in cls.suggestable]
        if stray:
            raise TypeError(f"{cls.__name__}.gated: not a field, or offered by /suggest: {stray}")
        missing = [n for n in cls.suggestable if n not in cls.filterable]
        if missing:
            raise TypeError(f"{cls.__name__}.suggestable: not filterable: {missing}")
        if cls.__dict__.get("table_settings") is not None:  # filterable, ops and enum values; in-row: a guard test
            from uniops_base.table_settings import check_doc
            try:
                cls.table_settings = check_doc(cls.table_settings, cls)
            except InvalidInput as e:
                raise TypeError(f"{cls.__name__}.table_settings: {e.message}") from e
        if cls.money_fields and not (cls.money_currency or cls.sum_currency):
            raise TypeError(f"{cls.__name__}.money_fields: no currency field (money_currency or sum_currency)")
        if cls.money_fields and cls.sum_currency is None:
            cls.sum_currency = cls.money_currency  # the totals of the amounts, per their currency
        # What the totals add up: the declared sums, then every amount that is a column of the query.
        cls.totalled = tuple(dict.fromkeys([*cls.summable, *(f for f in cls.money_fields
                                                             if f in cls.sortable and f not in cls.unsummed)]))

    def __init__(self, uow) -> None:
        self.uow = uow

    @property
    def session(self):
        return self.uow.session

    # ── reads ────────────────────────────────────────────────────────────────
    def base_query(self) -> Select:
        """The model's rows. The automatic filters (a soft-deleted row, data scope) are not conditions here: the data
        filter adds them to every statement of the session, this one and a plain `select()` alike (data_filter.py)."""
        return select(self.model)

    async def get(self, id: int, *, for_update: bool = False) -> T:
        q = self.base_query().where(self.model.id == id)
        if for_update:  # the locked row as it is now, not an object the session loaded before the lock
            q = q.with_for_update().execution_options(populate_existing=True)
        row = (await self.session.execute(q)).scalar_one_or_none()
        # The Python side too: a row the identity map held is the one answered, whatever the statement selected.
        if row is None or not admitted(self.session, row):
            raise NotFound(self.model.__name__, id)
        return row

    def _plan(self) -> Mapping[str, str]:
        """The person's field plan (field_access.py, P1.4) for this list's record type."""
        return plan_of(self.session, self.model)

    async def _admit(self, spec: QuerySpec) -> None:
        """Refuses a query naming a gated field (`gated`) its caller may not use, or a field hidden from them (P1.4), as
        an unknown field; and a sensitive or masked field filtered by a part of it, sorted or grouped (§4.3, Q8)."""
        # The refusal is the very one a field the list does not have gets (same code, message and details), so a
        # caller cannot tell a gated field from a missing one.
        plan = self._plan()
        denied = {n for n in self.gated if not await may(self.uow, self.gated[n])} | hidden(plan)
        whole = whole_value_only(self.model, plan)
        for f in [*spec.scope, *spec.filters]:
            if f.field in denied or (f.field in whole and f.op not in WHOLE_VALUE_OPS):
                raise self._unknown_filter(f.field)
        for k in spec.sort:
            if k.field in denied or k.field in whole:
                raise self._unknown_sort(k.field)
        for k in spec.group:
            if k.field in denied or k.field in whole:
                raise self._not_groupable(k.field)

    def _unknown_filter(self, field: str) -> InvalidInput:
        return InvalidInput("query.unknown_field", f"cannot filter on {field!r}",
                            {"field": field,
                             "allowed": sorted(set(self.filterable) - set(self.gated) - hidden(self._plan()))})

    def _unknown_sort(self, field: str) -> InvalidInput:
        return InvalidInput("query.unknown_field", f"cannot sort on {field!r}",
                            {"field": field,
                             "allowed": sorted(set(self.sortable) - set(self.gated) - hidden(self._plan()))})

    def _not_groupable(self, field: str) -> InvalidInput:
        return InvalidInput("query.not_groupable", f"cannot group by {field!r}",
                            {"field": field, "allowed": [g for g in self.groupable if g not in self.gated
                                                     and g not in hidden(self._plan())]})

    async def list(self, spec: QuerySpec, *, open_work: bool = False) -> Page[T]:
        await self._admit(spec)
        q = self._apply(self.base_query(), spec, open_work=open_work)
        if spec.within is not None:  # one group's rows: its own count; the groups and totals are the whole list's
            q = await self._within(q, spec)
        # Counted over the keys only: over the full row, SQL would compute every computed field of
        # every matching row just to count them (8755 orders: 5 s).
        pk = self.model.__mapper__.primary_key[0]
        total = (await self.session.execute(
            select(func.count()).select_from(self._only(q, pk).order_by(None).subquery())
        )).scalar_one()
        whole = spec.within is None
        groups, truncated = (await self._groups(q, spec)) if spec.group and whole else (None, False)
        totals = (await self._totals(q)) if self.totalled and whole else None
        q = self._order(q, spec)
        offset = (spec.page - 1) * spec.page_size
        if offset:
            # A later page: its keys first, then the rows. With OFFSET over the full row, SQL computes
            # every computed field (correlated subqueries) of each skipped row too (page 100: 7.7 s).
            pk = self.model.__mapper__.primary_key[0]
            keys = self._only(q, pk).offset(offset).limit(spec.page_size).scalar_subquery()
            q = q.where(pk.in_(keys))
        else:
            q = q.limit(spec.page_size)
        items = list((await self.session.execute(q)).scalars().all())
        return Page[Any](items=items, total=total, groups=groups, groups_truncated=truncated, totals=totals)

    async def count(self, spec: QuerySpec) -> int:
        """How many rows the list's query selects: its filters and search, nothing else (no totals, groups or rows)."""
        await self._admit(spec)
        q = self._apply(self.base_query(), spec, open_work=False)
        pk = self.model.__mapper__.primary_key[0]
        return (await self.session.execute(select(func.count()).select_from(self._only(q, pk).order_by(None).subquery()))).scalar_one()

    async def matching_ids(self, spec: QuerySpec, limit: int) -> list[int]:
        """The ids the list's query selects (its filters and search; no paging), at most `limit`, in its order:
        a record action's "all matching" (platform/bulk_actions.py)."""
        await self._admit(spec)
        pk = self.model.__mapper__.primary_key[0]
        q = self._order(self._apply(self.base_query(), spec, open_work=False), spec)
        return [r[0] for r in (await self.session.execute(self._only(q, pk).limit(limit))).all()]

    async def suggest(self, field: str, text: str = "") -> list[str]:
        """The values of a field already in the list, most used first; the same rows the list reads."""
        plan = self._plan()
        if field not in self.suggestable or field in hidden(plan) or field in whole_value_only(self.model, plan):
            raise InvalidInput("query.not_suggestable", f"no suggestions for {field!r}",
                               {"field": field, "allowed": [f for f in self.suggestable if f not in hidden(plan)]})
        col = self.filterable[field].column
        q = self._apply(self.base_query(), QuerySpec(), open_work=False).where(col.is_not(None), col != "")
        if text.strip():
            q = q.where(col.ilike(f"%{_like_escape(text.strip())}%", escape="\\"))
        rows = await self.session.execute(self._only(q, col, func.count()).group_by(col)
                                          .order_by(func.count().desc(), col.asc()).limit(MAX_SUGGESTIONS))
        return [str(r[0]) for r in rows]

    # ── totals (the list footer) ─────────────────────────────────────────────
    def _summed(self) -> tuple[tuple[str, ...], dict[str, str]]:
        """What this person's totals add up, and what they withhold (P1.4 §4.3): a field hidden from them is not
        summed and not named; a masked or sensitive one is not summed either (a sum over a few rows tells their
        values), and is said so in words."""
        plan = self._plan()
        gone, whole = hidden(plan), whole_value_only(self.model, plan)
        kept = tuple(f for f in self.totalled if f not in gone and f not in whole)
        withheld = {f: TOTAL_WITHHELD for f in self.totalled if f in whole and f not in gone}
        if not self._currency_seen():
            # Totals split per currency would name the currencies; one sum across them would add CAD to USD. So
            # neither: the amounts are not totalled, and said so (the count stays).
            withheld.update({f: TOTAL_NO_CURRENCY for f in kept})
            kept = ()
        return kept, withheld

    def _currency_seen(self) -> bool:
        """Whether this person sees the totals' currency whole (no currency: nothing to see)."""
        if not self.sum_currency:
            return True
        plan = self._plan()
        return self.sum_currency not in hidden(plan) and self.sum_currency not in whole_value_only(self.model, plan)

    def _sum_columns(self, fields: Sequence[str]) -> tuple[Any, list[Any]]:
        cur = self.sortable[self.sum_currency] if self.sum_currency and self._currency_seen() else None
        return cur, [func.sum(self.sortable[f]) for f in fields]

    @staticmethod
    def _total_of(fields: Sequence[str], withheld: dict[str, str], currency: Any, count: int, sums: Sequence[Any]) -> Total:
        return Total(currency=currency, count=count, withheld=withheld or None,
                     sums={f: str(v if v is not None else 0) for f, v in zip(fields, sums)})

    async def _totals(self, q: Select) -> list[Total]:
        """The summable fields' sums over the whole filtered result, per currency."""
        fields, withheld = self._summed()
        cur, sums = self._sum_columns(fields)
        cols = [cur] if cur is not None else []
        tq = self._only(q, *cols, func.count(), *sums).order_by(None)
        if cur is not None:
            tq = tq.group_by(cur).order_by(cur.asc().nulls_last())
        rows = (await self.session.execute(tq)).all()
        if cur is None:
            return [self._total_of(fields, withheld, None, r[0], r[1:]) for r in rows if r[0]]
        return [self._total_of(fields, withheld, r[0], r[1], r[2:]) for r in rows]

    # ── grouping (design §13.19) ─────────────────────────────────────────────
    def _group_order(self, spec: QuerySpec) -> list[tuple[Any, Any]]:
        """(column, ORDER BY clause) per group key. Empty values come last in
        either direction, the same in the rows and in the counts."""
        out = []
        for k in spec.group:
            if k.field not in self.groupable:
                raise self._not_groupable(k.field)
            col = self.sortable.get(k.field)
            if col is None:
                col = self.filterable[k.field].column
            out.append((col, (col.desc() if k.desc else col.asc()).nulls_last()))
        return out

    async def _within(self, q: Select, spec: QuerySpec) -> Select:
        """`q` with only the rows of the group `spec.within` names (its JSON values, as `groups` gave them). The
        values are matched against the groups' own (the first MAX_GROUPS, in the same order), so each condition
        compares a column with a value of its own type (dates, decimals, booleans, the empty group); a group no longer
        there, or outside the person's rows (`q` is already scoped), selects nothing."""
        if not spec.group:
            raise InvalidInput("query.bad_within", "within needs group")
        n = len(spec.within or [])
        if not 0 < n <= len(spec.group):
            raise InvalidInput("query.bad_within", "within has more values than the list has group fields",
                               {"group_fields": len(spec.group)})
        order = self._group_order(spec)[:n]
        cols = [c for c, _ in order]
        want = list(spec.within or [])
        rows = (await self.session.execute(self._only(q, *cols).group_by(*cols)
                                           .order_by(*(o for _, o in order)).limit(MAX_GROUPS + 1))).all()
        raw = next((r for r in rows if [_json_key(v) for v in r] == want), None)
        if raw is None:
            return q.where(false())
        return q.where(*(c.is_(None) if v is None else c == v for c, v in zip(cols, raw)))

    async def _groups(self, q: Select, spec: QuerySpec) -> tuple[list[Group], bool]:
        """Each group of the whole filtered result and its row count — so a
        group header shows its true size whichever page it starts on."""
        order = self._group_order(spec)
        cols = [c for c, _ in order]
        gq = (self._only(q, *cols, func.count()).group_by(*cols)
              .order_by(*(o for _, o in order)).limit(MAX_GROUPS + 1))
        rows = (await self.session.execute(gq)).all()
        groups = [Group(key=[_json_key(v) for v in r[:-1]], count=r[-1]) for r in rows[:MAX_GROUPS]]
        if self.totalled and groups:
            await self._group_totals(q, cols, groups)
        return groups, len(rows) > MAX_GROUPS

    async def _group_totals(self, q: Select, cols: list[Any], groups: list[Group]) -> None:
        """Each group's sums, per currency (one more GROUP BY over the same rows)."""
        fields, withheld = self._summed()
        cur, sums = self._sum_columns(fields)
        by = [*cols, *([cur] if cur is not None else [])]
        rows = (await self.session.execute(
            self._only(q, *by, func.count(), *sums).group_by(*by)
            .order_by(*([cur.asc().nulls_last()] if cur is not None else [])))).all()
        index = {tuple(g.key): g for g in groups}
        n = len(cols)
        for r in rows:
            g = index.get(tuple(_json_key(v) for v in r[:n]))
            if g is None:  # beyond MAX_GROUPS
                continue
            currency = r[n] if cur is not None else None
            rest = r[n + (1 if cur is not None else 0):]
            g.totals = [*(g.totals or []), self._total_of(fields, withheld, currency, rest[0], rest[1:])]

    async def add(self, entity: T) -> T:
        self.session.add(entity)
        await self.session.flush()
        return entity

    async def soft_delete(self, entity: T) -> T:
        if not isinstance(entity, SoftDeletable):
            raise TypeError(f"{type(entity).__name__} is not SoftDeletable")
        actor = self.session.info.get("actor")
        entity.deleted_at = clock().now()
        entity.deleted_by = actor.user_id if actor else None
        await self.session.flush()
        return entity

    # ── query building ───────────────────────────────────────────────────────
    def _only(self, q: Select, *columns: Any) -> Select:
        """`q` with only these columns, still FROM the model's table. A computed field is a correlated
        subquery: with no plain column of the table left (and no filter naming it), SQL would lose the
        table, the subquery would no longer correlate and would read every row ("more than one row
        returned by a subquery")."""
        return q.with_only_columns(*columns).select_from(self.model)

    def _apply(self, q: Select, spec: QuerySpec, *, open_work: bool) -> Select:
        if self.historical_column is not None:
            col = getattr(self.model, self.historical_column)
            if open_work:
                q = q.where(col.is_(False))
        if spec.search and (self.search_fields or self.search_numbers or self.search_related):
            text = spec.search.strip()
            pattern = f"%{_like_escape(text)}%"
            number = int(text) if text.isdigit() and len(text) <= 18 else None
            plan = self._plan()
            gone, whole = hidden(plan), whole_value_only(self.model, plan)
            # a hidden field is not searched; a sensitive or masked one only by its whole value (P1.4 §4.3)
            q = q.where(or_(
                false(),  # every field hidden: nothing to look in, nothing found
                *(getattr(self.model, f).ilike(pattern, escape="\\") for f in self.search_fields
                  if f not in gone and f not in whole),
                *(func.lower(getattr(self.model, f)) == text.lower() for f in self.search_fields
                  if f in whole and f not in gone),
                *(getattr(self.model, f) == number for f in self.search_numbers
                  if number is not None and f not in gone),
                *(getattr(self.model, v.local).in_(select(v.key).where(v.label.ilike(pattern, escape="\\")))
                  for f, v in self.search_related.items() if f not in gone and v.local not in gone),
            ))
        for f in [*spec.scope, *spec.filters]:
            q = q.where(self._filter(f))
        return q

    async def outside_scope(self, ids: Sequence[int], scope: Sequence[Filter]) -> list[int]:
        """Of these ids, those the scope does not select (a scoped page's action on records it never showed)."""
        if not scope:
            return []
        await self._admit(QuerySpec(scope=list(scope)))
        pk = self.model.__mapper__.primary_key[0]
        q = self._apply(self.base_query(), QuerySpec(scope=list(scope)), open_work=False).where(pk.in_(list(ids)))
        inside = {r[0] for r in (await self.session.execute(self._only(q, pk))).all()}
        return sorted(set(ids) - inside)

    # ── field kinds and operators (one declaration: query and /meta) ────────
    @classmethod
    def field_kind(cls, name: str) -> str:
        if name in cls.enums:
            return "enum"
        rule = cls.filterable.get(name)
        if rule is not None and rule.tree is not None:
            return "tree"
        if rule is not None and rule.kind:
            return rule.kind
        column = rule.column if rule is not None else cls.sortable.get(name, getattr(cls.model, name, None))
        return kind_for(column)

    @classmethod
    def field_ops(cls, name: str) -> tuple[str, ...]:
        rule = cls.filterable.get(name)
        if rule is None:
            return ()
        if rule.ops is not None:  # a narrower set declared on purpose
            return tuple(sorted("between" if o == "range" else o for o in rule.ops))
        return OPS_BY_KIND[cls.field_kind(name)]

    @classmethod
    def unknown_view_columns(cls, read_schema: type[BaseModel] | None = None) -> list[str]:
        """Column ids the system views name that are neither a field nor a declared client column."""
        known = {f["name"] for f in cls.field_meta(read_schema)} | set(cls.client_columns) | set(cls.meta_hidden)
        named = {c for p in cls.presets for c in [*p.state.get("columns", []), *p.state.get("hidden", [])]}
        return sorted(named - known)

    @classmethod
    def field_meta(cls, read_schema: type[BaseModel] | None = None, without: Collection[str] = ()) -> list[dict[str, Any]]:
        """Every field a client can show, filter or sort: the read schema's
        scalar fields, then any other declared key. JSON / list fields are
        left out (nothing to filter, sort or show in a cell); so are `without` (gated fields its caller may not use)."""
        names: list[str] = []
        for name, info in (read_schema.model_fields.items() if read_schema else ()):
            if _scalar(info.annotation):
                names.append(name)
        # Each row carries these: a client may show them as columns — a list too (an item's Units), when it is a key
        # the list filters by (only a scalar field is offered on its own).
        in_row = set(read_schema.model_fields) if read_schema else set()
        currency = cls.money_currency or cls.sum_currency
        names = [n for n in dict.fromkeys([*names, *cls.filterable, *cls.sortable]) if n not in cls.meta_hidden and n not in without]  # each once, schema order first
        out = []
        for n in names:
            out.append({
                "name": n, "label": cls.labels.get(n) or _humanise(n), "type": cls.field_kind(n),
                "enum_values": list(cls.enums.get(n, ())), "filterable": n in cls.filterable,
                "sortable": n in cls.sortable, "groupable": n in cls.groupable, "operators": list(cls.field_ops(n)),
                **({"enum_labels": dict(e)} if isinstance(e := cls.enums.get(n), Mapping) else {}),
                "in_row": n in in_row,  # else a key to filter or sort on only: never offered as a column
                **({"suggestable": True} if n in cls.suggestable else {}),
                **({"summable": True} if n in cls.summable else {}),
                # None: the currency is one of `without` (its name is not theirs either)
                **({"money": True, "currency_field": None if currency in without else currency} if n in cls.money_fields else {}),
                "group": cls.group_of(n),
                **({"ref": r.as_dict(n)} if (r := cls.refs.get(n)) is not None else {}),
                **({"tree": _tree_key(t)} if (t := getattr(cls.filterable.get(n), "tree", None)) is not None else {}),
            })
        return out

    @classmethod
    def group_of(cls, name: str) -> str:
        return next((label for label, names in cls.field_groups if name in names), OTHER)

    @classmethod
    def group_labels(cls) -> list[str]:
        labels = [label for label, _ in cls.field_groups]
        return labels if OTHER in labels else [*labels, OTHER]

    def _filter(self, f: Filter):
        cond = self._condition(f)
        rule = self.filterable[f.field]
        return rule.through(cond) if rule.through is not None else cond

    def _condition(self, f: Filter):
        rule = self.filterable.get(f.field)
        if rule is None:
            raise self._unknown_filter(f.field)
        allowed = self.field_ops(f.field)
        op = "between" if f.op == "range" else f.op
        if op not in allowed:
            raise InvalidInput(
                "query.unsupported_operator", f"{f.op!r} is not allowed on {f.field!r}",
                {"field": f.field, "op": f.op, "allowed": list(allowed)},
            )
        col = rule.column
        if op in NO_VALUE_OPS:
            return col.is_(None) if op == "is_null" else col.is_not(None)
        if op == "under":  # at one of these nodes or below (tree.py), several ORed
            try:
                ids = [int(v) for v in (f.value if isinstance(f.value, list) else [f.value])]
            except (TypeError, ValueError) as e:
                raise InvalidInput("query.bad_value", f"bad value for {f.field!r}: node ids", {"field": f.field}) from e
            return child_of(col, rule.tree, ids)
        if op == "eq" and is_relative(f.value) and self.field_kind(f.field) in ("date", "datetime"):
            first, last = period(f.value, clock().today())  # the business day, Toronto
            if self.field_kind(f.field) == "date":
                return and_(col >= first, col <= last)
            return and_(col >= clock().at(first, time(0)), col < clock().at(last + timedelta(days=1), time(0)))
        if op in NO_VALUE_OPS:
            return col.is_(None) if op == "is_null" else col.is_not(None)
        try:
            if op in RANGE_OPS:
                low, high = (list(f.value) + [None, None])[:2]
                parts = []
                if low is not None:
                    parts.append(col >= rule.convert(low))
                if high is not None:
                    parts.append(col <= rule.convert(high))
                return and_(*parts) if parts else true()
            values = f.value if isinstance(f.value, list) else [f.value]
            if op in ("contains", "not_contains", "starts_with", "ends_with"):
                pats = [{"contains": "%{}%", "not_contains": "%{}%", "starts_with": "{}%", "ends_with": "%{}"}[op]
                        .format(_like_escape(str(v))) for v in values]
                likes = [col.ilike(p, escape="\\") for p in pats]
                if op == "not_contains":  # none of them; an empty value does not contain anything
                    return or_(col.is_(None), not_(or_(*likes)))
                return or_(*likes)
            converted = [rule.convert(v) for v in values]
            if op in ("eq", "in"):
                return col.in_(converted) if len(converted) > 1 or op == "in" else col == converted[0]
            if op in ("ne", "not_in"):  # none of them; NULL is not any of them either
                return or_(col.is_(None), col.not_in(converted))
            return {"gt": col > converted[0], "gte": col >= converted[0],
                    "lt": col < converted[0], "lte": col <= converted[0]}[op]
        except (ValueError, TypeError, ArithmeticError) as e:
            raise InvalidInput(
                "query.bad_value", f"bad value for {f.field!r}: {e}", {"field": f.field},
            ) from e

    @classmethod
    def sort_for(cls, plan: Mapping[str, str]) -> list[str]:
        """The list's own sort as this person gets it: without a field hidden or masked for them (P1.4 §4.3: the order
        of the rows would tell its values). A sort they ask for is refused instead (`_admit`)."""
        return [k for k in cls.default_sort if plan.get(k.removeprefix("-")) not in ("hidden", "masked")]

    def _order(self, q: Select, spec: QuerySpec) -> Select:
        keys = spec.sort or parse_sort(",".join(self.sort_for(self._plan())))
        clauses = [o for _, o in self._group_order(spec)]  # grouped rows first, then the sort
        for k in keys:
            col = self.sortable.get(k.field)
            if col is None:
                raise self._unknown_sort(k.field)
            clauses.append(col.desc() if k.desc else col.asc())
        # Stable paging: equal sort values never swap between pages.
        clauses.append(self.model.id.desc() if not keys or keys[-1].desc else self.model.id.asc())
        return q.order_by(*clauses)



def _humanise(name: str) -> str:
    """`source_order_number` → "Source order number"; `id` words → "ID"."""
    words = ["ID" if w == "id" else w for w in name.split("_") if w]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def _scalar(annotation: Any) -> bool:
    """str / int / Decimal / bool / date / datetime, a str enum or a Literal, optionally `| None`."""
    args = get_args(annotation) if get_origin(annotation) in (Union, UnionType) else (annotation,)
    args = tuple(a for a in args if a is not type(None))
    if len(args) == 1 and get_origin(args[0]) is Literal:
        return True
    return len(args) == 1 and isinstance(args[0], type) and (
        args[0] in (int, float, Decimal, bool, date, datetime) or issubclass(args[0], str))


def _json_key(v: Any) -> Any:
    """A group key value as JSON carries it (dates ISO, decimals as text)."""
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v
