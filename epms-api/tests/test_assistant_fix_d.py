"""Rules and OA, tracker round 25/11: ISS-0249 (English), 0025, 0213, 0262, 0285,
0284, 0019, 0263 ("pas").

The models are stubbed not to cooperate: the planner picks the PR chain, the
narrator contradicts the rule, the translator cuts, drops or must not be asked
at all.
"""
import json
import re
import sys
import types
from types import SimpleNamespace

import pytest

from app.services import (assistant_llm, assistant_port, guide_view, oa_guide, rule_book,
                          rule_registry, rule_verdicts)
from tests.test_assistant_iss_batch4 import _stub

CHAT = "/api/v1/assistant/chat"
ZH = "Chinese (Simplified)"


def _no_translation(monkeypatch):
    async def never(text, question, language):
        raise AssertionError(f"a model was asked to translate: {text[:60]}")
    monkeypatch.setattr(assistant_llm, "render_fixed_reply", never)


def _no_planner(monkeypatch, narration="Purchase requests need a receipt."):
    calls = _stub(monkeypatch, plans=[{"kind": "process", "doc_type": "pr"}] * 6, narration=narration)
    _no_translation(monkeypatch)
    return calls


async def _ask(client, message, app="oa"):
    r = await client.post(CHAT, json={"message": message, "context": {"app": app}})
    assert r.status_code == 200, r.text
    return r.json()


# ── ISS-0263: French "pas" is not a payment application ──────────────────────

@pytest.mark.parametrize("q", [
    "Pourquoi je ne peux pas supprimer ma note de frais ?",
    "Je n'ai pas reçu de courriel pour ma tâche d'approbation, pourquoi ?",
    "Ma note n'est pas encore payée, qui la paie ?",
])
def test_pas_does_not_make_a_french_question_procurements(q):
    assert oa_guide.is_oa_question(q, "oa")


@pytest.mark.parametrize("q,app", [
    ("How many POs did I raise this month?", "oa"), ("这张PO收货了吗？", "oa"), ("我的po到哪了", "oa"),
    ("Where is my po?", "oa"), ("status of pa-20260923-0017", "oa"), ("PA 什么时候付？", "oa"),
    ("NC 订单多久同步一次", "oa"), ("Can I claim two PAs?", "portal"),
])
def test_the_abbreviations_are_still_procurements(q, app):
    assert not oa_guide.is_oa_question(q, app)


def test_a_right_narration_is_passed_on_and_a_wrong_one_is_not():
    """The list of what can be answered replaced whole good answers: for a French
    "pas", and for saying what the cards themselves say."""
    for good in (
            "Vous ne pouvez pas modifier une note soumise ; l'approbateur doit la renvoyer.",
            "An approved claim is paid by a Payment Officer. Payment Applications belong to "
            "Procurement and play no part in paying a claim.",
            "Submit is not blocked. The over-budget modes of purchase requests do not apply to claims.",
            "请在 OA 里打开这张报销单，看 Approval Status。",
            "Open it and look in the OA Task Inbox.",
            "自己开车不属于差旅报销单，用里程报销单。"):
        assert oa_guide.guarded(good) == good, good
    for bad in ("Expense claims are handled in the OA module, not in EPMS purchasing, so I have no data.",
                "No. A purchase request of types 2 to 6 is checked against its budget.",
                "No — a payment application must be in the same currency as its POs.",
                "A PA must be approved first.", "报销不属于 EPMS 的范围。", "付款申请需要收货。",
                "请到 OA 系统查看。"):
        assert oa_guide.guarded(bad) != bad, bad


# ── ISS-0249: the English (and every) verdict recognises its question ────────

MATCH_FIRST = [
    "The goods have not arrived yet. Can the invoice be matched first?",
    "The goods haven't arrived, can I match the invoice?",
    "The goods haven’t arrived — can the invoice be matched?",
    "Can an invoice be matched before delivery?",
    "Can I match an invoice if the goods are not delivered yet?",
    "The order has not been delivered. Is it possible to match the invoice?",
    "Can we match the invoice before the goods arrive?",
    "The goods are still in transit, can the invoice be matched?",
    "Can an invoice be matched without a GR?",
    "We didn't receive anything yet, can the invoice be matched now?",
]


@pytest.mark.parametrize("q", MATCH_FIRST)
def test_goods_not_here_yet_in_english(q):
    v = rule_verdicts.match(q)
    assert v and v.id == "invoice_can_be_matched_before_receipt", (q, v and v.id)


