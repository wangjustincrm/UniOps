"""Wire DTOs of `requests.request`."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from platform_core.records import Instant, WireIn
from platform_core.services import AuditedEntityDto, HasVersionDto


class RequestStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    REJECTED = "rejected"


class RequestDto(AuditedEntityDto[UUID], HasVersionDto):
    title: str
    category_id: UUID
    details: str | None = None
    status: RequestStatus
    submitted_at: Instant | None = None
    decided_at: Instant | None = None
    decided_by: str | None = None
    decided_by_name: str | None = None
    decision_note: str | None = None


class CreateRequestIn(WireIn):
    title: str
    category_id: UUID
    details: str | None = None


class UpdateRequestIn(WireIn):
    """The status is not a member: it changes through submit, approve and reject only."""

    title: str | None = None
    category_id: UUID | None = None
    details: str | None = None
