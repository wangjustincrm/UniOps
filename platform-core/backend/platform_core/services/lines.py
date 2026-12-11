"""Lines of a document (contract §7.5, §7.6; CORE §4.8 *Lines*): written inside the root's create and PATCH, never by a
route of their own, under the root's version and permission.

A module declares three things and writes no line code: the PART entity (``HasLineNo``, ``__part_of__``) with the root's
relationship ``lines``; the line DTOs; and ``lines`` in the root's create, update and output DTOs. ``CrudAppService``
does the rest. Errors name a line by its id, or by the client's ``_key`` while it has none, never by its position.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, get_args
from uuid import UUID

from pydantic import Field
from sqlalchemy import inspect

from platform_core.data import HasLineNo, PartOf
from platform_core.kernel import InvalidInput
from platform_core.records import WireIn

LINES = "lines"
MAX_LINE_OPS = 500
LINE_KEY = r"^[A-Za-z0-9_-]{1,32}$"
_ECHO = re.compile(r"[A-Za-z0-9_-]{1,36}")

TLineCreate = TypeVar("TLineCreate")
TLineUpdate = TypeVar("TLineUpdate")


class LineCreateIn(WireIn):
    """Base of a new line: ``_key`` is the client's name for it until it has an id."""

    key: str = Field(alias="_key", pattern=LINE_KEY)


class LineUpdateIn(WireIn):
    """Base of a changed line: its id and only the members that change."""

    id: UUID


class LinesCreate(WireIn, Generic[TLineCreate]):
    add: list[TLineCreate] = Field(default_factory=list)


class LinesPatch(WireIn, Generic[TLineCreate, TLineUpdate]):
    add: list[TLineCreate] = Field(default_factory=list)
    update: list[TLineUpdate] = Field(default_factory=list)
    remove: list[UUID] = Field(default_factory=list)


@dataclass(frozen=True)
class LineModel:
    """What a root's lines are: found from the root's DTOs and its ``lines`` relationship."""

    entity: type
    root_key: str  # the line's attribute that holds the root's id
    create_input: type
    update_input: type
    output_dto: type
    resource: str


def _member(model: type, name: str) -> Any:
    """The class inside ``X | None`` or ``list[X] | None`` of a DTO member."""
    annotation = model.model_fields[name].annotation  # type: ignore[attr-defined]
    while not isinstance(annotation, type) or get_args(annotation):
        annotation = next(a for a in get_args(annotation) if a is not type(None))
    return annotation


def line_model(service: str, entity: type, create: type, update: type, output: type) -> LineModel | None:
    declared = [LINES in dto.model_fields for dto in (create, update, output)]  # type: ignore[attr-defined]
    if not any(declared):
        return None
    if not all(declared):
        raise TypeError(f"{service}: lines.dto_incomplete (create, update and output all declare `lines`)")
    relation = inspect(entity).relationships.get(LINES)
    part = relation.mapper.class_ if relation is not None else None
    owner = getattr(part, "__part_of__", None)
    if part is None or not issubclass(part, HasLineNo) or not isinstance(owner, PartOf) or owner.root is not entity:
        raise TypeError(f"{service}: lines.part_missing ({entity.__name__}.lines must hold a HasLineNo PART of it)")
    inputs = _member(create, LINES), _member(update, LINES)
    if not issubclass(inputs[0], LinesCreate) or not issubclass(inputs[1], LinesPatch):
        raise TypeError(f"{service}: lines.dto_invalid (LinesCreate for create, LinesPatch for update)")
    line_create, line_update = _member(inputs[1], "add"), _member(inputs[1], "update")
    if _member(inputs[0], "add") is not line_create or not issubclass(line_create, LineCreateIn) \
            or not issubclass(line_update, LineUpdateIn):
        raise TypeError(f"{service}: lines.dto_invalid (LineCreateIn and LineUpdateIn)")
    return LineModel(part, owner.fk, line_create, line_update, _member(output, LINES), part.__record_spec__["key"])


def line_errors(exc: InvalidInput, body: Mapping[str, Any]) -> InvalidInput:
    """The parser's positions (``lines.add.0.qty``) as line keys (``lines.n1.qty``). A key the client sent is repeated
    only when it looks like one."""
    out = []
    for loc, code, params in exc.errors:
        if loc[:1] == (LINES,) and len(loc) == 2 and loc[1] in ("update", "remove") and code == "field.unknown":
            code = "lines.create_add_only"
        elif loc[:1] == (LINES,) and len(loc) >= 3 and isinstance(loc[2], int):
            item = body[LINES][loc[1]][loc[2]]
            key = item if loc[1] == "remove" else \
                item.get("_key" if loc[1] == "add" else "id") if isinstance(item, Mapping) else None
            if isinstance(key, str) and _ECHO.fullmatch(key):
                loc = (LINES, key, *loc[3:])
            if loc[1:] in ((key,), (key, "id")) and code == "field.invalid":
                loc, code = (LINES, key), "field.ref_invalid"  # not the id of any line
        out.append((loc, code, params))
    return InvalidInput(out)


def check_operations(lines: Any) -> None:
    """Limits of one request's line operations, and every line named once."""
    added = [line.key for line in lines.add]
    known = [line.id for line in getattr(lines, "update", ())] + list(getattr(lines, "remove", ()))
    if len(added) + len(known) > MAX_LINE_OPS:
        raise InvalidInput([((LINES,), "lines.too_many", {"max": MAX_LINE_OPS})])
    twice = {str(k) for names in (added, known) for k in names if names.count(k) > 1}
    if twice:
        raise InvalidInput([((LINES, key), "field.invalid", {}) for key in sorted(twice)])
