"""Record types (design F0.1, user 2026-11-27: "a mechanism for any entity by adding a parent class").

A *record* is an entity the platform can name, link, guard and later discuss, follow, put in a tree or
restrict: it inherits `Record` and declares itself once, in its class line —

    class Order(Record, Audited, Versioned, Base,
                record_type="shop.order", label="Order", read="shop.read", write="shop.order.operate"):

    class OrderLine(Record, Audited, Base, record_type="shop.order_line", label="Order line",
                    read="shop.read", write="shop.order.operate", parent="shop.order"):

The class line registers a `RecordType` in `RECORD_TYPES` (key → type). The key is `<module>.<name>`, stable
and never the table name: other tables point at a record by `record_type` + `record_id`, so a key is never
renamed. `parent` makes a child record: its access follows the parent's (F0.4). `key_field` is what names
the record in a link (an item by `item_code`, a lot by its lot); `id_type` is that field's type.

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

from sqlalchemy.orm import configure_mappers

from app.platform.registry import Registry

KEY = re.compile(r"[a-z][a-z0-9]*\.[a-z][a-z0-9_]*")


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

    @property
    def is_child(self) -> bool:
        return self.parent is not None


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
                          key_field: str = "id", **kw: Any) -> None:
        caps = _capabilities_of(cls)
        cap_kw: dict[type[Capability], dict[str, Any]] = {}
        for cap in caps:
            cap_kw[cap] = {k: kw.pop(k) for k in cap.kwargs if k in kw}
        if record_type is None:
            stray = {k for c in cap_kw.values() for k in c} | {
                k for k, v in (("label", label), ("read", read), ("write", write), ("parent", parent)) if v}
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
            raise ValueError(f"{cls.__name__}: record type {record_type!r} is its own parent")

        super().__init_subclass__(**kw)  # the declarative base maps the class here
        if cls.__dict__.get("__mapper__") is None:
            raise TypeError(f"{cls.__name__}: a record type must be a mapped class (put the declarative Base last)")

        id_type = _id_type(cls, key_field)
        capabilities = {cap.capability: cap.configure(cls, **cap_kw[cap]) for cap in caps}
        rt = RecordType(key=record_type, model=cls, label=label, read=read, write=write, parent=parent,
                        key_field=key_field, id_type=id_type, capabilities=MappingProxyType(capabilities))
        cls.__record_registry__.register(record_type, rt)
        cls.__record_type__ = rt
        if caps:
            _PENDING.append((cls.__record_registry__, rt, caps))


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


def validate_record_types(types: Iterable[RecordType], known_permissions: Iterable[str]) -> list[str]:
    """Every problem of a set of record types, in words (empty: all fine): a permission that is not known,
    a parent that is not a record type, a parent chain that comes back to itself."""
    types = list(types)
    known = set(known_permissions)
    by_key = {t.key: t for t in types}
    problems: list[str] = []
    for t in types:
        for what, perm in (("read", t.read), ("write", t.write)):
            if perm is not None and perm not in known:
                problems.append(f"{t.key}: {what} permission {perm!r} is not a known permission")
        if t.parent is not None and t.parent not in by_key:
            problems.append(f"{t.key}: parent {t.parent!r} is not a record type")
    for t in types:
        seen = [t.key]
        p = t.parent
        while p is not None and p in by_key:
            if p in seen:
                problems.append(f"{t.key}: parent chain {' → '.join(seen + [p])} is a cycle")
                break
            seen.append(p)
            p = by_key[p].parent
    return problems


def record_types_of(registry: Registry[str, RecordType] = RECORD_TYPES) -> list[RecordType]:
    return [registry.get(k) for k in registry.keys()]


def record_type_of(model: type) -> RecordType | None:
    """The model's own record type (not one inherited from a base)."""
    rt = model.__dict__.get("__record_type__")
    return rt if isinstance(rt, RecordType) else None
