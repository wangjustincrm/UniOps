"""The app's own background paths carry a data scope (F0.3, D1): with the no-context mode REFUSE — as F5.2 will run —
the scheduler's run of everything (each connection's intake cycle, then the system job and its outbox worker), the record-event
handlers it raises (an order filed under the customer and place trees) and Health all run to the end. A statement on a
scoped table from a session with no data scope would fail the run (a FAILED row) or the request (a 500).

The whole suite was also run with SALES_TEST_DATA_SCOPE=refuse: every refusal came from a test's own helper session,
none from the app."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.platform import data_filter as df
from app.runtime import build_runtime
from app.services.config.customer_tree import wire
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture


@pytest.fixture
def refuse():
    old = df.MISSING.mode, df.MISSING.count
    df.MISSING.mode, df.MISSING.count = df.REFUSE, 0  # the process's count: other tests' WARN sessions count too
    yield
    df.MISSING.mode, df.MISSING.count = old


async def test_a_run_of_every_job_its_filing_and_health_run_with_a_data_scope(api, monkeypatch, refuse):  # noqa: F811
    wire(api.env.factory)  # every order written is filed (as the app wires its own factory)
    runtime = build_runtime(settings, api.env.factory, shopify=api.env.shop)
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302)]
    rid = await runtime.scheduler.system.claim()  # "Run now" of everything: each connection's cycle, then the system job
    await runtime.scheduler.run_everything(rid)
    runs = await api.env.q("SELECT job, status, error FROM sales_runs ORDER BY id")
    assert runs and all(r["status"] in ("SUCCEEDED", "PARTIAL") for r in runs), runs
    assert {r["job"] for r in runs} >= {"sales_system"}
    filed = await api.env.q("SELECT count(*) n FROM sales_orders WHERE classified_by = 'auto' AND place_id IS NOT NULL "
                            "AND customer_id IS NOT NULL")
    assert filed[0]["n"] == 2  # the record-event handler filed both (place and buyer; no channel seeded here)
    monkeypatch.setitem(GRANTS, "everything", ALL)
    r = await api.get("/api/v1/operations/health", headers={"Authorization": f"Bearer {make_token('everything')}"})
    assert r.status_code == 200, r.text
    check = next(c for c in r.json()["checks"] if c["key"] == "data_scope")
    assert check["result"] == "PASSED" and check["count"] == 0
