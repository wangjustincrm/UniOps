"""Group D, found in review (26/11/2026): an opening the rule does not give, a
sentence that agrees with the conclusion taken out, a second question lost.

Each case was first run against the code as group D left it and failed there.
"""
import re

import pytest

from app.services import assistant_constants, oa_guide, rule_facts, rule_verdicts
from tests.test_assistant_fix_d import _ask, _no_planner
from tests.test_assistant_iss_batch4 import _stub


# ── OA: the Yes / No a card gives only where the rule gives it ───────────────

@pytest.mark.parametrize("q,never", [
    # Only a Travel Expense needs a Travel Application (OA TRV-GATE-001).
    ("Can I claim mileage without a Travel Application?", "No."),
    ("没有出差申请能报里程吗？", "不能。"),
    ("Can I submit a general expense claim without a Travel Application?", "No."),
    ("没有出差申请能报一般费用吗？", "不能。"),
    # A manager approves a subordinate's claim; only their own is never theirs.
    ("我是部门经理，下属提交的报销单需要我审批吗？", "不用。"),
])
async def test_no_opening_the_rule_does_not_give(admin_client, monkeypatch, q, never):
    _no_planner(monkeypatch)
    answer = (await _ask(admin_client, q))["answer"]
    assert not answer.startswith(never), answer


@pytest.mark.parametrize("q,starts", [
    # "Travel request" is a name the OA words already take for a Travel Application.
    ("Must a travel claim have a travel request first?", "Yes."),
    ("Can I claim travel expenses without a travel request?", "No."),
    # "可以不可以" asks for a yes or no as "能不能" does.
    ("提交后可以不可以撤回？", "不能。"),
    # Still as before.
    ("没有出差申请能报差旅费吗？", "不能。"),
    ("我是部门经理，提交的差旅报销要自己批吗？", "不用。"),
    ("我自己的报销单需要我审批吗？", "不用。"),
])
async def test_the_opening_the_rule_gives(admin_client, monkeypatch, q, starts):
    _no_planner(monkeypatch)
    answer = (await _ask(admin_client, q))["answer"]
    assert answer.startswith(starts), answer


def test_nc_in_an_oa_answer_is_not_a_procurement_document():
    """NC is where the budget actuals come from; an OA answer may name it."""
    assert oa_guide.acceptable("The budget-account picker shows the NC posted actuals for the year.")
    assert not oa_guide.acceptable("Raise a PO for it and the PA will follow.")


def test_a_custom_form_question_with_the_oa_rules_unreadable_is_no_error(monkeypatch):
    from app.services import assistant_port, rule_book

    def unreadable():
        raise assistant_port.DataUnavailable("oa")
    monkeypatch.setattr(rule_book, "current", unreadable)
    # A chain question about a custom form is still OA's; nothing raises.
    assert oa_guide.is_oa_question("自定义表单的审批流程是怎样的？", "portal") is True
    assert oa_guide.is_oa_question("自定义表单能导出吗？", "portal") is False


# ── Verdicts: a sentence that agrees with the conclusion stays ───────────────

@pytest.mark.parametrize("vid,right", [
    # 应 of 供应商 was read as 应该 (the same as the prepayment drop, fixed 26/11).
    ("invoice_can_be_matched_before_receipt", "如果供应商到货后才开发票，匹配照常进行。"),
    ("invoice_can_be_matched_before_receipt", "供应商的货到了以后再匹配发票也可以。"),
    ("fully_received_po_takes_no_receipt", "PO 全部收货后就不再可以新建收货单。"),
    ("the_requester_acknowledges_and_collects",
     "You do not need to create the receipt yourself: the warehouse records it."),
    ("delegation_is_set_up_in_portal", "你自己设置不了，请联系系统管理员。"),
    ("the_requester_can_confirm_a_service", "Not only the owner can confirm it."),
    ("owner_is_required_and_anyone", "The Remarks field is optional."),
    ("owner_is_required_and_anyone", "备注可以留空。"),
])
def test_a_sentence_that_agrees_stays(vid, right):
    v = next(x for x in rule_verdicts.verdicts() if x.id == vid)
    assert right in rule_verdicts.without_sentences(f"开头。{right}", v.drops), (vid, right)


@pytest.mark.parametrize("vid,wrong", [
    ("invoice_can_be_matched_before_receipt", "要等货到了以后才能匹配。"),
    ("invoice_can_be_matched_before_receipt", "得先收货再匹配。"),
    ("invoice_can_be_matched_before_receipt", "匹配之前必须先收到货。"),
    ("fully_received_po_takes_no_receipt", "全部收货的 PO 还能再建收货单。"),
    ("delegation_is_set_up_in_portal", "你可以自己设置代理。"),
    ("the_requester_can_confirm_a_service", "Only the owner can confirm it."),
    ("owner_is_required_and_anyone", "The owner is optional."),
    ("owner_is_required_and_anyone", "负责人可以不填。"),
])
def test_a_sentence_that_contradicts_still_goes(vid, wrong):
    v = next(x for x in rule_verdicts.verdicts() if x.id == vid)
    assert wrong not in rule_verdicts.without_sentences(f"开头。{wrong}", v.drops), (vid, wrong)


@pytest.mark.parametrize("said", ["不是必须先设置预付比例。", "并不一定需要先设置。"])
def test_not_having_to_set_it_is_not_taken_for_cannot(said):
    for patterns in (rule_facts._CANNOT_PREPAY, assistant_constants.CANNOT_PREPAY_PATTERNS):
        assert not [p for p in patterns if re.search(p, said, re.I)], said


# ── Routing: the verdict answers its own question, not every question ────────

async def test_a_second_question_beside_an_alone_verdict_is_answered(admin_client, monkeypatch):
    _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 3,
          narration="在 EPMS → Admin → Budget Config 里改超预算模式。")
    body = await _ask(admin_client, "改成 Allow 以后，已经在审批中的请购单还要走超预算审批步骤吗？这个在哪里改？",
                      app="epms")
    assert body["answer"].startswith("不用。"), body["answer"]
    assert "Budget Config" in body["answer"], body["answer"]


async def test_the_one_question_still_gets_the_verdict_alone(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[], narration="审批中的请购单仍按原来的审批链走。")
    body = await _ask(admin_client, "改成 Allow 以后，已经在审批中的请购单还要走超预算审批步骤吗？", app="epms")
    assert body["answer"].startswith("不用。") and "原来的审批链" not in body["answer"]
    assert calls["guide"] == []


@pytest.mark.parametrize("q", [
    "When my PR is submitted, can the first approver approve it from Teams?",
    "我提交的请购单，第一审批人可以在 Teams 里审批吗？",
])
async def test_approving_in_teams_is_the_teams_answer_whoever_asks(admin_client, monkeypatch, q):
    from app.services import rule_book
    assert rule_verdicts.match(q) is None or rule_verdicts.match(q).id != \
        "requester_who_is_first_approver_still_approves", q
    assert "approve_only_in_the_system" in rule_book.pinned_for(q), q
