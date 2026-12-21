"""Assistant, tracker fixes of 2026-11-25, group C: how an order was placed, the
remittance advice, credits after a paid PA, the settlement of a prepayment, several
dashboard figures at once, the date in a document number.

The model never cooperates here: the planner takes another route than it should and
every narrator writes the wrong sentence production wrote. The reply must be right
all the same, and not carry that sentence.
"""
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PurchaseOrder
from app.services import (answer_facts, assistant_answers, assistant_llm, code_answers, fact_replies,
                          next_step, reply_language, workflow_view)
from tests.test_assistant_asst2_b import _REMITTANCE_TABLE
from tests.test_assistant_asst2_h import _credits, _factory, _tag, _vendor
from tests.test_assistant_iss_batch4 import _seed_chain, _stub, _uid

CHAT = "/api/v1/assistant/chat"


async def _ask(client, message: str, history=None, context=None) -> dict:
    r = await client.post(CHAT, json={"message": message, "history": history or [],
                                      **({"context": context} if context else {})})
    assert r.status_code == 200, r.text
    return r.json()


def _pa_number() -> str:
    return f"PA-2026{uuid.uuid4().int % 10**4:04d}-{uuid.uuid4().int % 10**4:04d}"


# ── ISS-0013: was the order sent to the vendor ───────────────────────────────

async def _po(test_engine, client, status: str, **kw) -> PurchaseOrder:
    async with _factory(test_engine)() as db:
        v = await _vendor(db, name=kw.pop("vendor", None) or f"Raise The Standard {_tag()}")
        po = PurchaseOrder(number=f"PO-{_tag()}-2605-03", title="t", type=2, vendor_id=v.id,
                           vendor_name=v.name, subtotal=Decimal("1"), total=Decimal("1"),
                           status=status, created_by=_uid(client), **kw)
        db.add(po)
        await db.commit()
        return po


@pytest.mark.parametrize("status", ["issued", "fully_received", "closed", "partially_received"])
async def test_a_po_without_a_placement_record_is_neither_sent_nor_not_sent(
        test_engine, admin_client, monkeypatch, status):
    """PO-079-2605-03, carried over from the old system: "已经发给供应商 Raise The
    Standard 了" in one answer, "还没有发给供应商" in the next."""
    po = await _po(test_engine, admin_client, status)
    plan = {"kind": "query", "query": {
        "entity": "purchase_order", "select": ["number", "status"],
        "where": [{"field": "number", "op": "eq", "value": po.number, "because": "po"}]}}
    for wrong in (f"是的，已经发给供应商 {po.vendor_name} 了。", "还没有发给供应商。还没有向供应商下单。"):
        _stub(monkeypatch, plans=[plan] * 3, narration=wrong)
        for question in (f"{po.number} 已经发给供应商了吗？", f"{po.number} 供应商收到了吗？",
                         f"{po.number} 下单了吗？"):
            answer = (await _ask(admin_client, question))["answer"]
            assert answer.startswith(po.number), answer
            assert "在 EPMS 里没有下单记录" in answer and "无法判断是否已经发给供应商" in answer
            assert "已经发给供应商 " not in answer and "还没有" not in answer
    _stub(monkeypatch, plans=[plan] * 2, narration="Yes, the vendor has received it.")
    for question in (f"Has {po.number} been sent to the vendor?",
                     f"Has the vendor received {po.number}?"):
        answer = (await _ask(admin_client, question))["answer"]
        assert "has no EPMS placement record" in answer
        assert "EPMS cannot say whether it was sent to the vendor" in answer
        assert "not been placed" not in answer and "Yes" not in answer


async def test_a_draft_is_said_not_to_have_been_placed(test_engine, admin_client, monkeypatch):
    po = await _po(test_engine, admin_client, "draft")
    _stub(monkeypatch, plans=[], narration="已经发给供应商了。")
    answer = (await _ask(admin_client, f"{po.number} 发给供应商了吗？"))["answer"]
    assert answer == f"{po.number} 还没有向供应商下单。"


async def test_on_the_po_page_it_is_this_po(test_engine, admin_client, monkeypatch):
    po = await _po(test_engine, admin_client, "issued", place_order_method="email",
                   place_order_email_to="orders@v.test",
                   placed_at=datetime(2026, 5, 20, 15, tzinfo=timezone.utc))
    _stub(monkeypatch, plans=[{"kind": "cannot", "reason": "x", "explanation": "n/a"}] * 3)
    page = {"app": "epms", "doc_type": "po", "doc_id": str(po.id)}
    answer = (await _ask(admin_client, "已经发给供应商了吗？", context=page))["answer"]
    assert "订单邮件已于2026-MAY-20 发送到 orders@v.test" in answer and "并不记录供应商是否收到" in answer
    # Rules and other things sent, asked on the same page, are not its record.
    for question in ("停用后还能下单吗？", "系统会自动发给供应商吗？", "供应商的发票收到了吗？"):
        answer = (await _ask(admin_client, question, context=page))["answer"]
        assert "orders@v.test" not in answer, question


