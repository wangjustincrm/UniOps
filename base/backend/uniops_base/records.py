"""Record types (design F0.1, user 2026-11-27: "a mechanism for any entity by adding a parent class").

A *record* is an entity the platform can name, link, guard and later discuss, follow, put in a tree or
restrict: it inherits `Record` and declares itself once, in its class line —

    class Order(Record, Audited, Versioned, Base,
                record_type="shop.order", label="Order", read="shop.read", write="shop.order.operate"):

    class OrderLine(Record, Audited, Base, record_type="shop.order_line", label="Order line",
                    read="shop.read", write="shop.order.operate", parent="shop.order"):

The class line registers a `RecordType` in `RECORD_TYPES` (key → type). The key is `<module>.<name>`, stable
and never the table name: other tables point at a record by `record_type` + `record_id`, so a key is never
renamed. `parent` makes a child record: its access follows the parent's (record_access.py); `parent_key` is the
child's column that names its parent — a foreign key to the parent's primary key or `key_field`, taken from
`__part_of__` when the model has one (and then the two must agree). `key_field` is what names the record in a link (an
item by `item_code`, a lot by its lot); `id_type` is that field's type. `title` is the column that names one record
to a person (the audit log's Record column; a field hidden from them shows "#<id>"). A record type on a select
instead of a table (`virtual`) is never flushed, and its key may name several rows.

Bases go in this order (the convention; only the keywords are enforced): `Record` and its capabilities
first, the data mixins (`Audited`, `Versioned`, …) next, the declarative `Base` last. `Record` takes its own class keywords before the declarative base sees
them; a class that passes `record_type=` without inheriting `Record` fails at once (Python refuses the
keyword).

Capabilities (`Capability`) are mixins that add behaviour to a record type — a state machine, a workflow,
a tree. Each one names its class keywords; `Record` hands them to its `configure` right after the class is
mapped, and keeps what it returns in `RecordType.capabilities[<name>]`. At that moment other models may not
be defined yet: `configure` reads columns only through `cls.__mapper__.columns` (never `inspect(cls).attrs`
or relationships, which configure every mapper). What needs relationships goes in `finalize`: the module
calls `finalize_record_types()` once, after importing all its models; it configures the mappers and runs
each pending `finalize` (a failing one stays pending and is raised again on the next call).

What a record type's permissions are is the module's business: `validate_record_types` takes the known
permission keys from its caller (the platform names no module's permissions).
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar

from sqlalchemy import Table
from sqlalchemy.orm import configure_mappers

from uniops_base.registry import Registry

KEY = re.compile(r"[a-z][a-z0-9]*\.[a-z][a-z0-9_]*")
MAX_DEPTH = 5  # a record and its parents: a longer chain is a mistake (and a cycle in the data cannot loop)


@dataclass(frozen=True)
class RecordType:
    key: str
    model: type
    label: str
    read: str
    write: str | None  # None: read-only (a read model, or records nobody edits)
    parent: str | None = None
    key_field: str = "id"
    id_type: str = "int"  # "int" | "str" | "uuid": the type of key_field
    capabilities: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    parent_key: str | None = None  # a child's column that names its parent (a foreign key to the parent's key)
    title: str | None = None  # the column that names one record to a person (a contact's name); None: "#<id>"
    # its own key for deleting a record for good (deletion.py), a child of `write`; None: it cannot be deleted
    delete: str | None = None

    @property
    def is_child(self) -> bool:
        return self.parent is not None

    @property
    def virtual(self) -> bool:
        """A read model (its `__table__` is a select): never flushed, and its key may name
        several rows — it is resolved as the set of rows with that key, never by `session.get`."""
        return not isinstance(self.model.__table__, Table)


RECORD_TYPES: Registry[str, RecordType] = Registry("record types")


class Capability:
    """A mixin that adds behaviour to a record type. Subclasses set `capability` (its name in
    `RecordType.capabilities`) and `kwargs` (the class keywords it takes), and implement `configure`."""

    capability: ClassVar[str] = ""
    kwargs: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def configure(cls, model: type, **kw: Any) -> Any:
        """At class creation, after mapping: check `model` (columns via `model.__mapper__.columns` only)
        and return what the record type keeps for this capability."""
        return MappingProxyType(dict(kw))

    @classmethod
    def finalize(cls, model: type, record_type: RecordType) -> None:
        """From `finalize_record_types()`, once all mappers are configured (relationships resolved). Optional.
        Must be idempotent: when another capability of the same record type fails, the entry stays pending
        and this one runs again on the next call."""


def _id_type(model: type, key_field: str) -> str:
    try:
        column = model.__mapper__.columns[key_field]
    except KeyError:
        raise TypeError(f"{model.__name__}: key_field {key_field!r} is not a column") from None
    try:
        py = column.type.python_type
    except NotImplementedError:
        py = None
    if py is bool:
        py = None
    for kind, types in (("int", int), ("uuid", uuid.UUID), ("str", str)):
        if py is not None and issubclass(py, types):
            return kind
    raise TypeError(f"{model.__name__}: key_field {key_field!r} must be an integer, text or uuid column")


def _capabilities_of(cls: type) -> list[type[Capability]]:
    """The capability mixins among cls's bases: a class that names `capability` itself (a record class
    inherits the name from its mixin and is not one). One per name."""
    found: dict[str, type[Capability]] = {}
    for base in cls.__mro__:
        if issubclass(base, Capability) and base.__dict__.get("capability"):
            found.setdefault(base.capability, base)
    return list(found.values())


class Record:
    """The root of every record type (see the module docstring)."""

    __record_type__: ClassVar[RecordType]
    # Where the class line registers. Tests give a throwaway root a registry of its own.
    __record_registry__: ClassVar[Registry[str, RecordType]] = RECORD_TYPES

    def __init_subclass__(cls, *, record_type: str | None = None, label: str | None = None,
                          read: str | None = None, write: str | None = None, parent: str | None = None,
                          parent_key: str | None = None, key_field: str = "id", title: str | None = None,
                          delete: str | None = None, **kw: Any) -> None:
        caps = _capabilities_of(cls)
        cap_kw: dict[type[Capability], dict[str, Any]] = {}
        for cap in caps:
            cap_kw[cap] = {k: kw.pop(k) for k in cap.kwargs if k in kw}
        if record_type is None:
            stray = {k for c in cap_kw.values() for k in c} | {
                k for k, v in (("label", label), ("read", read), ("write", write), ("parent", parent),
                               ("parent_key", parent_key), ("title", title), ("delete", delete)) if v}
            if key_field != "id":
                stray.add("key_field")
            if stray:
                raise TypeError(f"{cls.__name__}: record keywords {sorted(stray)} without record_type=")
            super().__init_subclass__(**kw)
            return

        if not KEY.fullmatch(record_type):
            raise ValueError(f"{cls.__name__}: record_type {record_type!r} is not '<module>.<name>' (lower case)")
        if not label:
            raise ValueError(f"{cls.__name__}: record type {record_type!r} needs a label")
        if not read:
            raise ValueError(f"{cls.__name__}: record type {record_type!r} needs a read permission")
        if parent is not None and not KEY.fullmatch(parent):
            raise ValueError(f"{cls.__name__}: parent {parent!r} is not '<module>.<name>'")
        if parent == record_type:
            raise ValueError(f"{cls.__name__}: record type {record_type!r} is its own parent (a tree of one type is `Hierarchical`, app/platform/tree.py)")
        if parent_key is not None and parent is None:
            raise ValueError(f"{cls.__name__}: parent_key {parent_key!r} without parent=")
        if delete is not None and write is None:
            raise ValueError(f"{cls.__name__}: a delete key ({delete!r}) needs a write key: it is the write key's child")

        super().__init_subclass__(**kw)  # the declarative base maps the class here
        if cls.__dict__.get("__mapper__") is None:
            raise TypeError(f"{cls.__name__}: a record type must be a mapped class (put the declarative Base last)")

        id_type = _id_type(cls, key_field)
        if parent is not None:
            parent_key = parent_key or _part_fk(cls)
            if parent_key is None:
                raise TypeError(f"{cls.__name__}: a child record names its parent's column: parent_key= (or __part_of__)")
            if parent_key not in cls.__mapper__.columns:
                raise TypeError(f"{cls.__name__}: parent_key {parent_key!r} is not a column")
        if title is not None and title not in cls.__mapper__.columns:
            raise TypeError(f"{cls.__name__}: title {title!r} is not a column")
        capabilities = {cap.capability: cap.configure(cls, **cap_kw[cap]) for cap in caps}
        rt = RecordType(key=record_type, model=cls, label=label, read=read, write=write, parent=parent,
                        key_field=key_field, id_type=id_type, capabilities=MappingProxyType(capabilities),
                        parent_key=parent_key, title=title, delete=delete)
        cls.__record_registry__.register(record_type, rt)
        cls.__record_type__ = rt
        if caps:
            _PENDING.append((cls.__record_registry__, rt, caps))


def _part_fk(cls: type) -> str | None:
    part = getattr(cls, "__part_of__", None)
    return getattr(part, "fk", None)


def parent_target(child: RecordType, parent: RecordType) -> str | None:
    """The parent's column that the child's `parent_key` points at (its foreign key's target), if it is the parent's
    primary key or `key_field` — else None."""
    column = child.model.__mapper__.columns.get(child.parent_key) if child.parent_key else None
    if column is None or not hasattr(parent.model, "__mapper__"):
        return None
    table = parent.model.__table__
    allowed = {c.name for c in table.primary_key.columns} | {parent.model.__mapper__.columns[parent.key_field].name}
    for fk in column.foreign_keys:
        if fk.column.table is table and fk.column.name in allowed:
            return fk.column.name
    return None


# Record types whose capabilities still wait for finalize: (registry, record type, capabilities).
_PENDING: list[tuple[Registry[str, RecordType], RecordType, list[type[Capability]]]] = []


def finalize_record_types(registry: Registry[str, RecordType] = RECORD_TYPES) -> None:
    """Configure the mappers, then run each pending capability `finalize` of `registry`'s record types. An
    entry leaves the queue only when all its capabilities finalized; a failure is raised, and raised again
    on the next call. Other registries' entries are left alone."""
    configure_mappers()
    for entry in [e for e in _PENDING if e[0] is registry]:
        _reg, rt, caps = entry
        for cap in caps:
            cap.finalize(rt.model, rt)
        _PENDING.remove(entry)


def pending_finalize(registry: Registry[str, RecordType] = RECORD_TYPES) -> list[str]:
    """The keys of `registry`'s record types still waiting for finalize."""
    return [rt.key for reg, rt, _caps in _PENDING if reg is registry]


def validate_record_types(types: Iterable[RecordType], known_permissions: Iterable[str],
                          parents: Mapping[str, str | None] | None = None) -> list[str]:
    """Every problem of a set of record types, in words (empty: all fine): a permission that is not known,
    a parent that is not a record type, a parent chain that comes back to itself or is longer than MAX_DEPTH, a child
    whose `parent_key` is not a foreign key to its parent's key, a part (`__part_of__`) whose record parent says
    otherwise; a delete key whose parent (`parents`: each key's) is not the type's write key."""
    types = list(types)
    known = set(known_permissions)
    by_key = {t.key: t for t in types}
    problems: list[str] = []
    for t in types:
        for what, perm in (("read", t.read), ("write", t.write), ("delete", t.delete)):
            if perm is not None and perm not in known:
                problems.append(f"{t.key}: {what} permission {perm!r} is not a known permission")
        if t.delete is not None and t.delete in known and parents is not None and parents.get(t.delete) != t.write:
            problems.append(f"{t.key}: delete permission {t.delete!r} must be a child of its write key {t.write!r}")
        if t.parent is not None and t.parent not in by_key:
            problems.append(f"{t.key}: parent {t.parent!r} is not a record type")
        mapped = hasattr(t.model, "__mapper__")  # a type built by hand (a test of permissions or parents) has no columns
        if mapped and t.parent in by_key and parent_target(t, by_key[t.parent]) is None:
            problems.append(f"{t.key}: parent_key {t.parent_key!r} is not a foreign key to {t.parent}'s key")
        part = getattr(t.model, "__part_of__", None) if mapped else None
        if part is not None:
            root = record_type_of(part.root)
            target = parent_target(t, by_key[t.parent]) if t.parent in by_key else None
            if root is None or root.key != t.parent or part.fk != t.parent_key or (target is not None and target != part.key):
                problems.append(f"{t.key}: __part_of__ ({part.root.__name__}.{part.fk}) and parent= "
                                f"({t.parent}.{t.parent_key}) disagree")
    for t in types:
        seen = [t.key]
        p = t.parent
        while p is not None and p in by_key:
            if p in seen:
                problems.append(f"{t.key}: parent chain {' → '.join(seen + [p])} is a cycle")
                break
            seen.append(p)
            p = by_key[p].parent
        if len(seen) > MAX_DEPTH:
            problems.append(f"{t.key}: parent chain {' → '.join(seen)} is longer than {MAX_DEPTH}")
    return problems


def record_types_of(registry: Registry[str, RecordType] = RECORD_TYPES) -> list[RecordType]:
    return [registry.get(k) for k in registry.keys()]


def record_type_of(model: type) -> RecordType | None:
    """The model's own record type (not one inherited from a base)."""
    rt = model.__dict__.get("__record_type__")
    return rt if isinstance(rt, RecordType) else None
