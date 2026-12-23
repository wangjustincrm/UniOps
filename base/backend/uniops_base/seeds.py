"""Seed contributors (design A12, ≈ ABP's IDataSeedContributor): each module declares what a fresh database, a test
database or a new environment needs from it — its permission keys, record types, settings, sample rows — as a list of
items, in one place. Declaration only: nothing here writes. Applying a plan to a database (tests, a dev server) is a
separate, explicit step. Never to identity: a key is the code's definition (permissions.py), and an application's
starting roles and people are identity/seed.py's.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from uniops_base.registry import Registry


@dataclass(frozen=True)
class SeedItem:
    kind: str                 # "permission" | "record_type" | "setting" | … (the module may add its own)
    key: str
    data: Mapping[str, Any] = field(default_factory=dict)


class SeedContributor(Protocol):
    name: str

    def contribute(self) -> Iterable[SeedItem]: ...


SEED_CONTRIBUTORS: Registry[str, SeedContributor] = Registry("seed contributors")


def seed_plan(contributors: Iterable[SeedContributor]) -> list[SeedItem]:
    """Every item of the contributors, in their order; one (kind, key) twice is a mistake."""
    seen: dict[tuple[str, str], str] = {}
    out = []
    for c in contributors:
        for item in c.contribute():
            held = seen.get((item.kind, item.key))
            if held is not None:
                raise ValueError(f"seed {item.kind} {item.key!r} comes from {held} and {c.name}")
            seen[(item.kind, item.key)] = c.name
            out.append(item)
    return out
