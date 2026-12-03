"""The data filter reaches every statement on a scoped table (F0.3 coverage): a test-only policy gives every root record
type an always-true criterion of its own that is easy to find in SQL ('df_sales.order' = 'df_sales.order'); a child type
has no rule of its own (data_filter.py refuses one) and carries its parent's, up to the root. Every list, count, CSV
export, suggest and /meta route, and every read of one record (GET /{id}, its files and child reads) is called; each
SELECT must carry, for every record type's table it names, that type's tag — a child's, its root's.

One stated exception (data_filter.py, "a computed fact"): a table named only by a mapper's column_property of a record
the statement selects and tags (an order's shipment state, a customer's order count) — the record is filtered, its facts
count what is under it. Those tables are found from the mappers (`_computed`), never listed by hand, and an excused
statement must still carry the selecting record's own tag.

ORM UPDATE and DELETE carry it too: shown on the compiled SQL in tests/platform/test_data_filter.py (a route's own
writes are flushed rows, loaded through the filter first). The no-context mode is REFUSE here: a statement on a
scoped table from a session without a data scope fails the request."""
from __future__ import annotations

import re

import pytest
from sqlalchemy import event, literal_column

from app.main import app
from app.platform import data_filter as df
from app.platform.records import RECORD_TYPES as record_types, record_types_of
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL, CALLS, _id_of, params_of
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

def tag(key: str) -> str:
    return f"'df_{key}' = 'df_{key}'"


class Tag:
    name = "test-tag"

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        if record_types.get(record_type).parent is not None:
            return None  # a child follows its parent
        lit = literal_column(f"'df_{record_type}'")
        return df.Specification(f"tag {record_type}", lambda c: lit == lit, lambda r: True)  # noqa: ARG005


@pytest.fixture
def tagged(api, monkeypatch):  # noqa: F811
    old_policy, old_mode = df.use_scope_policy(Tag()), df.MISSING.mode
    df.MISSING.mode = df.REFUSE
    yield
    df.use_scope_policy(old_policy)
    df.MISSING.mode = old_mode


def _scoped_tables() -> dict[str, str]:
    """Each record type's table → the tag its statements must carry (a child's: its root's)."""
    import app.core.records as declarations  # noqa: F401 — every model's class line has run
    out = {}
    for t in record_types_of():
        if t.virtual:
            continue
        root = t
        while root.parent is not None:
            root = record_types.get(root.parent)
        out[t.model.__tablename__] = tag(root.key)
    return out


def _normal(sql: str) -> str:
    """The parts of an SQL text that differ between two renderings of one expression: bind numbers, an expanding IN
    (compiled: one POSTCOMPILE mark; executed: a bind per value), and the numbers of anonymous labels and aliases
    (sum_1, sales_places_2: numbered in the order a statement meets them)."""
    sql = re.sub(r"\$\d+", "$?", " ".join(sql.split()))
    sql = re.sub(r"IN \((?:__\[POSTCOMPILE_\w+\]|\$\?(?:::\w+)?(?:, \$\?(?:::\w+)?)*)\)", "IN ($list)", sql)  # an expanding IN, either way
    return re.sub(r"\b([a-z][a-z0-9_]*?)_\d+\b", r"\1_?", sql)


def _subqueries(sql: str) -> list[str]:
    """The outermost "(SELECT …)" groups of an SQL text."""
    out, i = [], 0
    while (i := sql.find("(SELECT", i)) >= 0:
        depth = 0
        for j in range(i, len(sql)):
            depth += {"(": 1, ")": -1}.get(sql[j], 0)
            if depth == 0:
                out.append(sql[i:j + 1])
                break
        i = j + 1
    return out


def _computed() -> dict[str, list[str]]:
    """Each record type's table → the SQL of its computed facts (its column_property subqueries), rendered as the app
    renders them (the asyncpg dialect, correlated to the record's table)."""
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql.asyncpg import dialect
    from sqlalchemy.orm import ColumnProperty
    out: dict[str, list[str]] = {}
    for t in record_types_of():
        if t.virtual:
            continue
        own = t.model.__table__
        for prop in t.model.__mapper__.iterate_properties:
            if not isinstance(prop, ColumnProperty):
                continue
            for expr in prop.columns:
                if getattr(expr, "table", None) is own:
                    continue  # a plain column
                sql = str(select(own.c.id, expr).compile(dialect=dialect()))
                out.setdefault(own.name, []).extend(_normal(q) for q in _subqueries(_normal(sql)))
    return out


