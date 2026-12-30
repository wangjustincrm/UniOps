"""assistant-api's tests. The services are played by a transport (`services`); the
assistant's own two tables live in a database of their own whose name must end in _test."""
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

_URL = os.environ["TEST_DATABASE_URL"]
assert _URL.rsplit("/", 1)[1].endswith("_test"), "TEST_DATABASE_URL must name a *_test database"
os.environ["DATABASE_URL"] = _URL

from app.core import ontology  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db import session as db_session_module  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.assistant_saved_question import AssistantSavedQuestion  # noqa: E402,F401
from app.models.assistant_usage import AssistantUsage  # noqa: E402,F401
from app.services import assistant_port, rule_book  # noqa: E402


def token(user_id=None, role="requester", type_="access") -> str:
    return jwt.encode({"sub": str(user_id or uuid.uuid4()), "role": role, "type": type_,
                       "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                      settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine(_URL, poolclass=NullPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session_module, "AsyncSessionLocal", factory)
    async with factory() as s:
        yield s
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
    await engine.dispose()

def field(kind="text", label="A field", **kw) -> dict:
    return {"kind": kind, "label": label, "values": [], "enumerate_values": False, "is_expression": False,
            "value_labels": [], "value_notes": [], "doc_number": None, "when_listed": None, "scheduled": False, **kw}


def entity(name: str, fields=None, links=None, **kw) -> dict:
    return {"name": name, "label": f"{name.title()} — what it is", "date_field": None, "nullable_axis_ok": False,
            "default_filter": None, "default_filter_note": "", "default_filter_stand_down": [],
            "amount_excludes": None, "hidden_in_apps": [],
            "fields": fields or {"number": field(doc_number="PO")},
            "metrics": {"count": {"fn": "count", "field": "*", "label": "How many", "currency": None}},
            "links": links or {}, **kw}


DEFINED = {
    "epms": [entity("purchase_order", links={"vendor": {"target": "vendor", "cardinality": "many_to_one", "label": "V"}}),
             entity("vendor", {"name": field(label="Vendor name — as invoiced")}), entity("user"), entity("department")],
    "finance": [entity("payment_record")], "mrp": [entity("mrp_mps_line")],
    "mdm": [entity("material")], "budget": [entity("budget_plan")],
}
BOOK = {
    "epms": {"areas": [{"area": "oa", "label": "EPMS copy", "covers": ""}, {"area": "pa", "label": "PA", "covers": "x"}],
             "said_when": [], "verdicts": [], "matched": [{"area": "oa", "id": "stale", "title": "t", "match": ["x"], "fallback": ""}]},
    "oa": {"areas": [{"area": "oa", "label": "OA", "covers": "claims"}], "said_when": [], "verdicts": [],
           "matched": [{"area": "oa", "id": "oa_mileage", "title": "Receipts on a Mileage Claim",
                        "match": ["mileage.*receipt"], "fallback": ""}]},
}
MODULES = {":8000": "epms", ":8004": "finance", ":8011": "mrp", ":8002": "mdm", ":8007": "budget", ":8006": "oa"}


class Services:
    """Every service at once: what each was asked, what it answers, which are down."""

    def __init__(self):
        self.asked: list[tuple] = []
        self.down: set[str] = set()
        self.answers: dict = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        module = next(m for port, m in MODULES.items() if port in url)
        path = url.split("/assistant-data/", 1)[1]
        body = json.loads(request.content) if request.content else None
        self.asked.append((module, request.method, path, body, request.headers["authorization"]))
        if module in self.down:
            return httpx.Response(503)
        if (module, path) in self.answers:
            got = self.answers[(module, path)]
            return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got)
        if path == "definitions":
            return httpx.Response(200, json={"entities": DEFINED[module]})
        if path.startswith("schema"):
            return httpx.Response(200, json={"entities": [{"name": e["name"], "label": e["label"]} for e in DEFINED[module]]})
        if path == "answer/rule_book":
            return httpx.Response(200, json=BOOK[module])
        return httpx.Response(404, json={"detail": "Not Found"})

    def paths(self, module=None):
        return [p for m, _method, p, _b, _t in self.asked if module in (None, m)]


@pytest.fixture
def services(monkeypatch):
    s = Services()
    http = httpx.AsyncClient(transport=httpx.MockTransport(s))
    monkeypatch.setattr(assistant_port, "client", lambda: http)
    monkeypatch.setattr(assistant_port, "_owners", {})
    monkeypatch.setattr(assistant_port, "_read_at", 0.0)
    monkeypatch.setattr(assistant_port, "_complete", False)
    monkeypatch.setattr(assistant_port, "_down_until", {})
    monkeypatch.setattr(rule_book, "_book", None)
    monkeypatch.setattr(rule_book, "_read_at", 0.0)
    ontology.REGISTRY.clear()
    ontology._OWNER.clear()
    yield s
    ontology.REGISTRY.clear()
    ontology._OWNER.clear()


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as c:
        yield c


def signed_in(user_id=None, **kw) -> dict:
    return {"Authorization": f"Bearer {token(user_id, **kw)}"}
