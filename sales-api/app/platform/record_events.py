"""Automatic record events (design A1, ABP's pre-built entity events): every write of a record (records.py) through a
unit of work raises RecordCreated / RecordUpdated / RecordDeleted into the unit's EventBuffer, next to StatusChanged.

At each flush, `before_flush` notes the records the session will insert, change or delete; `after_flush` (ids known)
raises one event each. An update names the columns that changed — `audit.changed_columns`, the same history the audit
trail reads (for an Audited record, exactly the fields of its audit row; a model audited only for some fields,
`__audited_fields__`, has every changed column here) — and only when one did: a flush that changes nothing raises
nothing. The events are handled in the
transaction (HandlerRegistry, before COMMIT); a savepoint undone drops its events with its writes (uow.Savepoint);
a failed flush raises none. No subscriber exists yet (follow, inbox, automation, cache, webhooks come later).

Never raised (by design, listed in the guard test tests/test_record_events.py):
- a read model (`__table__` a select, e.g. a virtual record type such as a lot): it is never flushed;
- a write that is not a flush of an ORM object: Core or ORM-bulk `insert()` / `update()` / `delete()` statements,
  raw SQL, a session outside a unit of work (scripts, jobs that open their own session);
- a model that is not a record type itself (`record_type_of`: a subclass does not inherit its base's events);
- a root whose only change is the version or `updated_at` its part moved (bookkeeping columns, as in the audit):
  the part raises its own event;
- rows a database ON DELETE CASCADE removes.

Also: the audit writes no row for a part changed "in its making" (`__audited_rows__` without "create"); its event is
raised. An update that changes `key_field` names the new key. `session.flush([objects])` and delete-orphan cascades are
not used by the business code and not handled (the listener reads the whole session, as the audit does).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import Table, event, inspect
from sqlalchemy.orm import Session

from app.platform.audit import changed_columns
from app.platform.events import EventBuffer, RecordCreated, RecordDeleted, RecordUpdated
from app.platform.records import RecordType, record_type_of

_PENDING = "_record_events_pending"


def raises_events(model: type) -> bool:
    """Whether a write of `model` through a unit of work raises record events: a record type mapped on a table."""
    return record_type_of(model) is not None and isinstance(getattr(model, "__table__", None), Table)


def _key(obj: Any, rt: RecordType) -> str | None:
    # By its identity when the key is the primary key: an expired row (after a savepoint undone) is not loaded again.
    ident = inspect(obj).identity if rt.key_field == "id" else None
    value = ident[0] if ident else getattr(obj, rt.key_field, None)
    return None if value is None else str(value)


class RecordEvents:
    """Attached to a unit of work's session (uow.py): raises the record events into `buffer`."""

    def __init__(self, buffer: EventBuffer) -> None:
        self.buffer = buffer

    def attach(self, session: Session) -> None:
        """`session` is a sync Session (for an AsyncSession: `.sync_session`)."""
        if session.info.get("_record_events_attached"):
            return
        session.info["_record_events_attached"] = True
        event.listen(session, "before_flush", self._before_flush)
        event.listen(session, "after_flush", self._after_flush)

    @staticmethod
    def _before_flush(session: Session, flush_context, instances) -> None:  # noqa: ARG004
        # Set anew each flush: what a failed flush noted is never raised by the next one.
        pending: list[tuple[type, Any, RecordType, str | None, tuple[str, ...]]] = []
        session.info[_PENDING] = pending
        for obj in list(session.new):
            if raises_events(type(obj)):
                pending.append((RecordCreated, obj, record_type_of(type(obj)), None, ()))
        for obj in list(session.dirty):
            if not raises_events(type(obj)) or not session.is_modified(obj, include_collections=False):
                continue
            fields = changed_columns(obj)
            if fields:
                pending.append((RecordUpdated, obj, record_type_of(type(obj)), None, tuple(sorted(fields))))
        for obj in list(session.deleted):
            if raises_events(type(obj)):
                rt = record_type_of(type(obj))
                pending.append((RecordDeleted, obj, rt, _key(obj, rt), ()))  # its key, while it is still loaded
        if pending and session.info.get("actor") is None:
            # As the audit trail: a record written by nobody is a bug — every event names who did it.
            raise RuntimeError(f"{type(pending[0][1]).__name__} flushed without an actor — open the unit of work "
                               "with the user's Actor or SYSTEM_ACTOR")

    def _after_flush(self, session: Session, flush_context) -> None:  # noqa: ARG002
        pending = session.info.pop(_PENDING, [])
        if not pending:
            return
        actor = session.info.get("actor")
        for cls, obj, rt, key, fields in pending:
            common = {"actor": actor, "record_type": rt.key, "entity": obj.__table__.name,
                      "record_id": key if cls is RecordDeleted else _key(obj, rt)}
            self.buffer.raise_(RecordUpdated(**common, fields=fields) if cls is RecordUpdated else cls(**common))
