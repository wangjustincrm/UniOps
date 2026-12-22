"""Group E: the language of a reply, and the dates in it.

ISS-0264 "Answer in English" repeats the previous answer; an English question is
answered in English. ISS-0263 / ISS-0249 / ISS-0262: a question in any other
language goes by its English restatement through the same rules and queries, and
the English reply is rendered in the asker's language (names and figures kept,
the conclusion checked). ISS-0266: dates the model writes are shown as the
screens show them (UI-DATE-002).
"""
import pytest

from app.services import assistant_llm, reply_language
from tests.test_assistant_iss_batch4 import _stub

CHAT = "/api/v1/assistant/chat"


async def _ask(client, message, app="epms", history=None):
    r = await client.post(CHAT, json={"message": message, "context": {"app": app},
                                      "history": history or []})
    assert r.status_code == 200, r.text
    return r.json()


# ── ISS-0266: one date format ────────────────────────────────────────────────

@pytest.mark.parametrize("said,shown", [
    ("已于 2026-10-19 付款", "已于 2026-OCT-19 付款"),
    ("2026-10-09 收货，发票日期 2026-09-15。", "2026-OCT-09 收货，发票日期 2026-SEP-15。"),
    ("2026 年 9 月 28 日提交", "2026-SEP-28提交"),
    ("2026年10月13日", "2026-OCT-13"),
    ("提交时间 2026-11-12 10:10。", "提交时间 2026-NOV-12 10:10。"),
    ("上周（2026-11-02 至 2026-11-08）", "上周（2026-NOV-02 至 2026-NOV-08）"),
    ("那么上周就是 2026 年 10 月 19 日至 10 月 25 日", "那么上周就是 2026-OCT-19至2026-OCT-25"),
    ("如果今天是 2026 年 10 月 28 日（星期三）", "如果今天是 2026-OCT-28（星期三）"),
    ("It was paid on October 19, 2026.", "It was paid on 2026-OCT-19."),
    ("Paid on 19 October 2026 and Oct 20, 2026.", "Paid on 2026-OCT-19 and 2026-OCT-20."),
    ("19/10/2026 – 25/10/2026", "2026-OCT-19 – 2026-OCT-25"),
    ("at 2026-10-19T14:30:00", "at 2026-OCT-19 14:30"),
])
def test_a_date_the_model_wrote_is_shown_as_the_screens_show_it(said, shown):
    assert reply_language.uniform_dates(said) == shown


@pytest.mark.parametrize("text", [
    "PR-20261023-0002", "INV-2026-0631", "PO-576-2610-01", "AGR-202610-0001", "GR-20261103-0007",
    "2026-NOV-12", "2026-NOV-12 10:10", "CAD 2,026.10", "2026-13-40", "EPMS 2.52",
    "PA-20261013-0003 已于 2026-OCT-19 付款。", "| 2026-OCT-01 | 1 |", "10 月 25 日", "",
])
def test_what_is_not_a_date_or_already_one_is_left_alone(text):
    assert reply_language.uniform_dates(text) == text


async def test_the_reply_carries_the_screen_format(admin_client, monkeypatch):
    _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pa"]}] * 2,
          narration="PA-20261013-0003 已于 2026-10-19 付款，2026 年 9 月 28 日提交。")
    answer = (await _ask(admin_client, "付款申请一般多久付款？"))["answer"]
    assert "2026-OCT-19" in answer and "2026-SEP-28" in answer, answer
    assert "2026-10-19" not in answer and "9 月 28 日" not in answer


# ── ISS-0264: the language is decided in code ───────────────────────────────

@pytest.mark.parametrize("q,language", [
    ("How was PO-576-2610-01 placed — by email or online? Who was it sent to, and when?", "English"),
    ("Can I put invoices from different vendors on one payment application?", "English"),
    ("How much was paid last week?", "English"),
    ("De quelle façon puis-je relancer l'approbateur de ma demande d'achat ?", "French"),
    ("Comment supprimer une demande de voyage ?", "French"),
    ("¿Cómo envío un recordatorio al aprobador?", "Spanish"),
    ("Wie kann ich den Genehmiger an meine Bestellanforderung erinnern?", "German"),
    ("承認者に催促するにはどうすればいいですか？", "Japanese"),
    ("승인자에게 독촉하려면 어떻게 하나요?", "Korean"),
    ("货还没收到，发票可以先匹配吗？", "Chinese (Simplified)"),
    ("PO-576-2610-01", None),
])
def test_the_language_of_a_question_is_told_by_code(q, language):
    assert reply_language.detect(q) == language