@pytest.mark.parametrize("q, asked", [
    ("PO-079-2605-03 已经发给供应商了吗？", True), ("PO-079-2605-03 寄给厂商了没有", True),
    ("供应商收到订单了吗？", True), ("PO-079-2605-03 已经下单了吗？", True),
    ("有没有下单", True), ("Has the vendor received PO-079-2605-03?", True),
    ("was it sent to the supplier?", True), ("did the vendor acknowledge the order", True),
    ("PA-20261013-0003 的汇款通知发给供应商了吗？", False), ("货收到了吗？", False),
    ("供应商收到付款了吗？", False), ("贷项发给供应商了吗？", False), ("为什么还没发给供应商？", False),
    ("系统会自动发给供应商吗？", False), ("停用后还能下单吗？", False), ("怎么发给供应商？", False),
    ("Has the vendor received the payment?", False), ("How is the order sent to the vendor?", False),
    ("已下单的 PO 有哪些？", False),
    # Asked politely, it is still asked of the record (found 26/11): the "can" of
    # "can you tell me" is not "can it be sent".
    ("Can you tell me if it was sent to the vendor?", True),
    ("Could you check whether it was sent to the supplier?", True),
    ("Do you know if the vendor received it?", True), ("能帮我看看已经发给供应商了吗？", True),
    ("可以帮忙查一下供应商收到了吗？", True),
    ("Can the system send it to the vendor automatically?", False),
    ("Can you tell me how it is sent to the vendor?", False), ("能帮我看看怎么发给供应商吗？", False),
])
def test_what_asks_whether_the_order_was_sent(q, asked):
    assert answer_facts.asks_if_sent(q) is asked


async def test_the_chain_answer_says_neither_without_a_record(test_engine, admin_client, monkeypatch):
    """The planner follows the chain, the narrator decides from nothing."""
    c = await _seed_chain(test_engine, _uid(admin_client))
    wrong = (f"是的，已经发给供应商了。已经发给 {c.vendor.name} 了。供应商已经收到。还没有发给供应商。"
             "PO 已部分收货。")
    plan = {"kind": "trace", "doc_type": "po", "doc_number": c.po.number}
    _stub(monkeypatch, plans=[plan], narration=wrong)
    answer = (await _ask(admin_client, f"{c.po.number} 已经发给供应商了吗？"))["answer"]
    assert answer.startswith(f"{c.po.number}（状态 Partially Received）在 EPMS 里没有下单记录")
    for words in ("是的", "已经发给供应商了", f"已经发给 {c.vendor.name}", "已经收到", "还没有发给"):
        assert words not in answer, words
    assert "PO 已部分收货。" in answer
    # Not asked: nothing is added, and the claim still goes.
    _stub(monkeypatch, plans=[plan], narration=wrong)
    answer = (await _ask(admin_client, f"{c.po.number} 现在怎么样了？"))["answer"]
    assert "已经发给" not in answer and "下单记录" not in answer and "PO 已部分收货。" in answer
    _stub(monkeypatch, plans=[plan], narration="It was sent to the vendor. The vendor has received it. "
                                               "The PO is partly received.")
    answer = (await _ask(admin_client, f"How is {c.po.number} doing?"))["answer"]
    assert answer == "The PO is partly received."


async def test_the_approval_route_says_it_too(test_engine, admin_client, monkeypatch):
    c = await _seed_chain(test_engine, _uid(admin_client))
    async with _factory(test_engine)() as db:
        (await db.get(PurchaseOrder, c.po.id)).status = "fully_received"
        await db.commit()

    async def fake_build(db, doc_type, doc, token):
        return {"document_number": doc.number, "status": doc.status, "steps": [], "history": [],
                "steps_available": True}
    monkeypatch.setattr(workflow_view, "build", fake_build)
    _stub(monkeypatch, plans=[{"kind": "workflow", "doc_type": "po", "doc_number": c.po.number}],
          narration="还没有向供应商下单。审批已完成。")
    answer = (await _ask(admin_client, f"{c.po.number} 发给供应商了吗？"))["answer"]
    assert "没有下单记录" in answer and "还没有向供应商下单" not in answer and "审批已完成。" in answer


# ── ISS-0066: the remittance advice ──────────────────────────────────────────

