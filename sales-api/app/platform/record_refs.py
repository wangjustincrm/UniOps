"""Columns that name a record of any type (design F0.4): what each stored value means.

A table that points at "some record" keeps a type and an id: a file's link (`entity_type` 'order'), an audit row and an
outbox row (the table's name, 'shop_orders'). Those stored values are older than the record-type keys and are never
rewritten (no migration): the module declares, per column, how a value maps to a record type —

    RECORD_REFS.register("shop_links.entity_type", StoredRef("shop_links", "entity_type", ALIAS,
                                                            aliases={"order": "shop.order"}))
    RECORD_REFS.register("shop_audit.entity", StoredRef("shop_audit", "entity", TABLE))

- ALIAS: a fixed word per record type (`aliases`);
- TABLE: the record type's table name (`model.__table__.name`), so a table must belong to one record type only.

`record_type_for` answers a value, or None for a table that is not a record (an audit row of a settings table); a value
that is neither is an error. The module's tests hold every such column declared and every value its code writes mapped.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from app.platform.records import RecordType
from app.platform.registry import Registry

ALIAS = "alias"
TABLE = "table"


@dataclass(frozen=True)
class StoredRef:
    table: str
    column: str
    kind: str  # ALIAS | TABLE
    aliases: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.kind not in (ALIAS, TABLE):
            raise ValueError(f"{self.table}.{self.column}: kind {self.kind!r} is not {ALIAS!r} or {TABLE!r}")
        if (self.kind == ALIAS) != bool(self.aliases):
            raise ValueError(f"{self.table}.{self.column}: aliases go with kind {ALIAS!r}, and only there")


RECORD_REFS: Registry[str, StoredRef] = Registry("record references")


def tables_of(types: Iterable[RecordType]) -> dict[str, RecordType]:
    """Table name → its record type (virtual types have no table). Two record types on one table is a mistake: a
    TABLE value would name either."""
    out: dict[str, RecordType] = {}
    for t in types:
        if t.virtual:
            continue
        name = t.model.__table__.name
        if name in out:
            raise ValueError(f"table {name!r} is both {out[name].key} and {t.key}")
        out[name] = t
    return out


def record_type_for(ref: StoredRef, value: str, types: Iterable[RecordType],
                    not_records: Iterable[str] = ()) -> RecordType | None:
    """The record type a stored value names. None: a TABLE value naming a table listed in `not_records`. Any other
    value that names no record type raises (KeyError)."""
    types = list(types)
    if ref.kind == ALIAS:
        key = ref.aliases.get(value)
        by_key = {t.key: t for t in types}
        if key is None or key not in by_key:
            raise KeyError(f"{ref.table}.{ref.column}: {value!r} names no record type")
        return by_key[key]
    rt = tables_of(types).get(value)
    if rt is None and value not in set(not_records):
        raise KeyError(f"{ref.table}.{ref.column}: table {value!r} is neither a record type's nor listed as not one")
    return rt


def alias_of(ref: StoredRef, key: str) -> str:
    """The stored word for a record type key (ALIAS columns): the way back, for writers and readers."""
    for word, k in ref.aliases.items():
        if k == key:
            return word
    raise KeyError(f"{ref.table}.{ref.column}: no stored word for {key!r}")