@pytest.mark.parametrize("q,expected", [
    ("If the over-budget mode changes, what happens to PRs waiting for approval?",
     "mode_change_reaches_in_flight_prs"),
    ("Does switching the over-budget approval mode affect PRs already under review?",
     "mode_change_reaches_in_flight_prs"),
    ("After it changes to Allow, does a PR in approval still need the over-budget step?",
     "allow_mode_skips_pending_over_budget_steps"),
    ("Does the project owner have to be from my department or can it be someone else?",
     "owner_is_required_and_anyone"),
    ("What do I need to fill out on a service PR before submitting?",
     "service_and_project_prs_name_an_owner"),
    ("Can invoices from multiple suppliers be paid together on one payment application?",
     "one_pa_one_vendor"),
    ("Why couldn't I combine these invoices on one PA?", "why_invoices_cannot_share_a_pa"),
    ("Is a direct payment application still possible?", "direct_pa_can_be_created"),
    ("The vendor doesn't have a maximum prepayment percentage. Can I create a prepayment PA?",
     "no_vendor_cap_takes_the_system_cap"),
    ("All goods have been received on this PO. Can I add another goods receipt?",
     "fully_received_po_takes_no_receipt"),
    ("The goods arrived, what do I have to do as the requester?",
     "the_requester_acknowledges_and_collects"),
    ("Who acknowledges a service purchase?", "service_receipt_is_the_owners_or_the_requesters"),
    ("I requested the service but I am not the owner. Am I able to confirm it?",
     "the_requester_can_confirm_a_service"),
    ("If the requester is the approver at the first step, do they approve it after submission?",
     "requester_who_is_first_approver_still_approves"),
    ("I will be out of office. How do I get a colleague to approve for me?",
     "delegation_is_set_up_in_portal"),
    ("Can you explain nc_pending?", "what_milk_and_nc_pending_mean"),
])
def test_the_other_verdicts_in_english(q, expected):
    v = rule_verdicts.match(q)
    assert v and v.id == expected, (q, v and v.id)


@pytest.mark.parametrize("q", [
    "Which invoices are matched but not yet received?",
    "How many invoices were matched before delivery last month?",
    "List the invoices whose goods have not arrived but are matched",
    "Show me matched invoices not delivered yet",
    "Can I create a PA if the goods have not arrived and the invoice is matched?",
    "When will the goods arrive?", "货到了吗？", "货什么时候到？",
    "Which fully received POs still have open receipts?",
    "How many direct payments are still unpaid?", "还有多少张直接付款没付？",
    "哪些供应商没有设置 Max Prepayment %？能预付吗？",
    "Which vendors have no max prepayment but were prepaid?",
    "Who approves a service PO receipt?",
    "How many service POs were confirmed and by whom?",
    "Which submitted PRs changed after the over-budget mode was switched?",
    "How many PRs have no owner?",
    "List PAs with more than one vendor",
])
def test_a_data_question_gets_no_verdict(q):
    v = rule_verdicts.match(q)
    assert v is None, (q, v.id)


async def test_the_english_question_opens_with_the_rules_yes(admin_client, monkeypatch):
    """12/11, twice: "No." over a body that said it can be matched."""
    _stub(monkeypatch, plans=[], narration="No. The system allows matching with nothing received. "
          "The goods must be received before the invoice can be matched.")
    body = await _ask(admin_client, MATCH_FIRST[0], app="epms")
    assert body["answer"].startswith("Yes. Matching compares amounts only")
    assert "No." not in body["answer"] and "must be received" not in body["answer"]
    assert "allows matching with nothing received" in body["answer"]


# ── ISS-0025: what the body must not say, and what it may ────────────────────

async def test_a_mode_change_is_answered_by_the_rule_alone(admin_client, monkeypatch):
    """12/11, twice: "会，但只会变轻" and further down "已经提交的请购单不会受影响"."""
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}],
                  narration="会。超预算模式改了以后，已经提交的请购单（购单）不会受影响。")
    body = await _ask(admin_client, "超预算模式改了以后，已经提交、正在审批中的请购单会受影响吗？", app="epms")
    assert body["answer"].startswith("会，但只会变轻") and "不会受影响" not in body["answer"]
    assert "之后新提交的" in body["answer"] and body["kind"] == "rules"
    assert body["verdict"] == "mode_change_reaches_in_flight_prs"
    assert calls["guide"] == [] and calls["plan"] == []


async def test_allow_mode_is_answered_by_the_rule_alone(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[], narration="审批中的请购单仍按原来的审批链走。")
    body = await _ask(admin_client, "改成 Allow 以后，已经在审批中的请购单还要走超预算审批步骤吗？", app="epms")
    assert body["answer"].startswith("不用。") and "原来的审批链" not in body["answer"]
    assert calls["guide"] == []