async def _paid(test_engine, client, log=(), payments: int = 1, status="processed",
                amount="7175.17", po=None) -> tuple[str, PurchaseOrder]:
    """A PA paid in `payments` parts; `log`: (status, email, minute, parts covered)."""
    uid = _uid(client)
    number = _pa_number()
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        if po is None:
            po = PurchaseOrder(number=f"PO-{_tag()}-2610-01", title="t", type=2, vendor_id=v.id,
                               vendor_name=v.name, subtotal=Decimal("1"), total=Decimal("1"),
                               status="fully_received", created_by=uid)
            db.add(po)
            await db.flush()
        pa = PaymentApplication(pa_number=number, title="t", vendor_id=po.vendor_id, po_id=po.id,
                                po_number=po.number, vendor_name=po.vendor_name,
                                subtotal=Decimal(amount), payment_amount=Decimal(amount),
                                currency="CAD", created_by=uid, status=status,
                                paid_at=datetime(2026, 10, 19, tzinfo=timezone.utc)
                                if status == "processed" else None)
        db.add(pa)
        await db.flush()
        db.add(PaPoLink(pa_id=pa.id, po_id=po.id, po_number=po.number))
        await db.commit()
    records = [uuid.uuid4() for _ in range(payments if status == "processed" else 0)]
    bank = uuid.uuid4()
    async with test_engine.begin() as conn:
        await conn.execute(sa.text(_REMITTANCE_TABLE))
        if records:
            await conn.execute(sa.text(
                "INSERT INTO bank_accounts (id, name, bank_name, currency, is_active, created_at)"
                " VALUES (:id, 'RBC CAD Checking', 'RBC', 'CAD', true, now())"), {"id": bank})
        for r in records:
            await conn.execute(sa.text(
                "INSERT INTO payment_records (id, pa_number, vendor_name, payment_date,"
                " payment_method, amount, credit_applied, currency, status, bank_account_id)"
                " VALUES (:id, :pa, 'V', :d, 'bank_transfer', :a, 0, 'CAD', 'completed', :b)"),
                {"id": r, "pa": number, "d": date(2026, 10, 19), "b": bank,
                 "a": Decimal(amount) / len(records)})
        for state, email, minute, parts in log:
            await conn.execute(sa.text(
                "INSERT INTO payment_remittance_notifications (id, scope_kind, scope_id,"
                " recipient_kind, party_id, party_name, email, payment_record_ids, amount,"
                " currency, status, error, sent_at, created_by) VALUES (:id, 'batch', :s, 'vendor',"
                " :p, 'V', :e, CAST(:ids AS jsonb), 1, 'CAD', :st, :err, :at, :u)"),
                {"id": uuid.uuid4(), "s": uuid.uuid4(), "p": uuid.uuid4(), "e": email, "u": uid,
                 "ids": json.dumps([str(records[i]) for i in parts]), "st": state,
                 "err": "mailbox unavailable" if state == "failed" else None,
                 "at": datetime(2026, 10, 19, 18, minute, tzinfo=timezone.utc)
                 if state == "sent" else None})
    return number, po


WRONG_BOTH = ("是的，汇款通知已经发给供应商了。汇款通知尚未发给供应商。还没有发送。已发送。"
              "The remittance advice has been sent. The remittance advice has not been sent.")
CANNOT = {"kind": "cannot", "reason": "not_in_schema", "explanation": "汇款通知尚未发给供应商。"}


async def test_the_remittance_advice_is_answered_from_the_log_whatever_the_planner(
        test_engine, admin_client, monkeypatch):
    """PA-20261013-0003: "尚未发给供应商" twice, over Sent in Finance (a batch)."""
    number, _po_ = await _paid(test_engine, admin_client, [("sent", "craig@v.test", 42, [0])])
    for plan in (CANNOT, {"kind": "trace", "doc_type": "pa", "doc_number": number},
                 {"kind": "workflow", "doc_type": "pa", "doc_number": number},
                 {"kind": "rules", "areas": ["pa"]}):
        calls = _stub(monkeypatch, plans=[plan], narration=WRONG_BOTH)
        answer = (await _ask(admin_client, f"{number} 的汇款通知发给供应商了吗？"))["answer"]
        assert answer == (f"{number} 已于 2026-OCT-19 付款。"
                          "汇款通知已于 2026-OCT-19 14:42 发送到 craig@v.test。")
        assert not calls["plan"]
    english = (await _ask(admin_client, f"Was the remittance advice for {number} sent to the vendor?"))
    assert english["answer"] == (f"{number} was paid on 2026-OCT-19. Remittance advice sent to "
                                 "craig@v.test on 2026-OCT-19 14:42.")
    # Asked together, all three are answered; one reply, not parts.
    out = await _ask(admin_client, f"{number} 什么时候付的？用的哪个账户？汇款通知发给了谁？什么时候发的？")
    assert out["kind"] == "answer"
    for words in ("已于 2026-OCT-19 付款", "付款账户：RBC CAD Checking", "CAD 7,175.17",
                  "14:42 发送到 craig@v.test"):
        assert words in out["answer"], words


async def test_none_failed_and_part_payments(test_engine, admin_client, monkeypatch):
    _stub(monkeypatch, plans=[], narration=WRONG_BOTH)
    number, _p = await _paid(test_engine, admin_client)
    answer = (await _ask(admin_client, f"{number} 的汇款通知发了吗？"))["answer"]
    assert "这笔付款还没有发送汇款通知：Finance 的汇款通知记录里没有" in answer
    number, _p = await _paid(test_engine, admin_client, [("failed", "x@v.test", 1, [0])])
    answer = (await _ask(admin_client, f"{number} 的汇款通知发了吗？"))["answer"]
    assert "发送到 x@v.test 的汇款通知失败：mailbox unavailable" in answer and "已于 2026-OCT-19 14" not in answer
    # Two payments, two advices; and one advice over both is said once.
    number, _p = await _paid(test_engine, admin_client, [("sent", "a@v.test", 1, [0]),
                                                         ("sent", "b@v.test", 2, [1])], payments=2)
    answer = (await _ask(admin_client, f"{number} 的汇款通知发给谁了？"))["answer"]
    assert answer.count("汇款通知已于") == 2 and "a@v.test" in answer and "b@v.test" in answer
    number, _p = await _paid(test_engine, admin_client, [("sent", "a@v.test", 1, [0, 1])], payments=2)
    answer = (await _ask(admin_client, f"{number} 的汇款通知发给谁了？"))["answer"]
    assert answer.count("汇款通知已于") == 1
    number, _p = await _paid(test_engine, admin_client, status="approved")
    answer = (await _ask(admin_client, f"{number} 的汇款通知发了吗？"))["answer"]
    assert answer == f"{number} 尚未付款（状态 approved），所以还没有汇款通知。"


