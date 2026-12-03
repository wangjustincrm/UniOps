"""Toolbox talks: monthly topic, per-supervisor delivery, many signatures."""
import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKey


class ToolboxTalk(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "ehs_toolbox_talks"

    talk_no: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    topic: Mapped[str | None] = mapped_column(Text, nullable=True)
    topic_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # First day of the month it belongs to, so a month is a value.
    period_month: Mapped[date] = mapped_column(Date, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False,
                                                default=False, server_default="false")

    # The month's sheet. The topic is a one-page PDF; without somewhere to put
    # it the crew signs for a talk nobody can produce afterwards.
    material_file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    material_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class TbtDelivery(UUIDPrimaryKey, TimestampMixin, Base):
    """One supervisor delivering the talk to their team."""

    __tablename__ = "ehs_tbt_deliveries"
    # One first delivery per person per talk (publishing twice does not double
    # it); a talk held again is a delivery of its own (UAT 13, rerun_of).
    __table_args__ = (Index("uq_ehs_tbt_delivery_first", "talk_id", "supervisor_id", unique=True,
                            postgresql_where=text("rerun_of IS NULL")),)

    talk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ehs_toolbox_talks.id", ondelete="CASCADE"), nullable=False)
    supervisor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False,
                                         default="pending", server_default="pending", index=True)
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_attendees: Mapped[int] = mapped_column(Integer, nullable=False,
                                                     default=0, server_default="0")
    signed_count: Mapped[int] = mapped_column(Integer, nullable=False,
                                               default=0, server_default="0")
    last_reminded_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # ★ UAT 13: "allow a supervisor the ability to pick a previous toolbox talk
    # and redo the training session with staff … Ensure the data is recorded for
    # tracking purposes." Set on a talk held again: the first delivery it repeats.
    rerun_of: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ehs_tbt_deliveries.id", ondelete="SET NULL"), nullable=True)


class TbtSignature(UUIDPrimaryKey, Base):
    """One person confirming they were at the meeting.

    Many of these per delivery — the model that is new here. Taken on one device
    passed round after the talk, which is why they arrive within a minute of
    each other and why there is no per-person login.
    """

    __tablename__ = "ehs_tbt_signatures"

    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ehs_tbt_deliveries.id", ondelete="CASCADE"),
        nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    person_name: Mapped[str] = mapped_column(String(255), nullable=False)
    person_role: Mapped[str | None] = mapped_column(String(150), nullable=True)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    signed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()"))
