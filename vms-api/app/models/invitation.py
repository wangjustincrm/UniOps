"""Invitations — the Host invites a company or event; its contact enters the visitors.

VMS phase 1 (review board "Final version 1.0", Dec 30). The Host enters only
the visit details; a registration link (and the same link as a QR code) goes
to the contact, who enters one row per visitor on a public form with no login.
When the Host confirms a row it becomes a NEW `vms_visitors` record and one
Visit (app.api.v1.invitations). A row is never matched to an existing visitor
record (an earlier prototype matched by email and gave one person's training
to another).

The link's `token` is stored so the Host can always show the link and its QR
code (see app.services.invitations for why that is acceptable). It stops
working at `token_expires_at` (the end of the invitation's last day, plant
time), when the invitation is cancelled, or when the Host asks for a new link.

Each row has its own edit key; only its sha256 (`edit_key_hash`) is stored.
The browser that added the row keeps the key, and the public form shows and
changes a row only for whoever sends its key.
"""
import enum
import uuid
from datetime import date, datetime, time

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKey
from app.models.visit import VisitPurpose
from app.models.visitor import VisitorType


class InvitationStatus(str, enum.Enum):
    open = "open"
    closed = "closed"
    cancelled = "cancelled"


class EntryStatus(str, enum.Enum):
    submitted = "submitted"   # entered on the form, waiting for the Host
    confirmed = "confirmed"   # the Host confirmed it: it has its own Visit
    removed = "removed"       # removed by the contact or the Host


# Rows that count: on the list and towards the row limit.
LIVE_ENTRY_STATUSES = (EntryStatus.submitted.value, EntryStatus.confirmed.value)


class Invitation(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "vms_invitations"

    host_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False,
    )

    # ── Visit details (the Host's part) ─────────────────────────────────────
    company_or_event: Mapped[str] = mapped_column(String(200), nullable=False)
    visit_purpose: Mapped[VisitPurpose] = mapped_column(
        SAEnum(VisitPurpose, name="vms_visit_purpose"), nullable=False,
    )
    # The zone's code (vms_zones.code), as on vms_visits.
    access_area: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("vms_zones.code", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Plant wall-clock times, the same on every day of the range.
    arrival_time: Mapped[time] = mapped_column(Time, nullable=False)
    departure_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    contact_name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_visitors: Mapped[int] = mapped_column(Integer, nullable=False)
    ppe_needed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    ppe_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # ── State ───────────────────────────────────────────────────────────────
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=InvitationStatus.open.value,
        server_default=InvitationStatus.open.value, index=True,
    )
    # When the Host first confirmed the list. Rows added after it are marked late.
    list_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    # When the Host was last emailed that rows were added (throttled).
    rows_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    # ── Registration link ───────────────────────────────────────────────────
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    link_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InvitationEntry(UUIDPrimaryKey, TimestampMixin, Base):
    """One visitor, as the contact (or someone scanning the QR code) typed it."""
    __tablename__ = "vms_invitation_entries"

    invitation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vms_invitations.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    job_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    visitor_type: Mapped[VisitorType] = mapped_column(
        SAEnum(VisitorType, name="vms_visitor_type"), nullable=False,
    )
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    # GMP-grade zones only: {"version": n, "answers": {question_id: "yes" | "no"}}.
    health_answers: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # sha256 of the row's edit key (the key itself is given to the browser once).
    edit_key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    is_late: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=EntryStatus.submitted.value,
        server_default=EntryStatus.submitted.value,
    )
    # The visit this row became when the Host confirmed it (one per row).
    visit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vms_visits.id", ondelete="SET NULL"),
        nullable=True, unique=True,
    )
    # The Host's optional reason when they removed the row.
    removed_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # The privacy notice version shown when the row was last submitted (added
    # or changed) on the form; 0 = the default notice (none saved yet).
    privacy_notice_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
