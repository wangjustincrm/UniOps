"""Wire models (contract §1): camelCase members from snake_case attributes, wire values per §3.2.

``WireModel`` is the base of every response schema; ``WireIn`` of every request body: aliases only (a snake_case
spelling is an unknown member), unknown members refused. ``Instant`` serialises as RFC 3339 UTC with ``Z``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel

from .formats import format_instant

Instant = Annotated[datetime, PlainSerializer(format_instant, return_type=str, when_used="json")]


def wire_name(attribute: str) -> str:
    """The wire name of a Python attribute (contract §1.1); never re-cases a value."""
    return to_camel(attribute)


class WireModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, serialize_by_alias=True,
                              from_attributes=True)


class WireIn(BaseModel):
    """A request body: wire names only, unknown members refused (422 ``field.unknown``, contract §1.1)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=False, extra="forbid",
                              str_strip_whitespace=False)
