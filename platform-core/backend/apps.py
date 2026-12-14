"""Composition root of the reference application: the business modules this deployment carries, in migration
order. There is no module registry and no DependsOn (CLASS_STRUCTURE §1.2); this list is the only wiring."""

from __future__ import annotations

from platform_core.schema import Chain

import modules.catalog as catalog
import modules.catalog.seeds as catalog_seeds
import modules.notes as notes
import modules.notes.seeds as notes_seeds
import modules.requests as requests
import modules.requests.seeds as requests_seeds
import modules.sales as sales
import modules.sales.seeds as sales_seeds
from modules.catalog.domain.entities import Base as CatalogBase
from modules.notes.domain.entities import Base as NotesBase
from modules.requests.domain.entities import Base as RequestsBase
from modules.sales.domain.entities import Base as SalesBase

MODULE_CHAINS: tuple[Chain, ...] = (
    Chain.for_module(catalog.SCHEMA, catalog.MIGRATIONS, CatalogBase.metadata),
    Chain.for_module(notes.SCHEMA, notes.MIGRATIONS, NotesBase.metadata),
    Chain.for_module(requests.SCHEMA, requests.MIGRATIONS, RequestsBase.metadata),
    Chain.for_module(sales.SCHEMA, sales.MIGRATIONS, SalesBase.metadata),
)

# Each module's seeds: PERMISSIONS (PermissionDefs) and ROLES ({role key: permission keys}).
MODULE_SEEDS = (catalog_seeds, notes_seeds, requests_seeds, sales_seeds)


def modules():
    """The ModuleDefs for ``create_app`` (imported lazily: the CLI's migrate needs no web stack)."""
    from modules.catalog.module import MODULE as catalog_module
    from modules.notes.module import MODULE as notes_module
    from modules.requests.module import MODULE as requests_module
    from modules.sales.module import MODULE as sales_module
    return (catalog_module, notes_module, requests_module, sales_module)
