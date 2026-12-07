"""Spike 2 (CORE_DESIGN §7.3, §4.4 NULL semantics): compile_criteria (SQL) and admits (Python) agree on
generated rows, NULLs included, for !=/not_in, empty, and Money conditions with currency."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from sqlalchemy import delete, insert, pool, select

from platform_core.data import TODAY, admits, compile_criteria, make_engine, resolve_placeholders
from platform_core.kernel import BusinessError, FixedClock, Money
from platform_core.records import Condition, Criteria

from ..conftest import db_url
from ..models import CritRow

TODAY_VALUE = date(2026, 1, 5)
PLACEHOLDERS = {"{today}": TODAY_VALUE}
CURRENCIES = ("CAD", "USD")

ints = st.none() | st.integers(-3, 3)
decs = st.none() | st.decimals(min_value=-5, max_value=5, places=2, allow_nan=False, allow_infinity=False)
strs = st.none() | st.text(alphabet="ab", max_size=2)
dates = st.none() | st.dates(date(2026, 1, 1), date(2026, 1, 9))
bools = st.none() | st.booleans()
curs = st.none() | st.sampled_from(CURRENCIES)

rows_st = st.lists(st.fixed_dictionaries({"i": ints, "d": decs, "s": strs, "dt": dates, "b": bools,
                                          "amount": decs, "currency": curs}), min_size=0, max_size=12)


def _values(field: str, *, placeholder: bool = True):
    day = st.dates(date(2026, 1, 1), date(2026, 1, 9))
    return {"i": st.integers(-3, 3), "d": st.decimals(min_value=-5, max_value=5, places=2, allow_nan=False,
                                                      allow_infinity=False),
            "s": st.text(alphabet="ab", max_size=2), "dt": (day | st.just("{today}")) if placeholder else day,
            "b": st.booleans(), "currency": st.sampled_from(CURRENCIES)}[field]


# operands the compiler must refuse identically on both sides: floats, wrong types, off-scale decimals
wrong = st.one_of(st.floats(allow_nan=False, allow_infinity=False, width=32), st.text(alphabet="x", max_size=1),
                  st.integers(-2, 2), st.booleans(), st.dates(date(2026, 1, 1), date(2026, 1, 2)),
                  st.decimals(min_value=-1, max_value=1, places=6, allow_nan=False, allow_infinity=False))


def _operand(field: str, *, placeholder: bool = True):
    return st.one_of(_values(field, placeholder=placeholder), _values(field, placeholder=placeholder),
                     _values(field, placeholder=placeholder), wrong)


ALL_OPS = ("=", "!=", "<", "<=", ">", ">=", "between", "in", "not_in", "empty")


@st.composite
def condition(draw):
    field = draw(st.sampled_from(("i", "d", "s", "dt", "b", "amount", "currency")))
    op = draw(st.sampled_from(ALL_OPS))  # text/bool ordering included: both sides must refuse it
    if op == "empty":
        return Condition(field, op, draw(st.booleans()))
    if field == "amount":
        currency = draw(st.sampled_from(CURRENCIES))
        money = st.decimals(min_value=-5, max_value=5, places=draw(st.sampled_from((2, 2, 2, 5))), allow_nan=False,
                            allow_infinity=False).map(lambda a: Money(a, currency))
        one = st.one_of(money, money, money, wrong)
        if op in ("in", "not_in"):
            return Condition(field, op, draw(st.lists(one, min_size=1, max_size=3)))
        if op == "between":
            return Condition(field, op, (draw(one), draw(one)))
        return Condition(field, op, draw(one))
    if op in ("in", "not_in"):  # placeholders inside in-lists included
        return Condition(field, op, draw(st.lists(_operand(field), max_size=3)))
    if op == "between":
        return Condition(field, op, (draw(_operand(field)), draw(_operand(field))))
    return Condition(field, op, draw(_operand(field)))


criteria_st = st.recursive(
    st.builds(Criteria, all_of=st.lists(condition(), max_size=3).map(tuple)),
    lambda inner: st.builds(Criteria, all_of=st.lists(condition(), max_size=2).map(tuple),
                            any_of=st.lists(inner, min_size=1, max_size=2).map(tuple)),
    max_leaves=8)

EMPTY_ROW = SimpleNamespace(id=0, i=None, d=None, s=None, dt=None, b=None, amount=None, currency=None)


def _outcome(fn):
    try:
        return "ok", fn()
    except BusinessError as e:
        return "refused", e.code


@pytest.fixture(scope="module")
def runner():
    with asyncio.Runner() as r:
        engine = make_engine(db_url(), poolclass=pool.NullPool)
        async def connect():
            return await engine.connect()

        conn = r.run(connect())
        yield r, conn
        r.run(conn.close())
        r.run(engine.dispose())


async def _evaluate(conn, rows, criteria_list):
    await conn.begin()
    try:
        await conn.execute(delete(CritRow))
        if rows:
            await conn.execute(insert(CritRow), [{"id": n, **row} for n, row in enumerate(rows, 1)])
        out = []
        for c in criteria_list:
            kind, expr = _outcome(lambda: compile_criteria(c, CritRow, None, PLACEHOLDERS))
            if kind == "refused":
                out.append(("refused", expr))
                continue
            sql_ids = set((await conn.execute(select(CritRow.id).where(expr))).scalars())
            values = (await conn.execute(select(CritRow.id, expr.label("v")))).all()
            out.append((sql_ids, [v for _, v in values]))  # type: ignore[arg-type]
        return out
    finally:
        await conn.rollback()  # each example leaves the table empty


@settings(max_examples=500, suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
          deadline=None)
@given(rows=rows_st, criteria_list=st.lists(criteria_st, min_size=1, max_size=4))
def test_sql_and_python_agree_on_generated_rows(runner, rows, criteria_list):
    r, conn = runner
    results = r.run(_evaluate(conn, rows, criteria_list))
    objects = [SimpleNamespace(id=n, **row) for n, row in enumerate(rows, 1)]
    for c, (sql_ids, values) in zip(criteria_list, results):
        if sql_ids == "refused":  # the compiler refused: admits refuses with the same code on any row
            event("refused: " + values)
            for o in [*objects, EMPTY_ROW]:
                assert _outcome(lambda: admits(c, o, None, PLACEHOLDERS, model=CritRow)) == ("refused", values), c
            continue
        event("compiled")
        py_ids = {o.id for o in objects if admits(c, o, None, PLACEHOLDERS, model=CritRow)}
        assert sql_ids == py_ids, (c, rows)
        assert all(v is not None for v in values), ("SQL produced NULL", c)  # two-valued output


@pytest.mark.parametrize("cond,expected", [
    (Condition("i", "!=", 1), {2}),                 # NULL never matches !=
    (Condition("i", "not_in", (1,)), {2}),          # ... nor not_in
    (Condition("i", "not_in", ()), {1, 2}),         # empty not_in: every non-NULL row
    (Condition("i", "in", ()), set()),
    (Condition("i", "empty", True), {3}),           # only `empty` matches NULL
    (Condition("i", "empty", False), {1, 2}),
    (Condition("amount", ">", Money(Decimal("0"), "CAD")), {1}),   # 5 USD in row 2 never passes a CAD threshold
    (Condition("amount", "!=", Money(Decimal("1"), "CAD")), {1}),
    (Condition("dt", "=", "{today}"), {1}),
])
def test_null_and_money_rules_explicitly(runner, cond, expected):
    r, conn = runner
    rows = [dict(i=1, d=None, s=None, dt=TODAY_VALUE, b=None, amount=Decimal("5"), currency="CAD"),
            dict(i=2, d=None, s=None, dt=None, b=None, amount=Decimal("5"), currency="USD"),
            dict(i=None, d=None, s=None, dt=None, b=None, amount=None, currency=None)]
    c = Criteria((cond,))
    [(sql_ids, _)] = r.run(_evaluate(conn, rows, [c]))
    objects = [SimpleNamespace(id=n, **row) for n, row in enumerate(rows, 1)]
    assert sql_ids == expected == {o.id for o in objects if admits(c, o, None, PLACEHOLDERS, model=CritRow)}


@pytest.mark.parametrize("cond,code", [
    (Condition("amount", ">", 5), "criteria.money_value_required"),     # a bare number on MONEY
    (Condition("amount", "in", (Money(Decimal(1), "CAD"), Money(Decimal(1), "USD"))), "criteria.money_currency_mixed"),
    (Condition("i", "=", Money(Decimal(1), "CAD")), "criteria.money_on_non_money"),
    (Condition("i", "=", None), "criteria.null_value"),
    (Condition("nope", "=", 1), "criteria.field_unknown"),
    (Condition("doc.title", "=", 1), "criteria.field_unknown"),
    (Condition("i", "child_of", 1), "criteria.op_unsupported"),
    (Condition("dt", "=", "{yesterday}"), "criteria.placeholder_unresolved"),
])
def test_refusals(cond, code):
    for run in (lambda: compile_criteria(Criteria((cond,)), CritRow, None, PLACEHOLDERS),
                lambda: admits(Criteria((cond,)), SimpleNamespace(i=1, amount=1, currency="CAD", dt=None), None,
                               PLACEHOLDERS, model=CritRow)):
        with pytest.raises(BusinessError) as e:
            run()
        assert e.value.code == code
