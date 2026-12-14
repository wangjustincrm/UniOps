"""Filter rules as SQL (contract §6.4): each kind reads its own value form; ranges and business-zone days."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

import pytest
from sqlalchemy import Boolean, Date, DateTime, Integer, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from platform_core.data import decimal_column, enum_column, text_column
from platform_core.kernel import InvalidInput
from platform_core.query import condition

ZONE = "America/Toronto"


class Colour(StrEnum):
    RED = "red"
    BLUE = "blue"


class _Base(DeclarativeBase):  # its own metadata: never part of a migration
    pass


class _Row(_Base):
    __tablename__ = "filters_row"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    n: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = decimal_column(12, 2)
    day: Mapped[date] = mapped_column(Date)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    flag: Mapped[bool] = mapped_column(Boolean)
    colour: Mapped[str] = enum_column(Colour)
    name: Mapped[str] = text_column(40)


def sql(col, op, value) -> str:
    where = condition(col, op, value, zone=ZONE)
    return str(select(_Row.id).where(where).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
               ).split("WHERE ", 1)[1]


def bounds(col, op, value) -> list:
    """The bound values of a condition, in order."""
    return list(condition(col, op, value, zone=ZONE).compile(dialect=postgresql.dialect()).params.values())


def test_a_business_day_is_from_its_start_to_the_next_start_in_the_zone():
    # 2026-11-01 is the day Toronto leaves daylight time: 25 hours long
    start, end = datetime(2026, 11, 1, 4, tzinfo=UTC), datetime(2026, 11, 2, 5, tzinfo=UTC)
    assert bounds(_Row.at, "=", {"day": "2026-11-01"}) == [start, end]
    assert "filters_row.at >=" in sql(_Row.at, "=", {"day": "2026-11-01"}) and " < " in sql(_Row.at, "=", {"day": "2026-11-01"})
    assert bounds(_Row.at, "<", {"day": "2026-11-01"}) == [start]       # before the day
    assert bounds(_Row.at, "<=", {"day": "2026-11-01"}) == [end]        # up to its end
    assert " < " in sql(_Row.at, "<=", {"day": "2026-11-01"})
    assert bounds(_Row.at, ">", {"day": "2026-11-01"}) == [end]         # after it
    assert " >= " in sql(_Row.at, ">", {"day": "2026-11-01"})
    assert bounds(_Row.at, ">=", {"day": "2026-11-01"}) == [start]
    assert bounds(_Row.at, "between", [{"day": "2026-11-01"}, {"day": "2026-11-01"}]) == [start, end]


def test_an_exact_instant_is_a_point():
    at = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
    assert bounds(_Row.at, ">", {"at": "2026-12-01T12:30:00Z"}) == [at]
    assert " > " in sql(_Row.at, ">", {"at": "2026-12-01T12:30:00Z"})


def test_ranges_on_numbers_and_dates_include_both_ends():
    assert sql(_Row.n, "between", [1, 5]) == "filters_row.n >= 1 AND filters_row.n <= 5"
    assert bounds(_Row.amount, "between", ["10", "20.50"]) == [Decimal("10"), Decimal("20.50")]
    assert sql(_Row.day, "<", "2026-12-01") == "filters_row.day < '2026-12-01'"
    assert sql(_Row.n, ">=", 3) == "filters_row.n >= 3"


def test_not_equal_and_not_in_never_match_an_empty_value():
    assert sql(_Row.n, "!=", 3) == "filters_row.n IS NOT NULL AND filters_row.n != 3"
    assert sql(_Row.colour, "not_in", ["red"]) == "filters_row.colour IS NOT NULL AND (filters_row.colour NOT IN ('red'))"
    assert sql(_Row.name, "empty", True) == "filters_row.name IS NULL"


@pytest.mark.parametrize(("col", "op", "value"), [
    (_Row.n, "=", "3"), (_Row.n, "=", True), (_Row.amount, ">", 10), (_Row.amount, ">", "1e3"),
    (_Row.day, "=", "2026-13-01"), (_Row.at, "=", "2026-12-01"), (_Row.at, "=", {"day": "x"}),
    (_Row.at, "=", {"at": "2026-12-01T12:00:00"}), (_Row.at, "=", {"day": "2026-12-01", "at": "x"}),
    (_Row.flag, "=", "true"), (_Row.colour, "=", "green"), (_Row.n, "between", [1]), (_Row.n, "between", 1),
    (_Row.n, "in", []), (_Row.name, "empty", "yes"), (_Row.n, "=", None),
])
def test_a_value_of_the_wrong_form_is_refused_by_name(col, op, value):
    with pytest.raises(InvalidInput) as e:
        condition(col, op, value, zone=ZONE, field=col.key)
    assert [(err[1], err[2]) for err in e.value.errors] == [("query.value_invalid", {"field": col.key})]


def test_the_right_forms_are_accepted():  # the admission beside the refusals above
    for col, op, value in [(_Row.n, "=", 3), (_Row.amount, ">", "10.5"), (_Row.day, "=", "2026-12-01"),
                           (_Row.at, "=", {"at": "2026-12-01T12:00:00+00:00"}), (_Row.flag, "=", False),
                           (_Row.colour, "in", ["red", "blue"]), (_Row.n, "empty", False)]:
        condition(col, op, value, zone=ZONE)
