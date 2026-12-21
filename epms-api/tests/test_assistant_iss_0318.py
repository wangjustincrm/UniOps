"""ISS-0318: the model calls that translate a question or a reply are written to
the usage records (AST-008: usage is logged per model call).

They were written to the service log only: restating a question in English
(restate_in_english / restate_and_identify) and rendering a reply back
(render_fixed_reply). Each now keeps its usage for the request, and the chat
endpoint records it at the end.
"""
import sys
import types

from app.services import assistant_llm

USAGE = {"input_tokens": 120, "output_tokens": 30, "cache_read_input_tokens": 0}


def _fake_anthropic(monkeypatch, text: str):
    mod = types.ModuleType("anthropic")
    for name in ("APIConnectionError", "RateLimitError", "APIStatusError"):
        setattr(mod, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", mod)

    class _Client:
        def __init__(self):
            self.messages = self

        async def create(self, **kw):
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text=text)],
                usage=types.SimpleNamespace(**USAGE))

    monkeypatch.setattr(assistant_llm, "_client", _Client)


class _Port:
    def __init__(self):
        self.recorded = []

    async def ask(self, name, **kw):
        assert name == "record_usage"
        self.recorded.append((kw["stage"], kw["usage"]))


async def test_restating_keeps_its_usage_for_the_record(monkeypatch):
    _fake_anthropic(monkeypatch, "How do I remind the approver?")
    token = assistant_llm.collect_unrecorded()
    english = await assistant_llm.restate_in_english("Come posso sollecitare l'approvatore?")
    port = _Port()
    await assistant_llm.record_unrecorded(port, "u-1", token)
    assert english == "How do I remind the approver?"
    assert port.recorded == [("restate_in_english", USAGE)]


async def test_nothing_is_kept_outside_a_request(monkeypatch):
    _fake_anthropic(monkeypatch, "x")
    await assistant_llm.restate_in_english("Ciao")          # no collector: nothing kept, no error
    token = assistant_llm.collect_unrecorded()
    port = _Port()
    await assistant_llm.record_unrecorded(port, "u-1", token)
    assert port.recorded == []


async def test_the_chat_records_the_translation_calls(admin_client, monkeypatch):
    from app.services import assistant_port

    recorded = []
    real_ask = assistant_port.DirectPort.ask

    async def ask(self, name, /, **args):
        if name == "record_usage":
            recorded.append(args["stage"])
            return None
        return await real_ask(self, name, **args)

    async def fake_restate(message):
        assistant_llm._keep_for_the_record("restate_in_english", dict(USAGE))
        return "How do I remind the approver of my purchase request?"

    async def fake_identify(message):
        assistant_llm._keep_for_the_record("restate_and_identify", dict(USAGE))
        return "Italian", "How do I remind the approver of my purchase request?"

    async def fake_render(text, question, language, conclusion=None):
        assistant_llm._keep_for_the_record("render_reply", dict(USAGE))
        return {"text": "Usa il pulsante Send reminder.", "usage": dict(USAGE), "conclusion": None}

    monkeypatch.setattr(assistant_port.DirectPort, "ask", ask)
    monkeypatch.setattr(assistant_llm, "restate_in_english", fake_restate)
    monkeypatch.setattr(assistant_llm, "restate_and_identify", fake_identify)
    monkeypatch.setattr(assistant_llm, "render_fixed_reply", fake_render)
    r = await admin_client.post("/api/v1/assistant/chat", json={
        "message": "Come posso sollecitare l'approvatore della mia richiesta d'acquisto?"})
    assert r.status_code == 200, r.text
    assert ("restate_in_english" in recorded or "restate_and_identify" in recorded)
    assert "render_reply" in recorded
