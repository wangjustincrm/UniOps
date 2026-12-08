"""Composition root of the reference application: the business modules this deployment carries, in migration
order. There is no module registry and no DependsOn (CLASS_STRUCTURE §1.2); this list is the only wiring."""

from __future__ import annotations

from platform_core.schema import Chain

import modules.catalog as catalog
import modules.catalog.seeds as catalog_seeds
from modules.catalog.domain.entities import Base as CatalogBase

MODULE_CHAINS: tuple[Chain, ...] = (
    Chain.for_module(catalog.SCHEMA, catalog.MIGRATIONS, CatalogBase.metadata),
)

# Each module's seeds: PERMISSIONS (PermissionDefs) and ROLES ({role key: permission keys}).
MODULE_SEEDS = (catalog_seeds,)


def modules():
    """The ModuleDefs for ``create_app`` (imported lazily: the CLI's migrate needs no web stack)."""
    from modules.catalog.module import MODULE as catalog_module
    return (catalog_module,)
