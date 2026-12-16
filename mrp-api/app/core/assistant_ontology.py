"""The MRP entities mrp-api serves to the assistant (assistant split, step 2).

Built with the shared engine's loader (packages/assistant-query) from
app/ontology/mrp.yaml. Access is the permission key alone (`mrp.report.view`,
as on the MRP pages): a forecast line is not "yours". The three run-selection
scopes are not access control but correctness — each planning table holds one
set of rows per run — and moved here unchanged from epms-api/app/core/ontology.py
(scope_mps_in_force, scope_forecast_current, scope_purchase_latest_run).
"""
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from uniops_assistant_query.ontology import _TABLE_MODELS, Entity, build, install

from app.models.mps import MrpMpsLine
from app.models.purchase import MrpPurchaseLine
from app.models.wms_inventory import WmsInventoryLot

# The entities in mrp.yaml that name a class (`model:`) rather than a table —
# the ones carrying computed fields (hybrid properties on the class).
MODELS = {m.__name__: m for m in (MrpMpsLine, MrpPurchaseLine, WmsInventoryLot)}

_ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
OWN_FILES = ("mrp.yaml",)
ONTOLOGY_FILES = (_ONTOLOGY_DIR / "mrp.yaml",)


def _latest(table: str, where: str = "", order: str = "created_at DESC"):
    return sa.text(f"SELECT id FROM {table} {where} ORDER BY {order} LIMIT 1")


async def scope_mps_in_force(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the plan in force: is_default, the marker the MPS and purchase
    screens select on (mps.py _default_run, purchase.py)."""
    return q.where(MrpMpsLine.run_id.in_(
        _latest("mrp_mps_runs", "WHERE is_default IS TRUE")))


async def scope_forecast_current(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the newest confirmed forecast version. Versions are not increments
    of each other; there is no is_default, so newest-confirmed is the closest
    thing to "the forecast" this table offers."""
    model = _TABLE_MODELS["mrp_forecast_lines"]
    return q.where(model.version_id.in_(
        _latest("mrp_forecast_versions", "WHERE status = 'confirmed'")))


async def scope_purchase_latest_run(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Only the newest purchase-suggestion run (no status, no is_default)."""
    return q.where(MrpPurchaseLine.run_id.in_(_latest("mrp_purchase_runs")))


async def scope_permission_only(q: Select, scope: dict, db: AsyncSession) -> Select:
    """No row filter: the entity's permission key is the whole decision."""
    return q


SCOPES = {
    "mps_in_force": scope_mps_in_force,
    "forecast_current": scope_forecast_current,
    "purchase_latest_run": scope_purchase_latest_run,
    "permission_only": scope_permission_only,
}


def load() -> dict[str, Entity]:
    return build(ONTOLOGY_FILES, MODELS, SCOPES)


REGISTRY = install(load())