# (verdict, a sentence that contradicts it, a sentence that is true beside it)
SAID = [
    ("mode_change_reaches_in_flight_prs", "已经提交的请购单不会受影响。", "改成更严格的模式，不会影响已经提交的请购单。"),
    ("mode_change_reaches_in_flight_prs", "PRs already submitted are not affected.",
     "A stricter mode does not affect PRs already submitted."),
    ("allow_mode_skips_pending_over_budget_steps", "审批中的请购单仍要走超预算审批步骤。",
     "改成 FM only 时，仍要走 Finance Manager 的超预算步骤。"),
    ("allow_mode_skips_pending_over_budget_steps", "PRs in approval still have to go through it.",
     "Approvals already given still need no repeating, and new PRs follow the new mode."),
    ("owner_is_required_and_anyone", "负责人可以不填。", "其他类型的请购单没有这个字段，可以留空。"),
    ("owner_is_required_and_anyone", "You can choose only someone of your own department.",
     "The owner can never be left empty."),
    ("service_and_project_prs_name_an_owner", "Owner 不是必填。", "成本中心只能选本部门的，备注可以留空。"),
    ("one_pa_one_vendor", "可以把不同供应商的发票放进同一张付款申请。", "同一供应商的几张发票可以放进一张付款申请，不同供应商要分别建。"),
    ("one_pa_one_vendor", "Invoices from different vendors can go on one PA.",
     "Invoices of different vendors can go on separate PAs."),
    ("why_invoices_cannot_share_a_pa", "不同供应商的发票可以放在同一张付款申请里。", "不同供应商的发票不能放在同一张付款申请里。"),
    ("direct_pa_can_be_created", "直接付款申请现在不能再新建。", "OA 的直接付款申请（PA-DIR）已停用。"),
    ("direct_pa_can_be_created", "A direct PA can no longer be created.",
     "OA's direct payment application can no longer be created."),
    ("invoice_can_be_matched_before_receipt", "货没收到时发票不能匹配。", "没有收货时付款申请不能建，但匹配不要求收货后再做。"),
    ("invoice_can_be_matched_before_receipt", "必须先收货，才能匹配发票。", "发票金额超过 PO 太多时不能匹配成 Matched。"),
    ("invoice_can_be_matched_before_receipt", "The goods must be received before it can be matched.",
     "The goods do not have to be received before the invoice is matched."),
    ("fully_received_po_takes_no_receipt", "全部收货的 PO 还能再建收货单。", "全部收货的 PO 不能再建收货单，但发票可以匹配。"),
    ("the_requester_acknowledges_and_collects", "你不需要做什么。", "没有 PR 的 PO，申请人不需要确认。"),
    ("the_requester_acknowledges_and_collects", "As the requester you do not need to do anything.",
     "For a PO with no PR the requester does not need to acknowledge it."),
    ("service_receipt_is_the_owners_or_the_requesters", "只有服务负责人才能确认。", "审批人不负责确认服务。"),
    ("service_receipt_is_the_owners_or_the_requesters", "The department manager confirms the service.",
     "The requester can confirm it as well."),
    ("the_requester_can_confirm_a_service", "申请人不能确认收货。", "没有 PR 的 PO，只有有收货权限的人才能确认。"),
    ("the_requester_can_confirm_a_service", "Only the owner can confirm it.", "The owner on the PR can confirm it too."),
    ("requester_who_is_first_approver_still_approves", "系统会自动批准，第一步会被系统自动跳过。", "如果你还持有下一步，下一步会自动通过。"),
    ("requester_who_is_first_approver_still_approves", "You do not need to approve it.",
     "The next step is automatically approved when you hold it too."),
    ("delegation_is_set_up_in_portal", "在 EPMS 左侧边栏的管理员菜单下设置代理。", "EPMS 的菜单里没有这个页面。"),
    ("delegation_is_set_up_in_portal", "You can set it up yourself.", "You cannot set it up yourself in EPMS."),
    ("what_milk_and_nc_pending_mean", "Milk / NC 的订单不能匹配发票。", "NC Pending 的订单在批准前不能匹配发票。"),
]


@pytest.mark.parametrize("vid,wrong,right", SAID)
def test_a_contradicting_sentence_goes_and_a_true_one_stays(vid, wrong, right):
    v = next(x for x in rule_verdicts.verdicts() if x.id == vid)
    kept = rule_verdicts.without_sentences(f"开头。{wrong} {right}", v.drops)
    assert wrong not in kept, (vid, kept)
    assert right in kept, (vid, kept)


async def test_every_verdict_has_what_it_drops_and_never_drops_itself():
    for v in rule_verdicts.verdicts():
        said = await rule_verdicts.sentences(v, assistant_port.of(None))
        assert said["drops"], v.id
        for p in said["drops"]:
            re.compile(p)
        # Its own sentences, and its rule card's, are no contradiction of it.
        # (no_vendor_cap's drops come from rule_facts and are older than this.)
        for text in (said["en"], said["zh"]) if v.id != "no_vendor_cap_takes_the_system_cap" else ():
            assert rule_verdicts.without_sentences(text, said["drops"]) == text, v.id
        card = rule_registry.RULES.by_id.get(v.rule)
        if card and v.id not in ("no_vendor_cap_takes_the_system_cap",):
            answer = " ".join(card["answer"].split())
            assert rule_verdicts.without_sentences(answer, said["drops"]) == answer, v.id


def test_a_field_this_assistant_does_not_know_is_no_error():
    """A service updated first may say more of a verdict."""
    raw = rule_registry.book()
    raw = {**raw, "verdicts": [{**v, "something_new": 1} for v in raw["verdicts"]]}
    assert len(rule_book.Book(raw).verdicts) == len(raw["verdicts"])


# ── ISS-0213, ISS-0262, ISS-0285: OA in Chinese, by code ─────────────────────

OA_CARDS = rule_registry.areas()["oa"].cards


async def test_the_chinese_text_has_no_space_from_a_folded_line():
    filled, _missing = await rule_registry.RULES.filled(["oa_approval_status"], lambda name: {})
    assert "Waiting、Returned" in filled[0]["answer_zh"]


