"""Pydantic schemas for invitations (Host side) and the public registration form."""
import uuid
from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.models.visit import VisitPurpose
from app.models.visitor import VisitorType

# The most days one invitation may cover, and the most rows it may hold.
MAX_DAYS = 31
MAX_ENTRIES = 200


def _max_200(value: str) -> str:
    if len(value) > 200:
        raise ValueError("Email address is too long (200 characters at most)")
    return value


# A valid email address that fits the 200-character columns.
Email200 = Annotated[EmailStr, AfterValidator(_max_200)]


def _check_range(start: date | None, end: date | None) -> None:
    if start is None or end is None:
        return
    if end < start:
        raise ValueError("The last day cannot be before the first day")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"An invitation can cover at most {MAX_DAYS} days")


# ── Host side ───────────────────────────────────────────────────────────────-

class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Defaults to the caller.
    host_id: uuid.UUID | None = None
    company_or_event: str = Field(min_length=1, max_length=200)
    visit_purpose: VisitPurpose
    access_area: str = Field(min_length=1, max_length=40)
    start_date: date
    end_date: date
    arrival_time: time
    departure_time: time | None = None
    contact_name: str = Field(min_length=1, max_length=200)
    contact_email: Email200
    message: str | None = Field(default=None, max_length=2000)
    expected_visitors: int = Field(ge=1, le=MAX_ENTRIES)
    ppe_needed: bool = False
    ppe_notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _dates(self):
        _check_range(self.start_date, self.end_date)
        if self.departure_time is not None and self.departure_time <= self.arrival_time:
            raise ValueError("Departure must be after arrival")
        return self


class InvitationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_or_event: str | None = Field(default=None, min_length=1, max_length=200)
    visit_purpose: VisitPurpose | None = None
    access_area: str | None = Field(default=None, min_length=1, max_length=40)
    start_date: date | None = None
    end_date: date | None = None
    arrival_time: time | None = None
    departure_time: time | None = None
    contact_name: str | None = Field(default=None, min_length=1, max_length=200)
    contact_email: Email200 | None = None
    message: str | None = Field(default=None, max_length=2000)
    expected_visitors: int | None = Field(default=None, ge=1, le=MAX_ENTRIES)
    ppe_needed: bool | None = None
    ppe_notes: str | None = Field(default=None, max_length=500)


class EntryResponse(BaseModel):
    """A row as the Host sees it."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    company_name: str
    job_title: str | None
    phone: str | None
    email: str | None
    visitor_type: VisitorType
    visit_date: date
    health_answers: dict | None
    is_late: bool
    status: str
    # Confirmed rows: the visit the row became.
    visit_id: uuid.UUID | None = None
    removed_reason: str | None = None
    # Confirmed rows: the visit's status, and the visitor's personal QR code
    # page (/my-visit/<token>, no login), so the Host can show or resend it.
    visit_status: str | None = None
    my_visit_url: str | None = None
    created_at: datetime
    updated_at: datetime


class InvitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    host_id: uuid.UUID
    created_by: uuid.UUID
    company_or_event: str
    visit_purpose: VisitPurpose
    access_area: str
    start_date: date
    end_date: date
    arrival_time: time
    departure_time: time | None
    contact_name: str
    contact_email: str
    message: str | None
    expected_visitors: int
    ppe_needed: bool
    ppe_notes: str | None
    status: str
    list_confirmed_at: datetime | None
    token_expires_at: datetime
    link_sent_at: datetime | None
    created_at: datetime
    updated_at: datetime

    host_name: str | None = None
    # Rows on the list (waiting or confirmed; removed rows do not count).
    entry_count: int = 0
    # Detail only: every row, removed ones included (with their status).
    entries: list[EntryResponse] | None = None
    can_manage: bool | None = None
    # While open: the registration link (the QR code encodes the same).
    registration_url: str | None = None
    # Whether the contact (and the Host's copy) email was handed to SMTP.
    email_sent: bool | None = None
    # Cancel only: visits cancelled with the invitation, and visits left as
    # they are because the visitor already arrived (or was marked no-show).
    visits_cancelled: int | None = None
    visits_left: int | None = None
    # Group check-out only: visits of that day checked out now, and visits of
    # that day whose visitor was not on site (not arrived, already left, or
    # marked no-show; cancelled visits are not counted).
    checked_out: int | None = None
    not_on_site: int | None = None


class InvitationListResponse(BaseModel):
    items: list[InvitationResponse]
    total: int


class EntryRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class SendBack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def _not_blank(self):
        if not self.note.strip():
            raise ValueError("Please write what the contact should fix")
        return self


# ── Public form ─────────────────────────────────────────────────────────────-

YesNo = Literal["yes", "no"]


class PublicEntryIn(BaseModel):
    """One visitor row, as typed on the public form."""
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    company_name: str = Field(default="", max_length=200)
    job_title: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    email: Email200 | None = None
    visitor_type: VisitorType = VisitorType.other
    visit_date: date
    # GMP-grade zones: an answer to every question, keyed by question id.
    health_answers: dict[str, YesNo] | None = Field(default=None, max_length=50)
    # The privacy notice version the form showed (PublicForm.privacy_notice_version).
    privacy_notice_version: int | None = Field(default=None, ge=0)


class PublicQuestion(BaseModel):
    id: str
    text: str


class PublicEntry(BaseModel):
    """One of the caller's OWN rows, as the public form shows it back. Health
    answers are never sent back: they are medical, and the form asks again
    when a row is changed."""
    id: uuid.UUID
    first_name: str
    last_name: str
    company_name: str
    job_title: str | None
    phone: str | None
    email: str | None
    visitor_type: VisitorType
    visit_date: date
    is_late: bool
    # "submitted" (can still be changed) or "confirmed" (the Host confirmed
    # it: read-only on the form).
    status: str


class PublicForm(BaseModel):
    """Everything the public form may see. Nothing else leaves the server:
    `entries` holds only the rows whose edit keys the caller sent, and nothing
    tells how many rows other people have added (only whether it is full)."""
    company_or_event: str
    start_date: date
    end_date: date
    host_name: str
    zone_label: str
    is_open: bool
    is_full: bool
    health_questions_required: bool
    health_questions: list[PublicQuestion]
    entries: list[PublicEntry]
    # POST only: the new row's edit key. Shown once; the browser keeps it.
    edit_key: str | None = None
    # The privacy notice shown under the form (plain text) and its version.
    privacy_notice: str = ""
    privacy_notice_version: int = 0


class GroupCheckOut(BaseModel):
    """Check out every visitor of the invitation on site on one day."""
    model_config = ConfigDict(extra="forbid")

    visit_date: date
    badge_returned: bool = True
    ppe_returned: bool = True
    notes: str | None = Field(default=None, max_length=2000)
