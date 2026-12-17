"""The identity provider's tables (docs/design/identity-provider.md §5, §6), on the identity tables' metadata. They are
registered only when the provider is imported: an application that does not host it never creates or reads them.

Every secret is kept as its SHA-256 only (a code, a session cookie, an access token); a password as its bcrypt hash.
`identity_users` itself does not change: a person's password lives in `identity_credentials`."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.identity.models import IdentityBase


class Credential(IdentityBase):
    """A person's password (bcrypt), and whether they must choose a new one. One row per person; the lock columns come
    with slice 2 (§5.3)."""
    __tablename__ = "identity_credentials"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    must_change: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProviderSession(IdentityBase):
    """The provider's own session behind `__Host-idp` (§6), keyed by the cookie's SHA-256. `sid` is its public name
    (in every ID token it gives: the back-channel logout of slice 3 names it)."""
    __tablename__ = "identity_provider_sessions"
    __table_args__ = (Index("ix_identity_provider_sessions_live", "user_id", postgresql_where=text("ended_at IS NULL")),)
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    sid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    auth_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amr: Mapped[list[str]] = mapped_column(ARRAY(String(20)), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_cause: Mapped[str | None] = mapped_column(String(32), nullable=True)  # rotated | inactive (slice 3: more)


class ProviderCode(IdentityBase):
    """An authorization code (its SHA-256): 60 seconds, used once (`used_at`, set atomically before the token is made)."""
    __tablename__ = "identity_provider_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    sid: Mapped[str] = mapped_column(String(64), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(String(2000), nullable=False)
    scope: Mapped[str] = mapped_column(String(500), nullable=False)
    nonce: Mapped[str] = mapped_column(String(500), nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(10), nullable=False)
    auth_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amr: Mapped[list[str]] = mapped_column(ARRAY(String(20)), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderToken(IdentityBase):
    """An access token (its SHA-256), for /userinfo only; revoked when its code is presented a second time."""
    __tablename__ = "identity_provider_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    scope: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