def test_every_oa_card_is_written_in_chinese():
    assert len(OA_CARDS) == 31
    for c in OA_CARDS:
        assert c.get("title_zh") and c.get("answer_zh"), c["id"]
        assert set(re.findall(r"\{([a-z_]+?)(?:_zh)?\}", c["answer_zh"])) == set(
            re.findall(r"\{([a-z_]+)\}", c["answer"])), c["id"]
        if c["provenance"] == "derived":
            assert c.get("fallback_zh") and "{" not in c["fallback_zh"], c["id"]
        # The same figures and the same number of screen names in both.
        figures = set(re.findall(r"\d+(?:\.\d+)?", c["answer"])) - set(
            re.findall(r"\d+(?:\.\d+)?", c["answer_zh"]))
        assert not figures, (c["id"], figures)


# What the translations lost or turned round (ISS-0262, ISS-0285, ISS-0213).
@pytest.mark.parametrize("card,must,never", [
    ("oa_claimant_never_approves",
     ["系统管理员也不例外", "如果这一步还有别人持有，就由那个人审批", "没有姓名", "之后才走到这一步时，都是这样",
      "Submit 会被拒绝"], ["仍需要批准", "申请人名字"]),
    ("oa_same_approver_next_step", ["只批一次", "并不是每一步都一定会走"], []),
    ("oa_send_reminder", ["不管这类任务的邮件设置是什么", "总会"], ["取决于", "根据"]),
    ("oa_no_recall", ["OA 没有 Recall 按钮", "不能撤回", "点 Withdraw"], ["没有 Cancel"]),
    ("oa_approval_status", ["Pending 的那一步就是现在在等的"], []),
    ("oa_only_travel_applications_are_deleted", ["已批准的不能删除", "点 Withdraw"], ["Cancel 按钮"]),
])
def test_the_chinese_cards_say_all_of_it(card, must, never):
    text = rule_registry.RULES.by_id[card]["answer_zh"].replace("\n", "").replace(" ", "")
    for words in must:
        assert words.replace(" ", "") in text, words
    for words in never:
        assert words not in text


@pytest.mark.parametrize("q,starts", [
    ("怎么给我的报销单发催办提醒？", "已提交（Submitted）或审批中（In Review）的报销单"),
    ("我的报销单被退回了怎么办？", "打开这张报销单"),
    ("出差用美元付款怎么报？", "一般费用报销单可以用 CAD 或 USD"),
    ("我是部门经理，提交的差旅报销要自己批吗？", "不用。任何人都不能审批自己的报销单"),
    ("没有出差申请能报差旅费吗？", "不能。差旅报销单（Travel Expense）必须挂在一张出差申请"),
    ("报差旅必须先有出差申请吗？", "需要。差旅报销单（Travel Expense）必须挂在一张出差申请"),
    ("报里程需要收据吗？", "不需要。里程报销单"),
    ("提交后能撤回吗？", "不能。OA 没有 Recall"),
    ("能报退款或负数吗？", "可以。报销单的一行可以是负数"),
    ("一张出差申请能报多张单吗？", "可以。一张已批准的出差申请"),
    ("超预算能提交报销吗？", "可以。一般费用报销单的预算科目"),
    ("为什么 Submit 按钮是灰的？", "一般费用报销单和差旅报销单至少要有一个附件"),
])
async def test_a_chinese_oa_question_is_answered_without_a_model(admin_client, monkeypatch, q, starts):
    calls = _no_planner(monkeypatch)
    body = await _ask(admin_client, q)
    assert body["answer"].startswith(starts), body["answer"]
    assert calls["plan"] == [] and calls["guide"] == [] and "_fixed_text" not in body
    assert not re.search(r"\{[a-z_]+\}", body["answer"])


async def test_the_email_settings_are_said_in_chinese(admin_client, monkeypatch):
    _no_planner(monkeypatch)
    answer = (await _ask(admin_client, "为什么没收到报销审批的邮件？"))["answer"]
    assert "no email" not in answer and "at once" not in answer
    assert re.search(r"一般费用报销单，(不发邮件|立即发一封邮件|写进每日摘要邮件)", answer)


async def test_what_cannot_be_answered_is_said_in_chinese_by_code(admin_client, monkeypatch):
    _no_planner(monkeypatch, narration="这不属于 EPMS，请到 OA 系统查看。")
    answer = (await _ask(admin_client, "出差有着装要求吗？"))["answer"]
    assert answer.startswith("没有哪条 OA 规则能准确回答这个问题") and "里程报销单要不要收据" in answer
    answer = (await _ask(admin_client, "EXP-20261016-0001 现在谁在审批？"))["answer"]
    assert answer.startswith("我不能读取 OA 的单据本身，所以说不出 EXP-20261016-0001")


async def test_an_oa_service_without_chinese_text_still_answers(monkeypatch):
    """expense-api not updated yet: English cards, rendered as before."""
    from app.api.v1 import assistant_chat

    class Old:
        async def ask(self, name, /, **a):
            assert name == "rules_filled"
            return [{"id": i, "answer": "No. OA has no Recall."} for i in a["ids"]], []
    out = await assistant_chat._answer_oa(Old(), SimpleNamespace(message="提交后能撤回吗？"), None)
    assert out["_fixed_text"] and out["answer"] == "No. OA has no Recall."


