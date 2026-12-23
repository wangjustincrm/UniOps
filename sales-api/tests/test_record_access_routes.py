"""Every request-driven read of a record by (type, id) goes through the read contract (platform/record_access.py,
design F0.4). The routes are found by walking the app, not listed by hand: a new history, files or attachments route
fails here until it is classified."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.main import app
from app.platform.errors import NotFound
from app.platform.record_access import RECORD_ACCESS, unrestricted
from tests.conftest import make_token
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

GONE = 99_999
ALL = {"sales.read", "sales.order.operate", "sales.invoice.manage", "sales.transfer.manage", "sales.inventory.adjust",
       "sales.file.retry", "sales.config", "sales.operations.read"}

# Path → the record type it reads (for /attachments: per entity_type word).
READS = {
    "/api/v1/attachments/{entity_type}/{entity_id}": {"order": "sales.order", "transfer": "sales.transfer"},
    "/api/v1/config/carriers/{id}/audit": "sales.carrier",
    "/api/v1/config/connections/{id}/audit": "sales.connection",
    "/api/v1/config/dc-routing/{id}/audit": "sales.dc_routing",
    "/api/v1/config/items/{id}/audit": "sales.item",
    "/api/v1/config/notification-rules/{id}/audit": "sales.notification_rule",
    "/api/v1/config/partner-codes/{id}/audit": "sales.item_partner_code",
    "/api/v1/config/partners/{id}/audit": "sales.partner",
    "/api/v1/config/warehouses/{id}/audit": "sales.warehouse",
    "/api/v1/customers/{id}/audit": "sales.customer",
}
# Found by the walk but not a read about one record, and why.
NOT_RECORD_READS = {
    "/api/v1/audit-logs/{id}": "the Admin audit log: one request's log entry by its own id (F0.3 list: filter by scope or "
                               "stay admin-only once scope is real)",
    "/api/v1/audit-logs/{id}/detail": "the same entry's detail (as above)",
}
WORDS = ("/audit", "/history", "/files", "/attachments/", "/links", "/timeline", "/followers", "/messages")


def record_reads(routes) -> set[str]:
    """GET routes with a path parameter that read something about one record (its history, files, links …)."""
    return {r.path for r in routes if "GET" in (getattr(r, "methods", None) or set()) and "{" in r.path
            and any(w in r.path for w in WORDS)}


def test_every_record_read_route_is_classified():
    assert record_reads(app.routes) == set(READS) | set(NOT_RECORD_READS)
    assert all(why.strip() for why in NOT_RECORD_READS.values())


def test_the_walk_finds_a_new_one():
    class R:
        def __init__(self, path, methods=("GET",)):
            self.path, self.methods = path, set(methods)
    found = record_reads([R("/api/v1/orders/{id}/files"), R("/api/v1/orders/{id}"), R("/api/v1/x/{id}/audit", ("POST",))])
    assert found == {"/api/v1/orders/{id}/files"}


def _calls():
    return [(path.replace("{entity_type}", word).replace("{entity_id}", str(GONE)).replace("{id}", str(GONE)), key)
            for path, kind in READS.items()
            for word, key in (kind.items() if isinstance(kind, dict) else [("", kind)])]


@pytest.mark.parametrize(("url", "key"), _calls(), ids=[u for u, _ in _calls()])
async def test_each_one_asks_the_contract_for_its_record_type(api, monkeypatch, url, key):  # noqa: F811
    asked = []
    monkeypatch.setitem(GRANTS, "everything", ALL)

    async def spy(uow, k, record_id, *, by_pk=False):  # noqa: ARG001
        asked.append((k, record_id, by_pk))
        raise NotFound("Spy", record_id)

    monkeypatch.setattr(RECORD_ACCESS, "may_read", spy)
    r = await api.get(url, headers={"Authorization": f"Bearer {make_token('everything')}"})
    assert r.status_code == 404 and asked == [(key, GONE, True)], r.text


# One real record end to end: a buyer part code is a child of its item.

async def _code_id(api):  # noqa: F811
    async with api.env.factory.session_factory() as s:
        return (await s.execute(sa.text(
            "SELECT id FROM sales_item_partner_codes WHERE buyer_part = 'L-555'"))).scalar_one()


async def test_a_child_s_history_is_403_without_the_read_and_200_with_it(api, monkeypatch):  # noqa: F811
    cid = await _code_id(api)
    monkeypatch.setitem(GRANTS, "nothing", set())
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    r = await api.get(f"/api/v1/config/partner-codes/{cid}/audit", headers={"Authorization": f"Bearer {make_token('nothing')}"})
    assert r.status_code == 403
    r = await api.get(f"/api/v1/config/partner-codes/{cid}/audit", headers={"Authorization": f"Bearer {make_token('reader')}"})
    assert r.status_code == 200, r.text


async def test_a_child_whose_item_is_hidden_answers_the_same_bytes_as_one_that_is_gone(api, monkeypatch):  # noqa: F811
    cid = await _code_id(api)
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    url, who = f"/api/v1/config/partner-codes/{cid}/audit", {"Authorization": f"Bearer {make_token('reader')}"}

    async def hide_cf0092(uow, rt, keys):  # noqa: ARG001
        return {k for k in keys if (rt.key, k) != ("sales.item", "CF0092")}

    monkeypatch.setattr(RECORD_ACCESS, "visible", hide_cf0092)
    hidden = await api.get(url, headers=who)
    monkeypatch.setattr(RECORD_ACCESS, "visible", unrestricted)
    assert (await api.get(url, headers=who)).status_code == 200  # the admission half: nothing hidden
    async with api.env.factory.session_factory() as s:
        await s.execute(sa.text("DELETE FROM sales_item_partner_codes WHERE id = :id"), {"id": cid})
        await s.commit()
    gone = await api.get(url, headers=who)
    assert hidden.status_code == gone.status_code == 404
    assert hidden.content == gone.content
    assert hidden.json()["error"]["code"] == "entity.not_found"


async def test_an_item_s_history_is_read_by_its_id_though_it_is_named_by_its_code(api, monkeypatch):  # noqa: F811
    """/config/items/{id}/audit: the id is the primary key, the item is named (and scoped) by item_code."""
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    who = {"Authorization": f"Bearer {make_token('reader')}"}
    async with api.env.factory.session_factory() as s:
        iid = (await s.execute(sa.text("SELECT id FROM sales_items WHERE item_code = 'CF0092'"))).scalar_one()
    assert (await api.get(f"/api/v1/config/items/{iid}/audit", headers=who)).status_code == 200
    assert (await api.get(f"/api/v1/config/items/{GONE}/audit", headers=who)).status_code == 404

    async def hide_cf0092(uow, rt, keys):  # noqa: ARG001
        return {k for k in keys if k != "CF0092"}

    monkeypatch.setattr(RECORD_ACCESS, "visible", hide_cf0092)
    assert (await api.get(f"/api/v1/config/items/{iid}/audit", headers=who)).status_code == 404


def test_every_history_service_on_a_record_type_reads_with_the_type_s_read():
    """CrudService.history now asks the record type's read (the contract); the list asks its own read_permission. The
    two must stay one key, for every service that offers a history."""
    import importlib
    import pkgutil

    import app.services
    from app.platform.records import record_type_of
    from app.platform.services import ReadOnlyService
    seen, wrong = set(), []
    names = [m.name for m in pkgutil.walk_packages(app.services.__path__, prefix="app.services.") if not m.ispkg]
    assert len(names) == 71, names
    for name in names:
        mod = importlib.import_module(name)
        for obj in vars(mod).values():
            if not (isinstance(obj, type) and issubclass(obj, ReadOnlyService) and obj.__module__ == mod.__name__):
                continue
            res = getattr(obj, "resource", None)
            repo = getattr(obj, "repo_cls", None)
            if res is None or repo is None or not getattr(res, "history", False):
                continue
            rt = record_type_of(repo.model)
            if rt is None:
                continue
            seen.add(rt.key)
            if rt.read != obj.read_permission:
                wrong.append(f"{obj.__name__}: {obj.read_permission} ≠ {rt.key}'s {rt.read}")
    assert wrong == []
    assert seen >= {"sales.item", "sales.partner", "sales.warehouse", "sales.carrier", "sales.connection",
                    "sales.notification_rule", "sales.item_partner_code", "sales.dc_routing"}


async def test_no_list_reads_records_one_by_one(api, monkeypatch):  # noqa: F811
    """A list or count asks the scope hook once for its keys (visible_ids), never may_read per row: every GET route
    without a path parameter, called by someone who holds every key, makes no may_read call."""
    monkeypatch.setitem(GRANTS, "everything", ALL)
    calls = []
    real = RECORD_ACCESS.may_read

    async def counting(*a, **kw):
        calls.append(a[1:3])
        return await real(*a, **kw)

    monkeypatch.setattr(RECORD_ACCESS, "may_read", counting)
    lists = sorted(r.path for r in app.routes if "GET" in (getattr(r, "methods", None) or set()) and "{" not in r.path
                   and r.path.startswith("/api/v1/"))
    assert len(lists) > 20 and "/api/v1/orders" in lists and "/api/v1/config/items" in lists
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    answered = 0
    for path in lists:
        try:  # what the route answers is not the point here (some need outside tables): whether it read row by row
            await api.get(path, headers=who)
            answered += 1
        except Exception:  # noqa: BLE001, S112
            continue
    assert calls == [] and answered > 20
    # The counter counts: a history route does call it.
    await api.get(f"/api/v1/config/items/{GONE}/audit", headers=who)
    assert calls == [("sales.item", GONE)]