def _untagged(statements: list[str], tables: dict[str, str], computed: dict[str, list[str]] | None = None) -> list[str]:
    """Each SELECT that names a record type's table without that type's tag. The text of a computed fact of a record
    the statement tags is left out first — only that text: the same table anywhere else needs its own tag."""
    out = []
    for raw in statements:
        if not raw.lstrip().upper().startswith(("SELECT", "WITH")):
            continue
        sql = _normal(raw)
        outside = re.sub(r" AND '(df_[a-z_.]+)' = '\1'", "", sql)  # a fact on a scoped class carries its tag inside too
        for owner, want in tables.items():
            if want in sql and re.search(rf"\b{owner}\b", sql):
                for fact in sorted((computed or {}).get(owner, []), key=len, reverse=True):  # one inside another: outer first
                    outside = outside.replace(fact, "(fact)")
        missing = sorted(t for t, want in tables.items() if re.search(rf"\b{t}\b", outside) and want not in sql)
        if missing:
            out.append(f"{missing}: {raw[:300]}")
    return out


async def test_every_read_of_a_scoped_table_carries_the_filter(api, monkeypatch, db_engine, tagged):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    tables, computed = _scoped_tables(), _computed()
    assert any("sales_shipments" in f for f in computed["sales_orders"])  # the facts are found (an order's shipments)
    assert {"sales_orders", "sales_items", "sales_order_lines", "sales_item_units"} <= set(tables)
    assert tables["sales_item_units"] == tag("sales.item")  # a child: its root's tag
    seen: list[str] = []

    def hook(conn, cursor, statement, params, context, executemany):  # noqa: ARG001
        seen.append(statement)
    event.listen(db_engine.sync_engine, "before_cursor_execute", hook)
    urls = sorted(r.path for r in app.routes if "GET" in (getattr(r, "methods", None) or set()) and "{" not in r.path
                  and r.path.startswith("/api/v1/"))
    ids = {}
    for call in CALLS:
        if call.startswith("GET "):
            url = call[4:]
            for p, key in params_of(call).items():
                ids.setdefault(key, await _id_of(api, key))
                url = url.replace("{" + p + "}", str(ids[key]))
            urls.append(url)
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
            bad = _untagged(seen, tables, computed)
            if bad or r.status_code >= 500:
                failures[url] = (r.status_code, bad[:2])
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", hook)
    assert failures == {}, "\n".join(f"{u}: {v[0]} {[b.split(': ', 1)[0] for b in v[1]] if isinstance(v[1], list) else v[1]}"
                                      for u, v in sorted(failures.items()))
    assert answered > 40


def test_the_check_finds_an_untagged_read():
    tables = {"sales_orders": tag("sales.order"), "sales_order_lines": tag("sales.order")}
    o = tag("sales.order")
    assert _untagged(["SELECT 1 FROM sales_orders", f"SELECT x FROM sales_orders WHERE {o}",
                      "UPDATE sales_orders SET a=1", "SELECT 1 FROM sales_orders_x",
                      f"SELECT 1 FROM sales_order_lines JOIN sales_items ON 1=1 WHERE {o}",
                      f"SELECT 1 FROM sales_orders JOIN sales_items ON 1=1 WHERE {tag('sales.item')}"], tables) == [
        "['sales_orders']: SELECT 1 FROM sales_orders",
        f"['sales_orders']: SELECT 1 FROM sales_orders JOIN sales_items ON 1=1 WHERE {tag('sales.item')}"]
    computed = {"sales_orders": ["(SELECT 1 FROM sales_items)"]}
    tables["sales_items"] = tag("sales.item")
    assert _untagged([f"SELECT (SELECT 1 FROM sales_items) FROM sales_orders WHERE {o}",  # a fact of a tagged order
                      "SELECT (SELECT 1 FROM sales_items) FROM sales_orders",
                      f"SELECT (SELECT 1 FROM sales_items) FROM sales_orders JOIN sales_items ON 1=1 WHERE {o}"],
                     tables, computed) == [
        "['sales_items', 'sales_orders']: SELECT (SELECT 1 FROM sales_items) FROM sales_orders",
        f"['sales_items']: SELECT (SELECT 1 FROM sales_items) FROM sales_orders JOIN sales_items ON 1=1 WHERE {o}"]


def test_a_fact_excuses_its_own_text_only_not_a_join_on_the_same_table():
    """The app's own SQL: an order with its facts (they name sales_shipments) is excused; the same order joined
    explicitly to the shipments table with no shipment criterion is not."""
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql.asyncpg import dialect
    from app.models.orders import WITH_FACTS, Order
    from app.models.shipments import Shipment
    tables, computed = _scoped_tables(), _computed()
    o = literal_column("'df_sales.order'") == literal_column("'df_sales.order'")

    def sql(q):
        return str(q.compile(dialect=dialect()))
    facts = sql(select(Order).options(WITH_FACTS).where(o))
    assert "sales_shipments" in facts
    assert _untagged([facts], tables, computed) == []
    sh = Shipment.__table__
    joined = sql(select(Order).options(WITH_FACTS).join(sh, sh.c.order_id == Order.id).where(o))
    assert [b.split(": ", 1)[0] for b in _untagged([joined], tables, computed)] == ["['sales_shipments']"]
