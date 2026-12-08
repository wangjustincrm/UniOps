"""UserNames: display names of user ids for ``*ByName`` members (DSC: names are never stored beside the ids;
they are read at answer time, so a renamed or anonymised user shows the current value)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

NAMES = 'SELECT id::text, display_name FROM platform."user" WHERE id = ANY(CAST(:ids AS uuid[]))'


class UserNames:
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def __call__(self, ids: Iterable[str | None]) -> Mapping[str, str]:
        wanted = []
        for i in {i for i in ids if i}:
            try:
                wanted.append(str(UUID(i)))
            except ValueError:
                continue  # a service or system id: no user name
        if not wanted:
            return {}
        async with self._engine.connect() as conn:
            return dict((await conn.execute(text(NAMES), {"ids": wanted})).all())
