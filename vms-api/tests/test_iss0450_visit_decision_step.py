"""Visit approval: the decision names the step on screen, and the engine's own
refusal reaches the page as a refusal, not as "service not available"
(ISS-0450, ISS-0452 C4)."""
import uuid

import httpx
import pytest

from tests.test_iss0449_badge_needs_id_verified import _visit, _visitor


@pytest.mark.asyncio
async def test_expected_step_is_forwarded(requester, monkeypatch):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))
    calls = []

    async def _fake(visit_id, *, action, bearer_token, comment=None, expected_step=None):
        calls.append((action, expected_step))
        return {"new_status": "in_review"}
    from app.services import approval as approval_svc
    monkeypatch.setattr(approval_svc, "run_action", _fake)

    r = await client.post(f"/api/v1/visits/{visit['id']}/action",
                          json={"action": "approve", "expected_step": 1})

    assert r.status_code == 200, r.text
    assert calls == [("approve", 1)]


@pytest.mark.asyncio
async def test_engine_refusal_is_passed_on_with_its_status(requester, monkeypatch):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))
    sentence = ("This VMS_VISIT has already moved past the step you acted on "
                "— refresh the page to see where it is now.")

    async def _refuse(visit_id, **kw):
        req = httpx.Request("POST", "http://approval/x")
        raise httpx.HTTPStatusError("409", request=req,
                                    response=httpx.Response(409, json={"detail": sentence}, request=req))
    from app.services import approval as approval_svc
    monkeypatch.setattr(approval_svc, "run_action", _refuse)

    r = await client.post(f"/api/v1/visits/{visit['id']}/action",
                          json={"action": "approve", "expected_step": 0})

    assert r.status_code == 409
    assert r.json()["detail"] == sentence


@pytest.mark.asyncio
async def test_timeout_with_nothing_recorded_says_so(requester, monkeypatch):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))

    async def _slow(visit_id, **kw):
        raise httpx.ReadTimeout("slow")
    from app.services import approval as approval_svc
    monkeypatch.setattr(approval_svc, "run_action", _slow)

    r = await client.post(f"/api/v1/visits/{visit['id']}/action", json={"action": "approve"})

    assert r.status_code == 504
    assert "did not answer in time" in r.json()["detail"]
    assert "http" not in r.json()["detail"].lower()


@pytest.mark.asyncio
async def test_bad_expected_step_is_a_422(requester):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))
    r = await client.post(f"/api/v1/visits/{visit['id']}/action",
                          json={"action": "approve", "expected_step": "two"})
    assert r.status_code == 422
