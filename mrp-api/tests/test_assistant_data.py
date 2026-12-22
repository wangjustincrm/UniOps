"""mrp-api's /assistant-data (assistant split, step 2).

Access is `mrp.report.view` alone, as on the MRP pages. Each planning table
answers for one run only: the MPS plan in force (is_default), the newest
confirmed forecast version, the newest purchase-suggestion run — never all runs
added together.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

import uniops_authz
from app.models.forecast import ForecastLine, ForecastVersion
from app.models.mps import MrpMpsLine, MrpMpsRun
from app.models.purchase import MrpPurchaseLine, MrpPurchaseRun
from app.models.wms_inventory import WmsInventoryLot
from tests.conftest import _token

pytestmark = pytest.mark.asyncio

QUERY = "/api/v1/assistant-data/query"
# Later than anything the migrations or other tests create, so "newest" is ours.
T0 = datetime(2099, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    """mrp-api's test DB has no identity matrix tables; stand in for
    effective_permissions: only the planner holds mrp.report.view."""
    async def fake(db, user_id, base_role):
        return {"mrp.report.view": base_role in ("planner", "system_admin")}
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest.fixture
async def world(db_session):
    db = db_session
    # Forecast: an older confirmed version, the newest confirmed one, and a
    # still newer draft. Only the newest CONFIRMED counts.
    versions = {}
    for i, (key, status) in enumerate((("OLD", "confirmed"), ("NEW", "confirmed"), ("DRAFT", "draft"))):
        v = ForecastVersion(version_no=f"AD-FV-{key}", status=status, horizon_start_month="2026-01",
                            created_at=T0 + timedelta(days=i))
        db.add(v)
        await db.flush()
        db.add(ForecastLine(version_id=v.id, material_code=f"FC-{key}", month="2026-02", qty=Decimal("1")))
        versions[key] = v
    # MPS: the plan in force is the is_default run, not the newest one.
    for i, (key, default) in enumerate((("IN", True), ("OUT", False))):
        run = MrpMpsRun(run_no=f"AD-MPS-{key}", forecast_version_id=versions["NEW"].id,
                        horizon_start_month="2026-01", is_default=default,
                        created_at=T0 + timedelta(days=i))
        db.add(run)
        await db.flush()
        db.add(MrpMpsLine(run_id=run.id, material_code=f"MPS-{key}", demand_month="2026-02",
                          plan_week_start=date(2026, 2, 2), plan_week_month="2026-02", qty=Decimal("1")))
    # Purchase suggestions: the newest run.
    for i, key in enumerate(("OLD", "NEW")):
        run = MrpPurchaseRun(run_no=f"AD-PUR-{key}", created_at=T0 + timedelta(days=i))
        db.add(run)
        await db.flush()
        db.add(MrpPurchaseLine(run_id=run.id, material_code=f"PUR-{key}", need_week=date(2026, 3, 2),
                               order_date=date(2026, 2, 2), gross_qty=1, available_qty=0, net_qty=1,
                               suggested_qty=1, raised_to_moq=0))
    for lot in ("A", "B"):
        db.add(WmsInventoryLot(warehouse_id="CANADA", material_code=f"LOT-{lot}", lot_no=f"AD-{lot}",
                               mapped_status="available", sync_batch_id="ad"))
    await db.commit()
    return {"planner": _token(uuid.uuid4(), "planner"), "admin": _token(uuid.uuid4(), "system_admin"),
            "requester": _token(uuid.uuid4(), "requester")}


SEEDED = {"FC-": ["FC-OLD", "FC-NEW", "FC-DRAFT"], "MPS-": ["MPS-IN", "MPS-OUT"],
          "PUR-": ["PUR-OLD", "PUR-NEW"], "LOT-": ["LOT-A", "LOT-B"]}


async def _codes(client, token, entity, prefix):
    r = await client.post(QUERY, headers={"Authorization": f"Bearer {token}"}, json={
        "entity": entity, "select": ["material_code"], "limit": 100,
        "where": [{"field": "material_code", "op": "in", "value": SEEDED[prefix]}]})
    assert r.status_code == 200, r.text
    body = r.json()
    return "denied" if body.get("denied") else sorted(row["material_code"] for row in body["rows"])


@pytest.mark.parametrize("who", ["planner", "admin"])
async def test_each_table_answers_for_one_run(client, world, who):
    t = world[who]
    assert await _codes(client, t, "mrp_forecast_line", "FC-") == ["FC-NEW"]
    assert await _codes(client, t, "mrp_mps_line", "MPS-") == ["MPS-IN"]
    assert await _codes(client, t, "mrp_purchase_suggestion", "PUR-") == ["PUR-NEW"]
    assert await _codes(client, t, "wms_inventory_lot", "LOT-") == ["LOT-A", "LOT-B"]


async def test_without_mrp_report_view_nothing(client, world):
    t = world["requester"]
    for entity, prefix in (("mrp_forecast_line", "FC-"), ("mrp_mps_line", "MPS-"),
                           ("mrp_purchase_suggestion", "PUR-"), ("wms_inventory_lot", "LOT-")):
        assert await _codes(client, t, entity, prefix) == "denied"


async def test_schema(client, world):
    r = await client.get("/api/v1/assistant-data/schema", headers={"Authorization": f"Bearer {world['planner']}"})
    assert r.status_code == 200, r.text
    assert {e["name"] for e in r.json()["entities"]} == {
        "mrp_forecast_line", "mrp_mps_line", "mrp_purchase_suggestion", "wms_inventory_lot"}
    r = await client.get("/api/v1/assistant-data/schema", headers={"Authorization": f"Bearer {world['requester']}"})
    assert r.json()["entities"] == []


async def test_other_modules_entities_are_refused(client, world):
    r = await client.post(QUERY, headers={"Authorization": f"Bearer {world['admin']}"},
                          json={"entity": "bom", "select": ["code"]})
    assert r.status_code == 422 and "not MRP data" in r.json()["detail"]