@pytest.mark.parametrize("what", ["denied", "unreadable"])
async def test_what_cannot_be_read_is_said_neither_way(test_engine, admin_client, monkeypatch, what):
    number, _p = await _paid(test_engine, admin_client, [("sent", "craig@v.test", 42, [0])])

    async def records(db, scope, pa_number):
        return {"denied": True} if what == "denied" else {"payments": [], "remittance": None}
    monkeypatch.setattr(assistant_answers, "payment_records_facts", records)
    _stub(monkeypatch, plans=[], narration=WRONG_BOTH)
    answer = (await _ask(admin_client, f"{number} 的汇款通知发给供应商了吗？"))["answer"]
    assert ("需要 View Finance 权限" in answer and "这里不能说汇款通知有没有发送" in answer
            if what == "denied" else "这里读不到汇款通知是否已发送" in answer)
    for words in ("已经发给", "尚未发给", "还没有发送", "craig"):
        assert words not in answer, words
    # A question that goes its own way (it asks for more): both of the narrator's
    # sentences go there too, and the code says what can be said.
    for plan in ({"kind": "trace", "doc_type": "pa", "doc_number": number},
                 {"kind": "query", "query": {
                     "entity": "payment_record", "select": ["pa_number", "amount"],
                     "where": [{"field": "pa_number", "op": "eq", "value": number, "because": "pa"}]}}):
        _stub(monkeypatch, plans=[plan], narration=WRONG_BOTH + " 审批人是 A。")
        answer = (await _ask(admin_client, f"{number} 审批完以后汇款通知发给供应商了吗？"))["answer"]
        for words in ("已经发给", "尚未发给", "还没有发送。", "。已发送。", "has been sent", "has not been sent"):
            assert words not in answer, (plan["kind"], words, answer)
        assert "审批人是 A。" in answer


async def test_by_its_purchase_its_page_and_the_question_before(test_engine, admin_client, monkeypatch):
    number, po = await _paid(test_engine, admin_client, [("sent", "craig@v.test", 42, [0])])
    _stub(monkeypatch, plans=[CANNOT] * 4, narration=WRONG_BOTH)
    assert "发送到 craig@v.test" in (
        await _ask(admin_client, f"{po.number} 的汇款通知发给供应商了吗？"))["answer"]
    history = [{"role": "user", "text": f"{number} 什么时候付的？"},
               {"role": "assistant", "text": "PA-20261013-0003 …"}]
    assert "发送到 craig@v.test" in (
        await _ask(admin_client, "那汇款通知发了吗？", history))["answer"]
    async with _factory(test_engine)() as db:
        pa = (await db.execute(sa.select(PaymentApplication).where(
            PaymentApplication.pa_number == number))).scalar_one()
    assert "发送到 craig@v.test" in (await _ask(
        admin_client, "汇款通知发给供应商了吗？", context={
            "app": "epms", "doc_type": "pa", "doc_id": str(pa.id)}))["answer"]
    # A rule question is not given this PA's record.
    for rule in ("付款以后系统会自动发汇款通知吗？", "怎么发汇款通知？", "谁可以发汇款通知？"):
        answer = (await _ask(admin_client, rule, history))["answer"]
        assert "craig@v.test" not in answer, rule


async def test_the_next_step_does_not_send_an_advice_already_sent(
        test_engine, admin_client, monkeypatch):
    question = "{} 现在到哪一步了？下一步该谁做什么？"
    sent, _p = await _paid(test_engine, admin_client, [("sent", "craig@v.test", 42, [0])])
    none, _p = await _paid(test_engine, admin_client)
    _stub(monkeypatch, plans=[CANNOT] * 4, narration="汇款通知尚未发送给供应商。PA 已付款。")
    answer = (await _ask(admin_client, question.format(sent)))["answer"]
    assert f"{sent} 已付款，汇款通知已发送。" in answer
    assert "财务（AP Clerk" not in answer and "尚未发送" not in answer and "PA 已付款。" in answer
    answer = (await _ask(admin_client, question.format(none)))["answer"]
    assert f"{none} 已付款。下一步：财务（AP Clerk 或执行付款的人）" in answer

    async def denied(db, scope, pa_number):
        return {"denied": True}
    monkeypatch.setattr(assistant_answers, "payment_records_facts", denied)
    for wrong in ("汇款通知尚未发送给供应商。", "汇款通知已经发送给供应商。"):
        _stub(monkeypatch, plans=[CANNOT] * 2, narration=wrong + "PA 已付款。")
        answer = (await _ask(admin_client, question.format(sent)))["answer"]
        assert f"{sent} 已付款。如果还没有发送，下一步：财务" in answer and wrong not in answer
    english = (await _ask(admin_client, f"What is the next step for {sent}?"))["answer"]
    assert f"{sent} is paid. Next, if it has not been sent yet: Finance" in english


