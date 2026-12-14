"""Project endpoint tests."""
import pytest

URL = "/api/v1/projects"


def _payload(**overrides):
    base = {
        "code": "PROJ-2026-001",
        "name": "Factory Upgrade",
        "status": "active",
        "budget": "500000.00",
        "currency": "CAD",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "owner_dept": "OPS",
        "manager_name": "Jane Doe",
    }
    base.update(overrides)
    return base


async def _create(client, **overrides):
    resp = await client.post(URL, json=_payload(**overrides))
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_list_projects(admin_client):
    resp = await admin_client.get(URL)
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_create_project(admin_client):
    p = await _create(admin_client, code="PROJ-TST-01")
    assert p["code"] == "PROJ-TST-01"
    assert p["status"] == "active"
    assert float(p["budget"]) == 500000.0


@pytest.mark.asyncio
async def test_create_project_duplicate(admin_client):
    await _create(admin_client, code="PROJ-DUP-01")
    resp = await admin_client.post(URL, json=_payload(code="PROJ-DUP-01"))
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_get_project(admin_client):
    p = await _create(admin_client, code="PROJ-GET-01")
    resp = await admin_client.get(f"{URL}/{p['id']}")
    assert resp.status_code == 200
    assert resp.json()["id"] == p["id"]


@pytest.mark.asyncio
async def test_update_project(admin_client):
    p = await _create(admin_client, code="PROJ-UPD-01")
    resp = await admin_client.patch(f"{URL}/{p['id']}", json={"status": "on_hold"})
    assert resp.json()["status"] == "on_hold"


@pytest.mark.asyncio
async def test_create_requires_admin(client):
    resp = await client.post(URL, json=_payload(code="PROJ-UNAUTH"))
    assert resp.status_code == 403


# ISS-0385 ②: Procurement Officer, Procurement Manager and System Admin maintain
# projects; nobody else gained anything.
_WRITERS = ["procurement_officer", "procurement_manager", "system_admin"]
_READERS = [
    "requester", "dept_admin", "dept_manager", "supervisor", "director", "gm", "opm",
    "warehouse_staff", "ap_clerk", "finance_bp", "finance_manager", "vendor_manager",
    "cfo", "auditor",
]


async def _client_as(test_engine, role):
    from tests.conftest import _authenticated_client
    return await _authenticated_client(test_engine, role)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", _WRITERS)
async def test_maintainers_create_and_edit(test_engine, role):
    async with await _client_as(test_engine, role) as c:
        p = await _create(c, code=f"PROJ-W-{role[:14]}")
        r = await c.patch(f"{URL}/{p['id']}", json={"name": "Renamed"})
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "Renamed"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", _READERS)
async def test_everybody_else_reads_only(test_engine, admin_client, role):
    p = await _create(admin_client, code=f"PROJ-R-{role[:14]}")
    async with await _client_as(test_engine, role) as c:
        assert (await c.get(f"{URL}/{p['id']}")).status_code == 200
        assert (await c.post(URL, json=_payload(code=f"PROJ-X-{role[:12]}"))).status_code == 403
        assert (await c.patch(f"{URL}/{p['id']}", json={"name": "No"})).status_code == 403