@pytest.mark.parametrize("q", ["Answer in English", "用中文回答", "Réponds en français", "auf Deutsch bitte",
                               "日本語で答えてください", "한국어로 답해 주세요"])
def test_only_asking_for_another_language(q):
    assert reply_language.is_language_only_request(q), q


async def test_answer_in_english_repeats_the_previous_answer(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[], narration="never")
    before = "可以。匹配只比较金额，不要求先收货。"
    history = [{"role": "user", "text": "货还没收到，发票可以先匹配吗？"}, {"role": "assistant", "text": before}]
    body = await _ask(admin_client, "Answer in English", history=history)
    assert calls["plan"] == [] and calls["guide"] == []
    assert [c["text"] for c in calls["fixed"]] == [before]
    assert body["answer"] == before and body["kind"] == "answer"


async def test_asked_in_the_language_it_is_already_in_it_is_the_same(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[], narration="never")
    before = "No. A payment application has one vendor."
    history = [{"role": "user", "text": "Can I put invoices from different vendors on one PA?"},
               {"role": "assistant", "text": before}]
    body = await _ask(admin_client, "Answer in English", history=history)
    assert calls["fixed"] == [] and calls["plan"] == [] and body["answer"] == before


# ── ISS-0263 / ISS-0249 / ISS-0262: another language goes by its English ─────

def _english_route(monkeypatch, calls, english):
    async def restate(message):
        calls.setdefault("restate", []).append(message)
        return english

    async def render(text, question, language, conclusion=None):
        calls["fixed"].append({"text": text, "question": question, "language": language})
        return {"text": f"[{language}] {text}", "usage": {}}
    monkeypatch.setattr(assistant_llm, "restate_in_english", restate)
    monkeypatch.setattr(assistant_llm, "render_fixed_reply", render)


async def test_a_french_oa_question_is_answered_from_its_english(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[], narration="never")
    _english_route(monkeypatch, calls, "How do I send a reminder to the approver of my claim?")
    body = await _ask(admin_client, "Comment relancer l'approbateur de ma note de frais ?", app="oa")
    assert body["answer"].startswith("[French] "), body["answer"]
    assert "reminder" in body["answer"].lower()
    assert body["understood_as"] == "How do I send a reminder to the approver of my claim?"
    assert calls["plan"] == []


async def test_a_question_in_another_language_is_planned_from_its_english(admin_client, monkeypatch):
    english = "How do I remind the approver of my purchase request?"
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2,
                  narration="Use Send reminder on the purchase request.")
    _english_route(monkeypatch, calls, english)
    body = await _ask(admin_client, "De quelle façon puis-je relancer l'approbateur de ma demande d'achat ?")
    # Whatever answers it — the reminder rule's own answer here — answers the English.
    asked = [c["message"] for c in calls["plan"] + calls["guide"]]
    assert all(m == english for m in asked), asked
    assert body["understood_as"] == english
    assert body["answer"].startswith("[French] ") and "Send reminder" in body["answer"], body["answer"]
    # One rendering of the whole reply, from English.
    assert [c["language"] for c in calls["fixed"]] == ["French"]


async def test_japanese_goes_the_same_way(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2, narration="Use Send reminder.")
    _english_route(monkeypatch, calls, "How do I remind the approver?")
    body = await _ask(admin_client, "承認者に催促するにはどうすればいいですか？")
    assert calls["restate"] and body["answer"].startswith("[Japanese] ")


async def test_a_restatement_that_lost_the_document_is_not_used(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["po"]}] * 2, narration="Le statut est Issued.")
    _english_route(monkeypatch, calls, "What is the status?")
    body = await _ask(admin_client, "Quel est le statut de PO-576-2610-01 ?")
    asked = [c["message"] for c in calls["plan"] + calls["guide"]]
    assert asked and all(m == "Quel est le statut de PO-576-2610-01 ?" for m in asked), asked
    assert "understood_as" not in body


async def test_english_and_chinese_are_not_restated(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 4, narration="ok")
    _english_route(monkeypatch, calls, "never")
    await _ask(admin_client, "How do I remind the approver of my purchase request?")
    await _ask(admin_client, "怎么催审批人？")
    assert not calls.get("restate")