async def test_the_same_conclusion_is_not_written_twice(test_engine, admin_client, monkeypatch):
    async with _factory(test_engine)() as db:
        v = await _vendor(db, name=f"Raise The Standard {_tag()}")
        await db.commit()
    plan = {"kind": "query", "query": {
        "entity": "vendor", "select": ["name", "max_prepayment_pct"],
        "where": [{"field": "name", "op": "eq", "value": v.name, "because": "v"}]}}
    _stub(monkeypatch, plans=[plan], narration=(
        f"{v.name} 没有设置自己的最大预付款百分比，因此适用系统上限 100%，可以预付。联系人是 A。"))
    answer = (await _ask(admin_client, f"供应商 {v.name} 可以预付吗？"))["answer"]
    assert answer.count("适用系统上限") == 1 and "联系人是 A。" in answer
    _stub(monkeypatch, plans=[plan], narration=(
        f"{v.name} has no prepayment cap of its own, so the system cap of 100% applies and it can "
        f"be prepaid. The contact is A."))
    answer = (await _ask(admin_client, f"Can {v.name} be prepaid?"))["answer"]
    assert answer.count("system cap") == 1 and "The contact is A." in answer


def test_a_sentence_with_something_of_its_own_stays():
    said = ("PA-20261013-0003 was paid on 2026-OCT-19.", "PA-20261013-0003 已于 2026-OCT-19 付款。")
    keep = answer_facts.without_restated
    assert keep("PA-20261013-0003 已于 2026-OCT-19 付款了。供应商是 Distribution Qualtech。", said) == \
        "供应商是 Distribution Qualtech。"
    # Another figure, another document, a table, a list: kept.
    for text in ("PA-20261013-0004 已于 2026-OCT-19 付款。", "PA-20261013-0003 已于 2026-OCT-20 付款。",
                 "| PA-20261013-0003 | 已于 2026-OCT-19 付款 |", "- PA-20261013-0003 已于 2026-OCT-19 付款",
                 "Paid.", "PA-20261013-0003 已于 2026-OCT-19 由 Yaping 付款。", "PA-20261013-0003 already went through approval by the Finance Director."):
        assert keep(text, said) == text
    assert keep("随便什么。", ()) == "随便什么。"


# ── ISS-0056: the credits of a paid PA's vendor ──────────────────────────────

async def test_credits_asked_after_a_paid_pa_are_its_vendors(test_engine, admin_client, monkeypatch):
    number, po = await _paid(test_engine, admin_client, amount="18.14")
    await _credits(test_engine, po.vendor_name, [("available", "328.49", "CAD"),
                                                 ("available", "236.95", "CAD"),
                                                 ("available", "9.00", "USD")])
    _stub(monkeypatch, plans=[CANNOT] * 6, narration="没有任何可用的贷项。")
    first = (await _ask(admin_client, f"{number} 扣掉贷项后实际付多少？"))["answer"]
    assert first.startswith(f"{number} 已于 2026-OCT-19 付款。付款账户：RBC CAD Checking")
    assert "可用（Available）" not in first, "not a follow-up: as before"
    # The PA of the person's own question, not one a table listed since.
    history = [{"role": "user", "text": f"{number} 扣掉贷项后实际付多少？"},
               {"role": "assistant", "text": first},
               {"role": "user", "text": "有哪些 PA 待付款？"},
               {"role": "assistant", "text": "| PA-20261013-0003 | 7,175.17 |\n| PA-20261013-0004 | 1 |"}]
    answer = (await _ask(admin_client, "那有可用的贷项吗？", history))["answer"]
    assert f"{po.vendor_name} 当前可用（Available）的 CAD 供应商贷项共 2 张" in answer
    assert "CAD 565.44" in answer and "USD" not in answer
    assert "付款账户" not in answer and "PA-20261013-0003" not in answer
    english = (await _ask(admin_client, "And are there any available credits?", history))["answer"]
    assert f"{po.vendor_name} has 2 Available CAD vendor credits" in english
    # In one message, by number, with what is asked besides.
    answer = (await _ask(admin_client, f"{number} 扣掉贷项后实际付多少？那有可用的贷项吗？"))["answer"]
    assert "付款账户：RBC CAD Checking" in answer and "贷项共 2 张" in answer
    answer = (await _ask(admin_client, f"{number} 的供应商还有可用的贷项吗？"))["answer"]
    assert "贷项共 2 张" in answer and "付款账户" not in answer


async def test_a_part_sees_the_parts_before_it(test_engine, admin_client, monkeypatch):
    """Split by the planner: the last part, alone, names no PA."""
    number, po = await _paid(test_engine, admin_client, amount="18.14")
    await _credits(test_engine, po.vendor_name, [("available", "328.49", "CAD")])
    history = [{"role": "user", "text": "有哪些付款？"},
               {"role": "assistant", "text": "PA-20261013-0003 已付款。"}]
    _stub(monkeypatch, plans=[{"kind": "split", "parts": [
        f"{number} 扣掉贷项后实际付多少？", "有可用的贷项吗？"]}])
    out = await _ask(admin_client, "帮我看看两件事", history)
    assert out["kind"] == "parts"
    assert "供应商贷项共 1 张" in out["parts"][1]["answer"] and number in out["parts"][1]["answer"]
    assert "PA-20261013-0003" not in out["answer"]
    # And the planner of a later part is given them, in order.
    calls = _stub(monkeypatch, plans=[
        {"kind": "split", "parts": ["x 是什么？", "y 是什么？"]}, CANNOT, CANNOT])
    await _ask(admin_client, "x y", history)
    assert [t["content"] for t in calls["plan"][1]["history"]] == ["有哪些付款？", "PA-20261013-0003 已付款。"]
    assert [t["content"] for t in calls["plan"][2]["history"]][2] == "x 是什么？"
    assert len(calls["plan"][2]["history"]) == 4


