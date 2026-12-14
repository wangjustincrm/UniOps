"""Idempotency (CORE §4.6 *Idempotency*, §4.8 *Idempotency on the wire*; contract §7.9, §8.1): a write sent twice
under the same ``Idempotency-Key`` has one effect, and the repeat gets the first answer.

- The key is per actor: the row is named by sha256("<actor kind>:<actor id>:<key>"), so two people never share a key.
- ``begin`` is the first write of the business transaction. A request with the same key that is still running holds
  the row, so the insert waits for it (``lock_timeout``) → 409 ``idempotency.in_progress`` with ``Retry-After: 1``.
- Only successes are stored: the row commits or rolls back with the change. A refused or failed request leaves none,
  so the user can correct and resend with the same key.
- A stored row with another ``request_hash`` → 409 ``idempotency.key_reused`` (a client bug). The same hash is a
  replay: the route authorizes again and reads the record now (current permissions, current values), with the
  first answer's status.
- A row older than ``RETENTION`` is gone for the key's purposes: the key is new again (owner decision §8 row 41,
  recommended option (a), not yet confirmed).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Index, SmallInteger, String, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.auditing import PlatformBase
from platform_core.data import Entity, HasCreationTime, UnitOfWork, stamp_actor, unscoped
from platform_core.kernel import BusinessError, Conflict

IDEMPOTENCY_HEADER = HEADER = "Idempotency-Key"
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
RETENTION = timedelta(hours=24)
WAIT = "2s"  # how long a repeat waits for the first request to finish before 409 in_progress
RESERVED = ("version", "_reason", "_acks", "_acksByCode")


class IdempotencyRecord(HasCreationTime, Entity[str], PlatformBase):
    """One successful keyed write. No business data: the answer is read again from the record on replay."""

    __tablename__ = "idempotency_record"
    __table_args__ = (Index("ix_idempotency_record_created_at", "created_at"),)
    id_hash: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    operation_id: Mapped[str] = mapped_column(String(200, collation="C"), nullable=False)
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    result_ref: Mapped[str | None] = mapped_column(String(200, collation="C"), nullable=True)
    outcomes: Mapped[Any | None] = mapped_column(JSONB, nullable=True)


T = IdempotencyRecord


class InProgress(Conflict):
    headers: Mapping[str, str] = {"Retry-After": "1"}

    def __init__(self) -> None:
        super().__init__("idempotency.in_progress")


def check_key(value: str | None) -> str | None:
    """The header's value, or None when absent; malformed → 422 ``idempotency.key_invalid``."""
    if value is None:
        return None
    if not KEY_PATTERN.fullmatch(value):
        raise BusinessError("idempotency.key_invalid")
    return value


def canonical_body(data: Mapping[str, Any]) -> str:
    """Contract §7.9: the parsed body without the reserved members, sorted keys, no whitespace, UTF-8."""
    body = {k: v for k, v in data.items() if k not in RESERVED}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def request_hash(operation_id: str, path: str, target: str | None, version: int | None, data: Mapping[str, Any]) -> str:
    """Contract §7.9: sha256 of [operationId, path, target key text, version, canonical body]."""
    raw = json.dumps([operation_id, path, target, version, json.loads(canonical_body(data))], sort_keys=True,
                     separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class Stored:
    """What a replay needs: the first answer's status and the record it named."""

    status: int
    result_ref: str | None
    outcomes: Any


@dataclass(frozen=True)
class Keyed:
    """One keyed request: ``begin`` it in the business UoW, then ``complete`` it with the answer."""

    key: str
    operation_id: str
    hash: str

    def _id_hash(self, uow: UnitOfWork) -> str:
        actor_id, kind = stamp_actor(uow.ctx.actor)
        if actor_id is None:
            raise BusinessError("idempotency.unsupported")  # only a user or a service names its own keys
        return hashlib.sha256(f"{kind}:{actor_id}:{self.key}".encode()).hexdigest()

    async def begin(self, uow: UnitOfWork) -> Stored | None:
        """None: this request is the first and goes on. ``Stored``: an earlier success to replay."""
        session = uow.session
        id_hash = self._id_hash(uow)
        await session.execute(unscoped(text(f"SET LOCAL lock_timeout = '{WAIT}'"), "idempotency lock timeout"))
        try:
            await session.execute(delete(T).where(T.id_hash == id_hash, T.created_at < uow.now - RETENTION))
            inserted = (await session.execute(
                insert(T).values(id_hash=id_hash, request_hash=self.hash, operation_id=self.operation_id, status=0,
                                 created_at=uow.now).on_conflict_do_nothing(index_elements=[T.id_hash])
                .returning(T.id_hash))).first()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03" or "lock timeout" in str(exc.orig).lower():
                raise InProgress() from None
            raise
        await session.execute(unscoped(text("SET LOCAL lock_timeout = DEFAULT"), "idempotency lock timeout"))
        if inserted is not None:
            return None
        row = (await session.execute(select(T.request_hash, T.operation_id, T.status, T.result_ref, T.outcomes)
                                     .where(T.id_hash == id_hash))).one()
        if row.request_hash != self.hash or row.operation_id != self.operation_id:
            raise Conflict("idempotency.key_reused")
        return Stored(row.status, row.result_ref, row.outcomes)

    async def complete(self, uow: UnitOfWork, status: int, result_ref: str | None, outcomes: Any = None) -> None:
        await uow.session.execute(update(T).where(T.id_hash == self._id_hash(uow))
                                  .values(status=status, result_ref=result_ref, outcomes=outcomes))


async def purge_expired(uow: UnitOfWork, now: datetime) -> int:
    """Removes rows past ``RETENTION``; for the retention job (not scheduled yet: begin already ignores them)."""
    result = await uow.session.execute(delete(T).where(T.created_at < now - RETENTION))
    return int(result.rowcount or 0)

