"""The identity provider's tables (docs/design/identity-provider.md §5, §6), on the identity tables' metadata. They are
registered only when the provider is imported: an application that does not host it never creates or reads them.

Every secret is kept as its SHA-256 only (a code, a session cookie, an access token); a password as its bcrypt hash.
`identity_users` itself does not change: a person's password lives in `identity_credentials`. The lockout (§5.3) keeps
its own rows (failures and locks, by key), not columns on `identity_credentials`: a name nobody has and an address
lock too, and they have no credentials row."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.entities import Audited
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
    # a second redemption: the tokens of the first are revoked, and ones not stored yet never are (checked under
    # this row's lock when they are)
    reused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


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


class ProviderFailure(IdentityBase):
    """A failed sign-in, counted for the lockout (§5.3): under the account's key (`user:<id>`, or `name:<SHA-256>` for
    a name nobody has: an unknown name locks the same way, so the lock tells nothing about who exists) and under the
    address's (`ip:<address>`). Removed when a lock is set on that key, when it is unlocked, and (the account's) at a
    sign-in that works."""
    __tablename__ = "identity_provider_failures"
    __table_args__ = (Index("ix_identity_provider_failures_key_at", "key", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProviderLock(IdentityBase):
    """A lock (§5.3), set by the limit for `lock_for`, then over by itself; or ended early (`unlocked_at`) by an
    administrator's Unlock, whose audited row is `ProviderUnlock`. `user_id` when the key is a person's."""
    __tablename__ = "identity_provider_locks"
    __table_args__ = (Index("ix_identity_provider_locks_key", "key", "until"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"),
                                                      nullable=True, index=True)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderUnlock(Audited, IdentityBase):
    """Unlock (R13) on a person: who did it (the audit columns), when, why. The audited fact, as a sign-out
    everywhere's `SessionRevocation` is."""
    __tablename__ = "identity_provider_unlocks"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"),
                                               nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)


class ProviderPasswordLink(Audited, IdentityBase):
    """A one-time "set your password" link (§5.4): sent by an administrator (`kind` admin, with a reason; the audit
    columns say who) or asked for on the sign-in page (`kind` forgot). Only the SHA-256 of its secret is kept. Live
    while `ended_at` is empty and `expires_at` is ahead; it ends `used`, or `replaced` by a newer one, or by the
    person's password being set another way."""
    __tablename__ = "identity_provider_password_links"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"),
                                               nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # admin | forgot
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_cause: Mapped[str | None] = mapped_column(String(16), nullable=True)  # used | replaced


class ProviderKey(Audited, IdentityBase):
    """A signing key (§8, keys.py). The private part is kept only encrypted (AES-256-GCM, the key-encryption key from
    the environment, the kid as associated data) and is emptied when the key is dropped; the public JWK stays, as the
    record. Published from `created_at`; signs from `signs_from` until the next key's; published until `keep` after
    that, then dropped. `kind`: first | schedule | administrator (with a reason)."""
    __tablename__ = "identity_provider_keys"
    kid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    public_jwk: Mapped[dict] = mapped_column(JSONB, nullable=False)
    private_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    signs_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    dropped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderChallenge(IdentityBase):
    """The second step (§5.2): after the right password, before the session. Named by the `__Host-idp-step` cookie
    (its SHA-256 only); the code is kept as SHA-256(the cookie's secret, the code), so the table alone cannot be
    tried against the million codes. `tries` wrong codes of the current one; `used_at` once it signed in (or ended).
    `authorize`: the client's request, to finish it after the code."""
    __tablename__ = "identity_provider_challenges"
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"),
                                               nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    authorize: Mapped[str] = mapped_column(String(4000), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderPasswordStep(IdentityBase):
    """After the password (and the code), when the password must be changed (§5.1): the sign-in waits here, behind
    the browser's `__Host-idp-pw` cookie (its SHA-256 is the key), until a new password is chosen."""
    __tablename__ = "identity_provider_password_steps"
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    authorize: Mapped[str] = mapped_column(String(4000), nullable=False)  # the client's request, as kept at the sign-in
    amr: Mapped[list[str]] = mapped_column(ARRAY(String(20)), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderSessionClient(IdentityBase):
    """Which modules got a sign-in from a provider session (written at /token): the ones its end tells (§7)."""
    __tablename__ = "identity_provider_session_clients"
    sid: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"), nullable=False)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProviderLogout(IdentityBase):
    """One back-channel logout to send (§7): tried at once, then every LOGOUT_RETRY_SECONDS up to LOGOUT_TRIES."""
    __tablename__ = "identity_provider_logouts"
    __table_args__ = (Index("ix_identity_provider_logouts_due", "next_at",
                            postgresql_where=text("delivered_at IS NULL AND gave_up_at IS NULL")),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sid: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cause: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    gave_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)


class ProviderCodeSend(IdentityBase):
    """One e-mailed code sent to a person: at most `code_resends_per_hour` an hour."""
    __tablename__ = "identity_provider_code_sends"
    __table_args__ = (Index("ix_identity_provider_code_sends_user_at", "user_id", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("identity_users.user_id"),
                                               nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
