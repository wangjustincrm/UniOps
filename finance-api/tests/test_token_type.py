"""ISS-0291: only access tokens may call finance-api.

identity-api signs refresh tokens (type "refresh", long-lived) and MFA
challenge tokens (type "mfa_challenge", issued before the second factor) with
the same key as access tokens. app.core.deps.get_token_payload now rejects any
token whose type is not "access" (401 "Invalid token type"), as epms-api does.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt

from app.core.config import settings as app_settings
from app.db.base import get_db
from app.main import app


def _h(token_type=None, role="finance_manager", expired=False):
    payload = {"sub": str(uuid.uuid4()), "role": role,
               "exp": datetime.now(timezone.utc) + timedelta(hours=-1 if expired else 1)}
    if token_type is not None:
        payload["type"] = token_type
    tok = jwt.encode(payload, app_settings.jwt_secret_key, algorithm=app_settings.jwt_algorithm)
    return {"Authorization": f"Bearer {tok}"}


@pytest_asyncio.fixture
async def client(db_session):
    async def _override():
        yield db_session
    app.dependency_overrides[get_db] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_access_token_is_accepted(client):
    r = await client.get("/finance/v1/fx/status", headers=_h("access"))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("token_type", ["refresh", "mfa_challenge", "service"])
async def test_non_access_token_is_rejected(client, token_type):
    # Same signing key, finance role in the payload: only the type is wrong.
    r = await client.get("/finance/v1/fx/status", headers=_h(token_type))
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


async def test_token_without_type_is_rejected(client):
    r = await client.get("/finance/v1/fx/status", headers=_h(None))
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


@pytest.mark.parametrize("token_type", ["refresh", "mfa_challenge"])
async def test_permission_routes_reject_non_access_token(client, token_type):
    # require_permission (app.core.authz) reads the payload through the same
    # get_token_payload, so the check covers permission-gated routes too.
    r = await client.get("/finance/v1/qbo-credit-import/candidates",
                         headers=_h(token_type, role="system_admin"))
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token type"


async def test_expired_access_token_still_invalid(client):
    r = await client.get("/finance/v1/fx/status", headers=_h("access", expired=True))
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Invalid token"
