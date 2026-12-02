"""Sales' seed contributor (design A12, platform/seeds.py): what a fresh test database or dev server needs from Sales —
its permission keys (as identity's migrations seed them), its record types and its declared settings. Declaration only:
nothing writes to a database from here; applying it to dev2 needs the user's OK."""
from __future__ import annotations

from collections.abc import Iterable

from app.core.permissions import SALES_PERMISSION_DEFINITIONS
from app.platform.records import record_types_of
from app.platform.seeds import SEED_CONTRIBUTORS, SeedItem


class SalesSeeds:
    name = "sales"

    def contribute(self) -> Iterable[SeedItem]:
        for d in sorted(SALES_PERMISSION_DEFINITIONS, key=lambda d: d.sort):
            yield SeedItem("permission", d.key, {"label": d.label, "module": "sales", "sort": d.sort, "parent": d.parent})
        import app.models  # noqa: F401 — every record type declared
        for t in record_types_of():
            yield SeedItem("record_type", t.key, {"label": t.label, "read": t.read, "write": t.write, "parent": t.parent})
        from app.services.config.settings import SETTINGS
        for s in SETTINGS.declared:
            yield SeedItem("setting", s.key, {"default": s.default, "description": s.description})


SEED_CONTRIBUTORS.register(SalesSeeds.name, SalesSeeds())
