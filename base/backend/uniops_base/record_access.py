"""Reading a record by (type, id) — the RecordChild read contract (design F0.4, §13 C1).

Whatever is read *about* a record — its files, its history, its links, later its messages and followers — is read through
`RecordAccess.may_read(uow, key, record_id)` first. It answers the record's root, or refuses:

- the person lacks a type's read permission — the record's own or any of its parents' (`parent=`): 403
  `PermissionDenied`, as for any operation; it says nothing about one record;
- the row is not there, a parent it names is not there, or the scope hook (`visible`) hides one of them: 404
  `entity.not_found` — one answer, the same bytes for a hidden record as for a missing one.

A child is reached from its parent through `parent_key` (one select per hop, at most `MAX_DEPTH`; a record hidden higher
up costs more selects than a missing one — accepted). A virtual record type (one key, many rows) is the set of rows with
that key: visible when one of them is.

`visible(uow, rt, keys)` (it must not raise: it answers the visible keys) is data scope: by default `in_scope`, the data
filter's Specification for the type (platform/data_filter.py) — the same condition the session adds to every statement,
here asked of the keys. The rows the contract reads come through that filtered session already; each loaded row is also
checked on the Python side (`admitted`), for a row the identity map held. With today's policy (unrestricted) every key
is visible and no statement is added: the contract changes no answer.

`may_write` is the same contract for a write (the type's write and its parents' read). `may_see` is the row part only —
the row and its parents there and visible, else the one 404 — for a route whose permission is its own (a settle, a
reveal, an amend …): it checks no function permission, so no route's 403 changes.
"""
from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from sqlalchemy import select

from uniops_base.authorization import PermissionDenied, authorize
from uniops_base.data_filter import REFUSALS, RowRefused, admitted, spec_for
from uniops_base.errors import NotFound
from uniops_base.records import MAX_DEPTH, RECORD_TYPES, RecordType, parent_target
from uniops_base.registry import Registry

Visible = Callable[[Any, RecordType, list[Any]], Awaitable[set[Any]]]


async def unrestricted(uow: Any, rt: RecordType, keys: list[Any]) -> set[Any]:  # noqa: ARG001
    """Every key is visible (a test's hook; the default is `in_scope`)."""
    return set(keys)


async def in_scope(uow: Any, rt: RecordType, keys: list[Any]) -> set[Any]:
    """The keys the data filter's scope admits for this unit's person: no rule for the type → every key, no statement."""
    spec = spec_for(uow.session, rt.model)
    if spec is None or not keys:
        return set(keys)
    # the model's attribute (an ORM entity): this SELECT names its class, so CORE_BYPASS admits it (the spec is
    # also the criterion's; said here too, so the hook never depends on the filter being on)
    column = rt.model.__mapper__.get_property_by_column(rt.model.__mapper__.columns[rt.key_field]).class_attribute
    return set((await uow.session.execute(
        select(column).where(column.in_(list(keys)), spec.where(rt.model)))).scalars())


_AS = {"int": int, "str": str, "uuid": lambda v: v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))}


def _as_key(rt: RecordType, value: Any, by_pk: bool) -> Any:
    """`value` as the type of the column it is compared with (`id_type`, or the primary key's own type): a value of
    another type names no row (a 404, never a database error)."""
    kind = rt.id_type
    if by_pk:
        (pk,) = rt.model.__table__.primary_key.columns
        py = pk.type.python_type
        kind = "int" if issubclass(py, int) else "uuid" if issubclass(py, uuid.UUID) else "str"
    try:
        return _AS[kind](value)
    except (TypeError, ValueError):
        return None