async def test_credits_of_every_vendor_are_not_taken_for_a_follow_up(test_engine, admin_client, monkeypatch):
    number, po = await _paid(test_engine, admin_client, amount="18.14")
    await _credits(test_engine, po.vendor_name, [("available", "328.49", "CAD")])
    calls = _stub(monkeypatch, plans=[CANNOT])
    await _ask(admin_client, "所有供应商一共有多少可用贷项？",
               [{"role": "user", "text": f"{number} 付了吗？"}, {"role": "assistant", "text": "付了"}])
    assert calls["plan"], "planned, not answered from that PA's vendor"


# ── ISS-0030: a prepayment is settled after it is paid ───────────────────────

async def _prepaid(test_engine, client, status="approved", settlement_status="pending", **kw):
    c = await _seed_chain(test_engine, _uid(client))
    async with _factory(test_engine)() as db:
        pa = await db.get(PaymentApplication, c.pa.id)
        pa.pa_type, pa.status, pa.settlement_status = "prepayment", status, settlement_status
        pa.invoice_ids, pa.prepayment_pct = [], Decimal("100")
        if status == "processed":
            pa.paid_at = datetime(2026, 11, 5, tzinfo=timezone.utc)
        (await db.get(PurchaseOrder, c.po.id)).status = kw.get("po_status", "fully_received")
        if "invoice" in kw:
            (await db.get(Invoice, c.inv.id)).status = kw["invoice"]
        if kw.get("settlement"):
            s = PaymentApplication(
                pa_number=f"PA-ST-{c.tag}", title="s", po_id=c.po.id, po_number=c.po.number,
                vendor_id=c.vendor.id, vendor_name=c.vendor.name, invoice_ids=[str(c.inv.id)],
                gr_ids=[], subtotal=Decimal("0"), payment_amount=Decimal("0"),
                pa_type="settlement", prepayment_pa_id=pa.id, status=kw["settlement"],
                created_by=_uid(client))
            db.add(s)
            await db.flush()
            db.add(PaPoLink(pa_id=s.id, po_id=c.po.id, po_number=c.po.number))
        await db.commit()
    return c


async def _next(client, monkeypatch, number, narration="无需进一步操作。"):
    _stub(monkeypatch, plans=[CANNOT], narration=narration)
    zh = (await _ask(client, f"{number} 现在到哪一步了？下一步该谁做什么？"))["answer"]
    _stub(monkeypatch, plans=[CANNOT], narration=narration)
    en = (await _ask(client, f"What is the next step for {number}?"))["answer"]
    return zh, en


async def test_an_approved_prepayment_is_paid_then_settled(test_engine, admin_client, monkeypatch):
    """PA-20261103-0006 (100%): "之后" named the remittance advice only."""
    c = await _prepaid(test_engine, admin_client)
    zh, en = await _next(admin_client, monkeypatch, c.pr.number,
                         "无需进一步操作。下一步需要创建付款申请。发票已匹配。")
    after = zh.split("之后：")[1]
    assert "发汇款通知邮件" in after and "Prepayment Settlement：" in after
    assert "Settlement PA" in after and "0 金额" in after and "PR 申请人" in after
    assert "建付款申请（PA）并提交" not in zh, "no ordinary PA while the prepayment is open (PP-008)"
    assert f"{c.inv.internal_ref} 已匹配，但预付款 {c.pa.pa_number} 还没有付完" in zh
    assert "无需进一步操作" not in zh and "需要创建付款申请" not in zh and "发票已匹配。" in zh
    assert "settle the prepayment" in en.split("After that:")[1] and "ONE Settlement PA" in en
    assert "create and submit the payment application" not in en


async def test_a_paid_prepayment_is_settled_next(test_engine, admin_client, monkeypatch):
    c = await _prepaid(test_engine, admin_client, status="processed")
    zh, en = await _next(admin_client, monkeypatch, c.pa.pa_number)
    assert (f"{c.pa.pa_number} 是已付款的预付款，还没有结算。下一步：PR 申请人" in zh)
    assert "建付款申请（PA）并提交" not in zh
    assert f"{c.pa.pa_number} is a paid prepayment, not settled yet. Next: the PR requester" in en
    # Not received or invoiced yet: later, after those.
    c = await _prepaid(test_engine, admin_client, status="processed", invoice="unmatched",
                       po_status="partially_received")
    zh, _en = await _next(admin_client, monkeypatch, c.po.number)
    assert "还没有结算" not in zh and "Prepayment Settlement：" in zh.split("之后：")[1]
    assert "审批付款申请" not in zh and "建付款申请（PA）并提交" not in zh


@pytest.mark.parametrize("kw", [
    {"settlement_status": "settled"}, {"settlement": "submitted"}, {"settlement": "approved"}])
async def test_settled_or_being_settled_is_not_settled_again(test_engine, admin_client, monkeypatch, kw):
    c = await _prepaid(test_engine, admin_client, status="processed", **kw)
    zh, en = await _next(admin_client, monkeypatch, c.pa.pa_number)
    assert "Prepayment Settlement" not in zh and "settle the prepayment" not in en


