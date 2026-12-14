"""Entity change history (CORE §4.3 *3.2 history*; DSC §1.19, §6.1; contract §11 ``history``): who changed what,
when, from which value to which, for every business record, written once for every module.

- ``HistoryHook`` (rank 40, before every flush) reads what the ORM is about to write: new, changed and deleted rows of
  every record class except LOG. Stamps and keys are not history (they are on the ChangeSet row or never change).
- ``HistoryWriter`` (rank 64, before commit, before ``AuditWriter``) merges the captures to ONE ``ChangeSet`` row per
  record per unit of work: a field changed twice keeps its first old and last new value; a field changed back is not
  history. The row commits or rolls back with the change.
- A PART (a document's line) is written with its root, so the document's history lists its lines' changes too.
- A row carries the business step that caused it (``action``, e.g. ``requests.request.submit``, and its reason), read
  from the audit entry of the same record in the same unit of work.
- Entries are ``{"f", "k", "o", "n"}`` with canonical values (DSC §1.19). A value over ``MAX_VALUE`` characters keeps
  its first ``KEEP`` characters and the sha256 of the whole (``"t": true``). A field marked PERSONAL or higher
  (``info["sensitivity"]``) stores only that it changed: ``{"f", "k", "c": true}`` (K-2). No names: readers resolve them.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import CheckConstraint, Index, SmallInteger, String, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import AppendOnly, HookBase, PartitionedEntity, is_computed, is_masked, stamp_actor
from platform_core.records import AuditEntry, Record, RecordKind, UowView, canonical_decimal, format_instant, key_text

from .models import PlatformBase, _partitioned

HISTORY = "history"
MAX_VALUE = 1024
KEEP = 256
NOT_HISTORY = frozenset({"id", "version", "created_at", "created_by", "created_by_kind", "updated_at", "updated_by",
                         "updated_by_kind"})
OPS = ("create", "update", "delete")


class ChangeSet(Record, AppendOnly, PartitionedEntity, PlatformBase, kind=RecordKind.LOG, read="platform.history.read",
                retention="platform.history"):
    __tablename__ = "change_set"
    __table_args__ = _partitioned(
        CheckConstraint("op IN ('create', 'update', 'delete')", name="op"),
        CheckConstraint("actor_kind IN ('user', 'service', 'system', 'anonymous')", name="actor_kind"),
        CheckConstraint("jsonb_typeof(changes) = 'array'", name="changes_array"),
        Index("ix_change_set_root", "root_type", "root_id", "created_at"),
    )

    schema_version: Mapped[int] = mapped_column(SmallInteger, default=1, server_default=text("1"))
    record_type: Mapped[str] = mapped_column(String(100))
    record_id: Mapped[str] = mapped_column(String(100))
    root_type: Mapped[str] = mapped_column(String(100))
    root_id: Mapped[str] = mapped_column(String(100))
    part_no: Mapped[int | None] = mapped_column(nullable=True)
    op: Mapped[str] = mapped_column(String(16))
    action: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_kind: Mapped[str] = mapped_column(String(16))
    correlation_id: Mapped[str] = mapped_column(String(64))


def kept(obj: Any) -> bool:
    """A business record keeps history; evidence (LOG) and platform bookkeeping rows do not."""
    spec = getattr(type(obj), "__record_spec__", None)
    return spec is not None and spec["kind"] != RecordKind.LOG


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "BOOL"
    if isinstance(value, int):
        return "INT"
    if isinstance(value, Decimal):
        return "DECIMAL"
    if isinstance(value, datetime):
        return "INSTANT"
    return "TEXT"


def canonical(value: Any) -> Any:
    """The stored form of a value (DSC §6.1): JSON scalars; Decimal and instants as canonical text."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Enum):
        return canonical(value.value)
    if isinstance(value, Decimal):
        return canonical_decimal(value)
    if isinstance(value, datetime):
        return format_instant(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    return str(value)


def _side(entry: dict[str, Any], name: str, value: Any) -> None:
    v = canonical(value)
    if isinstance(v, str) and len(v) > MAX_VALUE:
        entry[name] = v[:KEEP]
        entry[f"{name}h"] = hashlib.sha256(v.encode()).hexdigest()
        entry["t"] = True
    else:
        entry[name] = v


@dataclass
class Capture:
    """What one flush is about to write to one record."""

    obj: Any
    op: str
    old: dict[str, Any] = field(default_factory=dict)
    new: dict[str, Any] = field(default_factory=dict)
    key: str | None = None  # known before the flush for a changed or deleted row; a new row gets it at the flush
    root_id: str | None = None  # a PART's root, read while the row still names it


def _columns(obj: Any) -> list[Any]:
    mapper = inspect(type(obj))
    part = getattr(type(obj), "__part_of__", None)
    skip = NOT_HISTORY | ({part.fk, "line_no"} if part else set())
    return [c for c in mapper.column_attrs if c.key not in skip and c.columns[0].info.get("history", True)
            and not is_computed(c.columns[0])]  # a computed field is worked out, never changed


def _root_of(obj: Any) -> str | None:
    part = getattr(type(obj), "__part_of__", None)
    if part is None:
        return None
    value = getattr(obj, part.fk)
    if value is None:
        hist = inspect(obj).attrs[part.fk].history
        value = hist.deleted[0] if hist.deleted else None
    return None if value is None else key_text(value)


class HistoryHook(HookBase):
    name = "platform.history"
    rank = 40

    def before_flush(self, uow: UowView) -> None:
        session = uow.session
        out = uow.items[HISTORY]
        for obj in list(session.new):
            if kept(obj):
                values = {c.key: getattr(obj, c.key) for c in _columns(obj)}
                out.append(Capture(obj, "create", new={k: v for k, v in values.items() if v is not None}))
        for obj in list(session.dirty):
            if not kept(obj) or not session.is_modified(obj, include_collections=False):
                continue
            state = inspect(obj)
            cap = Capture(obj, "update", key=key_text(obj), root_id=_root_of(obj))
            for c in _columns(obj):
                hist = state.attrs[c.key].history
                if hist.has_changes():
                    cap.old[c.key] = hist.deleted[0] if hist.deleted else None
                    cap.new[c.key] = hist.added[0] if hist.added else None
            if cap.new:
                out.append(cap)
        for obj in list(session.deleted):
            if kept(obj):
                values = {c.key: getattr(obj, c.key) for c in _columns(obj)}
                out.append(Capture(obj, "delete", old={k: v for k, v in values.items() if v is not None},
                                   key=key_text(obj), root_id=_root_of(obj)))


class HistoryWriter(HookBase):
    name = "platform.history_writer"
    rank = 64
    consumes = (HISTORY,)

    async def before_commit(self, uow: UowView) -> None:
        merged: dict[int, Capture] = {}
        order: list[int] = []
        for cap in uow.unread(HISTORY, self):
            if not isinstance(cap, Capture):
                raise TypeError("items['history'] holds history Capture only")
            seen = merged.get(id(cap.obj))
            if seen is None:
                merged[id(cap.obj)] = Capture(cap.obj, cap.op, dict(cap.old), dict(cap.new), cap.key, cap.root_id)
                order.append(id(cap.obj))
                continue
            seen.key = seen.key or cap.key
            seen.root_id = seen.root_id or cap.root_id
            if cap.op == "delete":
                seen.op = "gone" if seen.op == "create" else "delete"  # made and removed in one unit: no history
                seen.old = {**cap.old, **seen.old} if seen.op == "delete" else seen.old
                seen.new = {}
                continue
            for k, v in cap.old.items():
                seen.old.setdefault(k, v)
            seen.new.update(cap.new)
        if not order:
            return
        actor_id, kind = stamp_actor(uow.ctx.actor)
        steps = {(e.ref.type, e.ref.id): e for e in uow.items["audit"] if isinstance(e, AuditEntry) and e.ref}
        for ident in order:
            cap = merged[ident]
            if cap.op == "gone":
                continue
            if cap.op == "create":  # the row as written: defaults the flush filled in (a starting status) included
                values = {c.key: getattr(cap.obj, c.key) for c in _columns(cap.obj)}
                cap.new = {k: v for k, v in values.items() if v is not None}
            changes = self._entries(cap)
            if not changes:
                continue
            obj = cap.obj
            spec = type(obj).__record_spec__
            part = getattr(type(obj), "__part_of__", None)
            if part is not None:
                root_type, root_id = part.root.__record_spec__["key"], cap.root_id or _root_of(obj)
                if root_id is None:
                    raise TypeError(f"history: {spec['key']} has no root")
            else:
                root_type, root_id = spec["key"], cap.key or key_text(obj)
            step = steps.get((root_type, root_id))
            uow.session.add(ChangeSet(
                record_type=spec["key"], record_id=cap.key or key_text(obj), root_type=root_type, root_id=root_id,
                part_no=getattr(obj, "line_no", None) if part is not None else None, op=cap.op,
                action=step.action if step else None, reason=(step.safe.get("reason") if step else None),
                changes=changes, actor_id=actor_id, actor_kind=kind, correlation_id=uow.ctx.correlation_id))

    @staticmethod
    def _entries(cap: Capture) -> list[dict[str, Any]]:
        columns = {c.key: c.columns[0] for c in _columns(cap.obj)}
        out: list[dict[str, Any]] = []
        for name in sorted(set(cap.old) | set(cap.new)):
            col = columns.get(name)
            if col is None:
                continue
            old, new = cap.old.get(name), cap.new.get(name)
            if cap.op == "update" and canonical(old) == canonical(new):
                continue  # changed and changed back in one unit of work
            entry: dict[str, Any] = {"f": name, "k": str(col.info.get("kind") or _kind(new if new is not None else old))}
            if is_masked(col):
                entry["c"] = True
            else:
                if cap.op != "create":
                    _side(entry, "o", old)
                if cap.op != "delete":
                    _side(entry, "n", new)
            out.append(entry)
        return out