class RecordAccess:
    def __init__(self, types: Registry[str, RecordType] = RECORD_TYPES, *, visible: Visible = in_scope) -> None:
        self.types = types
        self.visible = visible

    def chain(self, key: str) -> list[RecordType]:
        """The record type and its parents, the type first. Unknown → KeyError."""
        out = [self.types.get(key)]
        while out[-1].parent is not None:
            if len(out) >= MAX_DEPTH:
                raise ValueError(f"{key}: parent chain longer than {MAX_DEPTH}")
            out.append(self.types.get(out[-1].parent))
        return out

    async def may_read(self, uow: Any, key: str, record_id: Any, *, by_pk: bool = False) -> tuple[RecordType, Any]:
        """The record's root type and row (a virtual root: its visible rows), or refused (see the module).
        `record_id` is the type's key_field value; `by_pk`: its primary key (a route's /{id})."""
        return await self._check(uow, key, record_id, own=lambda rt: rt.read, by_pk=by_pk)

    async def may_write(self, uow: Any, key: str, record_id: Any, *, by_pk: bool = False) -> tuple[RecordType, Any]:
        """As `may_read`, with the record type's write permission in place of its read (its parents': read); a
        read-only type (write=None) is refused."""
        return await self._check(uow, key, record_id, own=lambda rt: rt.write, by_pk=by_pk, write=True)

    async def may_see(self, uow: Any, key: str, record_id: Any, *, by_pk: bool = False,
                      for_write: bool = False) -> tuple[RecordType, Any]:
        """The row part of the contract only: the record and its parents there and visible, else the one 404. For a route
        guarded by a permission of its own — it checks none, so the route's 403 stays what it was. `for_write`: the
        route changes the record — the root row must also be one the person may change (P1.2 §3.3: a 403
        `data_rule.write_denied` for a row they see but may not edit)."""
        return await self._check(uow, key, record_id, own=None, by_pk=by_pk, write=for_write)

    async def _check(self, uow: Any, key: str, record_id: Any, *, own: Callable[[RecordType], str | None] | None,
                     by_pk: bool, write: bool = False) -> tuple[RecordType, Any]:
        try:
            chain = self.chain(key)  # a chain longer than MAX_DEPTH raises ValueError: a mistake in the declarations
        except LookupError:
            raise NotFound(key, record_id) from None

        def hidden() -> NotFound:  # the one answer for every row-level refusal, whichever level it was
            return NotFound(chain[0].model.__name__, record_id)

        for i, rt in enumerate(chain if own is not None else []):  # function permissions first: nothing about the row
            perm = own(rt) if i == 0 else rt.read
            if perm is None:  # a read-only type: nobody writes it, whichever record
                raise PermissionDenied(f"{rt.key} (read-only)", uow.actor)
            await authorize(uow, perm)
        rt, rows = chain[0], None
        value = _as_key(rt, record_id, by_pk and not rt.virtual)
        if value is None:
            raise hidden()
        for i, rt in enumerate(chain):
            if i > 0:
                target = parent_target(chain[i - 1], rt)
                if target is None:  # an undeclared hop (startup validation refuses one): fail closed, never a 500
                    raise hidden()
                column = rt.model.__table__.c[target]
            elif by_pk and not rt.virtual:
                (column,) = rt.model.__table__.primary_key.columns
            else:
                column = rt.model.__mapper__.columns[rt.key_field]
            found = [r for r in (await uow.session.execute(select(rt.model).where(column == value))).scalars()
                     if admitted(uow.session, r)]  # the statement is filtered; the identity map's row is checked here
            if not found or (not rt.virtual and len(found) != 1):
                raise hidden()
            keys = [getattr(r, rt.key_field) for r in found]
            seen = await self.visible(uow, rt, keys)
            rows = [r for r, k in zip(found, keys, strict=True) if k in seen]
            if not rows:
                raise hidden()
            if rt.parent is not None:
                # One parent for the visible rows: a non-virtual type has one row; a virtual one (one key, several rows)
                # names its parent through each row, and those must agree — rows of one key under different parents are
                # not one record, so it is refused (fail closed) rather than judged by one of them.
                parents = {getattr(r, rt.parent_key) for r in rows}
                if len(parents) != 1 or None in parents:
                    raise hidden()
                (value,) = parents
        if write:  # seen; the root (the record, or the parent a child follows) must be one the write cell admits
            spec = spec_for(uow.session, rt.model, "write")
            if spec is not None and not all(spec.admits(r) for r in rows):
                raise RowRefused("data_rule.write_denied", REFUSALS["write_denied"],
                                 {"record_type": chain[0].key, "id": record_id})
        return rt, (rows if rt.virtual else rows[0])

    async def visible_ids(self, uow: Any, key: str, keys: Iterable[Any]) -> set[Any]:
        """Of `keys` (the type's key_field values), those this person may see — for a list that joins records by key.
        Only the scope hook: the caller has checked the type's read."""
        return await self.visible(uow, self.types.get(key), list(keys))


RECORD_ACCESS = RecordAccess()
