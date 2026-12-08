"""Identity tables in schema `platform` (CORE §4.4; DSC §1.6 user lifecycle, §3 key table).

Stage-1 subset of the frozen shapes: ``platform.user`` is soft-deleted and anonymised, never hard-deleted, and
deactivated instead of suspended; the INVITED/SUSPENDED status machine is an additive change later.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.auditing import PlatformBase
from platform_core.data import (AuditedEntity, Deactivatable, Entity, FullAuditedEntity, HasCreationTime, ref_column,
                                text_column)
from platform_core.records import RecordKind

KINDS = "('user', 'service', 'system', 'anonymous')"


class User(FullAuditedEntity[UUID], Deactivatable, PlatformBase, record_type="platform.user", kind=RecordKind.MASTER,
           read="platform.user.read", write="platform.user.manage", title_field="display_name"):
    __tablename__ = "user"
    __table_args__ = (CheckConstraint("anonymised_at IS NULL OR deleted_at IS NOT NULL", name="anonymised"),
                      CheckConstraint(f"anonymised_by_kind IS NULL OR anonymised_by_kind IN {KINDS}",
                                      name="anonymised_by_kind"))
    display_name: Mapped[str] = text_column(200, nullable=False)        # PERSONAL
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)  # PERSONAL
    anonymised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    anonymised_by: Mapped[str | None] = mapped_column(String(64, collation="C"), nullable=True)
    anonymised_by_kind: Mapped[str | None] = mapped_column(String(16, collation="C"), nullable=True)


class ExternalIdentity(AuditedEntity[UUID], PlatformBase):
    """(issuer, subject) → user. Never matched by e-mail alone."""

    __tablename__ = "external_identity"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)
    user_id: Mapped[UUID] = ref_column("platform.user")
    issuer: Mapped[str] = mapped_column(String(500, collation="C"), nullable=False)
    subject: Mapped[str] = mapped_column(String(255, collation="C"), nullable=False)  # PERSONAL


class UserSession(HasCreationTime, Entity[str], PlatformBase):
    """Server-side session behind the ``__Host-session`` cookie; keyed by the SHA-256 of the cookie value."""

    __tablename__ = "user_session"
    id_hash: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    user_id: Mapped[UUID] = ref_column("platform.user")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip: Mapped[str | None] = mapped_column(INET, nullable=True)                       # PERSONAL
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)        # PERSONAL
    csrf_hash: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(32, collation="C"), nullable=True)


class LoginState(HasCreationTime, Entity[str], PlatformBase):
    """One sign-in attempt (CORE §4.8 *Sign-in routes*): named by the ``__Host-login`` cookie, 10 minutes, single
    use. ``return_to`` is kept here and never read from the callback's query string (no open redirect)."""

    __tablename__ = "login_state"
    id_hash: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    state: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    nonce: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128, collation="C"), nullable=False)
    return_to: Mapped[str] = mapped_column(String(2000), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
