"""Reading a record's change history (contract §11 ``GET {rt}/{id}/history``): newest first, keyset paging.

The history is read like the record: whoever may read the record (permission and visibility) reads its history,
and nobody else. A document's history includes its lines' changes. Names are resolved now (no names in evidence).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from platform_core.auditing import ChangeSet
from platform_core.kernel import BusinessError
from platform_core.records import Instant, WireModel, wire_name

MAX_SIZE = 100
DEFAULT_SIZE = 20


class ChangeOut(WireModel):
    field: str
    old: Any = None
    new: Any = None
    masked: bool = False
    truncated: bool = False
    sha256: str | None = None


class PartRefOut(WireModel):
    """The line a change was made to."""

    resource: str
    id: str
    line_no: int | None = None


class ChangeSetOut(WireModel):
    id: str
    op: str
    action: str | None = None
    reason: str | None = None
    actor_name: str | None = None
    created_at: Instant
    part: PartRefOut | None = None
    changes: list[ChangeOut]


def page_args(after: str | None, size: str | None) -> tuple[int | None, int]:
    """``after`` is the last ``id`` of the previous page; ``size`` 1–100 (default 20). Bad values → 422."""
    try:
        cursor = int(after) if after not in (None, "") else None
        n = int(size) if size not in (None, "") else DEFAULT_SIZE
    except ValueError:
        raise BusinessError("query.value_invalid") from None
    if n < 1 or n > MAX_SIZE or (cursor is not None and cursor < 1):
        raise BusinessError("query.value_invalid")
    return cursor, n


def _change(entry: dict[str, Any]) -> ChangeOut:
    hidden = bool(entry.get("c"))
    return ChangeOut(field=wire_name(entry["f"]), old=None if hidden else entry.get("o"),
                     new=None if hidden else entry.get("n"), masked=hidden, truncated=bool(entry.get("t")),
                     sha256=entry.get("nh") or entry.get("oh"))


async def read_history(session: Any, user_names: Any, root_type: str, root_id: str, after: int | None,
                       size: int) -> tuple[list[ChangeSetOut], str | None]:
    query = select(ChangeSet).where(ChangeSet.root_type == root_type, ChangeSet.root_id == root_id)
    if after is not None:
        query = query.where(ChangeSet.id < after)
    rows = list((await session.execute(query.order_by(ChangeSet.id.desc()).limit(size + 1))).scalars())
    more = len(rows) > size
    rows = rows[:size]
    names = await user_names([r.actor_id for r in rows if r.actor_id]) if rows else {}
    out = [ChangeSetOut(
        id=str(r.id), op=r.op, action=r.action, reason=r.reason, actor_name=names.get(r.actor_id or ""),
        created_at=r.created_at,
        part=PartRefOut(resource=r.record_type, id=r.record_id, line_no=r.part_no) if r.record_type != root_type else None,
        changes=[_change(e) for e in r.changes]) for r in rows]
    return out, (str(rows[-1].id) if more else None)
