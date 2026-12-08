"""Record marker and Capability base (CORE_DESIGN §4.1). M0 subset: kwargs are collected, not validated.

Registration happens in install() (M1); here the class kwargs only land in ``cls.__record_spec__``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Literal

from .kinds import RecordKind


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


class Capability:
    """Protocol-like base for behaviour mixins (implemented in data and higher)."""

    capability: ClassVar[str] = ""
    kwargs: ClassVar[tuple[str, ...]] = ()
    requires: ClassVar[tuple[str, ...]] = ()
    kinds: ClassVar[frozenset[RecordKind] | None] = None

    @classmethod
    def session_hooks(cls, rt: Any) -> Sequence[Any]:
        return ()


def collect_record_spec(cls: type, *, kind: RecordKind | None = None, read: str | None = None,
                        record_type: str | None = None, label: str | None = None, write: str | None = None,
                        delete: str | None = None, key_field: str = "id",
                        id_type: Literal["int", "str", "uuid"] = "int", parent: str | None = None,
                        parent_key: str | None = None, title_field: str | None = None,
                        number_field: str | None = None, retention: str | None = None,
                        **capability_kwargs: Mapping[str, Any]) -> None:
    """Collects the record keywords into ``cls.__record_spec__``. Called by ``Record`` and by a data ``Base``
    (a mapped class may pass the keywords directly to its Base, M1 §2.4); never by application code."""
    if kind is None:  # an abstract intermediate class: nothing to collect
        return
    if read is None:
        raise TypeError(f"{cls.__name__}: `read` is always required")
    module = cls.__module__
    if record_type is None:
        if not module.startswith("platform_core."):
            raise TypeError(f"{cls.__name__}: a module record gives record_type and label (record.kind_rule)")
        record_type = f"platform.{_snake(cls.__name__)}"
    if label is None:
        label = f"{record_type}.label"
    for cap, value in capability_kwargs.items():
        if not isinstance(value, Mapping):
            raise TypeError(f"{cls.__name__}: capability kwarg {cap}= takes a dict (nested shape)")
    cls.__record_spec__ = {
        "key": record_type, "label": label, "kind": kind, "read": read, "write": write, "delete": delete,
        "key_field": key_field, "id_type": id_type, "parent": parent, "parent_key": parent_key,
        "title_field": title_field, "number_field": number_field, "retention": retention,
        "capabilities": {k: dict(v) for k, v in capability_kwargs.items()},
    }


class Record:
    """Marker for record classes that are not on a data Base (or that prefer the marker): same keywords."""

    __record_spec__: ClassVar[Mapping[str, Any]]

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__()
        collect_record_spec(cls, **kw)
