"""EffectivePermissions, PermissionChecker and ``authorize`` (CORE §4.4 access; stage 1).

Permissions are read per request (no cache): a revoked grant counts on the next request (stage-3 test). The read
runs on the platform engine in its own short transaction, never inside a module's unit of work (D0-4).
A refusal writes one ``denied`` AuditLog row through the AuditSink, in the sink's own transaction, BEFORE
``PermissionDenied`` is raised, so the row survives the caller's rollback.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.auditing import AuditSink
from platform_core.kernel import Actor, ActorKind, ExecutionContext, PermissionDenied

GRANTED_KEYS = """
SELECT p.key, p.parent_key FROM platform.user_role ur
JOIN platform."user" u ON u.id = ur.user_id AND u.active AND u.deleted_at IS NULL
JOIN platform.role r ON r.id = ur.role_id AND r.active
JOIN platform.role_permission rp ON rp.role_id = r.id AND rp.revoked_at IS NULL
JOIN platform.permission p ON p.key = rp.permission_key
WHERE ur.user_id = CAST(:uid AS uuid) AND ur.revoked_at IS NULL
"""


class EffectivePermissions:
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def of(self, actor: Actor) -> frozenset[str]:
        """USER: keys of live grants of active roles of an active, not deleted user; a child key counts only
        with its parent. Other actor kinds hold nothing here (service scopes arrive with API keys)."""
        if actor.kind is not ActorKind.USER or not actor.id:
            return frozenset()
        async with self._engine.connect() as conn:
            rows = (await conn.execute(text(GRANTED_KEYS), {"uid": actor.id})).all()
        parents = {key: parent for key, parent in rows}
        held = set(parents)
        changed = True
        while changed:  # drop children whose parent is not held, until stable
            changed = False
            for key in list(held):
                if parents[key] is not None and parents[key] not in held:
                    held.discard(key)
                    changed = True
        return frozenset(held)


class PermissionChecker:
    def __init__(self, permissions: EffectivePermissions, sink: AuditSink):
        self.permissions = permissions
        self.sink = sink

    async def has(self, actor: Actor, key: str) -> bool:
        return key in await self.permissions.of(actor)

    async def authorize(self, ctx: ExecutionContext, key: str, *, ref_type: str | None = None,
                        ref_id: str | None = None, code: str = "permission.denied") -> None:
        """403 ``code`` (``permission.denied`` unless the caller names its own, such as ``field.reveal_denied``);
        one ``denied`` AuditLog row always (written before raising)."""
        if await self.has(ctx.actor, key):
            return
        await self.sink.audit(ctx, action=key, result="denied", ref_type=ref_type, ref_id=ref_id)
        raise PermissionDenied(code, {"permission": key})
