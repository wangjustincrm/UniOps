"""mdm-api's /mdm/v1/assistant-data (assistant split, step 2).

Access is `mrp.report.view` alone, as for the BOM endpoints — and NOT the
ALLOWED_ROLES list of app.core.deps (PORTAL.md PO-42): a Supervisor or Director
holding the key is served, as the assistant serves them today. The recipe is
NC's default BOM unless the question is about versions.
"""
import uuid
from decimal import Decimal

import pytest
from jose import jwt

import uniops_authz
from app.core.config import settings
from app.models.bom import Bom, BomLine
from app.models.material import Material
from app.models.nc_bom import NcBom

pytestmark = pytest.mark.asyncio
QUERY = "/mdm/v1/assistant-data/query"


def _token(role: str, kind: str = "access") -> str:
    return jwt.encode({"sub": str(uuid.uuid4()), "role": role, "type": kind},
                      settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    """mdm-api's test DB has no identity matrix tables; stand in for
    effective_permissions: these roles hold mrp.report.view, others do not."""
    async def fake(db, user_id, base_role):
        return {"mrp.report.view": base_role in ("supervisor", "director", "procurement_manager")}
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest.fixture
async def world(db_session):
    db = db_session
    for code in ("AD-PROD", "AD-MILK", "AD-SUGAR"):
        db.add(Material(code=code, name=code))
    # Two versions of one recipe; NC marks 1.1 as the default.
    for version, default, component in (("1.0", False, "AD-MILK"), ("1.1", True, "AD-SUGAR")):
        pk = f"AD-NC-{version}"
        db.add(NcBom(nc_source_pk=pk, hbdefault="Y" if default else "N"))
        bom = Bom(product_material_code="AD-PROD", version=version, status="approved", nc_source_pk=pk)
        db.add(bom)
        await db.flush()
        db.add(BomLine(bom_id=bom.id, line_no=1, component_material_code=component, qty_per=Decimal("1")))
    await db.commit()


async def _post(client, role, body):
    return await client.post(QUERY, headers={"Authorization": f"Bearer {_token(role)}"}, json=body)


@pytest.mark.parametrize("role", ["supervisor", "director", "procurement_manager"])
async def test_the_recipe_is_the_default_version(client, world, role):
    r = await _post(client, role, {"entity": "bom_line", "select": ["component_material_code"],
                                   "where": [{"field": "bom.product_material_code", "op": "eq",
                                              "value": "AD-PROD"}]})
    assert r.status_code == 200, r.text
    assert [row["component_material_code"] for row in r.json()["rows"]] == ["AD-SUGAR"]


async def test_asking_about_versions_shows_them_all(client, world):
    r = await _post(client, "procurement_manager", {
        "entity": "bom", "select": ["version"], "order_by": {"field": "version"},
        "where": [{"field": "product_material_code", "op": "eq", "value": "AD-PROD"},
                  {"field": "version", "op": "in", "value": ["1.0", "1.1"]}]})
    assert r.status_code == 200, r.text
    assert [row["version"] for row in r.json()["rows"]] == ["1.0", "1.1"]


async def test_materials(client, world):
    r = await _post(client, "director", {"entity": "material", "select": ["code"],
                                         "where": [{"field": "code", "op": "in",
                                                    "value": ["AD-PROD", "AD-MILK", "AD-SUGAR"]}]})
    assert sorted(row["code"] for row in r.json()["rows"]) == ["AD-MILK", "AD-PROD", "AD-SUGAR"]


async def test_without_mrp_report_view_nothing(client, world):
    for entity in ("material", "bom", "bom_line"):
        r = await _post(client, "requester", {"entity": entity, "select": ["created_at"]})
        assert r.status_code == 200 and r.json()["denied"] is True


async def test_schema(client, world):
    r = await client.get("/mdm/v1/assistant-data/schema",
                         headers={"Authorization": f"Bearer {_token('supervisor')}"})
    assert r.status_code == 200, r.text
    assert {e["name"] for e in r.json()["entities"]} == {"material", "bom", "bom_line"}


async def test_tokens(client, world):
    body = {"entity": "material", "select": ["code"]}
    assert (await client.post(QUERY, json=body)).status_code in (401, 403)
    r = await client.post(QUERY, json=body,
                          headers={"Authorization": f"Bearer {_token('director', kind='refresh')}"})
    assert r.status_code == 401
    r = await _post(client, "director", {"entity": "budget_plan", "select": ["fiscal_year"]})
    assert r.status_code == 422 and "not master data" in r.json()["detail"]