# ── ISS-0262: Yes and No only where they are asked for ───────────────────────

def test_no_card_begins_with_yes_or_no():
    """Shown without their question they answer nothing; given to the narrator
    they became its opening ("No. Matching compares AMOUNTS", ISS-0249)."""
    word = re.compile(r"(?:yes|no|nobody|not)\b[ .,—:]|(?:可以|不可以|不能|能|会|不会|是|不是|需要|不需要|不用)[。，]", re.I)
    for _area, c in rule_registry.all_cards():
        for text in (c.get("answer"), c.get("fallback"), c.get("answer_zh"), c.get("fallback_zh"),
                     *(c.get("says") or {}).values()):
            text = " ".join((text or "").split())
            if re.match(r"Nobody approves|No budget is reserved|Not to Exceed", text):
                continue      # a statement: the sentence says it
            assert not word.match(text), (c["id"], text[:40])


@pytest.mark.parametrize("q,starts,not_in", [
    ("I paid in USD on a business trip. How do I claim?", "A General Expense claim can be in CAD or USD", "No."),
    ("Do I need a Travel Application?", "Yes. A Travel Expense claim must be raised", "No."),
    ("Is a Travel Application required before I claim travel expenses?", "Yes. A Travel Expense claim must", "No."),
    ("Can I claim travel expenses without a Travel Application?", "No. A Travel Expense claim must", "Yes."),
    ("Can I claim travel expenses before my Travel Application is approved?", "A Travel Expense claim must", "Yes."),
    ("Why must I have a Travel Application?", "A Travel Expense claim must be raised", "Yes."),
    ("Do I need a receipt for a mileage claim?", "No. A Mileage Claim needs no receipt", "Yes."),
    ("Can I submit a mileage claim without a receipt?", "Yes. A Mileage Claim needs no receipt", "No."),
    ("Can I approve my own claim?", "No. Nobody approves their own claim", "Yes."),
    ("Why can't I approve my own claim?", "Nobody approves their own claim", "No."),
    ("How do I recall my claim?", "OA has no Recall button", "No."),
    ("Can I take back a claim I have submitted?", "No. OA has no Recall", "Yes."),
    ("Can I withdraw a claim after I submitted it?", "No. OA has no Recall", "Yes."),
    # Draft and returned claims have Withdraw (ISS-0327, ISS-0404).
    ("Can I withdraw a draft claim?", "OA has no Recall button", "No."),
    ("Can I withdraw my expense claim?", "OA has no Recall button", "No."),
    ("What happens to a claim over the budget?", "On a General Expense claim the budget-account picker", "Yes."),
])
async def test_yes_or_no_only_for_a_question_of_that_shape(admin_client, monkeypatch, q, starts, not_in):
    _no_planner(monkeypatch)
    answer = (await _ask(admin_client, q))["answer"]
    assert answer.startswith(starts), answer
    assert not re.match(re.escape(not_in), answer)
    assert "\n\nNo." not in answer and "\n\nYes." not in answer


def test_a_trip_alone_still_reaches_the_gate_card():
    assert oa_guide.pick("What do I do for a business trip?") == [
        "oa_travel_expense_needs_an_approved_travel_application"]
    assert oa_guide.pick("I paid in USD on a business trip. How do I claim?") == ["oa_currency"]


# ── ISS-0285, ISS-0284: approval chains ──────────────────────────────────────

def _steps(monkeypatch, steps=(("dept_manager", "Department Manager"), ("finance_bp", "Finance BP")),
           **more):
    async def process(doc_type, token):
        return {"doc_type": doc_type, "label": guide_view.PROCESS_LABELS.get(doc_type, "CFM"),
                "steps": [{"index": i, "role": r, "label": label, "conditional": r == "director",
                           "condition": "Only runs when the department has a Director configured."
                           if r == "director" else None}
                          for i, (r, label) in enumerate(steps, start=1)],
                "steps_available": True, **more}
    monkeypatch.setattr(guide_view, "process_steps", process)


async def test_a_chain_is_the_chain_and_one_sentence(admin_client, monkeypatch):
    _no_planner(monkeypatch)
    _steps(monkeypatch)
    body = await _ask(admin_client, "What is the approval process for a General Expense claim?")
    assert body["answer"] == (
        "General Expense approval chain, as configured now: 1. Department Manager; 2. Finance BP.\n\n"
        "Steps that do not apply are skipped, and so is a step only the claimant holds.")
    assert body["sources"]["process"] == "General Expense" and body["sources"]["oa_rules"] == []
    body = await _ask(admin_client, "一般费用报销单的审批流程是什么？")
    assert body["answer"] == (
        "一般费用报销单（General Expense）现在设置的审批流程：1. 部门经理（Department Manager）；"
        "2. 财务BP（Finance BP）。\n\n不适用的步骤会跳过；只有申请人本人持有的步骤也会跳过。")


