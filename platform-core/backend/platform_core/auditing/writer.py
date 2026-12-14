"""AuditEntry and AuditWriter (CORE §4.3 *Audit and evidence rules*): the success row of a business write is
written in the business transaction, so the change and its audit row commit or roll back together.

Services append ``records.AuditEntry`` to ``uow.items["audit"]``; ``AuditWriter`` (rank 65, before commit) turns every
unread entry into one ``AuditLog`` row on the UoW's own session. Denials and failures do NOT come here: they go
to ``AuditSink``, which survives the rollback.
"""

from __future__ import annotations

from platform_core.data import HookBase, stamp_actor
from platform_core.records import AuditEntry, UowView

from .models import AuditLog, SecurityEvent


class AuditWriter(HookBase):
    name = "platform.audit_writer"
    rank = 65
    consumes = ("audit",)

    async def before_commit(self, uow: UowView) -> None:
        ctx = uow.ctx
        actor_id, kind = stamp_actor(ctx.actor)
        on_behalf = ctx.actor.on_behalf_of
        for entry in uow.unread("audit", self):
            if not isinstance(entry, AuditEntry):
                raise TypeError("items['audit'] holds AuditEntry only")
            uow.session.add(AuditLog(
                actor_id=actor_id, actor_kind=kind, on_behalf_of=on_behalf.id if on_behalf else None,
                correlation_id=ctx.correlation_id, causation_id=ctx.causation_id, origin=ctx.origin.value,
                action=entry.action, ref_type=entry.ref.type if entry.ref else None,
                ref_id=entry.ref.id if entry.ref else None, result=entry.result,
                safe_meta=dict(entry.safe)))
            if entry.security_kind is not None:  # e.g. scope_bypass: also a security event, in the same transaction
                uow.session.add(SecurityEvent(actor_id=actor_id, actor_kind=kind, kind=entry.security_kind,
                                              safe_meta={"action": entry.action, **dict(entry.safe)}))
