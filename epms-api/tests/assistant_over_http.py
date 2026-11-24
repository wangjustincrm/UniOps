"""Run the assistant's tests with its data coming over HTTP (split step 3.6).

    pytest -p tests.assistant_over_http -p tests.assistant_golden <assistant tests>

The port's requests go through the real endpoints of this same app (ASGI, the
caller's own token, a session of their own). Only EPMS runs in these tests, so
its /assistant-data answers for the other modules' entities too; their own
endpoints are tested in their own services. Used with ASSISTANT_GOLDEN=check,
the replies must be those of the direct port.
"""
import httpx
import pytest

COUNT = {"query": 0, "answer": 0, "near": 0}


@pytest.fixture(autouse=True)
async def _assistant_over_http(monkeypatch):
    from httpx import ASGITransport

    import app.api.v1.assistant_data as endpoint
    from app.core.config import settings
    from app.core.ontology import REGISTRY
    from app.main import create_app
    from app.services import assistant_port

    transport = ASGITransport(app=create_app())

    class Counting(httpx.AsyncClient):
        async def post(self, url, **kw):
            for kind in COUNT:
                if f"/assistant-data/{kind}" in str(url):
                    COUNT[kind] += 1
            return await super().post(url, **kw)

    client = Counting(transport=transport, base_url="http://test")
    monkeypatch.setattr(settings, "ASSISTANT_DATA_OVER_HTTP", True)
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)
    monkeypatch.setattr(assistant_port, "client", lambda: client)
    monkeypatch.setattr(assistant_port, "owners", lambda: dict.fromkeys(REGISTRY, "epms"))
    monkeypatch.setattr(endpoint, "OWN_ENTITIES", frozenset(REGISTRY))
    # What another module answers itself is answered in process here.
    monkeypatch.setattr(assistant_port, "_ANSWERED_BY", {})
    yield
    await client.aclose()


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"assistant over http: {COUNT}")
