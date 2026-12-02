"""Median beside the mean (PRD draft AST-066 #29, decided by Cassie 2026-12-02).

A few very large or very slow documents pull an average up; the middle value says
what is usual. The shared engine works it out exactly (percentile_cont), and an
average asked for brings the median of the same field with it.
"""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import assistant_chat
from tests.test_assistant_calc_batch2 import _inv, _uid, _vendor

QUERY = "/api/v1/assistant/query"


async def test_the_middle_value_not_the_mean(test_engine, admin_client):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        v = await _vendor(db, tag)
        db.add_all([_inv(v, uid, f"INV-MD{tag}-{n}", total=t, currency="CAD")
                    for n, t in enumerate(("10", "20", "90"))])
        await db.commit()
    r = await admin_client.post(QUERY, json={
        "entity": "invoice", "metrics": ["avg_total", "median_total"],
        "where": [{"field": "internal_ref", "op": "like", "value": f"INV-MD{tag}"}]})
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    assert Decimal(str(row["avg_total"])) == Decimal("40")       # (10 + 20 + 90) / 3
    assert Decimal(str(row["median_total"])) == Decimal("20")    # the middle one
    # Money is split by currency for a median as for a mean.
    assert row.get("currency") == "CAD"


async def test_an_even_count_takes_the_halfway_point(test_engine, admin_client):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        v = await _vendor(db, tag)
        db.add_all([_inv(v, uid, f"INV-ME{tag}-{n}", total=t, currency="CAD")
                    for n, t in enumerate(("10", "20", "30", "100"))])
        await db.commit()
    r = await admin_client.post(QUERY, json={
        "entity": "invoice", "metrics": ["median_total"],
        "where": [{"field": "internal_ref", "op": "like", "value": f"INV-ME{tag}"}]})
    assert Decimal(str(r.json()["rows"][0]["median_total"])) == Decimal("25")   # (20 + 30) / 2


def test_an_average_brings_its_median():
    q = assistant_chat._median_beside_mean({"entity": "invoice", "metrics": ["avg_days_to_pay"]})
    assert q["metrics"] == ["avg_days_to_pay", "median_days_to_pay"]
    q = assistant_chat._median_beside_mean({"entity": "purchase_order",
                                            "metrics": ["count", "avg_amount", "avg_pr_to_po_days"]})
    assert q["metrics"] == ["count", "avg_amount", "avg_pr_to_po_days",
                            "median_amount", "median_pr_to_po_days"]
    # Nothing added where there is no average, or it is already there.
    assert assistant_chat._median_beside_mean({"entity": "invoice", "metrics": ["count"]})["metrics"] == ["count"]
    q = {"entity": "invoice", "metrics": ["avg_total", "median_total"]}
    assert assistant_chat._median_beside_mean(q) == q
