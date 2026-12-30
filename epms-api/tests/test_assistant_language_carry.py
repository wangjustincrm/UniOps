"""ISS-0316: a message with only a code ("S0102") keeps the conversation's language.

Production, 2026-11-13: in a conversation held in Chinese the user sent only
"S0102" and the Assistant answered in English. Nothing in such a message tells a
language, so the language of the latest earlier question that had one is used.
"""
from app.services import reply_language


def test_wordless_messages():
    for m in ("S0102", "PO-576-2610-01", "12.5", "#3", " INV-2026-0075? "):
        assert reply_language.wordless(m), m
    for m in ("PO-576-2610-01 status?", "S0102 是什么", "ok", "Was ist S0102", ""):
        assert not reply_language.wordless(m), m


def test_a_code_alone_takes_the_conversations_language():
    token = reply_language.carry(["这个物料是什么？", "S0101"])
    try:
        assert reply_language.detect("S0102") == "Chinese (Simplified)"
        # A message with words of its own is still judged by itself.
        assert reply_language.detect("What is S0102?") == "English"
        assert reply_language.detect("Was ist das?") == "German"
    finally:
        reply_language.reset(token)
    # Outside the request nothing is carried: left to the model, as before.
    assert reply_language.detect("S0102") is None


def test_the_latest_question_with_a_language_counts():
    token = reply_language.carry(["这个物料是什么？", "What is it made of?", "S0101"])
    try:
        assert reply_language.detect("S0102") == "English"
    finally:
        reply_language.reset(token)


def test_no_earlier_language_leaves_it_to_the_model():
    token = reply_language.carry(["S0101"])
    try:
        assert reply_language.detect("S0102") is None
    finally:
        reply_language.reset(token)


async def test_through_the_chat(admin_client, monkeypatch):
    from app.services import assistant_llm

    seen = {}

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "select": ["number"],
            "where": [{"field": "number", "op": "eq", "value": "PO-NONE-0316"}]}}

    async def fake_narrate(message, query, result):
        seen["reply_in"] = reply_language.instructions(message)["reply_in"]
        return {"text": "没有找到。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post("/api/v1/assistant/chat", json={
        "message": "S0102",
        "history": [{"role": "user", "text": "这个物料是什么？"},
                    {"role": "assistant", "text": "请告诉我物料编码。"}]})
    assert r.status_code == 200, r.text
    assert seen["reply_in"] == "Chinese (Simplified)"
    # And nothing is left behind for the next request.
    assert reply_language.detect("S0102") is None
