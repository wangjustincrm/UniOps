"""Deleting a record for good (permission-keys.md §2, option A, 2026-12-27): opt-in per record type, under a key of
its own that nobody holds until an administrator gives it.

    class Contact(Record, ..., read=READ, write=MANAGE, delete=DELETE): ...   # DELETE: a child of MANAGE

The type's list then has a record action "delete" (Resource.action_registry adds it), run by the action engine like any
other: the key for the whole request (403), a record the person cannot see is "not found", one record at a time in a
savepoint of its own, a dry run first. Each record's check, before anything is removed:
- the "delete" data rule admits it (the flush checks the same again);
- nothing points at it: a module's references (tasks, a received file's links: `use_references`, set by BaseApp from
  ModuleDef.references) and the list's own record files. Else skipped, code `entity.referenced`, saying what points
  at it, so the confirm step says so before anyone confirms.

Deactivating stays on the write key: this is a new power, not a split of an old one, so no grant is copied and no
migration is needed. The audit trail keeps the row as it was (its reason "delete"), masked where the model says so."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from uniops_base.bulk_actions import Action
from uniops_base.data_filter import REFUSALS, integrity, spec_for
from uniops_base.errors import BusinessError
from uniops_base.records import RecordType

DELETE = "delete"  # the action's id


@dataclass(frozen=True)
class Reference:
    """A table whose rows name a record of any type: `type_column` holds the record type's key, `key_column` its id."""
    one: str     # "task"
    many: str    # "tasks"
    model: type
    type_column: str = "record_type"
    key_column: str = "record_key"


_references: tuple[Reference, ...] = ()


def use_references(refs: Iterable[Reference]) -> None:
    """Set by BaseApp from its modules (every build: two apps in a row never share them)."""
    global _references
    _references = tuple(refs)


def references() -> tuple[Reference, ...]:
    return _references


async def pointing_at(session: Any, rt: RecordType, key: Any, extra: Sequence[Reference] = ()) -> list[str]:
    """What points at this record, in words ("2 tasks"), one count per table that names records: every row, whatever
    the person may see (a task they cannot read still points at it), so only counts, never what the rows say."""
    out = []
    for ref in (*_references, *extra):
        m = ref.model
        with integrity(session, "a row the person cannot see still points at the record"):
            n = await session.scalar(select(func.count()).select_from(m).where(
                getattr(m, ref.type_column) == rt.key, getattr(m, ref.key_column) == str(key)))
        if n:
            out.append(f"{n} {ref.one if n == 1 else ref.many}")
    return out


def delete_action(rt: RecordType, extra: Sequence[Reference] = ()) -> Action:
    """The record action "delete" of a type that declares a delete key. `extra`: the list's own record files."""
    label = rt.label.lower()

    async def check(uow: Any, record: Any) -> BusinessError | None:
        spec = spec_for(uow.session, rt.model, "delete")
        if spec is not None and not spec.admits(record):
            return BusinessError("data_rule.delete_denied", REFUSALS["delete_denied"])
        what = await pointing_at(uow.session, rt, getattr(record, rt.key_field), extra)
        if what:
            verb = "points" if len(what) == 1 and what[0].startswith("1 ") else "point"
            return BusinessError("entity.referenced", f"{' and '.join(what)} {verb} at this {label}: it cannot be deleted",
                                 {"references": what})
        return None

    async def run(uow: Any, record: Any, data: Any, ctx: Any) -> None:  # noqa: ARG001
        uow.set_reason("delete")
        try:
            async with uow.session.begin_nested():
                await uow.session.delete(record)
                await uow.session.flush()
        except IntegrityError as e:  # a row of another table points at it with a foreign key
            raise BusinessError("entity.referenced", f"other records point at this {label}: it cannot be deleted") from e
        ctx.leaves_sight = True

    return Action(DELETE, permission=rt.delete, run=run, check=check, label="Delete", context=True,
                  confirm=f"The {label} is deleted for good. Its history stays in the audit log.")
