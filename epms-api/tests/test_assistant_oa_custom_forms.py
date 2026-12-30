"""OA custom forms by name (OA.md §6, CFM-003; PRD draft AST-OI-12, Cassie 2026-12-02).

Which forms are active, and whether one has an approval chain of its own, is read
from OA and the engine — never remembered. Built-in answers: test_assistant_answers
(epms) and expense-api's own tests; the engine's own_chain: approval-api.
"""
import pytest

from app.services import assistant_port, guide_view, oa_guide

CHAT = "/api/v1/assistant/chat"
FORMS = [{"code": "TRAINING", "name": "Training Request", "description": None},
         {"code": "GIFT", "name": "Gift Declaration", "description": None}]


def _chain(doc_type, label, steps, own=None):
    return {"doc_type": doc_type, "label": label, "name": label, "found": True, "own_chain": own,
            "steps": [{"index": i + 1, "role": r, "label": lab, "conditional": False,
                       "condition": None} for i, (r, lab) in enumerate(steps)],
            "steps_available": True}


@pytest.fixture
def oa(monkeypatch):
    asked = []
    real = assistant_port.DirectPort.ask

    async def ask(self, name, /, **args):
        asked.append((name, args))
        if name == "custom_forms":
            return {"forms": list(FORMS)}
        if name == "custom_form_process":
            if args["code"] == "TRAINING":
                return _chain("cfm_training", "Training Request",
                              [("finance_manager", "Finance Manager")], own=True)
            return _chain("cfm_gift", "Gift Declaration",
                          [("dept_manager", "Department Manager")], own=False)
        return await real(self, name, **args)
    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)

    async def steps(doc_type, token):
        return _chain(doc_type, "Custom Form", [("dept_manager", "Department Manager")])
    monkeypatch.setattr(guide_view, "process_steps", steps)
    return asked


async def test_the_active_forms_are_listed(admin_client, oa):
    r = await admin_client.post(CHAT, json={"message": "OA 里有哪些自定义表单？", "context": {"app": "oa"}})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "启用的自定义表单共 2 个：Training Request；Gift Declaration" in a


async def test_a_named_form_gets_its_own_chain(admin_client, oa):
    r = await admin_client.post(CHAT, json={
        "message": "What is the approval process for the Training Request custom form?",
        "context": {"app": "oa"}})
    a = r.json()["answer"]
    assert "Training Request approval chain, as configured now: 1. Finance Manager." in a
    assert "Training Request has an approval chain of its own" in a
    # Not the default chain, not the other forms.
    assert "Custom Form approval chain" not in a and "Gift Declaration" not in a


async def test_a_named_form_without_one_runs_the_default(admin_client, oa):
    r = await admin_client.post(CHAT, json={"message": "Gift Declaration 的审批流程是什么？",
                                            "context": {"app": "oa"}})
    a = r.json()["answer"]
    assert "Gift Declaration 没有单独设置审批流程，所以走自定义表单的默认流程" in a


async def test_the_default_chain_names_the_forms_with_their_own(admin_client, oa):
    r = await admin_client.post(CHAT, json={"message": "What is the custom form approval process?",
                                            "context": {"app": "oa"}})
    a = r.json()["answer"]
    assert "Custom Form approval chain, as configured now: 1. Department Manager." in a
    assert "These custom forms have an approval chain of their own: Training Request. The others run this one." in a


async def test_without_oa_the_general_note_stays(admin_client, monkeypatch):
    real = assistant_port.DirectPort.ask

    async def ask(self, name, /, **args):
        if name in ("custom_forms", "custom_form_process"):
            raise assistant_port.DataUnavailable("oa")
        return await real(self, name, **args)
    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)

    async def steps(doc_type, token):
        return _chain(doc_type, "Custom Form", [("dept_manager", "Department Manager")])
    monkeypatch.setattr(guide_view, "process_steps", steps)
    r = await admin_client.post(CHAT, json={"message": "What is the custom form approval process?",
                                            "context": {"app": "oa"}})
    assert oa_guide.CUSTOM_FORM_NOTE[0] in r.json()["answer"]


def test_list_words_do_not_take_a_rule_question():
    assert oa_guide.asks_form_list("有哪些自定义表单？")
    assert oa_guide.asks_form_list("Which custom forms do we have?")
    assert not oa_guide.asks_form_list("自定义表单哪些字段必填？")
    assert not oa_guide.asks_form_list("自定义表单的审批流程有哪些步骤？")


def test_a_form_is_named_by_name_or_code_only():
    assert [f["code"] for f in oa_guide.named_forms("GIFT 怎么审批", FORMS)] == ["GIFT"]
    assert oa_guide.named_forms("a gifted colleague", FORMS) == []
