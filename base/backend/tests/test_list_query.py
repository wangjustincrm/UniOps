"""The list query contract (design §13.19): typed operators per field kind,
several values (OR; none-of for the negative operators), AND across filters,
casts → 422, escaped LIKE, the whitelist, and the field metadata (/meta)."""
from decimal import Decimal

import pytest
import pytest_asyncio

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.errors import InvalidInput
from uniops_base.query import QuerySpec, parse_filter, parse_sort, split_values
from uniops_base.repository import Repository
from tests.conftest import Widget, WidgetRead


class Widgets(Repository[Widget]):
    model = Widget
    search_fields = ("code", "name")
    list_fields = ("code", "name", "email", "price", "active", "created_at")
    labels = {"email": "E-mail"}
    enums = {"code": ("A1", "B2", "C3", "N4")}
    groupable = ("active", "email", "price")
    default_sort = ("code",)


ROWS = [("A1", "Apple", "a@x.example", "3.00", True), ("B2", "Banana", None, "1.50", True),
        ("C3", "Cherry_pie", "c%@x.example", "9.99", False), ("N4", "banana split", "n@y.example", "0.00", True)]


@pytest_asyncio.fixture
async def seeded(uow_factory):
    async with uow_factory(SYSTEM_ACTOR) as uow:
        for code, name, email, price, active in ROWS:
            uow.session.add(Widget(code=code, name=name, email=email, price=Decimal(price), active=active))
        await uow.commit()


async def codes(uow_factory, *raw: str) -> list[str]:
    async with uow_factory(SYSTEM_ACTOR) as uow:
        page = await Widgets(uow).list(QuerySpec(filters=[parse_filter(r) for r in raw], page_size=50))
        return [w.code for w in page.items]


@pytest.mark.parametrize("raw, expected", [
    # text
    ("name:contains:an", ["B2", "N4"]),                      # case-insensitive
    ("name:contains:APP|cherry", ["A1", "C3"]),               # several values: any of them
    ("name:not_contains:an|pie", ["A1"]),                     # none of them
    ("email:not_contains:x.example", ["B2", "N4"]),           # an empty value contains nothing
    ("name:starts_with:ban", ["B2", "N4"]),
    ("name:ends_with:_PIE", ["C3"]),                          # _ is literal
    ("email:contains:%", ["C3"]),                             # % is literal
    ("name:eq:Banana", ["B2"]),
    ("name:eq:banana", []),                                   # equals is exact
    ("name:eq:Apple|Banana", ["A1", "B2"]),
    ("email:ne:a@x.example", ["B2", "C3", "N4"]),             # NULL is not equal to it either
    ("email:is_null:", ["B2"]),
    ("email:not_null:", ["A1", "C3", "N4"]),
    ("name:in:Apple|Cherry_pie", ["A1", "C3"]),
    ("name:not_in:Apple|Cherry_pie", ["B2", "N4"]),
    # number
    ("price:eq:1.5", ["B2"]),
    ("price:ne:1.50|3", ["C3", "N4"]),
    ("price:gt:1.5", ["A1", "C3"]),
    ("price:gte:1.5", ["A1", "B2", "C3"]),
    ("price:lt:1.5", ["N4"]),
    ("price:lte:1.5", ["B2", "N4"]),
    ("price:between:1..5", ["A1", "B2"]),
    ("price:between:..1", ["N4"]),
    ("price:range:5..", ["C3"]),                              # the old name still works
    ("price:in:0|9.99", ["C3", "N4"]),
    ("price:not_in:0|9.99", ["A1", "B2"]),
    # bool, enum, datetime
    ("active:eq:false", ["C3"]),
    ("active:ne:false", ["A1", "B2", "N4"]),
    ("code:in:A1|N4", ["A1", "N4"]),
    ("code:not_in:A1|N4", ["B2", "C3"]),
    ("created_at:gte:2000-01-01T00:00:00+00:00", ["A1", "B2", "C3", "N4"]),
    ("created_at:is_null:", []),
    ("created_at:gte:2000-01-01", ["A1", "B2", "C3", "N4"]),            # no zone: UTC, never a DB error
    ("created_at:between:2000-01-01T00:00..2001-01-01", []),
])
async def test_every_operator_per_field_kind(uow_factory, seeded, raw, expected):
    assert await codes(uow_factory, raw) == expected


