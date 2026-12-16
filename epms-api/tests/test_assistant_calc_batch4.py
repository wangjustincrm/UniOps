"""Calculation batch 4, trends and statistics (PRD draft AST-066, decided by Cassie 2026-12-02).

Month-by-month totals with the change from each month to the next; the groups of
a share answer taken together; a material's price order after order; receipt lines
marked discrepancy or damaged out of all; days from PR approval to the PO.
"""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.approval import ApprovalEvent
from app.models.gr import GoodsReceipt, GrLineItem
from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.services import answer_facts

QUERY = "/api/v1/assistant/query"
CHAT = "/api/v1/assistant/chat"


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _vendor(db, tag):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Calc4 {tag}", category="Services",
               contact_name="A", contact_email="a@t.test")
    db.add(v)
    await db.flush()
    return v


def _plan(monkeypatch, query, said):
    from app.services import assistant_llm

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": query}

    async def fake_narrate(message, query, result):
        return {"text": said, "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)


# ── month by month ───────────────────────────────────────────────────────────

def test_trend_month_by_month():
    result = {"entity": "purchase_order", "currency_split": "currency", "rows": [
        {"created_at:month": "2099-09-01", "currency": "CAD", "amount": "1000.00"},
        {"created_at:month": "2099-10-01", "currency": "CAD", "amount": "1500.00"},
        {"created_at:month": "2099-11-01", "currency": "CAD", "amount": "1200.00"}]}
    query = {"entity": "purchase_order", "metrics": ["amount"], "group_by": ["created_at:month", "currency"]}
    answer_facts._trend(None, "最近三个月每月采购额和环比", query, result)
    zh = result["said_with_this_list"][0][2]
    assert "2099-09 CAD 1,000.00；2099-10 CAD 1,500.00（+500.00，+50.0%）；2099-11 CAD 1,200.00（-300.00，-20.0%）" in zh


# ── shares together ──────────────────────────────────────────────────────────

def test_listed_groups_together():
    result = {"entity": "purchase_order", "currency_split": "currency",
              "totals": [{"currency": "CAD", "amount": "1000.00"}],
              "rows": [{"vendor_name": "A", "currency": "CAD", "amount": "500.00"},
                       {"vendor_name": "B", "currency": "CAD", "amount": "132.00"}]}
    query = {"entity": "purchase_order", "metrics": ["amount"], "group_by": ["vendor_name"]}
    answer_facts._shares(None, "前两家供应商占采购额多少？", query, result)
    zh = result["said_with_this_list"][0][2]
    assert "A 50.0%" in zh and "B 13.2%" in zh
    assert "以上 2 项合计 63.2%（CAD 632.00 ÷ CAD 1,000.00）" in zh


# ── price, order after order ─────────────────────────────────────────────────

async def test_price_order_after_order(test_engine, admin_client, monkeypatch):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        for i, price in enumerate(("10.00000", "11.00000", "9.90000")):
            po = PurchaseOrder(number=f"PO-PX{tag}-{i}", title="t", type=3, vendor_id=v.id, vendor_name=v.name,
                               subtotal=Decimal(price), total=Decimal(price), status="issued", created_by=uid,
                               created_at=datetime(2099, 3 + i, 5, 15, tzinfo=timezone.utc))
            db.add(po)
            await db.flush()
            db.add(PoLineItem(po_id=po.id, description="seal", material_id=f"MAT-{tag}", qty=Decimal("1"),
                              unit="pcs", unit_price=Decimal(price), line_total=Decimal(price)))
        await db.commit()
    _plan(monkeypatch, {"entity": "po_line", "select": ["unit_price"],
                        "where": [{"field": "material_id", "op": "eq", "value": f"MAT-{tag}"}]},
          "价格先涨了 15% 后来又降了。")
    r = await admin_client.post(CHAT, json={"message": f"物料 MAT-{tag} 最近几次采购单价变化怎么样？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "（+10.0%）" in a and "（-10.0%）" in a                    # 10 → 11 → 9.9
    assert "最低 CAD 9.90000，最高 CAD 11.00000" in a
    assert "15%" not in a


# ── receipt lines marked on arrival ──────────────────────────────────────────

async def test_receipt_discrepancy_rate(test_engine, admin_client, monkeypatch):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        po = PurchaseOrder(number=f"PO-GX{tag}-1", title="t", type=2, vendor_id=v.id, vendor_name=v.name,
                           subtotal=Decimal("4"), total=Decimal("4"), status="issued", created_by=uid)
        db.add(po)
        await db.flush()
        gr = GoodsReceipt(number=f"GR-GX{tag}-1", title="r", po_id=po.id, po_number=po.number, vendor_id=v.id,
                          vendor_name=v.name, gr_type="physical", procurement_type=2, status="collected",
                          created_by=uid, received_at=datetime(2099, 5, 2, 15, tzinfo=timezone.utc))
        db.add(gr)
        await db.flush()
        for i, cond in enumerate(("good", "good", "damaged", "discrepancy")):
            db.add(GrLineItem(gr_id=gr.id, description=f"l{i}", qty_ordered=Decimal("1"), qty_received=Decimal("1"),
                              unit="pcs", unit_price=Decimal("1"), line_total=Decimal("1"), sort_order=i,
                              condition=cond))
        await db.commit()
    _plan(monkeypatch, {"entity": "gr_line", "metrics": ["count"],
                        "where": [{"field": "receipt.number", "op": "eq", "value": f"GR-GX{tag}-1"}]},
          "问题行大约占三成。")
    r = await admin_client.post(CHAT, json={"message": f"GR-GX{tag}-1 的收货差异率是多少？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "差异 1 行，损坏 1 行，共 4 行中的 2 行（2 ÷ 4 = 50.0%）" in a


# ── PR approval to PO ────────────────────────────────────────────────────────

async def test_days_from_pr_approval_to_po(test_engine, admin_client):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        pr = PurchaseRequest(number=f"PR-2099{tag[:4]}-0002", title="t", type=2, status="approved",
                             amount=Decimal("5"), created_by=uid)
        db.add(pr)
        await db.flush()
        db.add(ApprovalEvent(id=uuid.uuid4(), document_type="pr", document_id=pr.id, document_number=pr.number,
                             step_idx=0, action="approve", actor_id=uid, actor_role="dept_manager",
                             created_at=datetime(2099, 6, 1, 15, tzinfo=timezone.utc)))
        db.add(PurchaseOrder(number=f"PO-PR{tag}-1", title="t", type=2, vendor_id=v.id, vendor_name=v.name,
                             subtotal=Decimal("5"), total=Decimal("5"), status="issued", created_by=uid,
                             pr_id=pr.id, created_at=datetime(2099, 6, 4, 15, tzinfo=timezone.utc)))
        await db.commit()
    r = await admin_client.post(QUERY, json={
        "entity": "purchase_order", "select": ["number", "pr_to_po_days"],
        "where": [{"field": "number", "op": "eq", "value": f"PO-PR{tag}-1"}]})
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["pr_to_po_days"] == 3
