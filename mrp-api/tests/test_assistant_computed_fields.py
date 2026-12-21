"""Computed fields on mrp-api's /assistant-data (PRD draft AST-055).

Arithmetic is the server's, never the Assistant model's: these fields are
hybrid properties on the ORM classes, counted by the database, and "today" is
the plant's date (core.plant_time) bound when the query is built. Each value is
read back through the same query endpoint the Assistant calls, including the
empty and negative cases.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

import app.core.plant_time as plant_time
import uniops_authz
from app.models.forecast import ForecastVersion
from app.models.mps import MrpMpsLine, MrpMpsRun
from app.models.purchase import MrpPurchaseLine, MrpPurchaseRun
from app.models.wms_inventory import WmsInventoryLot
from tests.conftest import _token

pytestmark = pytest.mark.asyncio

QUERY = "/api/v1/assistant-data/query"
# Later than anything the migrations or other tests create, so "newest" is ours.
T0 = datetime(2099, 1, 1, tzinfo=timezone.utc)
# A plant date far from the real one: a field that used the server's clock (or
# the database's CURRENT_DATE) instead of plant_today() would not match it.
TODAY = date(2031, 6, 15)


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    """mrp-api's test DB has no identity matrix tables; stand in for
    effective_permissions: only the planner holds mrp.report.view."""
    async def fake(db, user_id, base_role):
        return {"mrp.report.view": base_role in ("planner", "system_admin")}
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest.fixture(autouse=True)
def plant_date(monkeypatch):
    # app.core.plant_time IS uniops_assistant_query.plant_time (a sys.modules
    # alias), so this is the function the hybrids call.
    monkeypatch.setattr(plant_time, "plant_today", lambda now=None: TODAY)


@pytest.fixture
async def world(db_session):
    db = db_session
    v = ForecastVersion(version_no="CF-FV", status="confirmed", horizon_start_month="2031-01",
                        created_at=T0)
    db.add(v)
    await db.flush()

    # MPS: lines of the plan in force (is_default) only.
    run = MrpMpsRun(run_no="CF-MPS", forecast_version_id=v.id, horizon_start_month="2031-01",
                    is_default=True, created_at=T0)
    db.add(run)
    await db.flush()
    for code, qty, forecast in (("MPS-MORE", "120", "100"), ("MPS-LESS", "80", "100.5"),
                                ("MPS-NOFC", "50", None)):
        db.add(MrpMpsLine(run_id=run.id, material_code=code, demand_month="2031-06",
                          plan_week_start=date(2031, 6, 2), plan_week_month="2031-06",
                          qty=Decimal(qty),
                          demand_forecast=None if forecast is None else Decimal(forecast)))

    # Purchase suggestions: the newest run.
    prun = MrpPurchaseRun(run_no="CF-PUR", created_at=T0)
    db.add(prun)
    await db.flush()
    for code, net, suggested, order_date in (
            ("PUR-MOQ", "40", "100", TODAY + timedelta(days=7)),
            ("PUR-EXACT", "50", "50", TODAY - timedelta(days=3)),
            ("PUR-UNDER", "80", "60", TODAY)):
        db.add(MrpPurchaseLine(run_id=prun.id, material_code=code, need_week=order_date + timedelta(days=14),
                               order_date=order_date, gross_qty=Decimal(net), available_qty=0,
                               net_qty=Decimal(net), suggested_qty=Decimal(suggested), raised_to_moq=0))

    for code, qty, alloc, hold, expiry, inbound, status in (
            ("LOT-OK", "100", "30", "20", TODAY + timedelta(days=10), TODAY - timedelta(days=40), "available"),
            ("LOT-EXPIRED", "10", "0", "0", TODAY - timedelta(days=5), None, "expired"),
            ("LOT-NODATES", "5", "8", "0", None, TODAY, "available")):
        db.add(WmsInventoryLot(warehouse_id="CANADA", material_code=code, lot_no=f"CF-{code}",
                               qty=Decimal(qty), qty_allocated=Decimal(alloc), qty_onhold=Decimal(hold),
                               expiry_date=expiry, inbound_date=inbound,
                               mapped_status=status, sync_batch_id="cf"))
    await db.commit()
    return {"planner": _token(uuid.uuid4(), "planner"),
            "requester": _token(uuid.uuid4(), "requester")}


async def _rows(client, token, entity, select, where):
    r = await client.post(QUERY, headers={"Authorization": f"Bearer {token}"}, json={
        "entity": entity, "select": ["material_code", *select], "limit": 100, "where": where})
    assert r.status_code == 200, r.text
    body = r.json()
    if body.get("denied"):
        return "denied"
    return {row["material_code"]: row for row in body["rows"]}


def _dec(v):
    return None if v is None else Decimal(str(v))


async def test_inventory_lot_fields(client, world):
    rows = await _rows(client, world["planner"], "wms_inventory_lot",
                       ["available_qty", "days_to_expiry", "days_in_stock"],
                       [{"field": "material_code", "op": "in",
                         "value": ["LOT-OK", "LOT-EXPIRED", "LOT-NODATES"]}])
    assert set(rows) == {"LOT-OK", "LOT-EXPIRED", "LOT-NODATES"}
    # As the Inventory page: 100 - 20 on hold; allocated is not subtracted
    assert _dec(rows["LOT-OK"]["available_qty"]) == Decimal("80")
    assert rows["LOT-OK"]["days_to_expiry"] == 10
    assert rows["LOT-OK"]["days_in_stock"] == 40
    # Expired: negative; no inbound date: empty.
    assert _dec(rows["LOT-EXPIRED"]["available_qty"]) == Decimal("0")       # not an available lot
    assert rows["LOT-EXPIRED"]["days_to_expiry"] == -5
    assert rows["LOT-EXPIRED"]["days_in_stock"] is None
    # No expiry date: empty; received today: 0; allocated beyond stock still not subtracted.
    assert _dec(rows["LOT-NODATES"]["available_qty"]) == Decimal("5")
    assert rows["LOT-NODATES"]["days_to_expiry"] is None
    assert rows["LOT-NODATES"]["days_in_stock"] == 0


async def test_inventory_lot_filter_on_days_to_expiry(client, world):
    """"Expires within 30 days" as the field's label words it: between 0 and 30."""
    rows = await _rows(client, world["planner"], "wms_inventory_lot", ["days_to_expiry"],
                       [{"field": "material_code", "op": "in",
                         "value": ["LOT-OK", "LOT-EXPIRED", "LOT-NODATES"]},
                        {"field": "days_to_expiry", "op": "between", "value": [0, 30]}])
    assert set(rows) == {"LOT-OK"}