async def test_different_filters_are_and_also_on_one_field(uow_factory, seeded):
    assert await codes(uow_factory, "name:contains:an", "active:eq:true", "price:gt:1") == ["B2"]
    assert await codes(uow_factory, "price:gte:1", "price:lte:3") == ["A1", "B2"]


@pytest.mark.parametrize("raw, code", [
    ("price:eq:abc", "query.bad_value"),                      # a bad cast is a 422, never a DB error
    ("price:between:x..2", "query.bad_value"),
    ("created_at:gt:yesterday", "query.bad_value"),
    ("active:eq:maybe", "query.bad_value"),
    ("price:contains:1", "query.unsupported_operator"),       # text operators on a number
    ("code:contains:A", "query.unsupported_operator"),        # an enum: choose, never type
    ("active:gt:true", "query.unsupported_operator"),
    ("version:eq:1", "query.unknown_field"),                  # not on the whitelist
    ("historical:eq:true", "query.unknown_field"),
])
async def test_what_is_refused(uow_factory, seeded, raw, code):
    with pytest.raises(InvalidInput) as e:
        await codes(uow_factory, raw)
    assert e.value.code == code


def test_the_encoding():
    assert split_values(r"a|b\|c|\\d") == ["a", "b|c", "\\d"]
    assert parse_filter(r"name:eq:R\|D").value == "R|D"
    assert parse_filter("name:in:a").value == ["a"]
    assert parse_filter("name:is_null:").value is None
    assert parse_filter("price:between:1..").value == ["1", None]
    for raw, code in (("price:gt:1|2", "query.bad_filter"), ("name:eq:", "query.bad_filter"),
                      ("name:like:x", "query.unsupported_operator"), ("name:in:" + "|".join("x" * 101), "query.too_many_values"),
                      ("name:eq:" + "x" * 201, "query.value_too_long"), ("price:between:5", "query.bad_filter")):
        with pytest.raises(InvalidInput) as e:
            parse_filter(raw)
        assert e.value.code == code, raw


def test_field_meta_comes_from_the_declaration():
    meta = {f["name"]: f for f in Widgets.field_meta(WidgetRead)}
    assert list(meta)[:6] == ["id", "code", "name", "email", "price", "active"]  # the read schema's order first
    assert meta["code"] | {"operators": None} == {
        "name": "code", "label": "Code", "type": "enum", "enum_values": ["A1", "B2", "C3", "N4"], "filterable": True,
        "sortable": True, "groupable": False, "operators": None, "in_row": True, "group": "Other"}
    assert (meta["active"]["groupable"], meta["price"]["groupable"]) == (True, True)
    assert meta["code"]["operators"] == ["eq", "ne", "in", "not_in", "is_null", "not_null"]
    assert (meta["email"]["label"], meta["email"]["type"]) == ("E-mail", "text")
    assert "starts_with" in meta["email"]["operators"]
    assert (meta["price"]["type"], meta["active"]["type"], meta["created_at"]["type"]) == ("number", "bool", "datetime")
    assert "between" in meta["price"]["operators"] and "contains" not in meta["price"]["operators"]
    assert (meta["id"]["filterable"], meta["id"]["sortable"], meta["id"]["operators"]) == (False, False, [])
    assert meta["version"]["label"] == "Version"


def test_an_enum_declared_with_labels_gives_them_beside_its_values():
    class Labelled(Widgets):
        enums = {"code": {"A1": "First", "B2": "Second"}}
    code = {f["name"]: f for f in Labelled.field_meta(WidgetRead)}["code"]
    assert (code["type"], code["enum_values"]) == ("enum", ["A1", "B2"])
    assert code["enum_labels"] == {"A1": "First", "B2": "Second"}                                             # admit
    assert "enum_labels" not in {f["name"]: f for f in Widgets.field_meta(WidgetRead)}["code"]  # deny: only values



