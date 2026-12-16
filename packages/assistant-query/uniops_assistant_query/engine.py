"""Validate and execute the assistant's controlled queries.

The planner (an LLM) never writes SQL. It emits a structured description naming
an entity, some whitelisted fields, and a handful of operators; this module
checks every one of those names against app/ontology/epms.yaml and then
builds the statement itself. A name the registry does not know is rejected, so
the planner cannot reach a column we did not deliberately expose.

Two gates run on every query, in this order:

  1. ``may_view(entity, perms)`` — the Access Control Matrix gate. Cheap, decided
     before any row is touched, and the same key the list endpoints check.
  2. ``entity.apply_scope(stmt, scope)`` — the row filter. Applied
     unconditionally: there is no request field that can switch it off, and an
     entity whose scope callable is missing raises rather than running
     unfiltered. Fail closed, never open.

The whole statement additionally runs inside a READ ONLY transaction, so a
future bug here cannot write even if it tried to.
"""
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uniops_assistant_query import doc_numbers
from uniops_assistant_query.plant_time import plant_today, plant_tz, plant_tz_name
from uniops_assistant_query.ontology import (
    BOOL, DATE, DATETIME, ENUM, INT, MONEY, REGISTRY, TEXT, Entity, get_entity,
    may_view,
)

_BARE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Row caps. A planner asking for "all of them" gets this many, and the response
# says so — silent truncation would read as a complete answer when it is not.
MAX_ROWS_DETAIL = 100
MAX_ROWS_GROUPED = 200
# An export is a file someone will work from, so the on-screen caps would make
# it quietly incomplete. Still bounded — a request for everything should not be
# able to exhaust memory — and the result says when the bound bit.
MAX_ROWS_EXPORT = 50_000
STATEMENT_TIMEOUT_MS = 5_000

# Internal label for the row count attached to a bare aggregate; never a field
# name, so it cannot collide with anything the ontology declares.
_MATCHED = "__matched_rows"

# Operators permitted per field kind. Restricting by kind keeps the planner from
# building queries that are technically valid SQL but meaningless (LIKE against
# a money column) or expensive (LIKE against an unindexed date).
_OPS_BY_KIND: dict[str, frozenset[str]] = {
    TEXT: frozenset({"eq", "ne", "in", "not_in", "like", "not_like"}),
    ENUM: frozenset({"eq", "ne", "in", "not_in"}),
    MONEY: frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "between"}),
    INT: frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "between"}),
    DATE: frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "between"}),
    DATETIME: frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "between"}),
    BOOL: frozenset({"eq"}),
}

_AGG_FN = {"sum": func.sum, "count": func.count, "avg": func.avg,
           "min": func.min, "max": func.max,
           # The middle value (PRD draft AST-066 #29, Cassie 2026-12-02): given beside the
           # mean, as a few very slow documents pull the mean up. Exact (percentile_cont).
           "median": lambda col: sa.cast(func.percentile_cont(0.5).within_group(col), sa.Numeric),
           # "How many vendors have orders": counting order rows gave 7,067 and
           # grouping then counting groups gave 593 (ISS-0054).
           "count_distinct": lambda col: func.count(sa.distinct(col))}

# Grains a date can be grouped by, as `<field>:<grain>` (ISS-0033).
_GRAINS = frozenset({"day", "week", "month", "quarter", "year"})


class QueryRejected(Exception):
    """The request named something the registry does not expose, or is malformed.

    Carries a message meant to be read by the planner on a retry, so it says
    what was wrong and what is available instead.
    """


class QueryTimedOut(Exception):
    """The statement ran past STATEMENT_TIMEOUT_MS and Postgres cancelled it.

    Raised instead of the database error so a caller can answer "that took too
    long" rather than fail the request. Unhandled, it became a 500 — and a 500
    the browser could not read, shown as "Failed to fetch" (ISS-0052). The
    caller's transaction is aborted by then and must be rolled back before the
    session is used again.
    """


# Postgres query_canceled — what statement_timeout raises.
_QUERY_CANCELED = "57014"


def _is_statement_timeout(exc: BaseException) -> bool:
    """Whether a DBAPIError is Postgres cancelling the statement. asyncpg's
    error sits under SQLAlchemy's adapter, which may or may not copy the code
    up, so look at each layer."""
    seen = exc
    while seen is not None:
        for attr in ("sqlstate", "pgcode"):
            if getattr(seen, attr, None) == _QUERY_CANCELED:
                return True
        seen = getattr(seen, "orig", None) or seen.__cause__
    return False


def _reject(msg: str) -> None:
    raise QueryRejected(msg)


# ── The shape of a request ───────────────────────────────────────────────────
#
# Nothing checks what the planner puts in its tool call. A period written as a JSON
# string, a bare name where {field, desc} belongs, a list where one object does: each
# raised AttributeError or ValueError here or in the code that reads the query first,
# and the person saw "Internal server error" — the same question four times out of
# four on one page and never on another (ISS-0101, ISS-0048). What it plainly meant is
# read as meant; anything else is rejected, which the planner gets one retry for.

