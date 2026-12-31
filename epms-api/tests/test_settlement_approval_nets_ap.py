"""Approving a settlement PA tells Finance to take the prepayment off the
invoice's outstanding; other PA types do not; Finance being down never blocks."""
import uuid
from types import SimpleNamespace

import pytest

from app.api.v1 import pa as pa_api
from app.services import finance_client

pytestmark = pytest.mark.asyncio


class _Stop(Exception):
    """Ends on_pa_approved right after the part under test (PDF filing follows)."""


@pytest.mark.parametrize("pa_type,called", [("settlement", True), ("regular", False),
                                            ("prepayment", False)])
async def test_only_a_settlement_asks_finance(monkeypatch, pa_type, called):
    calls = []

    async def settled(db, pa, actor_id):
        calls.append("settled")

    async def apply(*, pa_id, bearer_token):
        calls.append((pa_id, bearer_token))

    monkeypatch.setattr("app.services.notification.fire_and_forget_pa_approved", lambda _id: None)
    monkeypatch.setattr(pa_api.pa_crud, "mark_prepayment_settled", settled)
    monkeypatch.setattr(finance_client, "apply_ap_prepayment", apply)

    class Db:
        async def execute(self, *_a):
            raise _Stop

    pa = SimpleNamespace(id=uuid.uuid4(), pa_type=pa_type)
    with pytest.raises(_Stop):
        await pa_api.on_pa_approved(Db(), pa, uuid.uuid4(), "tok")
    assert calls == (["settled", (pa.id, "tok")] if called else [])


async def test_finance_down_fails_open(monkeypatch):
    monkeypatch.setattr(finance_client.settings, "FINANCE_API_URL", "http://127.0.0.1:1")
    assert await finance_client.apply_ap_prepayment(pa_id=uuid.uuid4(), bearer_token="t") is None


@pytest.mark.parametrize("doc_type,path", [
    ("ap_prepayment", "/finance/ap"), ("ap_duplicate_invoice", "/finance/ap-duplicate-invoices")])
async def test_finance_ap_task_email_opens_the_finance_page(doc_type, path):
    """Unlisted types fell through to OA's /expenses/<id>, a dead link."""
    from app.core.config import settings
    from app.services.notification import _task_link
    assert _task_link(doc_type, uuid.uuid4()) == f"{settings.FINANCE_URL}{path}"


async def test_the_alert_is_emailed_unless_switched_off():
    from app.services.task_notify_policy import effective_policy, module_for
    t = "resolve_ap_prepayment"
    assert effective_policy({}, t) == (True, "immediate")
    assert effective_policy({"task_notifications": {t: {"email": False}}}, t)[0] is False
    assert module_for(t) == "Finance"
