"""Who sees which page (the user, 2026-12-23; identity 0032_sales_operations_read), over HTTP through the real
check_permission (the definitions: the parent chain, included_in) over a fake identity holding each role's keys as
identity grants them after 0032. Every refusal is paired with the same call let through for another role, so a
refusal never passes because everyone is refused.

- Payments and Settlements: sales.settle — Sales Finance and System Admin.
- The technical pages (sales.operations.read): Runs and log, Notification history, Audit log, Health (with its log
  levels and features) and Partner locations — Sales Operator and System Admin.
- Kept on sales.read for every Sales role, because other pages read them: the Documents, Items and Partner codes lists
  (a document's and an item's own page), the configuration lists (lookups), Home's order cards.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from app.core import deps
from app.models.documents import Run
from app.platform.actors import SYSTEM_ACTOR

from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — env is a fixture
from tests.test_orders_api import api  # noqa: F401 — a fixture

READ, CUSTOMER, SETTLE, OPS = "sales.read", "sales.customer.read", "sales.settle", "sales.operations.read"
ROLE_KEYS = {
    "sales_viewer": {READ, CUSTOMER},
    "sales_finance": {READ, CUSTOMER, SETTLE},
    "sales_operator": {READ, "sales.order.operate", "sales.file.retry", "sales.transfer.manage", "sales.inventory.adjust",
                       "sales.invoice.manage", CUSTOMER, "sales.order.create", "sales.transfer.create", OPS},
}
ROLES = (*ROLE_KEYS, "system_admin")


@pytest.fixture
def roles(api, monkeypatch):  # noqa: F811
    """The real check_permission, identity faked: each role's keys; system_admin holds every key (packages/authz)."""
    async def has_permission(session, user_id, role, key):
        return role == "system_admin" or key in ROLE_KEYS.get(role, set())
    monkeypatch.setattr(deps, "has_permission", has_permission)
    monkeypatch.setattr(api.env.factory, "permissions", deps.check_permission)
    return api


def as_(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(role)}"}


async def answers(api, path: str) -> dict[str, int]:  # noqa: F811
    return {r: (await api.get("/api/v1" + path, headers=as_(r))).status_code for r in ROLES}


FINANCE_ONLY = ("/payments", "/settlements")
OPERATIONS = ("/runs", "/log", "/notifications", "/audit-logs", "/entity-changes", "/operations/health",
              "/config/log-levels", "/config/features", "/config/dc-routing")
EVERY_ROLE = ("/documents", "/config/items", "/config/partner-codes", "/config/partners", "/config/warehouses",
              "/config/carriers", "/config/connections", "/config/notification-rules", "/trees/customer-groups/children",
              "/trees/places/children", "/transfers", "/orders", "/invoices", "/operations/dashboard", "/record-types")


@pytest.mark.parametrize("path", FINANCE_ONLY)
async def test_payments_and_settlements_are_finance_s(roles, path):
    assert await answers(roles, path) == {
        "sales_viewer": 403, "sales_finance": 200, "sales_operator": 403, "system_admin": 200}


@pytest.mark.parametrize("path", OPERATIONS)
async def test_the_technical_pages_are_the_operator_s(roles, path):
    assert await answers(roles, path) == {
        "sales_viewer": 403, "sales_finance": 403, "sales_operator": 200, "system_admin": 200}


@pytest.mark.parametrize("path", EVERY_ROLE)
async def test_what_other_pages_read_stays_on_sales_read(roles, path):
    assert await answers(roles, path) == dict.fromkeys(ROLES, 200)


async def test_the_operations_key_counts_only_with_sales_read(roles, monkeypatch):
    monkeypatch.setitem(ROLE_KEYS, "orphan", {OPS})
    assert (await roles.get("/api/v1/runs", headers=as_("orphan"))).status_code == 403
    monkeypatch.setitem(ROLE_KEYS, "orphan", {READ, OPS})
    assert (await roles.get("/api/v1/runs", headers=as_("orphan"))).status_code == 200


async def test_home_leaves_the_files_and_the_runs_to_the_technical_pages(roles):
    roles.env.shop.orders = [shopify_order(1, 9301)]
    await roles.env.pull()
    now = datetime.now(UTC)
    async with roles.env.factory(SYSTEM_ACTOR) as u:
        u.session.add(Run(job="sales_system", scope="system", trigger="MANUAL", status="SUCCEEDED", started_at=now,
                          heartbeat_at=now, finished_at=now))
        await u.commit()
    for role, ops in (("sales_viewer", False), ("sales_finance", False), ("sales_operator", True), ("system_admin", True)):
        d = (await roles.get("/api/v1/operations/dashboard", headers=as_(role))).json()
        assert ("failed_files" in {c["key"] for c in d["cards"]}) is ops, role
        assert bool(d["runs"]) is ops, role
        assert {"active", "on_hold", "invoice_work"} <= {c["key"] for c in d["cards"]}  # the order cards: everyone's


async def test_a_settlement_link_is_offered_to_finance_and_items_and_documents_to_everyone(roles):
    for role, settle in (("sales_viewer", False), ("sales_finance", True), ("sales_operator", False), ("system_admin", True)):
        t = (await roles.get("/api/v1/record-types", headers=as_(role))).json()
        assert t["sales.gateway_settlement"]["readable"] is settle, role
        assert t["sales.item"]["readable"] and t["sales.document"]["readable"] and t["sales.order"]["readable"], role