def _decoded(value: Any) -> Any:
    """What a JSON string holds, when that is an object or a list."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _whole(name: str, value: Any) -> int:
    """A whole number, or the request is rejected."""
    try:
        if isinstance(value, bool):
            raise ValueError
        return int(value)
    except (TypeError, ValueError, OverflowError):
        _reject(f"'{name}' must be a whole number, not {value!r}")


def _tidy_period(period: Any) -> dict:
    if isinstance(period, str) and period in CALENDAR_PERIODS:
        period = {"calendar": period}
    if not isinstance(period, dict):
        _reject("'period' must be an object, e.g. {\"calendar\": \"this_month\"} or "
                "{\"from\": \"2026-10-01\", \"to\": \"2026-10-31\"}")
    out = dict(period)
    for key in ("from", "to"):
        value = out.get(key)
        if value in (None, ""):
            continue
        day = str(value).strip()[:10]
        try:
            if not _BARE_DATE.match(day):
                raise ValueError
            date.fromisoformat(day)
        except ValueError:
            _reject(f"period.{key} must be a date, YYYY-MM-DD, not {value!r}")
    for key in ("last_n_months", "last_n_days"):
        if out.get(key) is not None:
            out[key] = _whole(f"period.{key}", out[key])
    if out.get("shift_years"):
        out["shift_years"] = _whole("period.shift_years", out["shift_years"])
    for key in ("calendar", "field"):
        if out.get(key) is not None and not isinstance(out[key], str):
            _reject(f"period.{key} must be a name, not {out[key]!r}")
    if out.get("calendar") and out["calendar"] not in CALENDAR_PERIODS:
        _reject(f"Unknown calendar period '{out['calendar']}'. Use one of: "
                f"{', '.join(CALENDAR_PERIODS)}")
    return out


def _tidy_where(where: Any) -> list[dict]:
    if isinstance(where, dict):
        where = [where]
    if not isinstance(where, list):
        _reject("'where' must be a list of {field, op, value}")
    out = []
    for clause in where:
        clause = _decoded(clause)
        if (not isinstance(clause, dict) or not isinstance(clause.get("field"), str)
                or not clause["field"] or not isinstance(clause.get("op") or "eq", str)):
            _reject(f"Each 'where' entry must be {{field, op, value}}, not {clause!r}")
        if (clause.get("op") or "eq").lower() in ("in", "not_in", "between"):
            value = _decoded(clause.get("value"))
            if value is not clause.get("value"):
                clause = {**clause, "value": value}
        out.append(clause)
    return out


def tidy(request: Any) -> dict:
    """The request in the shape execute() reads, or QueryRejected saying what is wrong
    with it. One already in that shape comes back as it is."""
    if not isinstance(request, dict):
        _reject("A query must be an object with an entity.")
    if not isinstance(request.get("entity") or "", str):
        _reject("'entity' must be the name of one entity.")
    out = dict(request)
    for key in ("select", "group_by", "metrics"):
        value = _decoded(out.get(key))
        if value is None:
            continue
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            _reject(f"'{key}' must be a list of names, not {value!r}")
        out[key] = value
    if (where := _decoded(out.get("where"))) is not None:
        out["where"] = _tidy_where(where)
    order = _decoded(out.get("order_by"))
    if order:
        if isinstance(order, list):     # one key orders a list: the first asked for
            order = _decoded(order[0])
        if isinstance(order, str):
            order = {"field": order}
        if not isinstance(order, dict) or not isinstance(order.get("field"), str):
            _reject(f"'order_by' must be {{field, desc}}, not {order!r}")
        out["order_by"] = order
    elif out.get("order_by"):           # "[]" or "{}"
        out["order_by"] = None
    period = _decoded(out.get("period"))
    if period:
        out["period"] = _tidy_period(period)
    elif out.get("period"):
        out["period"] = None
    if out.get("limit") is not None:
        out["limit"] = _whole("limit", out["limit"])
    return request if out == request else out


MAX_HOPS = 3

def _resolve(entity: Entity, name: str):
    """Resolve a field reference to (column, path).

    Accepts `field` on this entity, or a dotted path along declared links —
    `originating_pr.department_name`, or two hops for an invoice:
    `order.originating_pr.department_name`. purchase_orders has no department
    column at all; it lives on the requisition, so the only honest way to group
    orders by department is to walk there.

    Only declared links, and at most MAX_HOPS of them. Without this the planner
    reached for whatever column looked close enough — it grouped POs by
    budget_code and headed the column "department", which is not an
    approximation, it is a different fact.

    Returns `path` as the list of (link, target_entity) hops, empty for a local
    field.
    """
    parts = name.split(".")
    if len(parts) == 1:
        return _column(entity, name), []
    if len(parts) - 1 > MAX_HOPS:
        _reject(f"'{name}' crosses more than {MAX_HOPS} relationships")

    path = []
    current = entity
    for i, step in enumerate(parts[:-1]):
        link = current.links.get(step)
        if link is None:
            _reject(
                f"Unknown link '{step}' on {current.name}. "
                f"Available: {', '.join(sorted(current.links)) or '(none)'}"
            )
        target = REGISTRY.get(link.target)
        if target is None:  # pragma: no cover — validated at ontology load
            _reject(f"Link '{step}' points at unknown entity '{link.target}'")
        path.append((current, link, target))
        current = target

    field_name = parts[-1]
    if field_name not in current.fields:
        _reject(
            f"Unknown field '{field_name}' on {current.name} (via "
            f"{'.'.join(parts[:-1])}). Available: {', '.join(sorted(current.fields))}"
        )
    return getattr(current.model, field_name), path


def _kind_of(entity: Entity, name: str) -> str:
    """Field kind, following the same path _resolve does."""
    parts = name.split(".")
    current = entity
    for step in parts[:-1]:
        link = current.links.get(step)
        if link is None:
            _reject(f"Unknown link '{step}' on {current.name}")
        current = REGISTRY[link.target]
    return current.fields[parts[-1]].kind


def _field_of(entity: Entity, name: str):
    """The Field behind a result column, or None if the column is a metric."""
    parts = name.split(".")
    current = entity
    for step in parts[:-1]:
        link = current.links.get(step)
        if link is None:
            return None
        current = REGISTRY[link.target]
    return current.fields.get(parts[-1])


def _group_expr(entity: Entity, name: str):
    """A group_by entry as (expression, path): a field, or `<date field>:<grain>`.

    Grouping by a timestamp made one group per document — "purchases per month"
    came back as 200 single-order groups (ISS-0033). A date field is grouped by
    the calendar unit asked for, in the plant's time, and a timestamp without a
    grain is refused rather than silently grouped to the microsecond.
    """
    field, _, grain = name.partition(":")
    col, path = _resolve(entity, field)
    kind = _kind_of(entity, field)
    if grain:
        if grain not in _GRAINS:
            _reject(f"Unknown grain '{grain}' in '{name}'. Use one of: "
                    f"{', '.join(sorted(_GRAINS))}")
        if kind not in (DATE, DATETIME):
            _reject(f"'{field}' is not a date, so it cannot be grouped by {grain}")
        # Literals, not bound parameters: the SELECT and the GROUP BY copies of
        # this expression must be textually identical for Postgres to accept
        # them as one, and two binds of the same value are not. Both values
        # come from a fixed list (_GRAINS) or the validated IANA zone setting
        # (plant_tz_name), never from input.
        local = (func.timezone(sa.literal_column(f"'{plant_tz_name()}'"), col)
                 if kind == DATETIME else col)
        return sa.cast(func.date_trunc(sa.literal_column(f"'{grain}'"), local),
                       sa.Date), path
    if kind == DATETIME:
        _reject(f"Grouping by the timestamp '{field}' gives one group per record. "
                f"Group by a calendar unit instead, e.g. '{field}:month' "
                f"(grains: {', '.join(sorted(_GRAINS))}).")
    return col, path


def _normalize_numbers(entity: Entity, clauses: list[dict]) -> tuple[list, list]:
    """Rewrite typed document numbers into their stored form (ISS-0024).

    Only exact comparisons on a field declared as a document number; a `like`
    is a fragment search and is left alone. Returns the clauses and what was
    changed, so the answer can say which number it looked up.
    """
    out, changed = [], []
    for clause in clauses:
        op = (clause.get("op") or "eq").lower()
        field = _field_of(entity, clause.get("field") or "")
        if field is None or not field.doc_number or op not in ("eq", "ne", "in", "not_in"):
            out.append(clause)
            continue
        value = clause.get("value")
        values = value if isinstance(value, list) else [value]
        fixed = [doc_numbers.normalize(field.doc_number, v) if v is not None else v
                 for v in values]
        for before, after in zip(values, fixed):
            if before is not None and str(before) != after:
                changed.append({"field": clause["field"], "asked": before, "used": after})
        out.append({**clause, "value": fixed if isinstance(value, list) else fixed[0]})
    return out, changed


def _many_link(path):
    """The first one-to-many link on a resolved path, or None."""
    return next((link for _, link, _ in path if link.cardinality == "one_to_many"), None)


def _refuse_many(entity: Entity, name: str, path, use: str) -> None:
    """A select / group_by / order_by / period across a one-to-many link.

    Joined, it repeats the row once per child: a PO with three invoices is
    listed three times, and every count and sum over the result grows with it
    (1,104 "purchase orders" out of 535, ISS-0060). There is no correct way to
    show one value of a many-valued link per row, so it is refused with what to
    do instead.
    """
    link = _many_link(path)
    if link is None:
        return
    _reject(
        f"'{name}' cannot be used in {use}: it goes through '{link.name}', and "
        f"one {entity.name} has many {link.target} rows, so every {entity.name} "
        f"would be repeated once per {link.target}. Query {link.target} itself "
        f"(reach {entity.name}'s fields through its link), or use the field in "
        f"`where`, where it means \"has at least one {link.target} that ...\"."
    )


def _split_many(entity: Entity, clauses: list[dict]) -> tuple[list, list]:
    """Separate the `where` clauses that cross a one-to-many link.

    Those become EXISTS sub-queries (_apply_many) instead of joins, grouped by
    path so that several conditions on the same link describe the SAME child
    row: "an invoice that is matched and over 1,000", not "a matched invoice
    and some invoice over 1,000".
    """
    local, groups = [], {}
    for clause in clauses:
        name = clause.get("field") or ""
        _, path = _resolve(entity, name)
        if _many_link(path) is None:
            local.append(clause)
            continue
        key = tuple(link.name for _, link, _ in path)
        groups.setdefault(key, (path, []))[1].append(clause)
    return local, list(groups.values())


async def _apply_many(db: AsyncSession, stmt, entity: Entity, groups: list,
                      scope: dict):
    """Filter on child rows without multiplying the parent: EXISTS / NOT EXISTS.

    `invoices.status eq matched` keeps the POs that have at least one matched
    invoice, each once. A clause asking for the child field to be empty
    (`eq` null) asks for the opposite — "POs with no invoice" — so it becomes
    NOT EXISTS over the remaining conditions of the group. Every table on the
    path is scoped as its own entity, exactly as _apply_hops does for joins.
    """
    for path, clauses in groups:
        src, link, target = path[0]
        visible = await target.apply_scope(select(target.model.id), scope, db)
        sub = select(sa.literal(1)).select_from(target.model).where(
            getattr(entity.model, link.local) == getattr(target.model, link.remote),
            target.model.id.in_(visible),
        )
        for src, link, target in path[1:]:
            visible = await target.apply_scope(select(target.model.id), scope, db)
            sub = sub.join(target.model, sa.and_(
                getattr(src.model, link.local) == getattr(target.model, link.remote),
                target.model.id.in_(visible),
            ))
        absent = [c for c in clauses
                  if (c.get("op") or "eq").lower() == "eq" and c.get("value") is None]
        present = [c for c in clauses if c not in absent]
        local = [{**c, "field": c["field"].rsplit(".", 1)[1]} for c in present]
        sub = _apply_where(sub, target, local, [])
        exists = sub.exists()
        stmt = stmt.where(~exists if absent else exists)
    return stmt


def _column(entity: Entity, name: str):
    if name not in entity.fields:
        _reject(
            f"Unknown field '{name}' on {entity.name}. "
            f"Available: {', '.join(sorted(entity.fields))}"
        )
    col = getattr(entity.model, name, None)
    if col is None:
        # Registry lists a field the model does not have — a registry bug, not a
        # planner mistake. Surfacing it as a rejection keeps the request safe.
        _reject(f"Field '{name}' is registered but missing on {entity.name}")
    return col


def _coerce(kind: str, raw: Any) -> Any:
    """Turn a JSON scalar into the type the column expects.

    Dates arrive as ISO strings; money as numbers or numeric strings. A value
    that will not convert is a rejection, never a silent None — filtering on
    None would quietly widen the result set.
    """
    if raw is None:
        return None
    try:
        if kind in (DATE, DATETIME):
            if isinstance(raw, (date, datetime)):
                return raw
            text = str(raw).strip()
            if kind == DATE:
                return date.fromisoformat(text[:10])
            # Accept a trailing Z, which json encoders commonly emit.
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        if kind == MONEY:
            return Decimal(str(raw))
        if kind == INT:
            return int(raw)
        if kind == BOOL:
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("true", "1", "yes")
        return str(raw)
    except (ValueError, ArithmeticError, TypeError):
        _reject(f"Value {raw!r} is not a valid {kind}")


def _day_bounds(raw: Any) -> tuple[datetime, datetime] | None:
    """A bare date against a DATETIME column, as the plant's whole day.

    "2026-10-19" used to become 2026-10-19 00:00 — so `received_at <= to`
    dropped the last day of every range and a one-day question always found
    nothing (ISS-0074) — and the day began at midnight UTC, which is 20:00 the
    evening before in Toronto. A day someone names is a local day: it runs from
    their midnight to the next, half-open so the next midnight is not in it.

    None for anything that is not a bare date: a full timestamp means what it
    says and is compared as given.
    """
    if isinstance(raw, datetime):
        return None
    if isinstance(raw, date):
        day = raw
    elif isinstance(raw, str) and _BARE_DATE.match(raw.strip()):
        try:
            day = date.fromisoformat(raw.strip())
        except ValueError:
            _reject(f"{raw!r} is not a date on the calendar")
    else:
        return None
    tz = plant_tz()
    return (datetime.combine(day, time.min, tzinfo=tz),
            datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz))


def _datetime_day_clause(col, op: str, value: Any):
    """The clause for a DATETIME compared with bare date(s), or None."""
    if op == "between":
        lo, hi = _day_bounds(value[0]), _day_bounds(value[1])
        if lo is None or hi is None:
            return None
        return sa.and_(col >= lo[0], col < hi[1])
    bounds = _day_bounds(value)
    if bounds is None:
        return None
    start, end = bounds
    return {
        "eq": lambda: sa.and_(col >= start, col < end),
        "ne": lambda: sa.or_(col < start, col >= end),
        "gt": lambda: col >= end,
        "gte": lambda: col >= start,
        "lt": lambda: col < start,
        "lte": lambda: col < end,
    }[op]()


def _apply_default_filter(stmt, entity: Entity, clauses: list[dict], hops: list,
                          request: dict) -> tuple:
    """Apply the entity's safe default, unless the caller is asking about it.

    The BOM case is the one this exists for, and it has a failure on each side.
    With no default, "what is CF0063 made of" merges six versions of the recipe
    into one list of components. With the default forced — which is what a scope
    would do — "how many BOM versions does CS0026 have" answers 1 where the
    answer is 7, and that is the worse of the two: a confident wrong number
    rather than a muddled right one.

    So it assumes the default version and steps aside as soon as the question is
    about versions. What counts as "about versions" is declared in the ontology
    (`stand_down_on`) rather than guessed from the shape of the field name —
    asking for `version` is plainly such a question and shares no prefix with
    `is_default`, so no amount of string matching would have found it.
    """
    df = entity.default_filter
    if not df:
        return stmt, False
    field, value = df

    referenced = {c.get("field") for c in clauses if c.get("field")}
    referenced |= set(request.get("group_by") or [])
    referenced |= set(request.get("select") or [])
    order = request.get("order_by") or {}
    if order.get("field"):
        referenced.add(order["field"])

    if referenced & ({field} | set(entity.default_filter_stand_down)):
        return stmt, False

    col, path = _resolve(entity, field)
    hops.extend(path)
    return stmt.where(col.is_(True) if value is True else col == value), True


def _apply_amount_excludes(stmt, entity: Entity, clauses: list[dict], hops: list,
                           request: dict) -> tuple:
    """Leave cancelled / rejected / draft documents out of an amount.

    Only when the query asks for an amount (a metric with a currency) and does
    not itself mention the status field — "how much did we spend with X" is
    not a question about cancelled orders; "how much was cancelled" is, and is
    answered as asked. The answer says it was applied (`assumption`).
    """
    ax = entity.amount_excludes
    metrics = request.get("metrics") or []
    if not ax or not any(entity.metrics[k].currency for k in metrics
                         if k in entity.metrics):
        return stmt, False
    field, values, _ = ax
    referenced = {c.get("field") for c in clauses}
    referenced |= {g.partition(":")[0] for g in request.get("group_by") or []}
    referenced |= set(request.get("select") or [])
    referenced.add((request.get("order_by") or {}).get("field"))
    if field in referenced:
        return stmt, False
    col, path = _resolve(entity, field)
    hops.extend(path)
    return stmt.where(sa.or_(col.is_(None), col.notin_(values))), True


def _refuse_column_as_value(entity: Entity, name: str, kind: str, value: Any) -> None:
    """Reject `received_qty lt "qty"` with a reason the planner can act on.

    A value is always a literal. When it is instead the name of another field,
    the planner is trying to compare two columns — "not fully received" is
    received_qty < qty — and the generic "'qty' is not a valid money" sent it
    round the same loop twice before the person was told nothing could be built.
    """
    if kind not in (MONEY, INT, DATE, DATETIME) or not isinstance(value, str):
        return
    owner = entity
    for step in name.split(".")[:-1]:
        owner = REGISTRY[owner.links[step].target]
    if value.strip() not in owner.fields:
        return
    _reject(
        f"'{value}' is a field, not a value: comparing one field to another is "
        f"not supported, every value must be a literal. Look in {owner.name}'s "
        f"fields for one that already expresses the comparison (a difference or "
        f"a share) and filter that against a number; if none does, answer "
        f"cannot_answer and name the condition that cannot be expressed."
    )


def _apply_where(stmt, entity: Entity, clauses: list[dict], hops: list):
    for clause in clauses:
        name = clause.get("field")
        op = (clause.get("op") or "eq").lower()
        value = clause.get("value")

        col, path = _resolve(entity, name)
        hops.extend(path)
        kind = _kind_of(entity, name)
        allowed = _OPS_BY_KIND.get(kind, frozenset())
        if op not in allowed:
            _reject(
                f"Operator '{op}' is not allowed on {entity.name}.{name} "
                f"({kind}). Allowed: {', '.join(sorted(allowed))}"
            )
        # Only "is (not) empty" compares with nothing.
        if op not in ("eq", "ne") and (value is None or (
                op == "between" and isinstance(value, list) and None in value)):
            _reject(f"Operator '{op}' needs a value for '{name}'")

        if op in ("in", "not_in"):
            if not isinstance(value, list) or not value:
                _reject(f"Operator '{op}' needs a non-empty list for '{name}'")
            if len(value) > 100:
                _reject(f"Too many values for '{name}' (max 100)")
            items = [_coerce(kind, v) for v in value]
            stmt = stmt.where(col.in_(items) if op == "in" else col.notin_(items))
            continue

        if kind == DATETIME and op in ("eq", "ne", "gt", "gte", "lt", "lte", "between"):
            if op == "between" and (not isinstance(value, list) or len(value) != 2):
                _reject(f"Operator 'between' needs exactly two values for '{name}'")
            day_clause = _datetime_day_clause(col, op, value)
            if day_clause is not None:
                stmt = stmt.where(day_clause)
                continue

        if op == "between":
            if not isinstance(value, list) or len(value) != 2:
                _reject(f"Operator 'between' needs exactly two values for '{name}'")
            lo, hi = (_coerce(kind, value[0]), _coerce(kind, value[1]))
            stmt = stmt.where(col.between(lo, hi))
            continue

        if op in ("like", "not_like"):
            text = _coerce(TEXT, value)
            # The planner supplies a bare term; the wildcards are ours so it
            # cannot inject a leading % that forces a full scan on every column.
            safe = re.sub(r"[%_\\]", lambda m: "\\" + m.group(0), text)
            if op == "like":
                stmt = stmt.where(col.ilike(f"%{safe}%"))
            else:
                # NULL is "does not contain it" too. A plain NOT ILIKE drops NULL
                # rows, so "lines whose notes don't mention X" would silently
                # lose every line with no notes at all.
                stmt = stmt.where(sa.or_(col.is_(None), col.notilike(f"%{safe}%")))
            continue

        _refuse_column_as_value(entity, name, kind, value)

        operand = _coerce(kind, value)
        ops = {"eq": col.__eq__, "ne": col.__ne__, "gt": col.__gt__,
               "gte": col.__ge__, "lt": col.__lt__, "lte": col.__le__}
        stmt = stmt.where(ops[op](operand))
    return stmt


# Calendar periods the planner may name (ISS-0020). "This month" was read as
# the calendar month one time and as the last 31 days the next, so the same
# question gave 125 and 201; "this year" became the last 12 months. The
# planner now names the period and the server works out its dates.
CALENDAR_PERIODS = ("today", "yesterday", "this_week", "last_week", "this_month",
                    "last_month", "this_quarter", "last_quarter", "this_year",
                    "last_year")


def _shift_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February into a year without one
        return day.replace(year=day.year + years, day=28)


def calendar_range(name: str, shift_years: int = 0,
                   today: date | None = None, whole: bool = False) -> tuple[date, date]:
    """(first day, last day) of a named calendar period, in plant-local dates.

    Weeks start on Monday. A current period ("this_month") runs to today, as
    the dashboard's "this month" does. shift_years moves the whole range, so
    this_quarter with -1 is the same quarter-to-date a year earlier.

    `whole` runs a current period to its last day instead: for a date that can
    lie ahead (a due date), "due this month" is the whole month. Cut at today,
    "本月到期待付款的发票" left out INV-2026-0617, due 30/10, on 22/10 — and the
    planner, left to it, wrote "due_date ≤ today" with no start at all and
    counted every earlier month too (ISS-0035).
    """
    today = today or plant_today()
    frm, to = _calendar_range(name, today)
    if whole and name.startswith("this_"):
        to = _period_end(name, frm)
    if shift_years:
        frm, to = _shift_years(frm, shift_years), _shift_years(to, shift_years)
    return frm, to


def _period_end(name: str, first: date) -> date:
    """The last day of the current period that starts on `first`."""
    if name == "this_week":
        return first + timedelta(days=6)
    if name == "this_month":
        months = 1
    elif name == "this_quarter":
        months = 3
    else:  # this_year
        return date(first.year, 12, 31)
    month = first.month - 1 + months
    return date(first.year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def _calendar_range(name: str, today: date) -> tuple[date, date]:
    if name == "today":
        frm = to = today
    elif name == "yesterday":
        frm = to = today - timedelta(days=1)
    elif name in ("this_week", "last_week"):
        monday = today - timedelta(days=today.weekday())
        if name == "this_week":
            frm, to = monday, today
        else:
            frm, to = monday - timedelta(days=7), monday - timedelta(days=1)
    elif name in ("this_month", "last_month"):
        first = today.replace(day=1)
        if name == "this_month":
            frm, to = first, today
        else:
            to = first - timedelta(days=1)
            frm = to.replace(day=1)
    elif name in ("this_quarter", "last_quarter"):
        first = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
        if name == "this_quarter":
            frm, to = first, today
        else:
            to = first - timedelta(days=1)
            frm = date(to.year, 3 * ((to.month - 1) // 3) + 1, 1)
    elif name in ("this_year", "last_year"):
        if name == "this_year":
            frm, to = date(today.year, 1, 1), today
        else:
            frm, to = date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    else:
        _reject(f"Unknown calendar period '{name}'. Use one of: "
                f"{', '.join(CALENDAR_PERIODS)}")
    return frm, to


def _scheduled(entity: Entity | None, name: str | None) -> bool:
    """Whether a period field holds a date that can lie ahead (ontology
    `scheduled: true`): a due date, a needed-by date."""
    if entity is None:
        return False
    f = _field_of(entity, name or entity.date_field)
    return bool(f is not None and f.scheduled)


def period_dates(period: dict, entity: Entity | None = None) -> tuple[date, date]:
    """The dates a calendar period stands for on this entity's period field."""
    return calendar_range(period["calendar"], int(period.get("shift_years") or 0),
                          whole=_scheduled(entity, period.get("field")))


