"""Audit trail (design §13.13).

`AuditTrail(model)` attached to a session does two things on every flush:

- fills `created_by*` / `updated_by*` / `updated_at` on CreationAudited and
  Audited rows from the session's actor (`session.info["actor"]`); a flush of
  such a row without an actor is a bug and raises;
- writes one audit row per inserted / changed / deleted Audited entity with
  the changed fields before and after, the actor and the command's reason
  (`session.info["audit_reason"]`);
- for a model without those columns that says so (`__audited_rows__`: which of create / update / delete, of any field), the same
  rows — a part such as a transfer's line; without "create", only what changes after the transaction that made it;
- a model's `__audit_redacted__` fields (personal data) are recorded by name only: "[redacted]" in place of a value;
- for any other model, writes an update row when one of its
  `__audited_fields__` changes — the fields a state machine registered with
  `bind` — so every status transition is audited, documents and ACKs too
  (§13.6).

The audit table is the business code's model with `AuditRecordMixin`'s columns;
its name is chosen there, not here.
"""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import DateTime, Integer, String, Text, event, inspect, insert
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from uniops_base.clock import clock
from uniops_base.entities import Audited, CreationAudited
from uniops_base.made import made_here, track


class AuditRecordMixin:
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    user_name: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # create | update | delete
    entity: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Login-as (P1.1b R12): the real person when `user_*` is the person they act as; None otherwise
    impersonator_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    impersonator_name: Mapped[str | None] = mapped_column(String(255), nullable=True)


class AuditEntryRead(BaseModel):  # one entry of a record's history (GET /{id}/audit)
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    user_name: str
    action: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str | None
    # P1.4: how many fields of the change are hidden from the reader (left out of before / after)
    withheld: int = 0


# Columns the trail fills itself; recording them as "changes" is noise.
_BOOKKEEPING = {
    "created_at", "created_by", "created_by_name",
    "updated_at", "updated_by", "updated_by_name", "version",
}


def jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, enum.Enum):
        return jsonable(v.value)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    return str(v)


def _columns(obj: Any) -> list[str]:
    return [a.key for a in inspect(obj).mapper.column_attrs]


REDACTED = "[redacted]"


def _redacted(obj: Any, values: dict[str, Any]) -> dict[str, Any]:
    """A model's `__audit_redacted__` fields (personal data): the row says the field was set or changed, never to what.
    A value that is None stays None (cleared is not personal). Every reader of the trail — the history, the audit
    pages, a timeline — sees only this, as it is stored so."""
    hidden = getattr(type(obj), "__audit_redacted__", ())
    return {k: (REDACTED if k in hidden and v is not None else v) for k, v in values.items()}


def _snapshot(obj: Any) -> dict[str, Any]:
    return _redacted(obj, {k: jsonable(getattr(obj, k)) for k in _columns(obj) if k not in _BOOKKEEPING})


