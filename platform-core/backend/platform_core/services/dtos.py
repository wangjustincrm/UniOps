"""Wire DTOs (contract §3, §4; CLASS_STRUCTURE §2.4): the record envelope and the paged result.

Envelope members are always present (``_allowed``, ``_refusals``, ``_masked``, ``_refs``, ``warnings``). Stage 1
fills ``_allowed``; since stage 3 also ``_refusals`` and the ``_refs`` labels a service provides. Masking and
findings arrive with their stages and stay empty until then.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import Field

from platform_core.records import Instant, WireIn, WireModel

TKey = TypeVar("TKey")
T = TypeVar("T")

ENVELOPE = frozenset({"id", "allowed", "refusals", "masked", "refs", "warnings"})


# Contract §13 RefusalCode: the only codes sent in ``_refusals``. A module's own refusal is just "not allowed".
REFUSAL_CODES = ("permission.denied", "record.not_active", "record.locked", "approval.pending",
                 "workflow.edge_not_allowed", "sod.same_actor", "action.not_applicable", "feature.disabled")


class RefOut(WireModel):
    """The label of a REF target (contract §3.3)."""

    id: str
    label: str | None
    masked: bool = False


class EntityDto(WireModel, Generic[TKey]):
    id: TKey
    allowed: dict[str, bool] = Field(default_factory=dict, alias="_allowed")
    refusals: dict[str, str] = Field(default_factory=dict, alias="_refusals")
    masked: list[str] = Field(default_factory=list, alias="_masked")
    refs: dict[str, RefOut | None] = Field(default_factory=dict, alias="_refs")
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class RevealIn(WireIn):
    """``POST {rt}/{id}/reveal`` (contract §7.8): the wire name of one masked field."""

    field: str = Field(pattern=r"^[a-z][A-Za-z0-9]*$")


class RevealOut(WireModel):
    field: str
    value: Any = None
    version: int | None = None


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


class OutcomeOut(WireModel):
    id: str
    ok: bool
    code: str | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)


class ActionResultDto(WireModel, Generic[T]):
    """The answer of an action (contract §7.4). ``job`` stays null until actions can run as jobs."""

    outcomes: list[OutcomeOut]
    record: T | None = None
    job: None = None
