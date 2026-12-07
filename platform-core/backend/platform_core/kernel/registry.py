"""Registry (CORE_DESIGN §4.0): a keyed catalogue that refuses duplicates and freezes."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Generic, TypeVar

from .errors import PlatformError

K = TypeVar("K")
V = TypeVar("V")


class Registry(Generic[K, V]):
    def __init__(self, name: str):
        self.name = name
        self._items: dict[K, V] = {}
        self._frozen = False

    def add(self, key: K, value: V) -> None:
        if self._frozen:
            raise PlatformError("registry.frozen", {"registry": self.name})
        if key in self._items:
            raise PlatformError("registry.duplicate", {"registry": self.name, "key": str(key)})
        self._items[key] = value

    def freeze(self) -> None:
        self._frozen = True

    @property
    def frozen(self) -> bool:
        return self._frozen

    def __getitem__(self, key: K) -> V:
        return self._items[key]

    def get(self, key: K, default: V | None = None) -> V | None:
        return self._items.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._items

    def __iter__(self) -> Iterator[K]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def items(self):
        return self._items.items()
