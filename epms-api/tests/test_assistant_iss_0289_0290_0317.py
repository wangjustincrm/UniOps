"""ISS-0289, ISS-0290, ISS-0317 (2026-12-01).

0289: the PO-against-invoices answer named the PO's goods receipts to a caller
      who may not see goods receipts; the PO page reads them through the GR list,
      behind View GR.
0290: approval-progress and payment answers about one PA did not leave out OA's
      retired Direct PAs (no PO, no agreement, source 'oa_direct'), which the PA
      pages leave out (ontology.epms_owned_pa).
0317: "CRM01001 还剩多少预算" with an account and no cost centre was answered with
      every cost centre's variance, a different figure; the balance needs both.
"""
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.gr import GoodsReceipt
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _vendor(db, tag):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"V {tag}", category="Services",
               contact_name="A", contact_email="a@t.test")
    db.add(v)
    await db.flush()
    return v


# ── ISS-0289 ─────────────────────────────────────────────────────────────────

def _scope(view_gr: bool) -> dict:
    # Unrestricted rows; only the permission keys differ.
    return {"perms": {"view_po": True, "view_invoice": True, "view_gr": view_gr},
            "po_subq": None, "gr_po_subq": None}


async def test_goods_receipt_numbers_only_with_view_gr(test_engine, admin_client):
    from app.services import po_match_view

    tag = uuid.uuid4().hex[:6]
    uid = _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        po = PurchaseOrder(number=f"PO-G{tag}-2611-01", title="t", type=2, vendor_id=v.id,
                           vendor_name=v.name, total=Decimal("10"), subtotal=Decimal("10"),
                           status="issued", created_by=uid)
        db.add(po)
        await db.flush()
        db.add(GoodsReceipt(number=f"GR-G{tag}-0001", title="r", po_id=po.id, po_number=po.number,
                            vendor_id=v.id, vendor_name=v.name, gr_type="physical", procurement_type=3,
                            status="collected", created_by=uid,
                            received_at=datetime(2026, 11, 2, 14, tzinfo=timezone.utc)))
        await db.commit()
        seen = await po_match_view.compare(db, _scope(True), po.number)
        hidden = await po_match_view.compare(db, _scope(False), po.number)
    assert seen["goods_receipts"] == [f"GR-G{tag}-0001"] and seen["goods_receipts_hidden"] is False
    assert hidden["goods_receipts"] == [] and hidden["goods_receipts_hidden"] is True
    # The rest of the answer is the same: invoices and the match facts do not need View GR.
    assert {k: v for k, v in hidden.items() if not k.startswith("goods_receipts")} == \
        {k: v for k, v in seen.items() if not k.startswith("goods_receipts")}


# ── ISS-0290 ─────────────────────────────────────────────────────────────────

async def _pa(test_engine, client, tag, source):
    uid = _uid(client)
    number = f"PA-O{tag}-{source[:3]}"
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        db.add(PaymentApplication(pa_number=number, title="t", vendor_id=v.id, vendor_name=v.name,
                                  subtotal=Decimal("5"), payment_amount=Decimal("5"), created_by=uid,
                                  status="processed", source=source,
                                  paid_at=datetime(2026, 11, 3, tzinfo=timezone.utc)))
        await db.commit()
    return number


async def test_oa_direct_pas_are_left_out_of_payment_and_progress(test_engine, admin_client):
    from app.core.access_scope import build_scope
    from app.services import assistant_answers, workflow_view

    tag = uuid.uuid4().hex[:6]
    oa = await _pa(test_engine, admin_client, tag, "oa_direct")
    epms = await _pa(test_engine, admin_client, tag, "direct")
    async with _factory(test_engine)() as db:
        user = {"sub": str(_uid(admin_client)), "role": "system_admin"}
        scope = await build_scope(db, user)
        assert await assistant_answers.payment_facts(db, scope, oa) is None
        assert await workflow_view.resolve(db, scope, "pa", oa, None) is None
        # An EPMS PA without a PO (a Direct PA) is still answered.
        assert (await assistant_answers.payment_facts(db, scope, epms))["pa_number"] == epms
        assert (await workflow_view.resolve(db, scope, "pa", epms, None)).pa_number == epms


# ── ISS-0317 ─────────────────────────────────────────────────────────────────

async def _ask(monkeypatch, planned, message):
    from app.api.v1 import assistant_chat

    asked = []

    class Port:
        async def ask(self, name, **kw):
            asked.append(name)
            return {"allowed": True, "rows": [], "currency": "CAD"}

    async def fake_guide(m, payload):
        return {"text": "variance", "usage": {}}

    async def no_usage(*a, **k):
        return None

    from app.services import assistant_llm
    monkeypatch.setattr(assistant_llm, "narrate_guide", fake_guide)
    monkeypatch.setattr(assistant_llm, "record_usage", no_usage)
    out = await assistant_chat._answer_budget_variance(
        Port(), SimpleNamespace(message=message), planned, {})
    return out, asked


async def test_an_account_alone_asks_for_the_cost_centre(monkeypatch):
    out, asked = await _ask(monkeypatch, {"account_code": "CRM01001"}, "CRM01001 还剩多少预算？")
    assert asked == []                                  # no other figure is read
    assert "科目 CRM01001 是哪个成本中心的" in out["answer"]


async def test_a_cost_centre_alone_asks_for_the_account(monkeypatch):
    out, asked = await _ask(monkeypatch, {"cost_center": "MOH-ENG"}, "How much budget is left on MOH-ENG?")
    assert asked == [] and out["_fixed_text"]
    assert "Which budget account of MOH-ENG do you mean?" in out["answer"]


async def test_a_variance_question_is_answered_as_before(monkeypatch):
    out, asked = await _ask(monkeypatch, {"cost_center": "MOH-ENG"}, "MOH-ENG 今年预算执行情况怎么样？")
    assert asked == ["budget_variance"] and out["answer"] == "variance"
