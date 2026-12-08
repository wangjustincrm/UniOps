"""AuditSink (CORE §4.3): writes evidence rows in its OWN short transaction, on its own connection.

That is the point: a refusal (``denied``), a sign-in or a sign-out is recorded even when the caller's unit of work
rolls back, and an evidence row never depends on the caller's commit. Rows carry no names and no input values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.data import stamp_actor
from platform_core.kernel import ExecutionContext

from .models import AuditLog, SecurityEvent


class AuditSink:
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def audit(self, ctx: ExecutionContext, *, action: str, result: str, ref_type: str | None = None,
                    ref_id: str | None = None, safe_meta: Mapping[str, Any] | None = None) -> None:
        actor_id, kind = stamp_actor(ctx.actor)
        on_behalf = ctx.actor.on_behalf_of
        row = dict(created_at=ctx.clock.now(), actor_id=actor_id, actor_kind=kind,
                   on_behalf_of=on_behalf.id if on_behalf else None, correlation_id=ctx.correlation_id,
                   causation_id=ctx.causation_id, origin=ctx.origin.value, action=action, ref_type=ref_type,
                   ref_id=ref_id, result=result, safe_meta=dict(safe_meta or {}))
        async with self._engine.begin() as conn:
            await conn.execute(insert(AuditLog.__table__).values(**row))

    async def security(self, ctx: ExecutionContext, kind: str, *, ip: str | None = None,
                       user_agent: str | None = None, safe_meta: Mapping[str, Any] | None = None) -> None:
        actor_id, actor_kind = stamp_actor(ctx.actor)
        row = dict(created_at=ctx.clock.now(), actor_id=actor_id, actor_kind=actor_kind, kind=kind,
                   safe_meta=dict(safe_meta or {}), ip=ip, user_agent=(user_agent or None) and user_agent[:512])
        async with self._engine.begin() as conn:
            await conn.execute(insert(SecurityEvent.__table__).values(**row))
