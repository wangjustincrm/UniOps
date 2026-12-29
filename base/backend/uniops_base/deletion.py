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

from uniops_base.authorization import may
from uniops_base.bulk_actions import Action
from uniops_base.data_filter import REFUSALS, integrity, spec_for
from uniops_base.errors import BusinessError
from uniops_base.records import RecordType, record_type_of

DELETE = "delete"  # the action's id


@dataclass(frozen=True)
class Reference:
    """A table whose rows name a record of any type: `type_column` holds the record type's key, `key_column` its id."""
    one: str     # "task"
    many: str    # "tasks"
    model: type
    type_column: str = "record_type"
    key_column: str = "record_key"
    # the key that lets a person read these rows, where they are no record type of their own (a received file's link:
    # files.read); a record type's own read chain otherwise; None for neither (the record's own files: read with it)
    read: str | None = None


_references: tuple[Reference, ...] = ()


def use_references(refs: Iterable[Reference]) -> None:
    """Set by BaseApp from its modules (every build: two apps in a row never share them)."""
    global _references
    _references = tuple(refs)


def references() -> tuple[Reference, ...]:
    return _references


async def _may_read(uow: Any, ref: Reference) -> bool:
    own = record_type_of(ref.model)
    if own is not None:  # the type's read and its parents' (the record's read contract)
        chain = []
        while own is not None:
            chain.append(own.read)
            own = own.model.__record_registry__.get(own.parent) if own.parent is not None else None
        return all([await may(uow, k) for k in chain])
    return ref.read is None or await may(uow, ref.read)


async def pointing_at(uow: Any, rt: RecordType, key: Any, extra: Sequence[Reference] = ()) -> list[str]:
    """What points at this record, in words, one per table that names records. Every row counts, whatever the person
    may see (a task they cannot read still points at it): `integrity` decides. The words say a number only when the
    person may read every one of those rows, by the read key and by their data rules ("2 tasks"); else only that
    there are some ("at least one task": not "a task", which would say one), never how many or what."""
    out = []
    for ref in (*_references, *extra):
        m = ref.model
        count = select(func.count()).select_from(m).where(
            getattr(m, ref.type_column) == rt.key, getattr(m, ref.key_column) == str(key))
        with integrity(uow.session, "a row the person cannot see still points at the record"):
            n = await uow.session.scalar(count)
        if not n:
            continue
        # a number only when the person may read every one of them: the read key, and their data rules (the count
        # again with the filter on); else that there are some, never how many
        if await _may_read(uow, ref) and await uow.session.scalar(count) == n:
            out.append(f"{n} {ref.one if n == 1 else ref.many}")
        else:
            out.append(f"at least one {ref.one}")
    return out


def delete_action(rt: RecordType, extra: Sequence[Reference] = ()) -> Action:
    """The record action "delete" of a type that declares a delete key. `extra`: the list's own record files."""
    label = rt.label.lower()

    async def check(uow: Any, record: Any) -> BusinessError | None:
        spec = spec_for(uow.session, rt.model, "delete")
        if spec is not None and not spec.admits(record):
            return BusinessError("data_rule.delete_denied", REFUSALS["delete_denied"])
        what = await pointing_at(uow, rt, getattr(record, rt.key_field), extra)
        if what:
            one = len(what) == 1 and (what[0].startswith("1 ") or not what[0][0].isdigit())  # "1 task", "at least one task"
            verb = "points" if one else "point"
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
