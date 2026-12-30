"""Calculation batch 5, OA (PRD draft AST-067, decided by Cassie 2026-12-02).

Mileage and meal caps worked out from OA's own Expense Config (never remembered
defaults); spending against an expense budget account. Receipts in another
currency are not converted (her decision).
"""
import pytest

from app.services import answer_facts

CHAT = "/api/v1/assistant/chat"
POLICY = {"breakfast": "23.00", "lunch": "23.00", "dinner": "46.00", "incidental": "17.30",
          "rate": "0.72", "max_km": "1,000"}


@pytest.fixture
def policy(monkeypatch):
    from app.services import assistant_port

    real = assistant_port.DirectPort.ask

    async def ask(self, name, /, **args):
        if name == "oa_policy":
            return dict(POLICY)
        return await real(self, name, **args)
    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)


async def test_a_round_trip_at_the_policy_rate(admin_client, policy):
    r = await admin_client.post(CHAT, json={"message": "开车去多伦多来回 120 公里能报多少？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "120 公里 × 2（来回）= 240 公里 × 每公里 CAD 0.72（Expense Config 里的政策费率）= CAD 172.80" in a
    assert "超过了政策规定" not in a


async def test_past_the_most_km_is_warned_not_blocked(admin_client, policy):
    r = await admin_client.post(CHAT, json={"message": "How much can I claim for a 600 km round trip?"})
    a = r.json()["answer"]
    assert "600 km × 2 (round trip) = 1200 km × CAD 0.72/km" in a and "CAD 864.00" in a
    assert "more than the 1,000 km a claim may carry" in a and "does not stop the submission" in a


async def test_a_meal_over_its_cap(admin_client, policy):
    r = await admin_client.post(CHAT, json={"message": "晚饭 60 块能报吗？"})
    a = r.json()["answer"]
    assert "晚餐 CAD 60.00 超过上限 CAD 46.00，超出 CAD 14.00（60.00 − 46.00）" in a
    assert "不会被阻止" in a


async def test_caps_over_several_days_are_only_added_up(admin_client, policy):
    r = await admin_client.post(CHAT, json={"message": "出差 3 天，饭费最多能报多少？"})
    a = r.json()["answer"]
    assert "早餐 CAD 23.00；午餐 CAD 23.00；晚餐 CAD 46.00；杂费 CAD 17.30" in a
    assert "（23.00 + 23.00 + 46.00 + 17.30）× 3 = CAD 327.90" in a
    assert "没有每天合计的限制" in a


async def test_a_rule_question_about_meals_is_left_to_the_oa_rules():
    class NoPort:
        async def ask(self, name, **kw):
            raise AssertionError("not a calculation: OA policy must not be read")
    assert await answer_facts.oa_estimate(NoPort(), "餐费需要收据吗？") is None
    assert await answer_facts.oa_estimate(NoPort(), "里程报销需要附件吗？") is None


async def test_without_the_expense_config_no_figures_are_made_up():
    class DownPort:
        async def ask(self, name, **kw):
            raise RuntimeError("OA cannot be read")
    assert await answer_facts.oa_estimate(DownPort(), "来回 100 公里能报多少") is None


BALANCE = {"allowed": True, "found": True, "fiscal_year": 2026, "cost_center_code": "MOH-ENG",
           "account_code": "CRM0090202", "currency": "CAD", "annual_budget": "50000.00",
           "committed": "0.00", "actual_spent": "42125.50", "available": "7874.50"}


def test_spending_comes_off_what_is_left():
    _en, zh, _ = answer_facts.budget_balance_sentences(BALANCE, "这个科目再报 500 会不会超？")
    assert "如再花 CAD 500.00：7,874.50 − 500.00 = 7,374.50，不会超出预算" in zh
    _en, zh, _ = answer_facts.budget_balance_sentences(BALANCE, "还要花 1 万够吗")
    assert "如再花 CAD 10,000.00：7,874.50 − 10,000.00 = -2,125.50，会超出预算 CAD 2,125.50" in zh
    # Adding budget is still adding.
    _en, zh, _ = answer_facts.budget_balance_sentences(BALANCE, "预算再加 1 万够不够？")
    assert "如再追加 CAD 10,000.00：可用 = 7,874.50 + 10,000.00 = 17,874.50" in zh
