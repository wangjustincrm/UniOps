"""Run the assistant's tests with its data coming over HTTP (split step 3.6).

    pytest -p tests.assistant_over_http -p tests.assistant_golden <assistant tests>

The port's requests go through the real endpoints of this same app (ASGI, the
caller's own token, a session of their own). Only EPMS runs in these tests, so
its /assistant-data answers for the other modules' entities too; their own
endpoints are tested in their own services. Used with ASSISTANT_GOLDEN=check,
the replies must be those of the direct port.
"""
import importlib
import json

import httpx
import pytest

COUNT = {"query": 0, "answer": 0, "near": 0, "schema": 0}


@pytest.fixture(autouse=True)
async def _assistant_over_http(monkeypatch):
    from httpx import ASGITransport

    import app.api.v1.assistant_data as endpoint
    from app.core.config import settings
    from app.core.ontology import REGISTRY
    from app.main import create_app
    from app.services import assistant_port, rule_book, rule_registry
    from uniops_assistant_query.schema import definitions, entity_of

    transport = ASGITransport(app=create_app())

    class Counting(httpx.AsyncClient):
        async def request(self, method, url, **kw):
            for kind in COUNT:
                if f"/assistant-data/{kind}" in str(url):
                    COUNT[kind] += 1
            return await super().request(method, url, **kw)

    client = Counting(transport=transport, base_url="http://test")
    monkeypatch.setattr(settings, "ASSISTANT_DATA_OVER_HTTP", True)
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)
    monkeypatch.setattr(assistant_port, "client", lambda: client)
    monkeypatch.setattr(assistant_port, "owners", lambda: dict.fromkeys(REGISTRY, "epms"))
    monkeypatch.setattr(endpoint, "OWN_ENTITIES", frozenset(REGISTRY))
    # What another module answers itself is answered in process here.
    monkeypatch.setattr(assistant_port, "_ANSWERED_BY", {})
    monkeypatch.setattr(assistant_port, "_RULES_OF", {})
    # The brain reads a result with the definitions a service gives out, not with the
    # declarations of this process.
    defined = {e["name"]: entity_of(e) for e in json.loads(json.dumps(definitions()))["entities"]}
    for module in ("app.api.v1.assistant_chat", "app.services.answer_facts", "app.services.code_answers",
                   "app.services.fact_replies", "app.services.period_words", "app.services.query_conditions"):
        monkeypatch.setattr(importlib.import_module(module), "REGISTRY", defined)
    # ... and the rule book served, not this process's own.
    monkeypatch.setattr(rule_book, "_book", None)
    monkeypatch.setattr(rule_book, "_read_at", 0.0)
    served = json.loads(json.dumps(rule_registry.book()))
    monkeypatch.setattr(assistant_port, "local_rule_book", lambda: served)
    yield
    await client.aclose()


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"assistant over http: {COUNT}")
