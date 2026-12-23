"""A budget plan decision forwards the step on screen to approval-api (ISS-0450)."""
import uuid

import pytest

from app.schemas.plan import PlanActionRequest
from app.services import approval_client


def test_plan_action_request_takes_expected_step():
    assert PlanActionRequest(action="approve", expected_step=1).expected_step == 1
    assert PlanActionRequest(action="submit").expected_step is None


class _Resp:
    status_code = 200

    def json(self):
        return {"new_status": "in_review"}


@pytest.mark.asyncio
async def test_execute_plan_action_sends_the_step(monkeypatch):
    sent = {}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            sent.update(json)
            return _Resp()

    monkeypatch.setattr(approval_client.httpx, "AsyncClient", _Client)

    await approval_client.execute_plan_action(
        bearer_token="t", plan_id=uuid.uuid4(), action="approve", expected_step=2)
    assert sent == {"action": "approve", "expected_step": 2}

    sent.clear()
    await approval_client.execute_plan_action(bearer_token="t", plan_id=uuid.uuid4(), action="submit")
    assert sent == {"action": "submit"}