def resolved_period(period: dict | None, entity: Entity | None = None) -> dict | None:
    """The plant-local dates a period covered, for the answer to state."""
    if not period:
        return None
    if period.get("calendar"):
        frm, to = period_dates(period, entity)
        return {"from": frm.isoformat(), "to": to.isoformat(),
                "calendar": period["calendar"],
                **({"field": period["field"]} if period.get("field") else {}),
                **({"shift_years": int(period["shift_years"])}
                   if period.get("shift_years") else {})}
    if period.get("from") or period.get("to"):
        return {"from": period.get("from"), "to": period.get("to"),
                **({"field": period["field"]} if period.get("field") else {})}
    return None


def _apply_period(stmt, entity: Entity, period: dict | None, hops: list):
    """Relative time windows, resolved server-side.

    The planner says "the last three months"; it does not get to say what today
    is. Anchoring here keeps the answer stable regardless of what the model
    believes the date to be.
    """
    if not period:
        return stmt
    name = period.get("field") or entity.date_field
    col, path = _resolve(entity, name)
    _refuse_many(entity, name, path, "period")
    hops.extend(path)

    if period.get("calendar"):
        frm, to = period_dates(period, entity)
        period = {**period, "from": frm.isoformat(), "to": to.isoformat()}
    elif period.get("shift_years"):
        _reject("shift_years goes with calendar, e.g. {calendar: this_quarter, "
                "shift_years: -1} for the same quarter last year")

    months = period.get("last_n_months")
    days = period.get("last_n_days")
    if period.get("calendar"):
        months = days = None
    if months is not None:
        months = int(months)
        if not 1 <= months <= 60:
            _reject("last_n_months must be between 1 and 60")
        start = datetime.now(timezone.utc) - timedelta(days=31 * months)
    elif days is not None:
        days = int(days)
        if not 1 <= days <= 1830:
            _reject("last_n_days must be between 1 and 1830")
        start = datetime.now(timezone.utc) - timedelta(days=days)
    else:
        frm, to = period.get("from"), period.get("to")
        kind = _kind_of(entity, name)
        if frm:
            day = _day_bounds(frm) if kind == DATETIME else None
            stmt = stmt.where(col >= (day[0] if day else _coerce(kind, frm)))
        if to:
            day = _day_bounds(to) if kind == DATETIME else None
            # The whole of the last day is in the range: up to, not including,
            # the next local midnight.
            stmt = stmt.where(col < day[1] if day else col <= _coerce(kind, to))
        return stmt

    if _kind_of(entity, name) == DATE:
        return stmt.where(col >= start.date())
    return stmt.where(col >= start)


