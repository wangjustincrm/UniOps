"""Wire DTOs (contract §3, §4; CLASS_STRUCTURE §2.4): the record envelope and the paged result.

Envelope members are always present (``_allowed``, ``_refusals``, ``_masked``, ``_refs``, ``warnings``). Stage 1
fills ``_allowed``; masking, ``_refs`` labels and findings arrive with their stages and stay empty until then.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import Field

from platform_core.records import Instant, WireModel

TKey = TypeVar("TKey")
T = TypeVar("T")

ENVELOPE = frozenset({"id", "allowed", "refusals", "masked", "refs", "warnings"})


class EntityDto(WireModel, Generic[TKey]):
    id: TKey
    allowed: dict[str, bool] = Field(default_factory=dict, alias="_allowed")
    refusals: dict[str, str] = Field(default_factory=dict, alias="_refusals")
    masked: list[str] = Field(default_factory=list, alias="_masked")
    refs: dict[str, Any] = Field(default_factory=dict, alias="_refs")
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class HasVersionDto(WireModel):
    version: int


class CreationAuditedEntityDto(EntityDto[TKey], Generic[TKey]):
    created_at: Instant
    created_by: str | None = None
    created_by_name: str | None = None


class AuditedEntityDto(CreationAuditedEntityDto[TKey], Generic[TKey]):
    updated_at: Instant | None = None
    updated_by: str | None = None
    updated_by_name: str | None = None


class PagedResultDto(WireModel, Generic[T]):
    items: list[T]
    total_count: int | None
    total_capped: bool = False
    next_after: str | None = None
    groups: list[Any] | None = None
    totals: dict[str, Any] = Field(default_factory=dict)
