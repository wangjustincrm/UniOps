"""AST-062: "X 加税是多少" worked out at the master-data rate by code.

A PR records no tax, nor does an amount typed in a question. The rate comes from
master data (every signed-in user reads the tax codes, as the PR and PO forms do):
the code or province the question names, else Ontario HST, where the plant is —
and the answer says so (Cassie, 2026-12-01). A PO, PA or invoice keeps the tax it
records (AST-060), so a question naming one is not estimated. The codes below are
the test site's own (dev4 master data, 2026-12-01).
"""
import uuid
from decimal import Decimal

import pytest
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.pr import PurchaseRequest
from app.services import answer_facts

CHAT = "/api/v1/assistant/chat"
CODES = [
    {"code": "EXEMPT", "name": "Exempt 0% (no ITC)", "tax_type": "NONE", "province": None, "rate": "0.00000"},
    {"code": "GST", "name": "GST 5% (federal)", "tax_type": "GST", "province": None, "rate": "0.05000"},
    {"code": "HST_NS", "name": "HST 14% Nova Scotia", "tax_type": "HST", "province": "NS", "rate": "0.14000"},
    {"code": "HST_ON", "name": "HST 13% Ontario", "tax_type": "HST", "province": "ON", "rate": "0.13000"},
    {"code": "PST_BC", "name": "PST 7% British Columbia", "tax_type": "PST", "province": "BC", "rate": "0.07000"},
    {"code": "QST", "name": "QST 9.975% Quebec", "tax_type": "QST", "province": "QC", "rate": "0.09975"},
    {"code": "ZERO", "name": "Zero-rated 0%", "tax_type": "NONE", "province": None, "rate": "0.00000"},
]


def test_asked():
    assert answer_facts.asks_plus_tax("1,000 加税是多少？")
    assert answer_facts.asks_plus_tax("What is 2500 plus tax?")
    assert not answer_facts.asks_plus_tax("PO-ABC-2611-01 含税金额是多少？")      # recorded tax (AST-060)
    assert not answer_facts.asks_plus_tax("本月采购额是多少？")


def test_a_count_is_not_an_amount():
    assert answer_facts._typed_amount("上个月 3 张 PR 含税多少") is None
    assert answer_facts._typed_amount("total of 3 POs with tax") is None
    assert answer_facts._typed_amount("1,000 加税是多少") == Decimal("1000")
    assert answer_facts._typed_amount("1.5万 含税多少") == Decimal("15000")
    assert answer_facts._typed_amount("2500 plus tax") == Decimal("2500")


def test_which_codes():
    assert [c["code"] for c in answer_facts._codes_for("1000 加税", CODES)[0]] == ["HST_ON"]
    assert answer_facts._codes_for("500 plus tax on that", CODES)[1] == "plant"       # "on" is a word
    assert [c["code"] for c in answer_facts._codes_for("500 plus tax in ON", CODES)[0]] == ["HST_ON"]
    assert [c["code"] for c in answer_facts._codes_for("HST-NS 加税", CODES)[0]] == ["HST_NS"]
    assert [c["code"] for c in answer_facts._codes_for("hst ns plus tax", CODES)[0]] == ["HST_NS"]
    # A province without HST also charges the federal GST, which has no province.
    assert [c["code"] for c in answer_facts._codes_for("魁北克加税", CODES)[0]] == ["GST", "QST"]
    assert [c["code"] for c in answer_facts._codes_for("BC plus tax", CODES)[0]] == ["GST", "PST_BC"]


@pytest.fixture
def codes(monkeypatch):
    from app.services import assistant_port

    real = assistant_port.DirectPort.ask
    table = {"codes": list(CODES)}

    async def ask(self, name, /, **args):
        if name == "tax_codes":
            return table
        return await real(self, name, **args)
    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)
    return table


async def test_an_amount_with_no_code_uses_ontario_hst_and_says_so(admin_client, codes):
    r = await admin_client.post(CHAT, json={"message": "1,000 加税是多少？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "HST_ON（HST 13% Ontario）：1,000.00 × 13% = 130.00；含税合计 1,000.00 + 130.00 = 1,130.00" in a
    assert "按工厂所在的安大略省 HST 计算" in a and "这是估算" in a


async def test_a_province_named_gets_its_taxes_and_their_sum(admin_client, codes):
    r = await admin_client.post(CHAT, json={"message": "2000 在魁北克加税是多少"})
    a = r.json()["answer"]
    assert ("GST（GST 5% (federal)）：2,000.00 × 5% = 100.00；QST（QST 9.975% Quebec）：2,000.00 × 9.975% = 199.50；"
            "税额合计 100.00 + 199.50 = 299.50；含税合计 2,000.00 + 299.50 = 2,299.50") in a
    assert "安大略" not in a


async def test_a_code_named_is_used(admin_client, codes):
    r = await admin_client.post(CHAT, json={"message": "What is 500 plus tax at HST-NS?"})
    a = r.json()["answer"]
    assert "HST_NS (HST 14% Nova Scotia): 500.00 × 14% = 70.00; total with tax 500.00 + 70.00 = 570.00" in a
    assert "Ontario HST is used" not in a


async def test_no_plant_code_no_estimate(admin_client, codes):
    codes["codes"] = [c for c in CODES if c["province"] != "ON"]
    r = await admin_client.post(CHAT, json={"message": "1000 加税多少"})
    a = r.json()["answer"]
    assert "没有对应的税码" in a and "×" not in a


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def _pr(test_engine, client, amount, currency):
    number = f"PR-2099{uuid.uuid4().int % 10000:04d}-{uuid.uuid4().int % 10000:04d}"
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        db.add(PurchaseRequest(number=number, title="t", type=2, status="draft", amount=Decimal(amount),
                               currency=currency, created_by=_uid(client)))
        await db.commit()
    return number


async def test_a_prs_amount_is_read_under_the_askers_scope(test_engine, admin_client, codes):
    number = await _pr(test_engine, admin_client, "1000.00", "CAD")
    r = await admin_client.post(CHAT, json={"message": f"{number} 加税是多少？"})
    a = r.json()["answer"]
    assert f"{number} 金额 CAD 1,000.00（PR 不记录税额）" in a
    assert "1,000.00 × 13% = 130.00；含税合计 1,000.00 + 130.00 = 1,130.00" in a


async def test_a_foreign_currency_pr_is_not_estimated(test_engine, admin_client, codes):
    number = await _pr(test_engine, admin_client, "800.00", "USD")
    r = await admin_client.post(CHAT, json={"message": f"{number} 加税是多少？"})
    a = r.json()["answer"]
    assert "系统只对 CAD 金额计税" in a and "×" not in a
