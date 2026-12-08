"""Sessions (CORE §4.4 ``Sessions``; §4.8 *Session and actor*): the server-side session behind ``__Host-session``.

Only the SHA-256 of a cookie value is stored; the value itself exists in the browser and in the one response that
set it. Every call runs on the platform engine in its own short transaction (like ``EffectivePermissions``):
the session is resolved before any module's unit of work opens, and a revocation never waits on a caller's commit.

Stage-1 deviation from the CORE signature ``open(self, uow, ...)``: the methods take the engine-level context
instead of a UoW, for the reason above. Session values (idle 30 min, absolute 12 h) are trial values (D0-8).
"""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.auditing import AuditSink
from platform_core.kernel import ExecutionContext

from .models import UserSession


def digest(value: str) -> str:
    """Hex SHA-256 of a cookie value; the only form stored."""
    return hashlib.sha256(value.encode()).hexdigest()


def new_token() -> str:
    """256 random bits, URL-safe."""
    return secrets.token_urlsafe(32)


def client_ip(value: str | None) -> str | None:
    """A valid address or None (a test client's host name is not an address)."""
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


@dataclass(frozen=True)
class SessionConfig:
    idle: timedelta = timedelta(minutes=30)
    absolute: timedelta = timedelta(hours=12)

    def __post_init__(self) -> None:
        if self.idle <= timedelta(0) or self.absolute < self.idle:
            raise ValueError("session expiry: idle must be > 0 and absolute >= idle")


@dataclass(frozen=True)
class SessionCookie:
    """The two cookie values of a new session; returned once, never stored."""

    session: str
    csrf: str
    max_age: int  # seconds; the cookies never outlive the absolute expiry


@dataclass(frozen=True)
class LiveSession:
    id_hash: str
    user_id: UUID
    display_name: str
    csrf_hash: str
    idle_expires_at: datetime
    absolute_expires_at: datetime


_USER = 'platform."user" u'
_LIVE = """
WHERE s.id_hash = :h AND u.id = s.user_id AND u.active AND u.deleted_at IS NULL
  AND s.revoked_at IS NULL AND s.idle_expires_at > :now AND s.absolute_expires_at > :now
"""
_COLUMNS = "s.id_hash, s.user_id, u.display_name, s.csrf_hash, s.idle_expires_at, s.absolute_expires_at"
TOUCH = f"""UPDATE platform.user_session s
SET last_seen_at = :now, idle_expires_at = LEAST(:idle_until, s.absolute_expires_at)
FROM {_USER} {_LIVE} RETURNING {_COLUMNS}"""
PEEK = f"SELECT {_COLUMNS} FROM platform.user_session s, {_USER} {_LIVE}"
REVOKE = """UPDATE platform.user_session SET revoked_at = :now, revoked_reason = :reason
WHERE id_hash = :h AND revoked_at IS NULL"""
REVOKE_ALL = """UPDATE platform.user_session SET revoked_at = :now, revoked_reason = :reason
WHERE user_id = CAST(:uid AS uuid) AND revoked_at IS NULL"""


class Sessions:
    def __init__(self, engine: AsyncEngine, sink: AuditSink, config: SessionConfig | None = None):
        self._engine = engine
        self._sink = sink
        self.config = config or SessionConfig()

    async def open(self, ctx: ExecutionContext, user_id: UUID, *, ip: str | None, user_agent: str | None,
                   replaces: str | None = None) -> SessionCookie:
        """Always a new id (rotation): a session cookie the browser already held is revoked (``rotated``).
        Writes the ``login_succeeded`` SecurityEvent; ``ctx.actor`` is the signed-in user."""
        now = ctx.clock.now()
        cookie = SessionCookie(new_token(), new_token(), int(self.config.absolute.total_seconds()))
        row = dict(id_hash=digest(cookie.session), user_id=user_id, created_at=now, last_seen_at=now,
                   idle_expires_at=min(now + self.config.idle, now + self.config.absolute),
                   absolute_expires_at=now + self.config.absolute, ip=client_ip(ip),
                   user_agent=(user_agent or None) and user_agent[:512], csrf_hash=digest(cookie.csrf))
        async with self._engine.begin() as conn:
            if replaces:
                await conn.execute(text(REVOKE), {"h": digest(replaces), "now": now, "reason": "rotated"})
            await conn.execute(insert(UserSession.__table__).values(**row))
        await self._sink.security(ctx, "login_succeeded", ip=client_ip(ip), user_agent=user_agent)
        return cookie

    async def peek(self, cookie: str, now: datetime) -> LiveSession | None:
        """The live session named by ``cookie``, or None (unknown, revoked, idle- or absolute-expired, user
        inactive or deleted: the caller answers 401). Never moves the idle expiry: the caller first checks the
        request (CSRF), then calls ``extend`` for an interactive request (contract §8.3, §8.5)."""
        async with self._engine.connect() as conn:
            row = (await conn.execute(text(PEEK), {"h": digest(cookie), "now": now})).one_or_none()
        return LiveSession(*row) if row is not None else None

    async def extend(self, session: LiveSession, now: datetime) -> LiveSession | None:
        """Moves the idle expiry of a session that is still live (never past the absolute expiry); None when it
        ended meanwhile (revoked, expired, user deactivated)."""
        params = {"h": session.id_hash, "now": now, "idle_until": now + self.config.idle}
        async with self._engine.begin() as conn:
            row = (await conn.execute(text(TOUCH), params)).one_or_none()
        return LiveSession(*row) if row is not None else None

    async def revoke(self, id_hash: str, now: datetime, *, reason: str) -> bool:
        async with self._engine.begin() as conn:
            return (await conn.execute(text(REVOKE), {"h": id_hash, "now": now, "reason": reason})).rowcount == 1

    async def revoke_all(self, user_id: UUID, now: datetime, *, reason: str) -> int:
        async with self._engine.begin() as conn:
            return (await conn.execute(text(REVOKE_ALL), {"uid": str(user_id), "now": now,
                                                          "reason": reason})).rowcount

    async def logout(self, ctx: ExecutionContext, session: LiveSession, *, ip: str | None,
                     user_agent: str | None) -> None:
        """Revoke (``logout``) and write the ``logout`` SecurityEvent. Clearing the cookies is the route's job."""
        if await self.revoke(session.id_hash, ctx.clock.now(), reason="logout"):
            await self._sink.security(ctx, "logout", ip=client_ip(ip), user_agent=user_agent)
