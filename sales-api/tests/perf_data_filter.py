"""Not a test (not collected): the data filter's cost, run by hand (F0.3 perf baseline).

    pytest tests/perf_data_filter.py   with PERF_OUT=/out (a writable directory)

Three modes: off (the listener removed: the code before F0.3), unrestricted (today's policy), tag (every record type
given an always-true criterion: what a real policy's statements look like). Writes:
- perf_sql.json — every statement (and its parameters) of the Orders list (page 1, page 100) and the roll-up, per mode,
  for EXPLAIN on a database with real volume;
- perf_micro.json — the Python side: the median of 5 runs, per mode, of 300 statements on one order and of 20 Orders
  list requests (the test database is small: this is the hook's cost, not SQL's)."""
from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path

import pytest
from sqlalchemy import event, literal_column, select

from app.models.orders import Order
from app.platform import data_filter as df
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

OUT = Path(os.environ.get("PERF_OUT", "/out"))


class Tag:
    name = "perf-tag"

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        from app.platform.records import RECORD_TYPES
        if RECORD_TYPES.get(record_type).parent is not None:
            return None  # a child follows its parent (a rule of its own is refused)
        return df.Specification("tag", lambda c: literal_column("'df_tag'") == literal_column("'df_tag'"), lambda r: True)


class Mode:
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.old = df.scope_policy()
        if self.name == "off":
            event.remove(df.DataFilterSession, "do_orm_execute", df._filter_statement)
        elif self.name == "tag":
            df.use_scope_policy(Tag())
        return self

    def __exit__(self, *exc):
        if self.name == "off":
            event.listen(df.DataFilterSession, "do_orm_execute", df._filter_statement)
        df.use_scope_policy(self.old)


URLS = {"orders_page_1": "/api/v1/orders?page=1&page_size=50&sort=-first_received_at",
        "orders_page_100": "/api/v1/orders?page=100&page_size=50&sort=-first_received_at",
        "rollup_places": "/api/v1/reports/rollup?tree=places",
        "rollup_customer_groups": "/api/v1/reports/rollup?tree=customer-groups"}


@pytest.mark.skipif(not os.environ.get("PERF_OUT"), reason="run by hand")
async def test_perf(api, monkeypatch, db_engine):  # noqa: F811
    api.env.shop.orders = [shopify_order(i, 9300 + i) for i in range(1, 6)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    seen: list = []

    def hook(conn, cursor, statement, params, context, executemany):  # noqa: ARG001
        seen.append((statement, [str(p) for p in params] if isinstance(params, (list, tuple)) else str(params)))
    sql: dict = {}
    event.listen(db_engine.sync_engine, "before_cursor_execute", hook)
    try:
        for mode in ("off", "unrestricted", "tag"):
            with Mode(mode):
                for name, url in URLS.items():
                    seen.clear()
                    r = await api.get(url, headers=who)
                    assert r.status_code == 200, r.text
                    sql.setdefault(mode, {})[name] = [s for s in seen if s[0].lstrip().upper().startswith(("SELECT", "WITH"))]
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", hook)
    (OUT / "perf_sql.json").write_text(json.dumps(sql, indent=1))

    micro: dict = {}
    for mode in ("off", "unrestricted", "tag"):
        with Mode(mode):
            runs_stmt, runs_list = [], []
            for _ in range(5):
                async with api.env.factory(df_actor()) as u:
                    t = time.perf_counter()
                    for _ in range(300):
                        await u.session.execute(select(Order).where(Order.id == 1))
                    runs_stmt.append((time.perf_counter() - t) / 300 * 1e6)
                t = time.perf_counter()
                for _ in range(20):
                    await api.get(URLS["orders_page_1"], headers=who)
                runs_list.append((time.perf_counter() - t) / 20 * 1e3)
            micro[mode] = {"statement_us_median": round(statistics.median(runs_stmt), 1),
                           "orders_list_ms_median": round(statistics.median(runs_list), 2),
                           "statement_us_runs": [round(x, 1) for x in runs_stmt],
                           "orders_list_ms_runs": [round(x, 2) for x in runs_list]}
    (OUT / "perf_micro.json").write_text(json.dumps(micro, indent=1))


def df_actor():
    import uuid

    from app.platform.actors import Actor
    return Actor(uuid.uuid4(), "perf", role="everything")
