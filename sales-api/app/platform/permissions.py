"""Permission definitions in code (design F0.2, ≈ ABP's PermissionDefinitionProvider).

A module declares its permissions once, in groups, as a tree:

    class ShopPermissions(PermissionDefinitionProvider):
        def define(self, ctx):
            g = ctx.group("shop", "Shop")
            read = g.add("shop.read", "View Shop", sort=1)
            read.child("shop.order.operate", "Operate orders", sort=2)
            g.add("shop.preview", "Preview", requires_feature="SHOP_PREVIEW_ENABLED")

What a definition says, and `is_granted` enforces on top of the grant itself:
- a child counts only when its parent is granted too (all the way up);
- `requires_feature`: denied while that feature is off;
- `external` (default False): a key an external principal (a contractor, a partner) may ever hold; any other key is
  denied to an external principal whatever is granted.
- `included_in`: broader keys that include this one — who holds one of them (as it counts) holds this one too, granted or
  not. A narrow key for part of a broad key's work (`shop.order.create` in `shop.order.operate`): an operation open to
  both requires the narrow key alone, never "this or that" at each call. A broader key includes nothing itself (one
  level), is in the same group, and is never the key's own parent.
An unknown key is denied.

Grants (who holds a key) live in the identity service; the code never writes them. A new key still ships as an identity
migration, and a drift test holds the code's definitions equal to identity's seeded rows. `validate` refuses a broken
tree (an unknown parent, a cycle, a key twice, a feature that does not exist).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PermissionDefinition:
    key: str
    label: str
    group: str
    parent: str | None = None
    requires_feature: str | None = None
    external: bool = False
    sort: int = 0
    included_in: tuple[str, ...] = ()


@dataclass
class _Node:
    """A definition being declared: `child` adds one under it."""
    ctx: PermissionDefinitionContext
    group: str
    key: str

    def child(self, key: str, label: str, **kw: Any) -> _Node:
        return self.ctx._add(self.group, key, label, parent=self.key, **kw)


@dataclass
class PermissionGroup:
    ctx: PermissionDefinitionContext
    name: str
    label: str

    def add(self, key: str, label: str, **kw: Any) -> _Node:
        return self.ctx._add(self.name, key, label, **kw)


@dataclass
class PermissionDefinitionContext:
    groups: dict[str, str] = field(default_factory=dict)
    definitions: dict[str, PermissionDefinition] = field(default_factory=dict)

    def group(self, name: str, label: str) -> PermissionGroup:
        if name in self.groups:
            raise ValueError(f"permission group {name!r} is declared twice")
        self.groups[name] = label
        return PermissionGroup(self, name, label)

    def _add(self, group: str, key: str, label: str, **kw: Any) -> _Node:
        if key in self.definitions:
            raise ValueError(f"permission {key!r} is declared twice")
        self.definitions[key] = PermissionDefinition(key=key, label=label, group=group, **kw)
        return _Node(self, group, key)


class PermissionDefinitionProvider:
    """A module's permissions: subclass and declare them in `define`."""

    def define(self, ctx: PermissionDefinitionContext) -> None:
        raise NotImplementedError


class PermissionDefinitions:
    """Every definition of the given providers, checked (`validate`) and looked up by key."""

    def __init__(self, providers: Iterable[PermissionDefinitionProvider],
                 known_features: Iterable[str] | None = None) -> None:
        """A broken tree (an unknown parent, a cycle, a parent in another group; with `known_features`, a feature that
        does not exist) is refused here, when the module loads — never discovered by a request."""
        self.ctx = PermissionDefinitionContext()
        for p in providers:
            p.define(self.ctx)
        self._defs = self.ctx.definitions
        self._features = None if known_features is None else frozenset(known_features)
        problems = self.validate(self._features or (), check_features=self._features is not None)
        if problems:
            raise ValueError("permission definitions: " + "; ".join(problems))

    def __contains__(self, key: object) -> bool:
        return key in self._defs

    def __iter__(self) -> Iterator[PermissionDefinition]:
        return iter(self._defs.values())

    def keys(self) -> frozenset[str]:
        return frozenset(self._defs)

    def get(self, key: str) -> PermissionDefinition | None:
        return self._defs.get(key)

    def chain(self, key: str) -> list[PermissionDefinition]:
        """The definition and its parents, the key first."""
        out, seen, d = [], set(), self._defs.get(key)
        while d is not None:
            if d.key in seen:
                raise ValueError(f"permission {key!r}: its parent chain is a cycle")
            seen.add(d.key)
            out.append(d)
            if d.parent is None:
                return out
            if d.parent not in self._defs:
                raise ValueError(f"permission {key!r}: its parent {d.parent!r} is not a permission")
            d = self._defs[d.parent]
        return out

    def validate(self, known_features: Iterable[str] = (), *, check_features: bool = True) -> list[str]:
        """Every problem, in words (empty: all fine)."""
        features = set(known_features)
        problems = []
        for d in self._defs.values():
            if d.parent is not None and d.parent not in self._defs:
                problems.append(f"{d.key}: parent {d.parent!r} is not a permission")
            if check_features and d.requires_feature is not None and d.requires_feature not in features:
                problems.append(f"{d.key}: feature {d.requires_feature!r} does not exist")
            if d.parent is not None and d.parent in self._defs and self._defs[d.parent].group != d.group:
                problems.append(f"{d.key}: its parent {d.parent!r} is in another group")
            if d.parent is None or d.parent in self._defs:
                try:
                    self.chain(d.key)
                except ValueError as e:
                    problems.append(str(e))
            for b in d.included_in:
                broader = self._defs.get(b)
                if broader is None:
                    problems.append(f"{d.key}: included in {b!r}, which is not a permission")
                elif b in (d.key, d.parent):
                    problems.append(f"{d.key}: included in {b!r}, its own key or parent")
                elif broader.group != d.group:
                    problems.append(f"{d.key}: included in {b!r}, which is in another group")
                elif broader.included_in:
                    problems.append(f"{d.key}: included in {b!r}, which is itself included in another key (one level only)")
        return problems

    async def is_granted(self, key: str, *, granted: Callable[[str], Awaitable[bool]],
                         feature_on: Callable[[str], bool], external: bool = False) -> bool:
        """Whether `key` counts for a principal: defined, external-allowed for an external principal, every
        feature on and every key of its chain granted (`granted` asks identity, one key at a time) — or, for a key that is
        `included_in` a broader one, that broader key counting."""
        if key not in self._defs:
            return False
        try:
            chain = self.chain(key)
        except ValueError:
            return False  # a broken chain denies (fail closed), it never grants on the child alone
        for d in chain:
            if external and not d.external:
                return False
            if d.requires_feature is not None and not feature_on(d.requires_feature):
                return False
        for d in chain:
            if await granted(d.key):
                continue
            # Held through a broader key: that key counts as itself (its chain, features, external), one level deep.
            for b in d.included_in:
                if b in self._defs and not self._defs[b].included_in and await self.is_granted(
                        b, granted=granted, feature_on=feature_on, external=external):
                    break
            else:
                return False
        return True
