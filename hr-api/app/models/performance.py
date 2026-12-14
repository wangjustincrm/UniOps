"""Performance Review tables (PERFORMANCE-REVIEW.md; design HR-MODULE-DESIGN.md §4)."""
import uuid
from datetime import date, datetime

from sqlalchemy import (Boolean, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKey


class HrForm(UUIDPrimaryKey, Base):
    """One version of a review form. A review pins the version it started with."""
    __tablename__ = "hr_forms"
    __table_args__ = (
        UniqueConstraint("code", "version"),
        Index("uq_hr_forms_one_current", "code", unique=True, postgresql_where=text("is_current")),
    )

    code: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class HrSetting(Base):
    __tablename__ = "hr_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict | list | str | int | None] = mapped_column(JSONB, nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class HrCycle(UUIDPrimaryKey, TimestampMixin, Base):
    """A semi-annual / annual / ad hoc review cycle (PRD §4)."""
    __tablename__ = "hr_cycles"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(15), nullable=False)          # semi_annual | annual | ad_hoc
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    # Phase due dates (PR-CYC-04). KPI confirmation and calibration come with P2.
    assessment_due: Mapped[date] = mapped_column(Date, nullable=False)
    share_due: Mapped[date] = mapped_column(Date, nullable=False)
    ack_due: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(15), nullable=False, default="draft", index=True)  # draft | launched | closed | cancelled
    # PR-CYC-02: {department_ids, pay_types, sources, job_titles, include_ids, exclude_ids}
    population: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # PR-CFG-06: one employee's form chosen by hand {employee_id: form_code}
    form_overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    copied_from: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)   # cancel / force-close reason


class HrReview(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "hr_reviews"

    number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(15), nullable=False, index=True)     # probation | semi_annual | annual | ad_hoc
    reason: Mapped[str | None] = mapped_column(String(15), nullable=True)         # probation: new_hire | transfer | promotion
    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hr_forms.id"), nullable=False)
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hr_cycles.id"), nullable=True, index=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)

    employee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    # As at the start of the review, for the record and the print (PR-ORG-01).
    employee_number: Mapped[str] = mapped_column(String(6), nullable=False)
    employee_name: Mapped[str] = mapped_column(String(255), nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    department_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    reviewer_employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewer_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dept_manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    dept_manager_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # The reviewer has no sign-in: HR enters it from paper (PR-PAP-08).
    entered_by_hr: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open", index=True)  # open | closed | withdrawn
    outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)   # confirm | extend | not_confirmed
    outcome_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    extended_to: Mapped[date | None] = mapped_column(Date, nullable=True)   # PR-PRB-06 Extend
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class HrReviewRound(UUIDPrimaryKey, TimestampMixin, Base):
    """One assessment of a review: probation has three (4 / 10 / 16 weeks)."""
    __tablename__ = "hr_review_rounds"
    __table_args__ = (UniqueConstraint("review_id", "seq"),)

    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hr_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    key: Mapped[str | None] = mapped_column(String(10), nullable=True)       # the form's round key (w4 …)
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    # waiting | assessment | ready_to_share | acknowledgement | closed | withdrawn
    stage: Mapped[str] = mapped_column(String(20), nullable=False, default="waiting", index=True)
    answers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_mode: Mapped[str | None] = mapped_column(String(10), nullable=True)   # system | paper
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    employee_comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    disagree: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    refused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    witness: Mapped[str | None] = mapped_column(String(255), nullable=True)
    closed_how: Mapped[str | None] = mapped_column(String(20), nullable=True)  # acknowledged | paper | refused | withdrawn


class HrReviewNote(UUIDPrimaryKey, Base):
    """A progress note (PR-EXE-04): shared (employee sees) or private."""
    __tablename__ = "hr_review_notes"

    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hr_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    author_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    author_name: Mapped[str] = mapped_column(String(255), nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class HrReviewEvent(UUIDPrimaryKey, Base):
    """Activity and audit log (PR-TRK-10, PR-PRV-03). Never edited or deleted."""
    __tablename__ = "hr_review_events"

    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hr_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    round_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class HrReviewFile(UUIDPrimaryKey, Base):
    """A signed paper scan (PR-PAP-03). Stored here so its download has the
    review's own access rules (PR-PRV-09)."""
    __tablename__ = "hr_review_files"

    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hr_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    round_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class HrViewerGrant(UUIDPrimaryKey, Base):
    """PR-ROL-03 / PR-CFG-09: read access to closed results, granted by HR."""
    __tablename__ = "hr_viewer_grants"

    grantee_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    grantee_name: Mapped[str] = mapped_column(String(255), nullable=False)
    department_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    employee_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    include_pips: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)   # for P3 (PIPs)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    granted_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    granted_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)


class HrReminder(Base):
    """Which reminder a task has had, so each is sent once (PRD §12)."""
    __tablename__ = "hr_reminders"

    task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)   # monday:2027-01-18 | manual:<ts> (before/overdue/week: old schedule)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
