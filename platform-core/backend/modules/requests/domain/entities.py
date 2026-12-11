"""Request: draft → submitted → approved or rejected, or returned to the writer as a draft to correct. Every rule of the document is here, in one place:
``refusal`` answers both the enforcement below and what the client is told it may do, so the two cannot differ.

1. Only the person who created a request changes and submits it, lines included, and only while it is a draft.
2. Only a submitted request is decided, and never by the person who created it. Rule 1 makes that enough: nobody
   else can have written any part of it. A CHECK in the table holds the same line.
3. A request without lines is not submitted.
4. Returning for edit is a decision like the others: only a submitted request, never by its writer, and with a
   reason the writer reads. The request is a draft again; the last return stays on it until history exists.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from modules.catalog.contracts import CATEGORY
from platform_core.data import (AuditedAggregateRoot, AuditedEntity, HasLineNo, PartOf, UnitOfWork, actor_id_column,
                                actor_kind_column, decimal_column, enum_column, external_ref_column, lines_of,
                                make_base, root_column, stamp_actor, text_column)
from platform_core.kernel import Actor, BusinessError, Conflict, PermissionDenied, PlatformError
from platform_core.records import RecordKind

from .. import SCHEMA
from ..contracts import READ, WRITE, RequestStatus

Base = make_base(SCHEMA)

NOT_REQUESTER = "requests.request.not_requester"
NO_LINES = "requests.request.no_lines"
RETURN = "return_for_edit"
REFUSALS: dict[str, type[PlatformError]] = {
    "record.locked": Conflict, "workflow.edge_not_allowed": Conflict, "sod.same_actor": BusinessError,
    NOT_REQUESTER: PermissionDenied}


class Request(AuditedAggregateRoot[UUID], Base, record_type="requests.request", kind=RecordKind.DOCUMENT,
              title_field="title", read=READ, write=WRITE):
    __tablename__ = "requests_request"
    __table_args__ = (
        CheckConstraint("status = 'draft' OR submitted_at IS NOT NULL", name="submitted"),
        CheckConstraint("(status IN ('approved', 'rejected')) = (decided_at IS NOT NULL)", name="decided"),
        CheckConstraint("decided_by IS NULL OR created_by IS NULL OR decided_by <> created_by", name="decided_by_other"),
        CheckConstraint("returned_by IS NULL OR created_by IS NULL OR returned_by <> created_by", name="returned_by_other"),
        CheckConstraint("(returned_at IS NULL) = (return_note IS NULL)", name="returned"),
    )
    title: Mapped[str] = text_column(200, nullable=False)
    category_id: Mapped[UUID] = external_ref_column(CATEGORY, UUID)
    details: Mapped[str | None] = text_column(1000)
    status: Mapped[str] = enum_column(RequestStatus, default=RequestStatus.DRAFT)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = actor_id_column()
    decided_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="decided_by_kind")
    decision_note: Mapped[str | None] = text_column(2000)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    returned_by: Mapped[str | None] = actor_id_column()
    returned_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="returned_by_kind")
    return_note: Mapped[str | None] = text_column(2000)
    lines: Mapped[list["RequestLine"]] = lines_of("RequestLine")

    # ── rules ─────────────────────────────────────────────────────────────────────────────────────
    def refusal(self, op: str, actor: Actor) -> str | None:
        """Why ``actor`` may not do ``op`` now, or None."""
        mine = self.created_by is not None and (self.created_by, self.created_by_kind) == stamp_actor(actor)
        if op in ("update", "submit"):
            if not mine:
                return NOT_REQUESTER
            if self.status != RequestStatus.DRAFT:
                return "record.locked" if op == "update" else "workflow.edge_not_allowed"
            return None
        if op in ("approve", "reject", RETURN):
            if self.status != RequestStatus.SUBMITTED:
                return "workflow.edge_not_allowed"
            return "sod.same_actor" if mine else None
        raise ValueError(op)

    def require(self, op: str, actor: Actor) -> None:
        code = self.refusal(op, actor)
        if code is not None:
            raise REFUSALS[code](code)

    # ── transitions ───────────────────────────────────────────────────────────────────────────────
    def submit(self, uow: UnitOfWork) -> None:
        self.require("submit", uow.ctx.actor)
        if not self.lines:
            raise BusinessError(NO_LINES, field="lines")
        self.status, self.submitted_at = RequestStatus.SUBMITTED, uow.now

    def approve(self, uow: UnitOfWork, note: str | None) -> None:
        self._decide("approve", RequestStatus.APPROVED, uow, note)

    def reject(self, uow: UnitOfWork, note: str) -> None:
        self._decide("reject", RequestStatus.REJECTED, uow, note)

    def return_for_edit(self, uow: UnitOfWork, note: str) -> None:
        self.require(RETURN, uow.ctx.actor)
        self.status, self.submitted_at = RequestStatus.DRAFT, None
        self.returned_at, self.return_note = uow.now, note
        self.returned_by, self.returned_by_kind = stamp_actor(uow.ctx.actor)

    def _decide(self, op: str, status: RequestStatus, uow: UnitOfWork, note: str | None) -> None:
        self.require(op, uow.ctx.actor)
        self.status, self.decided_at, self.decision_note = status, uow.now, note
        self.decided_by, self.decided_by_kind = stamp_actor(uow.ctx.actor)


class RequestLine(AuditedEntity[UUID], HasLineNo, Base, record_type="requests.request_line", kind=RecordKind.PART,
                  parent="requests.request", parent_key="request_id", title_field="description", read=READ, write=WRITE):
    __tablename__ = "requests_request_line"
    __part_of__ = PartOf(Request, "request_id")
    __table_args__ = (UniqueConstraint("request_id", "line_no", name="uq_requests_request_line_no"),)
    request_id: Mapped[UUID] = root_column("requests.request")
    description: Mapped[str] = text_column(200, nullable=False)
    quantity: Mapped[Decimal] = decimal_column(13, 3, positive=True)
    unit: Mapped[str] = text_column(20, nullable=False)
