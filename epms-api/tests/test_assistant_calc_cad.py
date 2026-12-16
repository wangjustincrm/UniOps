"""Totals in CAD by the server, at Finance's own rates (PRD draft AST-055, FIN-FX-04).

Each amount is converted at the rate of its own document date; a missing rate stops
the conversion (never 1); without the rates nothing is converted and currencies are
not added together.
"""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.services import answer_facts

CHAT = "/api/v1/assistant/chat"


def test_cad_is_asked():
    for m in ("本月采购额换算成 CAD 是多少", "折合加币一共多少", "What is it in CAD?",
              "convert the total to CAD", "加币合计是多少"):
        assert answer_facts.asks_in_cad(m), m
    for m in ("本月 CAD 采购额", "CAD 和 USD 分别多少"):
        assert not answer_facts.asks_in_cad(m), m


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def _orders(test_engine, client, tag):
    uid = _uid(client)
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Fx {tag}", category="Services",
                   contact_name="A", contact_email="a@t.test")
        db.add(v)
        await db.flush()
        for i, (cur, total, day) in enumerate([("USD", "100", 2), ("USD", "50", 3), ("CAD", "10", 3)]):
            db.add(PurchaseOrder(number=f"PO-FX-{tag}-{i}", title="t", type=2, vendor_id=v.id,
                                 vendor_name=v.name, currency=cur, total=Decimal(total),
                                 subtotal=Decimal(total), status="issued", created_by=uid,
                                 created_at=datetime(2099, 5, day, 15, tzinfo=timezone.utc)))
        await db.commit()


@pytest.fixture
def planned(monkeypatch):
    from app.services import assistant_llm

    def plan_for(tag):
        async def fake_plan(schema, message, context=None, retry_error=None, history=None):
            return {"kind": "query", "usage": {}, "query": {
                "entity": "purchase_order", "metrics": ["amount"],
                "where": [{"field": "number", "op": "like", "value": f"PO-FX-{tag}"}],
                "period": {"from": "2099-05-01", "to": "2099-05-31"}}}

        async def fake_narrate(message, query, result):
            return {"text": "折合 CAD 约 220。其中两张是 USD 单。", "usage": {}}

        monkeypatch.setattr(assistant_llm, "plan", fake_plan)
        monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    return plan_for


def _rates(monkeypatch, table):
    from app.services import assistant_port

    real = assistant_port.DirectPort.ask

    async def ask(self, name, /, **args):
        if name != "fx_rates":
            return await real(self, name, **args)
        return {"rates": [{**p, "rate": table.get((p["currency"], p["day"]))} for p in args["pairs"]]}
    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)


async def test_each_amount_at_its_own_dates_rate(test_engine, admin_client, planned, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag)
    planned(tag)
    _rates(monkeypatch, {("USD", "2099-05-02"): "1.4", ("USD", "2099-05-03"): "1.5"})
    r = await admin_client.post(CHAT, json={"message": "2099年5月采购额换算成 CAD 是多少？"})
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    # 100 × 1.4 + 50 × 1.5 = 215.00; plus CAD 10.00 = 225.00
    assert "USD 150.00 = CAD 215.00（汇率 1.4–1.5）" in answer
    assert "合计 CAD 225.00" in answer
    assert "约 220" not in answer                   # its own conversion goes
    assert "其中两张是 USD 单" in answer


async def test_a_missing_rate_stops_the_conversion(test_engine, admin_client, planned, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag)
    planned(tag)
    _rates(monkeypatch, {("USD", "2099-05-02"): "1.4"})
    r = await admin_client.post(CHAT, json={"message": "2099年5月采购额换算成 CAD 是多少？"})
    answer = r.json()["answer"]
    assert "未换算成 CAD：Finance 没有 USD 2099-MAY-03 的汇率" in answer
    assert "合计 CAD" not in answer and "约 220" not in answer


async def test_without_the_rates_nothing_is_converted(test_engine, admin_client, planned):
    # The built-in Assistant (EPMS, forwarding off) does not serve fx_rates: said, not guessed.
    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag)
    planned(tag)
    r = await admin_client.post(CHAT, json={"message": "2099年5月采购额换算成 CAD 是多少？"})
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    assert "未换算成 CAD：暂时读不到汇率" in answer and "约 220" not in answer