# ── grouping (Stage B) ───────────────────────────────────────────────────────

async def grouped(uow_factory, group: str, **kw):
    from uniops_base.query import parse_sort
    async with uow_factory(SYSTEM_ACTOR) as uow:
        return await Widgets(uow).list(QuerySpec(group=parse_sort(group), **kw))


def keys(page):
    return [(g.key, g.count) for g in page.groups]


async def test_group_counts_cover_the_whole_result_on_every_page(uow_factory, seeded):
    p1 = await grouped(uow_factory, "active", page_size=1)
    p3 = await grouped(uow_factory, "active", page_size=1, page=3)
    assert keys(p1) == keys(p3) == [([False], 1), ([True], 3)]   # not just the page's one row
    assert [w.code for w in p1.items] == ["C3"] and p1.total == 4 and not p1.groups_truncated
    desc = await grouped(uow_factory, "-active", page_size=50)
    assert keys(desc) == [([True], 3), ([False], 1)] and [w.code for w in desc.items] == ["A1", "B2", "N4", "C3"]


async def test_grouping_with_sort_filters_and_search(uow_factory, seeded):
    from uniops_base.query import SortKey
    p = await grouped(uow_factory, "active", sort=[SortKey(field="price", desc=True)],
                      filters=[parse_filter("name:contains:an|apple")], search="a")
    assert keys(p) == [([True], 3)]
    assert [w.code for w in p.items] == ["A1", "B2", "N4"]  # within the group: price descending
    two = await grouped(uow_factory, "active,-price")
    assert keys(two) == [([False, "9.99"], 1), ([True, "3.00"], 1), ([True, "1.50"], 1), ([True, "0.00"], 1)]
    nulls = await grouped(uow_factory, "email")
    assert keys(nulls)[-1] == ([None], 1)  # an empty value is a group of its own, last
    assert (await grouped(uow_factory, "-email")).groups[-1].key == [None]  # last in either direction


async def test_within_gives_one_groups_rows_with_its_own_count(uow_factory, seeded):
    # A grouped list pages its groups, each group its own rows: `within` = a key of `groups`.
    p = await grouped(uow_factory, "active", within=[True], page_size=2)
    assert p.total == 3 and [w.code for w in p.items] == ["A1", "B2"]
    assert p.groups is None and p.totals is None  # the whole list's, read once with the list itself
    p2 = await grouped(uow_factory, "active", within=[True], page_size=2, page=2)
    assert [w.code for w in p2.items] == ["N4"]
    two = await grouped(uow_factory, "active,-price", within=[True, "1.50"])  # a decimal as `groups` gives it
    assert two.total == 1 and two.items[0].price == Decimal("1.50")
    outer = await grouped(uow_factory, "active,-price", within=[False])  # an outer group: its first values only
    assert [w.code for w in outer.items] == ["C3"]
    empty = await grouped(uow_factory, "email", within=[None])  # the "(empty)" group
    assert empty.total == 1 and empty.items[0].email is None
    gone = await grouped(uow_factory, "active", within=["nope"])  # deny: a group that is not there
    assert gone.total == 0 and gone.items == []


class DatedWidgets(Widgets):
    groupable = (*Widgets.groupable, "created_at")


async def test_within_counts_equal_the_group_counts_for_every_kind_of_key(uow_factory, seeded):
    """Each key `groups` gives, sent back as `within`, selects exactly its count: a bool, a decimal, the empty value
    and a date-time (its ISO text) round-trip to the column's own type."""
    async with uow_factory(SYSTEM_ACTOR) as uow:
        for group in ("active", "-price", "email", "created_at", "active,-price,email"):
            spec = QuerySpec(group=parse_sort(group))
            page = await DatedWidgets(uow).list(spec)
            assert page.groups, group
            for g in page.groups:
                inside = await DatedWidgets(uow).list(spec.model_copy(update={"within": g.key}))
                assert inside.total == g.count == len(inside.items), (group, g.key)


