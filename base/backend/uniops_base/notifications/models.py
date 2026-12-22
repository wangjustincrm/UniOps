"""The notification tables' columns, for the application's own declarative base (as audit.py and table_settings.py):

    class NotificationRule(NotificationRuleMixin, Base): __tablename__ = "<prefix>_notification_rules"
    class Notification(NotificationMixin, Base):         __tablename__ = "<prefix>_notifications"
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, String, Text, and_, case, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, declared_attr, mapped_column

from uniops_base.entities import Audited, Deactivatable, Entity, Versioned

EMAIL, TASK = "EMAIL", "TASK"
CHANNELS = (EMAIL, TASK)  # TASK: a rule's "Open a task" (uniops_base/tasks)
QUEUED, SENT, FAILED, SUPPRESSED, NO_RECIPIENT = "QUEUED", "SENT", "FAILED", "SUPPRESSED", "NO_RECIPIENT"
UNCONFIRMED = "UNCONFIRMED"  # read, never stored: QUEUED for longer than any sending lasts (the server stopped)
STATUSES = (QUEUED, SENT, FAILED, SUPPRESSED, NO_RECIPIENT, UNCONFIRMED)
UNCONFIRMED_AFTER_MINUTES = 30


class NotificationRuleMixin(Audited, Versioned, Deactivatable):
    """One rule: when `event` happens, tell these people. Several rules may name the same event."""
    event: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # the tree of checks and actions (steps.py), without the external addresses
    steps: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # the actions' external addresses, a line each ("s2: a@x.ca, b@y.ca"): text of its own, so it is masked wherever
    # it is shown
    external: Mapped[str | None] = mapped_column(Text, nullable=True)


class NotificationMixin(Entity):
    """The history: one row per message a rule made, or why it made none. Never the body."""
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    event: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    rule_name: Mapped[str | None] = mapped_column(String(200), nullable=True)  # as it was called then
    step_id: Mapped[str | None] = mapped_column(String(40), nullable=True)  # which action of the rule made it…
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)  # …and its number then, in reading order
    channel: Mapped[str] = mapped_column(String(10), nullable=False, default=EMAIL)
    record_type: Mapped[str] = mapped_column(String(100), nullable=False)
    record_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    people: Mapped[str | None] = mapped_column(Text, nullable=True)  # the users' names, never their addresses
    external: Mapped[str | None] = mapped_column(Text, nullable=True)
    test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(300), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @declared_attr
    def outcome(cls) -> Mapped[str]:  # noqa: N805
        late = func.now() - text(f"interval '{UNCONFIRMED_AFTER_MINUTES} minutes'")
        return column_property(case((and_(cls.status == QUEUED, cls.at < late), UNCONFIRMED), else_=cls.status))


__all__ = ["CHANNELS", "EMAIL", "TASK", "FAILED", "NO_RECIPIENT", "QUEUED", "SENT", "STATUSES", "SUPPRESSED", "UNCONFIRMED",
           "UNCONFIRMED_AFTER_MINUTES", "NotificationMixin", "NotificationRuleMixin"]
