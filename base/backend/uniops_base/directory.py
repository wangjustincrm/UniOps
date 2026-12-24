"""The directory (DIP review D4, 2026-12-24): who the people and the groups (roles) are, for the modules that name
them — tasks (whom a task is for) and notifications (whom a rule tells). Those modules depend on this port, never on
identity's tables; the identity module gives the implementation (identity.directory.IdentityDirectory) through
ModuleDef.directory, and BaseApp refuses a module that needs a directory when none is given (app.directory_missing).

How it reaches the code: BaseApp sets `app.directory` before any module's setup runs; the tasks and notifications
engines take it there, at build, and their services and background work read it from their engine. Nothing looks it
up through a module global, and nothing falls back to a default directory: none means the app is refused."""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Person:
    user_id: uuid.UUID
    name: str
    email: str | None
    active: bool


@dataclass(frozen=True)
class Group:
    """A set of people a task or a rule may be given to: identity's role."""
    id: int
    key: str
    label: str
    active: bool


class Directory(Protocol):
    async def people(self, session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Person]:
        """These people, active or not (an unknown id is left out)."""

    async def find_people(self, session: Any, q: str, *, limit: int, with_email: bool = False) -> list[Person]:
        """The active people whose name contains `q` (with an address only, if asked), by name, at most `limit`."""

    async def groups(self, session: Any, ids: Iterable[int]) -> dict[int, Group]:
        """These groups, active or not (an unknown id is left out)."""

    async def active_groups(self, session: Any) -> list[Group]:
        """Every active group, by label."""

    async def group_by_key(self, session: Any, key: str) -> Group | None:
        """The active group with this key, if any."""

    async def groups_held(self, session: Any, user_id: uuid.UUID, zones: frozenset[str]) -> set[int]:
        """The groups that count for this person on a request from `zones`, exactly as the permission gate counts
        them (identity: a role given to them or through a unit, active, with a live key, from its zone)."""

    async def group_members(self, session: Any, ids: Iterable[int]) -> set[uuid.UUID]:
        """The active people these active groups count for (given to them or through a unit)."""

    async def managers_of(self, session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
        """Each person's managers: the active managers of the active units they are in; never the person."""

    def inactive_assignee(self, user_column: Any, role_column: Any) -> Any:
        """A SQL condition: the person in `user_column` or the group in `role_column` is no longer active. Only a
        directory whose people live in the application's database can answer; one whose people are elsewhere returns
        None. Nobody calls this yet: All tasks' "Assigned to someone inactive" filter still reads identity's tables
        (its repository is built at import, before any app); it moves here when lists become app-scoped."""


def missing(needing: Iterable[str]) -> ValueError:
    return ValueError(f"app.directory_missing: {', '.join(sorted(needing))} need a directory (people and roles) and "
                      "no module gives one (the identity module does)")


__all__ = ["Directory", "Group", "Person", "missing"]