# ── Any language: one code cannot place is restated, the model naming it ─────

@pytest.mark.parametrize("q", [
    "Quanto abbiamo speso questo mese?",                       # Italian
    "Quais pedidos de compra estao abertos?",                   # Portuguese
    "Hoeveel hebben we deze maand uitgegeven?",                 # Dutch
    "Сколько мы потратили в этом месяце?",                      # Russian
    "كم أنفقنا هذا الشهر؟",                                      # Arabic
    "Mostra tutti gli ordini di acquisto aperti",               # Italian, no small word of any language
])
def test_a_question_code_cannot_place_is_unclear(q):
    assert reply_language.detect(q) is None and reply_language.unclear(q), q


@pytest.mark.parametrize("q", [
    "PO-576-2610-01", "PO-576-2610-01 status?", "open POs",     # too short to tell: as before
    "How much was paid last week?", "怎么催审批人？", "¿Cómo envío un recordatorio al aprobador?",
    "承認者に催促するにはどうすればいいですか？",                    # placed by code: not "unclear"
    "PO status for vendor Acme",                                # plain letters, an English small word
    "show me every PO", "list every purchase order", "List five PRs",   # English requests
])
def test_what_code_places_or_cannot_tell_is_not_unclear(q):
    assert not reply_language.unclear(q), q


@pytest.mark.parametrize("said,read", [
    ("Language: Italian\nEnglish: How much did we spend this month?", ("Italian", "How much did we spend this month?")),
    ("language: portuguese\nEnglish: Which POs are open?\n", ("Portuguese", "Which POs are open?")),
    ("Language: Chinese\nEnglish: x", ("Chinese (Simplified)", "x")),
    ("Language: English\nEnglish: Show open purchase orders", ("English", "Show open purchase orders")),
    ("How much did we spend?", (None, "")),
    ("Language: <script>\nEnglish: x", (None, "x")),
])
def test_the_identified_language_is_read_or_refused(said, read):
    assert assistant_llm.read_identified(said) == read


def _identify(monkeypatch, calls, language, english):
    async def identify(message):
        calls.setdefault("identify", []).append(message)
        return language, english
    monkeypatch.setattr(assistant_llm, "restate_and_identify", identify)


async def test_an_italian_question_goes_by_its_english_and_comes_back_in_italian(admin_client, monkeypatch):
    english = "How do I remind the approver of my purchase request?"
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2,
                  narration="Use Send reminder on the purchase request.")
    _english_route(monkeypatch, calls, "never")
    _identify(monkeypatch, calls, "Italian", english)
    body = await _ask(admin_client, "Come posso sollecitare l'approvatore della mia richiesta d'acquisto?")
    # Whatever answers it (the reminder rule's own answer here) answers the English.
    asked = [c["message"] for c in calls["plan"] + calls["guide"]]
    assert all(m == english for m in asked), asked
    assert not calls.get("restate") and len(calls["identify"]) == 1
    assert body["understood_as"] == english
    assert body["answer"].startswith("[Italian] ") and "Send reminder" in body["answer"], body["answer"]
    assert [c["language"] for c in calls["fixed"]] == ["Italian"]


async def test_a_russian_question_goes_the_same_way(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2, narration="Use Send reminder.")
    _english_route(monkeypatch, calls, "never")
    _identify(monkeypatch, calls, "Russian", "How do I remind the approver?")
    body = await _ask(admin_client, "Как напомнить согласующему о моей заявке?")
    assert body["answer"].startswith("[Russian] "), body["answer"]


async def test_unclear_but_english_is_answered_as_it_was_asked(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2, narration="Here they are.")
    _english_route(monkeypatch, calls, "never")
    _identify(monkeypatch, calls, "English", "Purchase orders awaiting goods receipt")
    body = await _ask(admin_client, "purchase orders awaiting goods receipt")
    asked = [c["message"] for c in calls["plan"] + calls["guide"]]
    assert asked and all(m == "purchase orders awaiting goods receipt" for m in asked), asked
    assert len(calls["identify"]) == 1 and "understood_as" not in body and calls["fixed"] == []


