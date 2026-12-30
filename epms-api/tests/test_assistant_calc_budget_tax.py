"""Budget sums and document tax by the server, never by the model (PRD draft AST-055).

Production, 2026-11-13: "预算再加 1 万够不够" — no budget was read, the 10,000 was
added to the PR's amount, and the reply said "not enough". PA-20261111-0004, a
freight PA: the model took subtotal × 13 % and said the system's tax was "17.32
short"; a PA's tax comes from its linked invoices (rule card pa_tax).
"""
import uuid
from decimal import Decimal
from types import SimpleNamespace

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.services import answer_facts

BALANCE = {"allowed": True, "found": True, "fiscal_year": 2026, "cost_center_code": "MOH-ENG",
           "cost_center_name": "Engineering", "account_code": "CRM0090202", "currency": "CAD",
           "annual_budget": "50000.00", "committed": "0.00", "actual_spent": "42125.50",
           "available": "7874.50", "over_budget_by": None}


# ── what-if amounts ──────────────────────────────────────────────────────────

def test_extra_amount_is_read_from_the_question():
    assert answer_facts.extra_amount("预算再加 1 万够不够？") == Decimal("10000")
    assert answer_facts.extra_amount("再加一万够吗") == Decimal("10000")
    assert answer_facts.extra_amount("追加 2,500 后还剩多少") == Decimal("2500")
    assert answer_facts.extra_amount("If we add another 5k, how much is left?") == Decimal("5000")
    assert answer_facts.extra_amount("increase by $12,000") == Decimal("12000")
    assert answer_facts.extra_amount("MOH-ENG 还剩多少预算") is None
    # Not money: a count, or a numeral without 万 / 千.
    assert answer_facts.extra_amount("再加一个成本中心呢？") is None
    assert answer_facts.extra_amount("add another 5 cost centres") is None


# ── one cost centre × account ────────────────────────────────────────────────

def test_balance_sums_and_share_used():
    en, zh, pcts = answer_facts.budget_balance_sentences(BALANCE, "MOH-ENG CRM0090202 还剩多少")
    assert "可用 = 年度预算 50,000.00 − 已承诺 0.00 − 已发生 42,125.50 = 7,874.50" in zh
    assert "使用率 = （0.00 + 42,125.50）÷ 50,000.00 = 84.3%" in zh
    assert "available = annual budget 50,000.00 − committed 0.00 − actual 42,125.50 = 7,874.50" in en
    assert pcts == ["84.3"]


def test_an_extra_amount_is_added_to_what_is_available():
    _en, zh, _ = answer_facts.budget_balance_sentences(BALANCE, "预算再加 1 万够不够？")
    assert "如再追加 CAD 10,000.00：可用 = 7,874.50 + 10,000.00 = 17,874.50" in zh


def test_no_share_used_of_a_zero_budget():
    zero = {**BALANCE, "annual_budget": "0.00", "actual_spent": "120.00", "available": "-120.00"}
    en, zh, pcts = answer_facts.budget_balance_sentences(zero, "how much is left")
    assert "年度预算为 0，无法计算使用率" in zh and "The annual budget is 0" in en
    assert pcts == [] and "%" not in zh


def test_nothing_is_worked_out_without_a_balance():
    assert answer_facts.budget_balance_sentences({"allowed": True, "found": False}, "x") is None
    assert answer_facts.budget_balance_sentences(
        {**BALANCE, "balance_unavailable": "down"}, "x") is None


async def test_the_balance_answer_leads_with_the_code_sums(monkeypatch):
    from app.api.v1 import assistant_chat
    from app.services import assistant_llm

    class Port:
        async def ask(self, name, **kw):
            assert name == "account_balance"
            return BALANCE

    async def fake_guide(message, payload):
        assert payload["from_code"]["budget_sums"].startswith("MOH-ENG / CRM0090202")
        return {"text": "MOH-ENG 的预算已经用了约 84.25%。加上 1 万之后还剩 17,874.50。", "usage": {}}

    async def no_usage(*a, **k):
        return None

    monkeypatch.setattr(assistant_llm, "narrate_guide", fake_guide)
    monkeypatch.setattr(assistant_llm, "record_usage", no_usage)
    out = await assistant_chat._answer_account_balance(
        Port(), SimpleNamespace(message="MOH-ENG CRM0090202 预算再加 1 万够不够？"),
        {"cost_center": "MOH-ENG", "account_code": "CRM0090202"}, {}, 2026)
    text = out["answer"]
    assert text.startswith("MOH-ENG / CRM0090202，2026 财年（CAD）：可用 = ")
    assert "84.25%" not in text                     # its own percentage goes
    assert "加上 1 万之后还剩 17,874.50" in text     # a sentence with no figure of its own stays


async def test_variance_percentages_not_from_the_service_go(monkeypatch):
    from app.api.v1 import assistant_chat
    from app.services import assistant_llm

    result = {"allowed": True, "currency": "CAD", "fiscal_year": 2026, "through_month": 11,
              "rows": [{"cost_center": "MOH-ENG", "annual_plan": "1000", "actual_to_date": "250",
                        "variance_vs_annual": "750", "variance_pct_vs_annual": "75.0"}],
              "totals": {"variance_pct_vs_annual": "75.0"}}

    class Port:
        async def ask(self, name, **kw):
            return result

    async def fake_guide(message, payload):
        return {"text": "MOH-ENG 还剩 75.0%。整体执行率约 26%。", "usage": {}}

    async def no_usage(*a, **k):
        return None

    monkeypatch.setattr(assistant_llm, "narrate_guide", fake_guide)
    monkeypatch.setattr(assistant_llm, "record_usage", no_usage)
    out = await assistant_chat._answer_budget_variance(
        Port(), SimpleNamespace(message="今年预算执行情况"), {"fiscal_year": 2026}, {})
    assert "75.0%" in out["answer"] and "26%" not in out["answer"]


# ── a document's tax ─────────────────────────────────────────────────────────

def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def test_the_recorded_tax_is_said_and_a_recomputed_one_goes(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag = uuid.uuid4().hex[:6]
    number = f"PO-TAX-{tag}"
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Tax {tag}", category="Services",
                   contact_name="A", contact_email="a@t.test")
        db.add(v)
        await db.flush()
        db.add(PurchaseOrder(number=number, title="t", type=2, vendor_id=v.id, vendor_name=v.name,
                             subtotal=Decimal("251.23"), tax_amount=Decimal("15.34"),
                             total=Decimal("266.57"), status="issued", created_by=_uid(admin_client)))
        await db.commit()

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "select": ["number", "subtotal", "tax_amount", "total"],
            "where": [{"field": "number", "op": "eq", "value": number}]}}

    async def fake_narrate(message, query, result):
        return {"text": f"{number} 的税额少了 17.32，应为 32.66（251.23 × 13%）。供应商是 Tax {tag}。",
                "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post("/api/v1/assistant/chat", json={"message": f"{number} 的税额对吗？"})
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    assert f"税额以单据记录为准（不另行推算）：{number}：CAD 15.34" in answer or \
        f"税额以单据记录为准（不另行推算）：{number}：15.34" in answer
    assert "17.32" not in answer and "32.66" not in answer
    assert f"供应商是 Tax {tag}" in answer