async def test_a_cancelled_settlement_does_not_count(test_engine, admin_client, monkeypatch):
    c = await _prepaid(test_engine, admin_client, status="processed", settlement="cancelled")
    zh, _en = await _next(admin_client, monkeypatch, c.pa.pa_number)
    assert "还没有结算" in zh


async def test_the_create_pa_task_is_read_as_the_settlement(test_engine, admin_client, monkeypatch):
    from tests.test_assistant_asst2_c import _add_task

    c = await _prepaid(test_engine, admin_client, status="processed")
    await _add_task(test_engine, type_="create_pa", doc_type="po", doc_id=c.po.id,
                    number=c.po.number, role="requester")
    zh, en = await _next(admin_client, monkeypatch, c.po.number)
    assert f"建预付款 {c.pa.pa_number} 的 Settlement PA" in zh and "不是建普通 PA（PP-008）" in zh
    assert "not a regular PA (PP-008)" in en


def test_a_settlement_waiting_for_finance_bp_is_not_in_the_approval_chain():
    chain = {"orders": [{"purchase_order": {"number": "PO-1", "status": "fully_received",
                                            "facts": {"anything_received": True}},
                         "goods_receipts": {"count": 0, "items": []},
                         "invoices": {"count": 1, "items": [{"number": "INV-1", "status": "matched",
                                                             "on_payment_applications": ["PA-2"]}]},
                         "payment_applications": {"count": 1, "items": [
                             {"number": "PA-2", "status": "submitted", "amount": "0.00"}]}}]}
    task = {"type": "confirm_settlement", "label": "Confirm Settlement", "document": "PA-2",
            "holder": "Finance BP", "pool": True}
    en, _zh = next_step.for_chain(chain, [task])
    assert "Confirm Settlement on PA-2 — Finance BP" in en and "approvers of the PA's chain" not in en


async def test_a_deposit_is_refunded_not_settled(test_engine, admin_client, monkeypatch):
    from tests.test_assistant_iss_fixes import _grant_agreement_read

    await _grant_agreement_read(test_engine, "system_admin")
    c = await _seed_chain(test_engine, _uid(admin_client))
    async with _factory(test_engine)() as db:
        db.add(PaymentApplication(
            pa_number=f"PA-DP-{c.tag}", title="d", agreement_id=c.agr.id,
            agreement_number=c.agr.number, vendor_id=c.vendor.id, vendor_name=c.vendor.name,
            invoice_ids=[], gr_ids=[], subtotal=Decimal("10"), payment_amount=Decimal("10"),
            pa_type="prepayment", settlement_status="pending", status="processed",
            paid_at=datetime(2026, 11, 5, tzinfo=timezone.utc), created_by=_uid(admin_client),
            source="agreement"))
        await db.commit()
    zh, en = await _next(admin_client, monkeypatch, f"PA-DP-{c.tag}")
    assert "结算" not in zh and "Prepayment Settlement" not in zh and "ettle" not in en and "ettlement" not in en


async def test_the_flow_itself_is_unchanged(admin_client, monkeypatch):
    assert [s.key for s in next_step.FLOW] == [
        "pr_approval", "create_po", "po_approval", "place_order", "receive", "match_invoice",
        "create_pa", "pa_approval", "process_pa", "remittance"]


# ── ISS-0037: several dashboard figures; the next-step block; role names ─────

async def test_four_dashboard_figures_are_answered_in_one_go(admin_client, monkeypatch):
    for plan in (CANNOT, {"kind": "split", "parts": [
            "总用户数是多少？", "活跃用户数是多少？", "部门数是多少？", "各角色的用户数是多少？"]}):
        calls = _stub(monkeypatch, plans=[plan], narration="各角色的用户数这次没有去查。")
        out = await _ask(admin_client, "总用户数、活跃用户数、部门数、各角色的用户数分别是多少？")
        board = {k["title"]: k["value"] for k in out["dashboard"]["kpis"]}
        answer = out["answer"]
        assert out["kind"] == "dashboard" and not calls["plan"] and not calls["guide"]
        assert answer.startswith("您的 Dashboard 上的数字：")
        assert f"- Total Users：{board['Total Users']}" in answer
        assert f"- Active Users：{board['Active Users']}" in answer
        assert f"- Departments：{board['Departments']}" in answer
        for r in out["dashboard"]["users_by_role"]:
            assert f"：{r['count']}" in answer
        assert "系统管理员（System Admin）：" in answer and "没有去查" not in answer
    # The planner's own split, of a message the code does not read as a list.
    _stub(monkeypatch, plans=[{"kind": "split", "parts": [
        "总用户数是多少？", "活跃用户数是多少？", "部门数是多少？", "各角色的用户数是多少？"]}])
    out = await _ask(admin_client, "把用户和部门的几个数字都给我看看吧")
    assert out["kind"] == "dashboard" and "- Users by Role：" in out["answer"]
    calls = _stub(monkeypatch, plans=[CANNOT])
    out = await _ask(admin_client, "What are the total users, active users, departments and users per role?")
    assert out["kind"] == "dashboard" and not calls["plan"]
    for words in ("Total Users: ", "Active Users: ", "Departments: ", "- Users by Role:", "  - System Admin: "):
        assert words in out["answer"], words