def _changes(obj: Any, only: frozenset[str] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    state = inspect(obj)
    before, after = {}, {}
    for k in _columns(obj):
        if k in _BOOKKEEPING or (only is not None and k not in only):
            continue
        h = state.attrs[k].history
        if h.has_changes():
            before[k] = jsonable(h.deleted[0]) if h.deleted else None
            after[k] = jsonable(h.added[0]) if h.added else None
    return _redacted(obj, before), _redacted(obj, after)


def changed_columns(obj: Any) -> set[str]:
    """The columns really changed since they were loaded (their history), the bookkeeping ones aside."""
    return set(_changes(obj)[1])


def _rows(obj: Any) -> frozenset[str]:
    return getattr(type(obj), "__audited_rows__", frozenset())


def _in_its_making(session: Session, obj: Any) -> bool:
    """Made in this transaction and its making not recorded: what is set on it here is its making too."""
    return "create" not in _rows(obj) and made_here(session, obj)


class AuditTrail:
    def __init__(self, model: type) -> None:
        self.model = model

    def attach(self, session: Session) -> None:
        """`session` is a sync Session (for an AsyncSession: `.sync_session`)."""
        if session.info.get("_audit_attached"):
            return
        session.info["_audit_attached"] = True
        track(session)
        event.listen(session, "before_flush", self._before_flush)
        event.listen(session, "after_flush", self._after_flush)

    def _before_flush(self, session: Session, flush_context, instances) -> None:  # noqa: ARG002
        actor = session.info.get("actor")
        now = clock().now()
        pending: list[tuple[str, Any, dict | None]] = session.info.setdefault("_audit_pending", [])

        for obj in list(session.new):
            if isinstance(obj, CreationAudited):
                _require_actor(actor, obj)
                obj.created_by = actor.user_id
                obj.created_by_name = actor.name
            if isinstance(obj, Audited) or "create" in _rows(obj):
                _require_actor(actor, obj)
                pending.append(("create", obj, None))

        for obj in list(session.dirty):
            if not session.is_modified(obj, include_collections=False):
                continue
            if not isinstance(obj, Audited):
                fields, rows = getattr(type(obj), "__audited_fields__", None), _rows(obj)
                if fields or ("update" in rows and not _in_its_making(session, obj)):
                    before, after = _changes(obj, only=fields)
                    if after:
                        _require_actor(actor, obj)
                        pending.append(("update", obj, {"before": before, "after": after}))
                continue
            before, after = _changes(obj)
            if not after:
                continue
            _require_actor(actor, obj)
            obj.updated_at = now
            obj.updated_by = actor.user_id
            obj.updated_by_name = actor.name
            pending.append(("update", obj, {"before": before, "after": after}))

        for obj in list(session.deleted):
            if isinstance(obj, Audited) or ("delete" in _rows(obj) and not _in_its_making(session, obj)):
                _require_actor(actor, obj)
                pending.append(("delete", obj, {"before": _snapshot(obj), "after": None}))

    def _after_flush(self, session: Session, flush_context) -> None:  # noqa: ARG002
        pending = session.info.pop("_audit_pending", [])
        if not pending:
            return
        actor = session.info.get("actor")
        reason = session.info.get("audit_reason")
        now = clock().now()
        rows = []
        for action, obj, change in pending:
            if action == "create":
                before, after = None, _snapshot(obj)
            else:
                before, after = change["before"], change["after"]
            ident = inspect(obj).mapper.primary_key_from_instance(obj)
            rows.append({
                "at": now,
                "user_id": actor.user_id,
                "user_name": actor.name,
                "action": action,
                "entity": obj.__tablename__,
                "entity_id": ",".join(str(i) for i in ident) if all(i is not None for i in ident) else None,
                "before": before,
                "after": after,
                "reason": reason,
            })
        if "impersonator_user_id" in self.model.__table__.c:  # both people on every row of a Login-as session
            for r in rows:
                r["impersonator_user_id"] = getattr(actor, "impersonator_id", None)
                r["impersonator_name"] = getattr(actor, "impersonator_name", None)
        # The audit log of the work running now (platform/auditing): its id on each row — once the table has the
        # column (the module's migration) — and its count of entity changes (≈ ABP's AuditLog.EntityChanges).
        from uniops_base.auditing.scope import current_scope
        scope = current_scope()
        if scope is not None:
            scope.entity_changed(len(rows))
            if "audit_log_id" in self.model.__table__.c:
                for r in rows:
                    r["audit_log_id"] = scope.log.id
        # Core insert on the flush's own connection: adding ORM objects is not
        # allowed while a flush is finishing.
        session.connection().execute(insert(self.model.__table__), rows)


def audit_also(session: Any, action: str, obj: Any) -> None:
    """Record a row the trail does not audit by itself — a link, a derived ledger row — with the session's actor and
    reason at the next flush ("record more, never less", user 2026-11-23). `action`: "create" (snapshot after the
    flush, so its id is known) or "delete" (snapshot now, before the row goes, e.g. by a Core DELETE)."""
    _require_actor(session.info.get("actor"), obj)
    pending = session.info.setdefault("_audit_pending", [])
    pending.append((action, obj, None if action == "create" else {"before": _snapshot(obj), "after": None}))


def audit_act(session: Any, action: str, obj: Any) -> None:
    """Record what a person did to a record that changes none of its fields (a repeated send): the actor and the unit's
    reason, with the record's next flush. The trail's own rows say what changed; this one only that it was done and why."""
    _require_actor(session.info.get("actor"), obj)
    session.info.setdefault("_audit_pending", []).append((action, obj, {"before": None, "after": None}))


def _require_actor(actor: Any, obj: Any) -> None:
    if actor is None:
        raise RuntimeError(
            f"{type(obj).__name__} flushed without an actor — open the unit of work "
            "with the user's Actor or SYSTEM_ACTOR",
        )
