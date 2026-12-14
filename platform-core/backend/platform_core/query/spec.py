"""QuerySpecIn and its two forms (contract §6), stage-1 subset.

Members: ``q``, ``filters`` (ops ``=``, ``!=``, ``<``, ``<=``, ``>``, ``>=``, ``between``, ``in``, ``not_in``, ``empty``; values: ``filters.py``), ``sort``, ``page``, ``size``.
``preset``, ``groupBy``, ``totals`` and ``after`` are members of the wire spec, refused in stage 1 with
422 ``query.unsupported`` (their machinery arrives with M3). Field names are wire names; the service's
``ListFields`` allowlist decides which field may do what (422 ``query.field_not_queryable``,
``query.op_not_allowed``). Limits: contract §6.2 and §6.7.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import Field, ValidationError

from platform_core.kernel import InvalidInput
from platform_core.records import WireIn

FilterOp = Literal["=", "!=", "<", "<=", ">", ">=", "between", "in", "not_in", "empty"]
QUERY_PARAMS = ("q", "filter", "sort", "preset", "groupBy", "totals", "page", "size", "after")
MAX_Q, MAX_FILTERS, MAX_SORT, MAX_IN, MAX_OFFSET = 200, 20, 3, 500, 10_000
DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, COUNT_CAP = 50, 200, 10_000


class FilterRule(WireIn):
    field: str = Field(pattern=r"^[a-z][A-Za-z0-9]*$")
    op: FilterOp
    value: Any = None


class SortKey(WireIn):
    field: str = Field(pattern=r"^[a-z][A-Za-z0-9]*$")
    desc: bool = False


class QuerySpecIn(WireIn):
    q: str | None = Field(default=None, max_length=MAX_Q)
    filters: list[FilterRule] = Field(default_factory=list, max_length=MAX_FILTERS)
    sort: list[SortKey] = Field(default_factory=list, max_length=MAX_SORT)
    preset: str | None = None
    group_by: str | None = None
    totals: list[str] = Field(default_factory=list)
    page: int | None = Field(default=None, ge=1)
    size: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    after: str | None = None


@dataclass(frozen=True)
class ListFields:
    """Wire name → Python attribute, per use. ``filter`` maps a wire name to (attribute, accepted ops)."""

    sort: Mapping[str, str] = field(default_factory=dict)
    filter: Mapping[str, tuple[str, frozenset[str]]] = field(default_factory=dict)
    search: Sequence[str] = ()  # Python attributes matched by q


@dataclass(frozen=True)
class QuerySpec:
    """The validated spec: Python attribute names, offset paging."""

    q: str | None
    filters: tuple[tuple[str, str, Any], ...]
    sort: tuple[tuple[str, bool], ...]
    offset: int
    limit: int


def pydantic_errors(exc: ValidationError, prefix: tuple[str | int, ...] = ()) -> InvalidInput:
    """A pydantic failure as field errors in wire names (contract §5.2); input values are never echoed."""
    codes = {"missing": "field.required", "extra_forbidden": "field.unknown", "string_too_long": "field.too_long",
             "too_long": "field.too_long", "string_pattern_mismatch": "field.invalid",
             "greater_than_equal": "field.out_of_range", "less_than_equal": "field.out_of_range",
             "literal_error": "field.value_unknown"}
    return InvalidInput([((*prefix, *e["loc"]), codes.get(e["type"], "field.invalid"), {}) for e in exc.errors()])


def from_query_string(items: Sequence[tuple[str, str]]) -> QuerySpecIn:
    """The GET form (contract §6.2): ``filter=<field>:<op>:<JSON value>`` split at the first two ``:``;
    an unknown parameter → 422 ``request.invalid`` at ``["$query", name]``."""
    errors: list[Any] = []
    body: dict[str, Any] = {"filters": []}
    for name, value in items:
        if name not in QUERY_PARAMS:
            errors.append((("$query", name), "request.invalid", {}))
        elif name == "filter":
            index = len(body["filters"])
            parts = value.split(":", 2)
            if len(parts) != 3:
                errors.append((("$query", "filter", index), "request.invalid", {}))
                continue
            try:
                parsed = json.loads(parts[2])
            except ValueError:
                errors.append((("$query", "filter", index), "request.invalid", {}))
                continue
            body["filters"].append({"field": parts[0], "op": parts[1], "value": parsed})
        elif name == "sort":
            body["sort"] = [{"field": f[1:], "desc": True} if f.startswith("-") else {"field": f}
                            for f in value.split(",") if f]
        elif name == "totals":
            body["totals"] = [f for f in value.split(",") if f]
        elif name in body:
            errors.append((("$query", name), "request.invalid", {}))  # a single-valued parameter repeated
        else:
            body[name] = value
    if errors:
        raise InvalidInput(errors)
    try:
        return QuerySpecIn.model_validate(body)
    except ValidationError as exc:
        raise pydantic_errors(exc, ("$query",)) from None


def validate_spec(spec: QuerySpecIn, fields: ListFields, *, default_sort: Sequence[tuple[str, bool]],
                  loc: tuple[str, ...] = ("$query",)) -> QuerySpec:
    errors: list[Any] = []
    for member in ("preset", "group_by", "after"):
        if getattr(spec, member) is not None:
            errors.append(((*loc, member if member != "group_by" else "groupBy"), "query.unsupported", {}))
    if spec.totals:
        errors.append(((*loc, "totals"), "query.unsupported", {}))
    filters = []
    for i, rule in enumerate(spec.filters):
        allowed = fields.filter.get(rule.field)
        if allowed is None:
            errors.append(((*loc, "filter", i), "query.field_not_queryable", {}))
            continue
        attr, ops = allowed
        if rule.op not in ops:
            errors.append(((*loc, "filter", i), "query.op_not_allowed", {}))
            continue
        if rule.op in ("in", "not_in") and (not isinstance(rule.value, list) or len(rule.value) > MAX_IN):
            errors.append(((*loc, "filter", i), "query.value_invalid", {}))
            continue
        if rule.op == "empty" and not isinstance(rule.value, bool):
            errors.append(((*loc, "filter", i), "query.value_invalid", {}))
            continue
        filters.append((attr, rule.op, rule.value))
    sort = []
    for i, key in enumerate(spec.sort):
        attr = fields.sort.get(key.field)
        if attr is None:
            errors.append(((*loc, "sort", i), "query.field_not_queryable", {}))
        else:
            sort.append((attr, key.desc))
    page = spec.page or 1
    if page * spec.size > MAX_OFFSET:
        errors.append(((*loc, "page"), "query.limit", {}))
    if errors:
        raise InvalidInput(errors)
    return QuerySpec(q=spec.q or None, filters=tuple(filters), sort=tuple(sort or default_sort),
                     offset=(page - 1) * spec.size, limit=spec.size)
