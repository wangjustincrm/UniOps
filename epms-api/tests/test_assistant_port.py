"""services/assistant_port: plain data both ways, the engine's own errors."""
import datetime as dt
import uuid
from decimal import Decimal

import pytest

from app.services import assistant_port
from app.services import controlled_query as cq


def test_plain_is_what_http_would_deliver():
    key = uuid.uuid4()
    assert assistant_port.plain({
        "t": (1, "x"), "d": dt.date(2026, 11, 24), 5: "number key", "u": key,
        "nested": [{"s": {"only"}}], "none": None}) == {
        "t": [1, "x"], "d": "2026-11-24", "5": "number key", "u": str(key),
        "nested": [{"s": ["only"]}], "none": None}


async def test_a_query_is_the_engine_s_reply_made_plain(monkeypatch):
    seen = {}

    async def execute(db, request, scope):
        seen.update(db=db, request=request, scope=scope)
        request["touched"] = True
        return {"rows": ({"amount": "1.10"},)}
    monkeypatch.setattr(cq, "execute", execute)
    asked = {"entity": "purchase_order", "limit": 5}
    assert await assistant_port.of("DB", {"perms": {}}).query(asked) == {"rows": [{"amount": "1.10"}]}
    assert seen["db"] == "DB" and seen["scope"] == {"perms": {}}
    assert asked == {"entity": "purchase_order", "limit": 5}    # the caller's own request is left alone


@pytest.mark.parametrize("error", [cq.QueryRejected("no such field"), cq.QueryTimedOut("57014")])
async def test_the_engine_s_errors_come_through(monkeypatch, error):
    async def execute(*_):
        raise error
    monkeypatch.setattr(cq, "execute", execute)
    with pytest.raises((assistant_port.QueryRejected, assistant_port.QueryTimedOut)) as got:
        await assistant_port.of(None, {}).query({"entity": "purchase_order"})
    assert got.value is error


async def test_near_numbers_asks_by_entity_name(monkeypatch):
    async def near(db, entity, scope, field, typed):
        return [entity.name, field, typed]
    monkeypatch.setattr(cq, "near_document_numbers", near)
    port = assistant_port.of(None, {})
    assert await port.near_numbers("purchase_order", "number", "PO-1") == ["purchase_order", "number", "PO-1"]
    assert await port.near_numbers("no_such_entity", "number", "PO-1") == []


async def test_abandon_rolls_the_session_back():
    class Session:
        rolled = 0

        async def rollback(self):
            self.rolled += 1
    db = Session()
    await assistant_port.of(db).abandon()
    assert db.rolled == 1