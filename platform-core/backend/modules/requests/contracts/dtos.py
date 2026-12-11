"""Wire DTOs of `requests.request`."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from platform_core.records import DecimalText, Instant, WireIn
from platform_core.services import (AuditedEntityDto, EntityDto, HasVersionDto, LineCreateIn, LinesCreate, LinesPatch,
                                    LineUpdateIn)


class RequestStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    REJECTED = "rejected"


class RequestLineDto(EntityDto[UUID]):
    request_id: UUID
    line_no: int
    description: str
    quantity: DecimalText
    unit: str


class CreateRequestLineIn(LineCreateIn):
    description: str
    quantity: DecimalText
    unit: str


class UpdateRequestLineIn(LineUpdateIn):
    description: str | None = None
    quantity: DecimalText | None = None
    unit: str | None = None


class RequestLinesCreate(LinesCreate[CreateRequestLineIn]):
    pass


class RequestLinesPatch(LinesPatch[CreateRequestLineIn, UpdateRequestLineIn]):
    pass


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
    returned_at: Instant | None = None
    returned_by: str | None = None
    returned_by_name: str | None = None
    return_note: str | None = None
    lines: list[RequestLineDto] | None = None  # null in a list answer: not read there


class CreateRequestIn(WireIn):
    title: str
    category_id: UUID
    details: str | None = None
    lines: RequestLinesCreate | None = None


class UpdateRequestIn(WireIn):
    """The status is not a member: it changes through submit, approve, reject and return_for_edit only."""

    title: str | None = None
    category_id: UUID | None = None
    details: str | None = None
    lines: RequestLinesPatch | None = None