async def test_what_is_not_the_askers_own_card_is_split_as_before(
        admin_client, requester_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[CANNOT] * 3)
    out = await _ask(requester_client, "总用户数、活跃用户数、部门数、各角色的用户数分别是多少？")
    assert out["kind"] == "parts" and len(calls["plan"]) == assistant_llm.MAX_PARTS == 3
    assert len(out["not_looked_up"]) == 1
    for other in ("PO-576-2610-01 的状态、PO-535-2609-02 的金额、供应商 Raise The Standard 的联系人分别是什么？",
                  "总用户数是多少？", "活跃用户数、逾期发票数分别是多少？"):
        assert fact_replies.dashboard_items(other) is None, other


async def test_the_next_step_block_comes_only_when_asked_for(test_engine, admin_client, monkeypatch):
    c = await _seed_chain(test_engine, _uid(admin_client))
    plan = {"kind": "trace", "doc_type": "po", "doc_number": c.po.number}
    for question, asked in ((f"{c.po.number} 的状态是什么？", False),
                            (f"What is the status of {c.po.number}?", False),
                            (f"{c.po.number} 从请购到付款的完整进度是怎样的？", True),
                            (f"{c.po.number} 付款以后还有什么？", True),
                            (f"{c.po.number} 下一步谁来做？", True),
                            (f"What happens after {c.po.number} is received?", True)):
        calls = _stub(monkeypatch, plans=[plan], narration="状态是 Partially Received。")
        answer = (await _ask(admin_client, question))["answer"]
        assert ("之后：" in answer or "After that:" in answer) is asked, question
        assert ("next_step_added_below" in calls["chain"][0]["chain"]) is asked, question


async def test_procurement_officer_is_one_word_in_chinese(test_engine, admin_client, monkeypatch):
    from app.models.pr import PurchaseRequest

    tag = _tag()
    async with _factory(test_engine)() as db:
        db.add(PurchaseRequest(number=f"PR-N{tag}", title="t", type=2, status="approved",
                               amount=Decimal("1"), created_by=_uid(admin_client)))
        await db.commit()
    _stub(monkeypatch, plans=[CANNOT], narration="等采购经理（Procurement Officer）建单，采购经理会处理。")
    answer = (await _ask(admin_client, f"PR-N{tag} 现在到哪一步了？"))["answer"]
    assert "采购经理" not in answer and "采购员（Procurement Officer）" in answer
    terms = reply_language.TERMS_ZH
    assert terms["Procurement Officer"] == "采购员" and terms["Procurement Manager"] == "采购经理"
    assert {"Warehouse Staff", "Service Owner", "ERP PA Officer"} <= set(terms)
    fixed = reply_language.keep_system_names
    assert fixed("由采购专员 (Procurement Officer) 下单") == "由采购员（Procurement Officer） 下单"
    assert fixed("仓库管理员（Warehouse Staff）登记") == f"{terms['Warehouse Staff']}（Warehouse Staff）登记"
    assert fixed("服务所有者（Service Owner）") == "服务负责人（Service Owner）"
    assert fixed("ERP PA Officer (ERP PA Officer)建单") == "ERP PA Officer建单"
    # The Procurement Manager, and English text, are left alone.
    for text in ("采购经理（Procurement Manager）审批", "采购经理审批", "The Procurement Officer pool"):
        assert fixed(text) == text
    assert reply_language.keep_terms("采购经理审批", given="Procurement Officer, Procurement Manager") == "采购经理审批"
    # Among the open tasks of a document.
    task = {"type": "create_po", "label": "Create Purchase Order", "document": "PR-1",
            "holder": "Procurement Officer", "pool": True}
    _en, zh = next_step.for_chain({"purchase_request": {"number": "PR-1", "status": "approved"}}, [task])
    assert "由 采购员（Procurement Officer）（该角色的任何人） 处理" in zh


# ── ISS-0022: the date in a number; where the notification settings are ──────

@pytest.mark.parametrize("prefix, number", [
    ("PO", "PO-ABC-2604-03"), ("PR", "PR-20260928-0001"), ("GR", "GR-20260928-0001"),
    ("PA", "PA-20260928-0001"), ("AGR", "AGR-202609-0003")])
async def test_the_date_in_a_number_is_the_plants(admin_client, monkeypatch, prefix, number):
    zh = code_answers.number_meaning(prefix, number, "zh")
    en = code_answers.number_meaning(prefix, number, "en")
    assert "UTC" not in zh + en and "工厂日期" in zh and "the plant's date" in en
    assert "8 点" not in zh and "20:00" not in en and "next day" not in en
    _stub(monkeypatch, plans=[], narration="the UTC date")
    answer = (await _ask(admin_client, f"What does the number {number} mean?"))["answer"]
    assert "the plant's date" in answer and "UTC" not in answer


def test_notification_settings_are_in_the_portal():
    fixed, page = reply_language.keep_system_names, "Portal → Admin → Notification Settings"
    for text in ("EPMS → 管理员 → 通知设置", "EPMS → Admin → Notification Settings", "管理员 → 通知设置",
                 "EPMS > 通知设置", "Portal → Notification Settings", "Admin Panel → Notification Settings", page):
        assert fixed(f"在 {text} 里开启") == f"在 {page} 里开启", text
    assert fixed(f"{page} → Daily Digest Time") == f"{page} → Daily Digest Time"
    assert fixed("打开 Notification Settings 页") == "打开 Notification Settings 页"
