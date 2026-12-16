"""A validation error in people's words (UX round 4 H2): "Name is missing", "Email is not a valid address
(name@company.com)" — never pydantic's "Input should be a valid string" or a regex.

A field may say more through its pydantic Field: `examples=["name@company.com"]` (shown in brackets) and
`json_schema_extra={"what": "address"}` (what a value of it is: "is not a valid address").
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

_NUMBER = {"int_parsing", "int_type", "int_from_float", "float_parsing", "float_type", "decimal_parsing",
           "decimal_type"}
_DATE = {"date_parsing", "date_type", "date_from_datetime_parsing", "datetime_parsing", "datetime_type",
         "datetime_from_date_parsing", "time_parsing", "time_type"}
_BOOL = {"bool_parsing", "bool_type"}


def said(err: Mapping[str, Any], label: str, example: Any = None, what: str | None = None) -> str:
    """One pydantic error about one field, as a sentence naming the field by its label."""
    kind, ctx = err.get("type", ""), err.get("ctx") or {}
    given = err.get("input")
    if kind == "missing" or given is None or (isinstance(given, str) and not given.strip()):
        return f"{label} is missing"
    tail = f" ({example})" if example is not None else ""
    if kind == "string_pattern_mismatch":
        return f"{label} is not a valid {what}{tail}" if what else f"{label} is not valid{tail}"
    if kind == "string_too_long":
        return f"{label} is too long (at most {ctx.get('max_length')} characters)"
    if kind == "string_too_short":
        return f"{label} is too short (at least {ctx.get('min_length')} characters)"
    if kind in _NUMBER:
        return f"{label} is not a number{tail}"
    if kind in _DATE:
        return f"{label} is not a date{tail or ' (2026-12-31)'}"
    if kind in _BOOL:
        return f"{label} is not yes or no (true or false)"
    if kind in ("literal_error", "enum"):
        return f"{label} must be one of {ctx.get('expected')}"
    if kind == "extra_forbidden":
        return f"{label} is not a column that can be set"
    return f"{label} is not valid{tail}"


def human_errors(exc: ValidationError, schemas: Sequence[type[BaseModel]],
                 labels: Mapping[str, str]) -> list[tuple[str | None, str]]:
    """Each error of `exc` as (field, sentence): the field's label from `labels` (else its name in words), its
    example and what it is from the first of `schemas` that declares it."""
    from uniops_base.repository import _humanise
    out: list[tuple[str | None, str]] = []
    for err in exc.errors():
        name = str(err["loc"][0]) if err.get("loc") else None
        info = next((s.model_fields[name] for s in schemas if name in s.model_fields), None) if name else None
        extra = info.json_schema_extra if info is not None and isinstance(info.json_schema_extra, dict) else {}
        example = info.examples[0] if info is not None and info.examples else None
        label = (labels.get(name) or _humanise(name)) if name else "The row"
        what = extra.get("what")
        out.append((name, said(err, label, example, what if isinstance(what, str) else None)))
    return out


def said_of_body_field(err: Mapping[str, Any], schema: type[BaseModel] | None) -> str | None:
    """A request body's field error in people's words (a form's server-side 422; H2 for forms): "Price is not a
    number". None for anything else (a query or path parameter, the body as a whole): that keeps pydantic's text."""
    from uniops_base.repository import _humanise
    loc = [str(p) for p in err.get("loc") or ()]
    if len(loc) < 2 or loc[0] != "body":
        return None
    info = schema.model_fields.get(loc[1]) if schema is not None and len(loc) == 2 else None
    extra = info.json_schema_extra if info is not None and isinstance(info.json_schema_extra, dict) else {}
    example = info.examples[0] if info is not None and info.examples else None
    what = extra.get("what")
    return said(err, _humanise(loc[-1]), example, what if isinstance(what, str) else None)