async def test_purchase_suggestion_fields(client, world):
    rows = await _rows(client, world["planner"], "mrp_purchase_suggestion",
                       ["extra_over_net_qty", "days_to_order_date"],
                       [{"field": "material_code", "op": "in",
                         "value": ["PUR-MOQ", "PUR-EXACT", "PUR-UNDER"]}])
    assert set(rows) == {"PUR-MOQ", "PUR-EXACT", "PUR-UNDER"}
    assert _dec(rows["PUR-MOQ"]["extra_over_net_qty"]) == Decimal("60")
    assert rows["PUR-MOQ"]["days_to_order_date"] == 7
    assert _dec(rows["PUR-EXACT"]["extra_over_net_qty"]) == Decimal("0")
    assert rows["PUR-EXACT"]["days_to_order_date"] == -3   # order date has passed
    assert _dec(rows["PUR-UNDER"]["extra_over_net_qty"]) == Decimal("0")   # never negative
    assert rows["PUR-UNDER"]["days_to_order_date"] == 0


async def test_mps_line_plan_vs_forecast(client, world):
    rows = await _rows(client, world["planner"], "mrp_mps_line", ["plan_vs_forecast_qty"],
                       [{"field": "material_code", "op": "in",
                         "value": ["MPS-MORE", "MPS-LESS", "MPS-NOFC"]}])
    assert set(rows) == {"MPS-MORE", "MPS-LESS", "MPS-NOFC"}
    assert _dec(rows["MPS-MORE"]["plan_vs_forecast_qty"]) == Decimal("20")
    assert _dec(rows["MPS-LESS"]["plan_vs_forecast_qty"]) == Decimal("-20.5")
    assert rows["MPS-NOFC"]["plan_vs_forecast_qty"] is None


async def test_new_fields_follow_the_entity_permission(client, world):
    for entity, field in (("wms_inventory_lot", "available_qty"),
                          ("mrp_purchase_suggestion", "extra_over_net_qty"),
                          ("mrp_mps_line", "plan_vs_forecast_qty")):
        assert await _rows(client, world["requester"], entity, [field], []) == "denied"


async def test_schema_lists_the_new_fields(client, world):
    r = await client.get("/api/v1/assistant-data/schema",
                         headers={"Authorization": f"Bearer {world['planner']}"})
    assert r.status_code == 200, r.text
    fields = {e["name"]: e["fields"] for e in r.json()["entities"]}
    names = {name: (set(f) if isinstance(f, dict) else {x["name"] for x in f})
             for name, f in fields.items()}
    assert {"available_qty", "days_to_expiry", "days_in_stock"} <= names["wms_inventory_lot"]
    assert {"extra_over_net_qty", "days_to_order_date"} <= names["mrp_purchase_suggestion"]
    assert {"plan_vs_forecast_qty"} <= names["mrp_mps_line"]