def test_within_is_parsed_and_checked():
    from uniops_base.query import query_spec
    assert query_spec(group="active,-price", within='[true, "1.50"]').within == [True, "1.50"]
    assert query_spec(group="active").within is None
    for bad in ("[]", "{}", "not json", "[[1]]", "[true, 1]"):
        with pytest.raises(InvalidInput) as e:
            query_spec(group="active", within=bad)
        assert e.value.code == "query.bad_within"


async def test_within_without_group_is_refused(uow_factory, seeded):
    async with uow_factory(SYSTEM_ACTOR) as uow:
        with pytest.raises(InvalidInput) as e:
            await Widgets(uow).list(QuerySpec(within=[True]))
    assert e.value.code == "query.bad_within"


async def test_more_groups_than_returned_are_flagged(uow_factory, seeded, monkeypatch):
    import uniops_base.repository as repo
    monkeypatch.setattr(repo, "MAX_GROUPS", 2)
    p = await grouped(uow_factory, "price")
    assert p.groups_truncated and keys(p) == [(["0.00"], 1), (["1.50"], 1)]
    assert p.total == 4 and len(p.items) == 4  # the rows themselves are all there


async def test_what_cannot_be_grouped_is_refused(uow_factory, seeded):
    from uniops_base.query import query_spec
    for field in ("name", "version"):  # free text / not a list field
        with pytest.raises(InvalidInput) as e:
            await grouped(uow_factory, field)
        assert e.value.code == "query.not_groupable" and e.value.details["field"] == field
    with pytest.raises(InvalidInput) as e:
        query_spec(group="active,email,price,code")
    assert e.value.code == "query.too_many_groups"
    assert [k.field for k in query_spec(group="active,-email,price").group] == ["active", "email", "price"]


# ── totals (the list footer and group headers) ───────────────────────────────
class SummedWidgets(Widgets):
    summable = ("price",)


class SummedPerEmail(Widgets):  # `email` stands in for a currency column
    summable = ("price",)
    sum_currency = "email"


async def summed(uow_factory, repo=SummedWidgets, **kw):
    async with uow_factory(SYSTEM_ACTOR) as uow:
        return await repo(uow).list(QuerySpec(**kw))


async def test_totals_cover_the_whole_filtered_result_not_the_page(uow_factory, seeded):
    p = await summed(uow_factory, page_size=1)
    assert len(p.items) == 1 and [(t.currency, t.count, t.sums) for t in p.totals] == [(None, 4, {"price": "14.49"})]
    p = await summed(uow_factory, filters=[parse_filter("active:eq:true")], search="an")
    assert [(t.count, t.sums["price"]) for t in p.totals] == [(2, "1.50")]  # Banana + banana split
    assert (await summed(uow_factory, filters=[parse_filter("code:eq:A1"), parse_filter("active:eq:false")])).totals == []
    async with uow_factory(SYSTEM_ACTOR) as uow:  # nothing summable: no totals at all
        assert (await Widgets(uow).list(QuerySpec())).totals is None


async def test_totals_are_never_added_across_currencies(uow_factory, seeded):
    p = await summed(uow_factory, SummedPerEmail)
    assert [(t.currency, t.sums["price"]) for t in p.totals] == [
        ("a@x.example", "3.00"), ("c%@x.example", "9.99"), ("n@y.example", "0.00"), (None, "1.50")]


async def test_each_group_carries_its_own_totals(uow_factory, seeded):
    p = await summed(uow_factory, group=parse_sort("active"), page_size=1)
    assert [(g.key, [(t.count, t.sums["price"]) for t in g.totals]) for g in p.groups] == [
        ([False], [(1, "9.99")]), ([True], [(3, "4.50")])]
    p = await summed(uow_factory, SummedPerEmail, group=parse_sort("active"))
    assert [(t.currency, t.sums["price"]) for t in p.groups[1].totals] == [
        ("a@x.example", "3.00"), ("n@y.example", "0.00"), (None, "1.50")]


def test_summable_fields_say_so_in_meta():
    meta = {f["name"]: f for f in SummedWidgets.field_meta(WidgetRead)}
    assert meta["price"]["summable"] is True and "summable" not in meta["code"]
