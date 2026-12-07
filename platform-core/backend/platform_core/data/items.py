"""uow.items: named, append-only lists (CORE_DESIGN §4.2 Items and rounds)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, NoReturn

from platform_core.kernel import PlatformError


def _refuse(*_: Any, **__: Any) -> NoReturn:
    raise PlatformError("uow.items_append_only")


class AppendList(list):
    """A list that only grows; the UoW truncates it on a savepoint rollback."""

    __setitem__ = __delitem__ = pop = remove = clear = insert = sort = reverse = __imul__ = _refuse  # type: ignore[assignment]

    def __iadd__(self, other: Iterable[Any]) -> "AppendList":
        self.extend(other)
        return self

    def _truncate(self, length: int) -> None:
        list.__delitem__(self, slice(length, None))


class Items(dict):
    """dict[str, AppendList]. A non-list value is refused; a missing key reads as a new empty list."""

    def __setitem__(self, key: str, value: Any) -> None:
        if not isinstance(key, str):
            raise PlatformError("uow.item_key_invalid")
        if not isinstance(value, list):
            raise PlatformError("uow.item_not_list", {"key": key})
        if key in self:
            if dict.__getitem__(self, key) is value:
                return
            raise PlatformError("uow.items_append_only", {"key": key})
        dict.__setitem__(self, key, value if isinstance(value, AppendList) else AppendList(value))

    def __missing__(self, key: str) -> AppendList:
        self[key] = AppendList()
        return dict.__getitem__(self, key)

    def setdefault(self, key: str, default: Any = None) -> AppendList:  # type: ignore[override]
        if key not in self:
            self[key] = [] if default is None else default
        return self[key]

    def update(self, *args: Any, **kw: Any) -> None:  # type: ignore[override]
        for key, value in dict(*args, **kw).items():
            self[key] = value

    __delitem__ = pop = popitem = clear = _refuse  # type: ignore[assignment]

    def marks(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.items()}

    def truncate_to(self, marks: Mapping[str, int]) -> None:
        for key, lst in self.items():
            lst._truncate(marks.get(key, 0))