async def test_no_language_named_or_no_model_takes_it_as_it_is(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 4, narration="ok")
    _english_route(monkeypatch, calls, "never")
    _identify(monkeypatch, calls, None, "")
    q = "Quanto abbiamo speso questo mese?"
    assert "understood_as" not in await _ask(admin_client, q)

    async def down(message):
        raise assistant_llm.LlmUnavailable("no model")
    monkeypatch.setattr(assistant_llm, "restate_and_identify", down)
    assert "understood_as" not in await _ask(admin_client, q)
    asked = [c["message"] for c in calls["plan"] + calls["guide"]]
    assert asked and all(m == q for m in asked), asked


async def test_an_unclear_restatement_that_lost_the_document_is_not_used(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["po"]}] * 2, narration="ok")
    _english_route(monkeypatch, calls, "never")
    _identify(monkeypatch, calls, "Italian", "What is the status?")
    body = await _ask(admin_client, "Qual e lo stato del PO-576-2610-01 adesso?")
    assert "understood_as" not in body
# ── Answers in layers: what may fold (plan §8, rules and process first) ──────

LONG = ("不用。审批中的请购单，只要还没走到新模式不再要求的超预算审批步骤，这一步就会被自动跳过（记为 Auto-skipped），"
        "单子转到下一个审批人；已经给出的审批不变。之后新提交的请购单按新模式走。" * 3)


def test_a_background_paragraph_folds_and_the_answer_stays_whole():
    from app.api.v1 import assistant_chat
    answer = LONG + "\n\n在 EPMS → Admin → Budget Config 里改。\n\n背景：超预算模式决定请购单超出预算时加哪几步审批（PRD BUD-004）。"
    shown, more = assistant_chat.layered(answer)
    assert more == "背景：超预算模式决定请购单超出预算时加哪几步审批（PRD BUD-004）。"
    assert shown == LONG + "\n\n在 EPMS → Admin → Budget Config 里改。"


@pytest.mark.parametrize("answer", [
    "不用。已经给出的审批不变。\n\n背景：很短的回答不折叠。",                                   # short
    LONG + "\n\n在 Budget Config 里改。",                                                    # nothing marked
    LONG + "\n\n背景：\n| 模式 | 步骤 |\n|---|---|\n| Allow | 无 |",                          # a table
    LONG + "\n\n背景：\n1. 打开请购单\n2. 点 Recall to Edit",                                 # steps
    LONG + "\n\nBackground: PR-20261023-0002 was approved on 2026-OCT-23.",                  # a document
])
def test_what_must_be_seen_never_folds(answer):
    from app.api.v1 import assistant_chat
    assert assistant_chat.layered(answer) is None


def test_the_rules_narrator_is_told_where_background_goes():
    assert "Background:" in assistant_llm._GUIDE_SYSTEM and "背景：" in assistant_llm._GUIDE_SYSTEM


async def test_a_rules_answer_carries_its_layers(admin_client, monkeypatch):
    narration = LONG + "\n\n背景：超预算模式决定请购单超出预算时加哪几步审批。"
    _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2, narration=narration)
    body = await _ask(admin_client, "超预算模式有哪几种？")
    assert body["kind"] == "rules"
    assert body["layers"]["more"] == "背景：超预算模式决定请购单超出预算时加哪几步审批。", body.get("layers")
    assert body["answer"].endswith(body["layers"]["more"]) and body["layers"]["shown"] in body["answer"]


async def test_a_data_answer_has_no_layers(admin_client, monkeypatch):
    narration = LONG + "\n\n背景：这不是规则题。"
    _stub(monkeypatch, plans=[{"kind": "query", "query": {"entity": "purchase_order", "metrics": ["count"]}}] * 2,
          narration=narration)
    body = await _ask(admin_client, "一共有多少张采购订单？")
    assert "layers" not in body or body["layers"] is None


async def test_layers_follow_the_translation(admin_client, monkeypatch):
    english = "How do the over-budget modes work?"
    calls = _stub(monkeypatch, plans=[{"kind": "rules", "areas": ["pr"]}] * 2,
                  narration=("No step is added in Allow mode. " * 20) + "\n\nBackground: the mode is set per company.")
    _english_route(monkeypatch, calls, english)
    body = await _ask(admin_client, "Comment fonctionnent les modes de dépassement de budget ?")
    assert body["layers"]["more"] == "Background: the mode is set per company.", body.get("layers")
    assert body["layers"]["shown"].startswith("[French] ")
