"""The data filter reaches every statement on a scoped table (F0.3 coverage): a test-only policy gives every record type an
always-true criterion that is easy to find in SQL ('df_tag' = 'df_tag'). Every list, count, CSV export, suggest and /meta
route, and every read of one record (GET /{id}, its files and child reads) is called; each SELECT that names a record
type's table must carry the tag — except the platform's own bookkeeping, which is listed.

ORM UPDATE and DELETE carry it too: shown on the compiled SQL in tests/platform/test_data_filter.py (a route's own
writes are flushed rows, loaded through the filter first). The no-context mode is REFUSE here: a statement on a
scoped table from a session without a data scope fails the request."""
from __future__ import annotations

import re

import pytest
from sqlalchemy import event, literal_column

from app.main import app
from app.platform import data_filter as df
from app.platform.records import record_types_of
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL, CALLS, _id_of, ROUTES
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

TAG = "'df_tag' = 'df_tag'"


class Tag:
    name = "test-tag"

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        return df.Specification("tag", lambda c: literal_column("'df_tag'") == literal_column("'df_tag'"), lambda r: True)


@pytest.fixture
def tagged(api, monkeypatch):  # noqa: F811
    old_policy, old_mode = df.use_scope_policy(Tag()), df.MISSING.mode
    df.MISSING.mode = df.REFUSE
    yield
    df.use_scope_policy(old_policy)
    df.MISSING.mode = old_mode


def _scoped_tables() -> set[str]:
    import app.core.records as declarations  # noqa: F401 — every model's class line has run
    return {t.model.__tablename__ for t in record_types_of() if not t.virtual}


def _untagged(statements: list[str], tables: set[str]) -> list[str]:
    out = []
    for sql in statements:
        if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
            continue
        named = {t for t in tables if re.search(rf"\b{t}\b", sql)}
        if named and TAG not in sql:
            out.append(sql[:300])
    return out


async def test_every_read_of_a_scoped_table_carries_the_filter(api, monkeypatch, db_engine, tagged):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    tables = _scoped_tables()
    assert {"sales_orders", "sales_items", "sales_order_lines"} <= tables
    seen: list[str] = []

    def hook(conn, cursor, statement, params, context, executemany):  # noqa: ARG001
        seen.append(statement)
    event.listen(db_engine.sync_engine, "before_cursor_execute", hook)
    urls = sorted(r.path for r in app.routes if "GET" in (getattr(r, "methods", None) or set()) and "{" not in r.path
                  and r.path.startswith("/api/v1/"))
    ids = {}
    for call in CALLS:
        if call.startswith("GET "):
            key = ROUTES[call][1]
            ids.setdefault(key, await _id_of(api, key))
            urls.append(call[4:].replace("{id}", str(ids[key])))
    failures, answered = {}, 0
    try:
        for url in urls:
            seen.clear()
            try:
                r = await api.get("/api/v1" + url if not url.startswith("/api/") else url, headers=who)
            except Exception as e:  # noqa: BLE001 — a route needing a table the test schema lacks (EPMS's users)
                if "data_scope" in str(e) or "DataScopeMissing" in type(e).__name__:
                    failures[url] = (type(e).__name__, str(e)[:200])
                continue
            answered += r.status_code < 500
            bad = _untagged(seen, tables)
            if bad or r.status_code >= 500:
                failures[url] = (r.status_code, bad[:2])
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", hook)
    assert failures == {}
    assert answered > 40


def test_the_check_finds_an_untagged_read():
    tables = {"sales_orders"}
    assert _untagged(["SELECT 1 FROM sales_orders", f"SELECT x FROM sales_orders WHERE {TAG}",
                      "UPDATE sales_orders SET a=1", "SELECT 1 FROM sales_orders_x"], tables) == ["SELECT 1 FROM sales_orders"]