async def test_a_rule_is_added_when_the_chain_question_asks_for_it(admin_client, monkeypatch):
    """ISS-0213, 12/11: the chain, the claimant's own step, and recall — all in
    the rule's own words."""
    _no_planner(monkeypatch)
    _steps(monkeypatch, steps=(("dept_manager", "Department Manager"), ("director", "Director")))
    answer = (await _ask(admin_client, "差旅报销的审批流程是怎样的？我是第一步审批人，提交后还要自己批吗？"))["answer"]
    assert answer.startswith("差旅报销单（Travel Expense）现在设置的审批流程：1. 部门经理（Department Manager）；"
                             "2. 总监（Director）（部门设了总监（Director）才走）。")
    assert "任何人都不能审批自己的报销单" in answer and "仍需要批准" not in answer and "Recall" not in answer
    answer = (await _ask(admin_client, "What is the approval chain of a Travel Application, and can I recall it?"))["answer"]
    assert "OA has no Recall button" in answer and "Nobody approves" not in answer
    answer = (await _ask(admin_client, "Which steps does a Travel Application need?"))["answer"]
    assert "must be raised against" not in answer


async def test_a_custom_form_chain_on_the_portal_home(admin_client, monkeypatch):
    for q, name in (("What is the approval chain for a custom form?", "Custom Form approval chain"),
                    ("自定义表单的审批流程是什么？", "自定义表单（Custom Form）现在设置的审批流程")):
        calls = _no_planner(monkeypatch)
        _steps(monkeypatch, steps=(("dept_manager", "Department Manager"),))
        body = await _ask(admin_client, q, app="portal")
        assert body["answer"].startswith(name) and "CFM" not in body["answer"]
        assert "Portal → Admin → Approval Workflows" in body["answer"] and calls["plan"] == []


async def test_other_custom_form_questions_stay_with_the_planner():
    assert not oa_guide.is_oa_question("How do I create a custom form for vendors?", "portal")
    assert not oa_guide.is_oa_question("How do I build a custom form?", "portal")
    assert oa_guide.is_oa_question("How do I build a custom form?", "oa")


@pytest.mark.parametrize("status,body,said,never", [
    (400, {"detail": "x"}, "I cannot read the Custom Form approval chain. It is set in Portal → Admin → Approval Workflows.", "just now"),
    (404, {}, "I cannot read the Custom Form approval chain", "just now"),
    (503, {}, "The Custom Form approval chain could not be read just now.", "cannot read the"),
    (None, None, "The Custom Form approval chain could not be read just now.", "cannot read the"),
])
async def test_just_now_only_when_it_may_be_different_in_a_minute(
        admin_client, monkeypatch, status, body, said, never):
    from app.services import approval_client

    _no_planner(monkeypatch)

    async def forward(method, path, token, *a, **k):
        if status is None:
            raise ConnectionError("down")
        return status, body
    monkeypatch.setattr(approval_client, "forward", forward)
    answer = (await _ask(admin_client, "What is the approval chain for a custom form?"))["answer"]
    assert answer.startswith(said) and never not in answer
    # Nothing is known of its steps, so nothing is said of them.
    assert "Steps that do not apply" not in answer
    answer = (await _ask(admin_client, "自定义表单的审批流程是什么？"))["answer"]
    assert ("现在读不到" in answer) is (status in (None, 503)) and answer.count("自定义表单") == 1


def test_an_unknown_reason_is_not_called_temporary():
    """A service that does not say why (not updated yet)."""
    text = oa_guide.chain_text({"doc_type": "tra", "steps": [], "steps_available": False})
    assert "just now" not in text and "Portal → Admin → Approval Workflows" in text


# ── A code-written reply in another language (render_fixed_reply) ────────────