def _serialise(value: Any) -> Any:
    """Shape a cell for JSON.

    Decimals go out as strings, matching what every other UniOps endpoint does —
    the consumer already knows to widen them, and a float here would introduce a
    second convention for money in the same system.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        # In the plant's time, offset included. Sent as UTC, an invoice
        # uploaded at 17:39 was reported as uploaded at 21:39 (ISS-0053).
        return value.astimezone(plant_tz()).isoformat()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _refuse_unseen(hops: list, scope: dict) -> None:
    """A link leads only to what the caller may see (PRD AST-002) — the rule the schema
    offers links by, checked where the query runs.

    The row scope is not enough: an entity gated by its permission alone has none, and
    through a link its rows came back whole. Someone without View Finance could not ask
    for payments, but could count the payment applications with a payment of at least a
    given amount, and so read the amounts (ISS-0288).
    """
    perms = scope.get("perms") or {}
    for source, link, target in hops:
        if not link.open and not may_view(target, perms):
            _reject(f"'{link.name}' on {source.name} leads to {target.name}, which this "
                    f"user has no permission to view. Leave it out.")


async def _apply_hops(db: AsyncSession, stmt, hops: list, scope: dict):
    """LEFT JOIN each relationship, and scope the far side as its own entity.

    The scope matters more than it looks. A purchase order can be visible for
    reasons that have nothing to do with its requisition — you created it, or a
    task was assigned to you — so "can see the PO" does not imply "can see the
    PR". Joining without the target's own filter would hand over fields from a
    requisition this person cannot open.

    LEFT rather than INNER so a row whose far side is out of scope still counts:
    dropping it would quietly change every total, which is the failure this
    layer exists to avoid. Such a row reports the linked field as null — unknown,
    not absent.
    """
    seen: set[tuple[str, str]] = set()
    for source, link, target in hops:
        key = (source.name, link.name)
        if key in seen:
            continue
        seen.add(key)

        visible = await target.apply_scope(select(target.model.id), scope, db)
        onclause = sa.and_(
            getattr(source.model, link.local) == getattr(target.model, link.remote),
            target.model.id.in_(visible),
        )
        stmt = stmt.join(target.model, onclause, isouter=True)
    return stmt


async def execute(db: AsyncSession, request: dict, scope: dict,
                  for_export: bool = False) -> dict:
    """Run one controlled query. Raises QueryRejected on anything unrecognised,
    and QueryTimedOut when Postgres cancels it for running too long.

    `scope` is build_scope()'s output; both gates are read from it and neither is
    optional.
    """
    try:
        return await _execute(db, request, scope, for_export)
    except sa.exc.DBAPIError as exc:
        if _is_statement_timeout(exc):
            raise QueryTimedOut(str(exc.orig)) from exc
        raise


async def _execute(db: AsyncSession, request: dict, scope: dict,
                   for_export: bool) -> dict:
    request = tidy(request)
    entity = get_entity(request.get("entity") or "")
    if entity is None:
        _reject(f"Unknown entity. Available: {', '.join(sorted(REGISTRY))}")

    # Gate 1 — may this user see this kind of document at all.
    if not may_view(entity, scope.get("perms") or {}):
        return {"entity": entity.name, "rows": [], "row_count": 0,
                "truncated": False, "denied": True}

    if entity.apply_scope is None:  # pragma: no cover — registry invariant
        raise RuntimeError(f"Entity {entity.name} has no scope function")

    # Read-only and time-limited from the first statement on: the totals of a
    # grouped query and the scope lookups ran before these were set and so had
    # neither (ISS-0319). Each statement is still limited on its own.
    await db.execute(sa.text("SET LOCAL TRANSACTION READ ONLY"))
    await db.execute(sa.text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}"))

    group_by = list(request.get("group_by") or [])
    metrics = request.get("metrics") or []
    grouped = bool(group_by or metrics)

    # Money is split by currency, always. A sum of CAD, USD, EUR and CNY amounts
    # is not an amount of anything (ISS-0035), and saying "include the currency"
    # in the prompt did nothing: a grouped row had no currency column to show.
    asked_group_by = list(group_by)
    currency_split = next(
        (entity.metrics[k].currency for k in metrics
         if k in entity.metrics and entity.metrics[k].currency
         and entity.metrics[k].fn in ("sum", "avg", "median", "min", "max")), None)
    if currency_split and currency_split not in group_by:
        group_by.append(currency_split)

    # Hops needed by any part of the request, collected before the statement is
    # built so each relationship is joined exactly once.
    hops: list = []

    if grouped:
        selected, labels = [], []
        for name in group_by:
            col, path = _group_expr(entity, name)
            _refuse_many(entity, name, path, "group_by")
            hops.extend(path)
            selected.append(col)
            labels.append(name)
        for key in metrics:
            metric = entity.metrics.get(key)
            if metric is None:
                _reject(
                    f"Unknown metric '{key}' on {entity.name}. "
                    f"Available: {', '.join(sorted(entity.metrics))}"
                )
            agg = _AGG_FN[metric.fn]
            if metric.field == "*":
                target = sa.literal_column("*")
            else:
                target, path = _resolve(entity, metric.field)
                _refuse_many(entity, metric.field, path, f"metric '{key}'")
                hops.extend(path)
            selected.append(agg(target).label(key))
            labels.append(key)
        # select_from is not optional here. count(*) uses a literal_column, which
        # is bound to no table, so a request for count ALONE leaves SQLAlchemy
        # with nothing to infer a FROM from — it emits a table-less SELECT
        # count(*), which returns 1 no matter how many rows exist. Asking for
        # count alongside any real column hid this; asking for it by itself did
        # not.
        stmt = select(*selected).select_from(entity.model)
        if not asked_group_by:
            # A bare aggregate over zero rows returns NULL, which reads exactly
            # like "there were rows but the value was empty" — the caller cannot
            # tell "no draft PAs exist" from "drafts exist with no amount", and a
            # model asked to narrate that will hedge across both. Count the rows
            # alongside so the difference is a fact rather than a guess. Stripped
            # out of the row before it is returned; surfaced as matched_rows.
            stmt = stmt.add_columns(func.count().label(_MATCHED))
            labels.append(_MATCHED)
    else:
        fields = request.get("select") or list(entity.fields)
        labels = list(fields)
        cols = []
        for f in fields:
            col, path = _resolve(entity, f)
            _refuse_many(entity, f, path, "select")
            hops.extend(path)
            cols.append(col)
        stmt = select(*cols).select_from(entity.model)

    # Gate 2 — the row filter. Unconditional, and applied before any caller
    # supplied predicate so nothing can be OR-ed around it.
    stmt = await entity.apply_scope(stmt, scope, db)
    clauses, numbers_read_as = _normalize_numbers(entity, list(request.get("where") or []))
    stmt, applied_default = _apply_default_filter(
        stmt, entity, clauses, hops, request)
    stmt, applied_excludes = _apply_amount_excludes(stmt, entity, clauses, hops, request)
    local_clauses, many_groups = _split_many(entity, clauses)
    stmt = _apply_where(stmt, entity, local_clauses, hops)
    _refuse_unseen([hop for path, _ in many_groups for hop in path], scope)
    stmt = await _apply_many(db, stmt, entity, many_groups, scope)
    stmt = _apply_period(stmt, entity, request.get("period"), hops)

    # Resolve grouping and ordering BEFORE the joins are built, because
    # resolving is what discovers which joins are needed. Ordering used to go
    # through _column, which cannot cross a link at all — "compare versions 1.5
    # and 1.6, ordered by version" was rejected with "Unknown field
    # 'bom.version'" while the identical name worked in select and where, and
    # the planner was told its query was invalid when it was not. Grouping did
    # use _resolve but dropped the path it returned, so a group_by across a link
    # only worked when select happened to mention the same side.
    # By its place in the SELECT, not the expression again: a computed field
    # (a PA's payment date) holds bound values, the second copy binds its own,
    # and Postgres took the two for different columns and refused the query.
    group_cols = []
    if grouped and group_by:
        for n in group_by:
            _, path = _group_expr(entity, n)
            hops.extend(path)
            group_cols.append(sa.literal_column(str(len(group_cols) + 1)))

    order = request.get("order_by")
    order_col = None
    if order:
        name = order.get("field")
        if name in entity.metrics and grouped:
            order_col = sa.literal_column(f'"{name}"')
        elif grouped and name in group_by:
            order_col = group_cols[group_by.index(name)]
        else:
            order_col, path = _resolve(entity, name)
            _refuse_many(entity, name, path, "order_by")
            hops.extend(path)

    _refuse_unseen(hops, scope)
    stmt = await _apply_hops(db, stmt, hops, scope)

    if group_cols:
        stmt = stmt.group_by(*group_cols)
    if order_col is not None:
        stmt = stmt.order_by(
            order_col.desc() if order.get("desc") else order_col.asc())

    # Totals for a grouped query, computed in SQL.
    #
    # Not a nicety. Given nine department subtotals and asked for the total, the
    # model added them itself and came out 2,000 over — every subtotal correct,
    # the sum wrong, and nothing in the reply to show it. Telling it not to do
    # arithmetic does not stop it; having the answer already there does. Run over
    # the whole result, not the returned page, or a capped list would total only
    # what happened to fit.
    totals: dict | list | None = None
    if grouped and asked_group_by:
        total_cols = []
        total_labels = []
        for key in metrics:
            metric = entity.metrics[key]
            agg = _AGG_FN[metric.fn]
            if metric.field == "*":
                target = sa.literal_column("*")
            else:
                target = _resolve(entity, metric.field)[0]
            total_cols.append(agg(target).label(key))
            total_labels.append(key)
        if total_cols:
            cur_col = _resolve(entity, currency_split)[0] if currency_split else None
            t_stmt = select(*([cur_col] if cur_col is not None else []),
                            *total_cols).select_from(entity.model)
            t_stmt = await entity.apply_scope(t_stmt, scope, db)
            # The same default as the grouped rows, or the total covers rows
            # the groups do not (every BOM version, every budget plan version).
            t_stmt, _ = _apply_default_filter(t_stmt, entity, clauses, [], request)
            t_stmt, _ = _apply_amount_excludes(t_stmt, entity, clauses, [], request)
            t_stmt = _apply_where(t_stmt, entity, local_clauses, [])
            t_stmt = await _apply_many(db, t_stmt, entity, many_groups, scope)
            t_stmt = _apply_period(t_stmt, entity, request.get("period"), [])
            t_stmt = await _apply_hops(db, t_stmt, hops, scope)
            if cur_col is not None:
                t_rows = (await db.execute(t_stmt.group_by(cur_col))).all()
                totals = [{currency_split: _serialise(r[0]),
                           **{k: _serialise(v) for k, v in zip(total_labels, r[1:])}}
                          for r in t_rows]
            else:
                t_row = (await db.execute(t_stmt)).first()
                if t_row is not None:
                    totals = {k: _serialise(v) for k, v in zip(total_labels, t_row)}

    if for_export:
        # The planner's own limit is ignored here: it was chosen for a chat
        # reply ("top 5 vendors"), and exporting the top 5 of a report someone
        # asked to have in full is the wrong file.
        cap = limit = MAX_ROWS_EXPORT
    else:
        cap = MAX_ROWS_GROUPED if grouped else MAX_ROWS_DETAIL
        limit = int(request.get("limit") or cap)
        limit = max(1, min(limit, cap))
    # One extra row tells us whether the cap actually bit, so the caller can say
    # "showing the first N" instead of implying it saw everything.
    stmt = stmt.limit(limit + 1)

    result = await db.execute(stmt)
    raw = result.all()

    truncated = len(raw) > limit
    rows = [dict(zip(labels, (_serialise(v) for v in row))) for row in raw[:limit]]

    # When the cap bit, how many there really are — counted over the same
    # statement (filters, joins, scope, grouping) without order or limit.
    # Without it a list cut at 100 was reported as "100 records match"
    # while the PO list showed 486 (ISS-0013).
    total_rows = None
    if truncated and not for_export:
        total_rows = (await db.execute(
            sa.select(sa.func.count()).select_from(
                stmt.order_by(None).limit(None).subquery()))).scalar_one()

    matched = None
    if grouped and not asked_group_by:
        # One row per currency when the aggregate was split; the match count is
        # theirs added up.
        matched = sum(int(r.pop(_MATCHED, None) or 0) for r in rows)

    # The total of the groups actually listed, when they are not all of them.
    # `totals` is every group the query matched; asked for "the top 10 and
    # their total", the model gave that figure as the top-10 total — 15.8M
    # against 8.8M for the ten it listed (ISS-0032). Added up here from the
    # unrounded values, per currency, for additive metrics only.
    totals_shown = None
    if truncated and asked_group_by and totals is not None:
        additive = [k for k in metrics if entity.metrics[k].fn in ("sum", "count")]
        if additive:
            by_cur: dict = {}
            for row in raw[:limit]:
                values = dict(zip(labels, row))
                key = values.get(currency_split) if currency_split else None
                acc = by_cur.setdefault(key, {k: 0 for k in additive})
                for k in additive:
                    acc[k] += values.get(k) or 0
            if currency_split:
                totals_shown = [{currency_split: _serialise(c),
                                 **{k: _serialise(v) for k, v in acc.items()}}
                                for c, acc in by_cur.items()]
            else:
                totals_shown = {k: _serialise(v) for k, v in by_cur.get(None, {}).items()}

    out = {"entity": entity.name, "rows": rows, "row_count": len(rows),
           "truncated": truncated, "denied": False,
           # What the columns are called and what they mean, so an export can
           # head them with something a person recognises.
           "labels": labels, "row_cap": limit}

    # Say so when a default narrowed the question. A result that quietly shows
    # one version of six is not wrong, but a reply that does not mention it is.
    notes = []
    if applied_default and entity.default_filter_note:
        notes.append(entity.default_filter_note)
    if applied_excludes:
        notes.append(entity.amount_excludes[2])
    if notes:
        out["assumption"] = " ".join(notes)

    # Codes that stand for something, for the columns actually returned. The
    # schema block carries these too, but only the planner sees that; whatever
    # writes the reply sees this result and nothing else, and without the
    # mapping it reports "type 2" — a number the reader cannot act on.
    coded, notes = {}, {}
    for label in labels:
        f = _field_of(entity, label)
        if f is not None and f.value_labels:
            coded[label] = {k: v for k, v in f.value_labels}
        if f is not None and f.value_notes:
            # For the narrator's understanding only, never to be shown
            # (ISS-0013); value_labels is the name the page shows.
            notes[label] = {k: v for k, v in f.value_notes}
    if coded:
        out["value_labels"] = coded
    if notes:
        out["value_notes"] = notes
    # A sentence the reply must carry whenever these values are listed — added
    # under the reply by the chat layer, not left to the narrator (ISS-0008).
    listed = []
    for name in asked_group_by:
        f = _field_of(entity, name.partition(":")[0])
        if f is not None and f.when_listed and f.when_listed not in listed:
            listed.append(f.when_listed)
    if listed:
        out["said_with_this_list"] = listed
    if matched is not None:
        out["matched_rows"] = matched
    if total_rows is not None:
        out["total_rows"] = total_rows
    if numbers_read_as:
        out["numbers_read_as"] = numbers_read_as
    covered = resolved_period(request.get("period"), entity)
    if covered:
        out["resolved_period"] = covered
    if totals is not None:
        out["totals"] = totals
    if totals_shown is not None:
        out["totals_shown"] = totals_shown
    if currency_split:
        out["currency_split"] = currency_split

    if not rows and not grouped:
        near = await _near_misses(db, entity, scope, clauses, hops)
        if near:
            out["near_misses"] = near
    return out


async def near_document_numbers(db: AsyncSession, entity, scope: dict, field: str,
                                typed: str) -> list[str]:
    """Real numbers close to a typed one that matched nothing, visible to this
    caller: those sharing all its digits in order, else those one typing slip
    away (ISS-0024: "PR-20260928-0091" for PR-20260928-0001). Best effort."""
    groups = doc_numbers.digit_groups(typed)
    if not groups:
        return []
    try:
        col, path = _resolve(entity, field)
        base = select(col).select_from(entity.model).distinct()
        base = await entity.apply_scope(base, scope, db)
        base = await _apply_hops(db, base, list(path), scope)
        async with db.begin_nested():
            found = [r[0] for r in (await db.execute(base.where(
                col.ilike("%" + "%".join(groups) + "%")).limit(_MAX_SUGGESTIONS))).all() if r[0]]
            if not found:
                # Every number sharing one digit group, then only those within
                # one slip of what was typed.
                pool = [r[0] for r in (await db.execute(base.where(sa.or_(*[
                    col.ilike(f"%{g}%") for g in groups if len(g) >= 4])).limit(500))).all()
                        if r[0]] if any(len(g) >= 4 for g in groups) else []
                found = doc_numbers.closest(str(typed), pool)[:_MAX_SUGGESTIONS]
    except Exception:  # noqa: BLE001 — a suggestion must never cost the answer
        return []
    return found


# Long enough that a fragment is worth searching on. Two-letter words ("of",
# "co") match most of the table and suggest nothing.
_MIN_FRAGMENT = 4
_MAX_SUGGESTIONS = 6

# Words that identify a company as a company rather than as itself. Searching on
# one finds every other firm carrying the same suffix: "Zzzyx Holdings" matched
# "Belzona Great Lakes Holdings Ltd." and offered it as a suggestion, which is
# worse than offering nothing — a confident pointer at an unrelated vendor.
# Only consulted when choosing which fragment to search ON; nothing is ever
# stripped from what the caller actually asked for.
_GENERIC_NAME_WORDS = frozenset({
    "holdings", "limited", "ltd", "inc", "incorporated", "corp", "corporation",
    "company", "compagnie", "group", "groupe", "services", "service",
    "solutions", "systems", "industries", "international", "enterprises",
    "canada", "canadian", "north", "america", "american", "national",
    "supply", "supplies", "products", "technologies", "technology",
})


async def _near_misses(db: AsyncSession, entity, scope: dict,
                       clauses: list, hops: list) -> dict[str, list[str]]:
    """What values DO exist, when a name search found nothing.

    A name filter that matches nothing is indistinguishable from "we never dealt
    with them" — and the second reading is the one people take. Someone asking
    for "Canadian Bearing" when the record says "Canadian Bearing Ltd" gets told
    there are no orders, which is false and gives them nothing to correct.

    So an empty result over a `like` filter goes looking for what is close, on
    the longest word of what they typed. Nothing here widens what the caller may
    see: the suggestion query is built from the same scoped statement, through
    the same apply_scope gate, so the names offered are only ever names on rows
    this person could already have listed.

    Best effort throughout — a failure here must not turn an honest empty
    result into an error.
    """
    suggestions: dict[str, list[str]] = {}
    for clause in clauses:
        numbered = _field_of(entity, clause.get("field") or "")
        if (clause.get("op") or "eq") == "eq" and numbered is not None and numbered.doc_number:
            # An exact document number that matched nothing: offer the numbers
            # that share its digits, in order, so "did you mean …" can be asked
            # instead of "not found" (ISS-0024).
            found = await near_document_numbers(db, entity, scope, clause["field"],
                                                clause.get("value") or "")
            if found:
                suggestions[clause["field"]] = found
            continue
        if clause.get("op") != "like":
            continue
        name = clause.get("field")
        term = str(clause.get("value") or "").strip()
        if not name or not term:
            continue
        words = [w for w in re.split(r"[\s,./()-]+", term) if len(w) >= _MIN_FRAGMENT]
        # Distinctive words first, generic ones last: "Canadian Bearing" has to
        # be searched on "Bearing". Searching on "Canadian" returns six
        # unrelated firms and none of them is the one they meant.
        words.sort(key=lambda w: (w.lower() in _GENERIC_NAME_WORDS, -len(w)))
        if not words or words[0].lower() in _GENERIC_NAME_WORDS:
            # Nothing distinctive to go on. Offering every company whose name
            # ends in "Ltd" is noise dressed as help.
            continue
        try:
            col, path = _resolve(entity, name)
        except QueryRejected:
            continue

        # The same scope gate, on a fresh statement. Never the caller's `where`:
        # those are what matched nothing, and re-applying them would find
        # nothing again.
        stmt = select(col).select_from(entity.model).distinct()
        stmt = await entity.apply_scope(stmt, scope, db)
        # _apply_hops scopes the far side of every join as its own entity, so a
        # name that lives on a linked row is only suggested when that row is
        # visible too.
        stmt = await _apply_hops(db, stmt, list(path), scope)
        # Try each distinctive word until one finds something. Stopping at the
        # longest missed "Canadan Bearing" entirely — the typo IS the longest
        # word, so the one fragment that would have worked was never tried.
        # Two passes, and the order between them is the whole point.
        #
        # Pass 1 tries every distinctive word whole. Pass 2 shortens each from
        # the end, which is what catches a plural or a last-letter slip —
        # "Canadian Bearings Inc" against a vendor recorded as "Canadian
        # Bearing Ltd".
        #
        # Truncation must not run before the other words have had their turn.
        # Interleaving them made "Canadan Bearing" suggest six unrelated firms:
        # the typo shortens to "Canada", which matches half the vendor list, and
        # it won before "Bearing" was ever tried. A shortened fragment is also
        # re-checked against the generic list for the same reason — "Canada" is
        # no more useful for having arrived by truncation.
        async def hits(fragment: str) -> list[str]:
            if fragment.lower() in _GENERIC_NAME_WORDS:
                return []
            safe = re.sub(r"[%_\\]", lambda m: "\\" + m.group(0), fragment)
            try:
                return [r[0] for r in (await db.execute(
                    stmt.where(col.ilike(f"%{safe}%")).limit(_MAX_SUGGESTIONS)
                )).all() if r[0]]
            except Exception:  # noqa: BLE001
                return []

        distinctive = [w for w in words if w.lower() not in _GENERIC_NAME_WORDS]
        found: list[str] = []
        for word in distinctive:
            found = await hits(word)
            if found:
                break
        if not found:
            for word in distinctive:
                for end_at in range(len(word) - 1, _MIN_FRAGMENT - 1, -1):
                    found = await hits(word[:end_at])
                    if found:
                        break
                if found:
                    break
        if found:
            suggestions[name] = found
    return suggestions
