"""ISS-0291: only access tokens may call approval-api.

identity-api signs refresh tokens (type "refresh", long-lived) and MFA
challenge tokens (type "mfa_challenge", issued before the second factor) with
the same key as access tokens. app.core.deps.get_token_payload now rejects any
token whose type is not "access" (401 "Invalid token type"), as epms-api does.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt as jose_jwt

from app.core.config import settings
from app.db.base import get_db
from app.main import app
from app.models.config import CompanyConfig

pytestmark = pytest.mark.asyncio
BASE = "/approval/v1"


@pytest.fixture(autouse=True)
def _override_get_db(engine_db_session):
    async def _get_db_override():
        yield engine_db_session
    app.dependency_overrides[get_db] = _get_db_override
    yield
    app.dependency_overrides.pop(get_db, None)


def _client(token_type=None, expired=False):
    payload = {"sub": str(uuid.uuid4()), "role": "system_admin",
               "exp": datetime.now(timezone.utc) + timedelta(hours=-1 if expired else 1)}
    if token_type is not None:
        payload["type"] = token_type
    token = jose_jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _config(db):
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={},
                         budget_admin_config={"over_budget_mode": "fm_gm_opm"}))
    await db.flush()


async def test_access_token_is_accepted(engine_db_session):
    await _config(engine_db_session)
    async with _client("access") as c:
        r = await c.get(f"{BASE}/workflows/agr")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("token_type", ["refresh", "mfa_challenge", "service"])
async def test_non_access_token_is_rejected(engine_db_session, token_type):
    await _config(engine_db_session)
    async with _client(token_type) as c:
        r = await c.get(f"{BASE}/workflows/agr")
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


async def test_token_without_type_is_rejected(engine_db_session):
    await _config(engine_db_session)
    async with _client(None) as c:
        r = await c.get(f"{BASE}/workflows/agr")
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


@pytest.mark.parametrize("token_type", ["refresh", "mfa_challenge"])
async def test_action_endpoint_rejects_non_access_token(engine_db_session, token_type):
    # The action endpoint (approve / reject) is the one that changes state.
    async with _client(token_type) as c:
        r = await c.post(f"{BASE}/approvals/pr/{uuid.uuid4()}/action",
                         json={"action": "approve"})
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


async def test_expired_access_token_still_invalid(engine_db_session):
    async with _client("access", expired=True) as c:
        r = await c.get(f"{BASE}/workflows/agr")
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token"
