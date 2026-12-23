"""Record types and references (user 2026-11-27).

A record with a page of its own (an order, an item, a lot) is a *record type*; the service of its list says so
(`record_type = "<module>.item"`). A list field that names such a record declares a `Ref` (`Repository.refs`),
sent in /meta, so every client turns it into a link without code of its own.

The record types themselves are the ones of `records.py` (`RECORD_TYPES`, declared in the models' class lines):
a type here is its key there (`<module>.<name>`), and this module only adds which list service shows it.

"May read" has one source: the record type's `read` (records.py). The list, the record's page and every link
to it decide from that same key — the type's list service declares the same `read_permission` (a guard test
holds them equal); /meta says, per type a list refers to, whether this person may.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from uniops_base.records import RECORD_TYPES


@dataclass(frozen=True)
class Ref:
    """A field that names a record: its type, and the field of the same row that holds the record's key
    (default: the field itself — e.g. `item_code`; an order is named by `order_ref` but keyed by `order_id`)."""
    type: str
    key: str | None = None
    # Where the type is registered when not in the app's RECORD_TYPES (a module's or a test's own Registry): its read
    # key is looked up there. Never sent.
    registry: Any = None

    def as_dict(self, field: str) -> dict[str, str]:
        return {"type": self.type, "key": self.key or field}


# Which list service shows each record type (its page's list): an attribute of the type, not a second registry.
_LISTS: dict[str, Any] = {}


def register(name: str, service_cls: Any) -> None:
    """One list service per type: a second one is a mistake, never a silent override. Whether `name` is a record
    type is checked where every model is loaded (`read_permission_of`, the guard tests), not here: a service module
    may be imported before the last model."""
    held = _LISTS.get(name)
    if held is not None and held.__qualname__ != service_cls.__qualname__:
        raise TypeError(f"record type {name!r} is {held.__name__}'s already, not {service_cls.__name__}'s")
    _LISTS[name] = service_cls


def record_types() -> Mapping[str, Any]:
    """Each record type that has a list of its own → that list's service."""
    return dict(_LISTS)


def read_permission_of(name: str, registry: Any = None) -> str:
    """The record type's read permission (records.py), in `registry` when given (else the app's RECORD_TYPES)."""
    try:
        return (registry if registry is not None else RECORD_TYPES).get(name).read
    except LookupError:
        raise KeyError(f"{name!r} is not a record type") from None
