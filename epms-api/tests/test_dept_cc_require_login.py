"""ISS-0418 / ISS-0429: GET /departments and /cost-centers answered without a
login. PORTAL.md §8: master-data "Reads are open to signed-in users except
where noted" — now they need a signed-in user, like /vendors and /parts.
Any signed-in role still reads them (PR create, Budget, Reports pages)."""
import uuid

import pytest

PATHS = [
    "/api/v1/departments",
    "/api/v1/cost-centers",
    f"/api/v1/departments/{uuid.uuid4()}",
    f"/api/v1/cost-centers/{uuid.uuid4()}",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_anonymous_is_refused(client, path):
    resp = await client.get(path)
    # Same answer as /api/v1/vendors without a token (HTTPBearer).
    assert resp.status_code in (401, 403), resp.text
    assert resp.status_code == (await client.get("/api/v1/vendors")).status_code


@pytest.mark.asyncio
async def test_bad_token_is_refused(client):
    resp = await client.get("/api/v1/departments",
                            headers={"Authorization": "Bearer not-a-token"})
    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["requester", "finance_manager", "system_admin"])
async def test_signed_in_users_still_read(test_engine, role):
    from tests.conftest import _authenticated_client
    async with await _authenticated_client(test_engine, role) as c:
        for path in ("/api/v1/departments", "/api/v1/cost-centers"):
            resp = await c.get(path)
            assert resp.status_code == 200, (path, resp.text)
        resp = await c.get("/api/v1/departments?active_only=true")
        assert resp.status_code == 200
        assert "items" in resp.json()


@pytest.mark.asyncio
async def test_signed_in_unknown_id_is_404(requester_client):
    for path in PATHS[2:]:
        assert (await requester_client.get(path)).status_code == 404