@pytest.fixture
def translator(monkeypatch):
    """The model, as a function of the masked paragraph: (message, conclusion, stop_reason)."""
    mod = types.ModuleType("anthropic")
    for name in ("APIConnectionError", "RateLimitError", "APIStatusError"):
        setattr(mod, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    calls = []
    how = {"fn": lambda text: (text, "none", "tool_use")}

    class Client:
        def __init__(self):
            self.messages = self

        async def create(self, **kw):
            calls.append(kw)
            said, conclusion, stop = how["fn"](json.loads(kw["messages"][0]["content"])["message"])
            return SimpleNamespace(content=[SimpleNamespace(
                type="tool_use", name="pass_on", input={"message": said, "conclusion": conclusion})],
                stop_reason=stop, usage=None)
    monkeypatch.setattr(assistant_llm, "_client", Client)
    return calls, how


TWO = ("On a submitted claim, Approval Status shows \"Send reminder\"; a reminder in the last 24 hours is "
       "refused, see Portal → Admin → Notification Settings.\n\nIt is recorded as \"Auto-approved (same "
       "approver holds both roles)\" on EXP-20261016-0001 for the PR.")


async def test_names_figures_and_identifiers_come_back_as_they_were_in_bold(translator):
    calls, how = translator
    how["fn"] = lambda t: ("한국어 " + t, "none", "tool_use")
    said = (await assistant_llm.render_fixed_reply(TWO, "알림은 어떻게 보내나요?", "Korean"))["text"]
    assert len(calls) == 2, "paragraph by paragraph"
    for kw in calls:
        assert kw["temperature"] == 0 and kw["max_tokens"] >= 400
        assert kw["tool_choice"] == {"type": "tool", "name": "pass_on"}
    sent = " ".join(json.loads(kw["messages"][0]["content"])["message"] for kw in calls)
    for kept in ("Approval Status", '"Send reminder"', "24", "Portal → Admin → Notification Settings",
                 '"Auto-approved (same approver holds both roles)"', "EXP-20261016-0001", "PR"):
        assert kept not in sent, kept
        assert f"**{kept}**" in said, kept
    assert said.count("한국어") == 2 and "⟦" not in said
    # Words that only begin a sentence are translated.
    assert sent.startswith("On a submitted claim") and "It is recorded" in sent


async def test_in_chinese_the_fixed_terms_are_translated_and_nothing_is_bold(translator):
    calls, how = translator
    how["fn"] = lambda t: ("中文 " + t, "none", "tool_use")
    said = (await assistant_llm.render_fixed_reply(
        "The Department Manager of the PR approves it within 24 hours.", "谁审批？", ZH))["text"]
    sent = json.loads(calls[0]["messages"][0]["content"])["message"]
    assert "Department Manager" in sent and "PR" in sent and "24" not in sent
    assert "**" not in said and "24" in said


@pytest.mark.parametrize("bad", [
    lambda t: (re.sub(r"⟦1⟧", "", t), "none", "tool_use"),      # one lost
    lambda t: (t + " ⟦1⟧", "none", "tool_use"),                 # one twice
    lambda t: (t.replace("⟦2⟧", "⟦9⟧"), "none", "tool_use"),    # one invented
    lambda t: (t, "none", "max_tokens"),                        # cut
    lambda t: ("", "none", "tool_use"),                         # nothing
])
async def test_a_paragraph_that_lost_something_stays_in_english(translator, bad):
    _calls, how = translator
    how["fn"] = bad
    said = (await assistant_llm.render_fixed_reply(TWO, "알림은?", "Korean"))["text"]
    assert TWO.split("\n\n")[0] in said and "Export to Excel" not in said


async def test_one_bad_paragraph_does_not_take_the_good_one_with_it(translator):
    _calls, how = translator
    how["fn"] = lambda t: ((t.replace("⟦1⟧", ""), "none", "tool_use") if "reminder in" in t
                           else ("번역 " + t, "none", "tool_use"))
    said = (await assistant_llm.render_fixed_reply(TWO, "알림은?", "Korean"))["text"]
    first, second = said.split("\n\n")
    assert first == TWO.split("\n\n")[0] and second.startswith("번역 ")


@pytest.mark.parametrize("english,given,model,kept", [
    ("Yes. Matching compares amounts only.", None, "no", True),      # turned round
    ("Yes. Matching compares amounts only.", None, "yes", False),
    ("Matching compares amounts only.", "yes", "no", True),          # the caller knows it
    ("Matching compares amounts only.", None, "no", False),          # nothing known
])
async def test_a_translation_that_states_another_conclusion_stays_in_english(
        translator, english, given, model, kept):
    _calls, how = translator
    how["fn"] = lambda t: ("Oui. " + t, model, "tool_use")
    out = await assistant_llm.render_fixed_reply(english, "q ?", "French", conclusion=given)
    assert (out["text"] == english) is kept
    assert out["conclusion"] == (given or assistant_llm.conclusion_of(english) if kept else model)


async def test_a_long_paragraph_gets_the_room_it_needs(translator):
    calls, _how = translator
    long = "The claim is not waiting for approval and nobody can be reached. " * 30
    await assistant_llm.render_fixed_reply(long, "알림은?", "Korean")
    assert calls[0]["max_tokens"] >= 2 * len(long) or calls[0]["max_tokens"] == 4096

def test_a_cut_answer_in_words_names_no_export():
    resp = SimpleNamespace(stop_reason="max_tokens", content=[SimpleNamespace(type="text", text="第一段\n第二段没写完")])
    for q in ("审批流程是什么？", "What is the chain?"):
        text = assistant_llm._reply_text(resp, q)
        assert "Export to Excel" not in text and ("截断" in text or "cut off" in text)
        assert "Export to Excel" in assistant_llm._reply_text(resp, q, rows=True)


# ── ISS-0019: Teams / email approval, and plant time ─────────────────────────

@pytest.mark.parametrize("q", [
    "怎么在 Teams 里审批？", "怎么回复邮件来审批？", "能在 Teams 里或者回复邮件来审批吗？", "邮件里能直接审批吗？",
    "可以用邮件审批吗？", "Teams 上怎么审批？",
    "Can I approve in Teams?", "How do I approve by replying to an email?", "can I approve a PR from my email",
    "Can I reply to the email to approve it?", "How do I approve a purchase request in Microsoft Teams?",
])
def test_approving_in_teams_or_by_email_is_the_rules_own_answer(q):
    assert rule_book.pinned_for(q) == ["approve_only_in_the_system"], q


@pytest.mark.parametrize("q", [
    "为什么在 Teams 里收不到审批通知？", "为什么我没有收到 PA 审批的邮件？", "审批邮件发给谁？", "怎么改成只收 Teams 通知？",
    "How many approval emails were sent?", "When I approve a PO, is the vendor notified by email?",
    "Who approves the email template?", "怎么催审批人？", "用邮件通知审批人吗？",
])
def test_a_question_about_the_notices_is_not(q):
    assert "approve_only_in_the_system" not in rule_book.pinned_for(q), q


@pytest.mark.parametrize("q,first,third", [
    ("怎么在 Teams 里审批？怎么回复邮件来审批？GR 确认超时会升级给谁？",
     "审批、退回和拒绝只能在 UniOps 系统里做", "工厂时间"),
    ("How do I approve in Teams? How do I approve by replying to an email? Who is a late goods receipt "
     "confirmation escalated to?",
     "Approving, returning and rejecting are done only in UniOps itself", "plant time"),
])
async def test_the_whole_question_carries_no_pr_chain(admin_client, monkeypatch, q, first, third):
    """12/11, twice: part 1 went on "你的请购单需要经过：部门经理、总监", and the
    service reminder ran "at UTC 09:00"."""
    calls = _stub(monkeypatch, plans=[{"kind": "process", "doc_type": "pr"}] * 4,
                  narration="你的请购单需要经过以下审批步骤：部门经理、总监。")
    body = await _ask(admin_client, q, app="epms")
    assert first in body["answer"] and third in body["answer"]
    for wrong in ("部门经理、总监", "UTC"):
        assert wrong not in body["answer"]
    assert calls["plan"] == [] and calls["guide"] == []


def test_no_rule_says_utc_and_no_settings_path_is_wrong():
    """UI-DATE-003: the plant's time. PRD EPMS §3.6: these pages are EPMS → Admin;
    the notification settings, workflows and access control are Portal's."""
    epms_pages = ("GR Notification SLA", "Service GR SLA", "Collection Config", "Email Settings",
                  "Incoterms Settings")
    portal_pages = ("Notification Settings", "Approval Workflows", "Access Control", "Company Settings",
                    "Currency", "NC Sync")
    for _area, c in rule_registry.all_cards():
        for text in (c.get("answer"), c.get("answer_zh"), *(c.get("says") or {}).values()):
            text = " ".join((text or "").split())
            assert "UTC" not in text, c["id"]
            assert "EPMS → 管理员" not in text, c["id"]
            for page in epms_pages:
                for m in re.finditer(rf"(\S+) → Admin → {page}|(?<!→ )Admin → {page}", text):
                    assert m.group(1) == "EPMS", (c["id"], m.group(0))
            for page in portal_pages:
                for m in re.finditer(rf"(\S+) → Admin → {page}", text):
                    assert m.group(1).lstrip("(（") == "Portal", (c["id"], m.group(0))



# ── Found in review (26/11): the prepayment drops and folded Chinese ─────────

@pytest.mark.parametrize("said", [
    "所以可以给它建预付款 PA，最多预付到这个比例，不需要先在供应商上设置。",
    "不需要先在供应商上设置 Max Prepayment %。", "无需先设置。", "不用先在供应商记录上设置。",
    "It does not need to be set on the vendor first.", "The vendor doesn't need to have it set.",
    "There is no need to set it on the vendor.", "You don't have to set anything first.",
    "供应商上设置了 Max Prepayment % 就按它自己的比例。", "记得在供应商上设置联系人。"])
def test_saying_nothing_needs_to_be_set_is_not_taken_for_cannot(said):
    """The true sentence "不需要先在供应商上设置" was removed as if it said the opposite."""
    from app.services import assistant_constants, rule_facts
    for patterns in (rule_facts._CANNOT_PREPAY, assistant_constants.CANNOT_PREPAY_PATTERNS):
        assert not [p for p in patterns if re.search(p, said, re.I)], said


@pytest.mark.parametrize("said", [
    "需要先在供应商记录上设置。", "必须先在供应商上填写 Max Prepayment %。",
    "不可以预付。", "The vendor must have it set first.", "It needs to be set on the vendor.",
    "No prepayment policy has been set up.", "应该先在供应商上设置。", "得先设置 Max Prepayment %。"])
def test_saying_it_must_be_set_first_is_still_taken_for_cannot(said):
    from app.services import assistant_constants, rule_facts
    for patterns in (rule_facts._CANNOT_PREPAY, assistant_constants.CANNOT_PREPAY_PATTERNS):
        assert [p for p in patterns if re.search(p, said, re.I)], said


def test_a_verdicts_chinese_has_no_space_where_its_line_was_folded():
    """"…受影响， 只会变轻": a folded line in the YAML left a space after the mark."""
    from app.services import rule_registry
    gaps = [(v["id"], m.group(0)) for v in rule_registry.verdicts()
            for m in re.finditer(r"[，。、；：！？（）“”]\s+\S|[^\x00-\x7f]\s+[^\x00-\x7f]", v["says_zh"] or "")]
    assert not gaps, gaps
