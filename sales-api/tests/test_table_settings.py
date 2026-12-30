"""Table settings of the Sales lists (docs/sales/table-settings-design.md): the code defaults (§4.2) fit their lists'
rows, `/table-settings` keeps an administrator's override (sales.config; optimistic version; audited; reset to the
default), a stored override that no longer fits is stale with its reason and the default applies, and every list's
/meta carries the effective document and whether this person may change it."""
import uuid

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.deps import get_uow_factory
from app.db.session import SESSION_OPTIONS
from app.main import app
from app.models.records import AuditRecord
from app.platform.audit import AuditTrail
from app.platform.table_settings import check_doc, default_doc, in_row
from app.platform.uow import UnitOfWorkFactory
from app.services.config.views import LISTS
from tests.conftest import make_token

GRANTS = {"reader": {"sales.read"}, "admin": {"sales.read", "sales.config"}}


async def matrix(session, actor, key):  # noqa: ARG001
    return key in GRANTS.get(actor.role or "", set())


READER = {"Authorization": f"Bearer {make_token('reader', uuid.uuid4())}"}
ADMIN = {"Authorization": f"Bearer {make_token('admin', uuid.uuid4())}"}
NOBODY = {"Authorization": f"Bearer {make_token('requester')}"}
URL = "/api/v1/table-settings"
SENT = {"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": ["Queued", "Ready"]}],
                              "every_seconds": 10, "stop_after_quiet_minutes": 5}}


@pytest_asyncio.fixture
async def http(db_engine):
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_table_settings, sales_audit RESTART IDENTITY CASCADE"))
    factory = UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS),
                                permissions=matrix, audit=AuditTrail(AuditRecord))
    app.dependency_overrides[get_uow_factory] = lambda: factory
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.db = db_engine
        yield c
    app.dependency_overrides.clear()


def rules(resource):
    return default_doc(LISTS[resource].repo_cls)["live"]


# ── the code defaults ────────────────────────────────────────────────────────
@pytest.mark.parametrize("resource", sorted(LISTS))
def test_every_code_default_fits_its_lists_rows(resource):
    """A default names fields its list's rows carry (the repository's own check cannot see the read schema)."""
    svc = LISTS[resource]
    doc = default_doc(svc.repo_cls)
    assert check_doc(doc, svc.repo_cls, in_row(svc)) == doc


def test_the_first_defaults_are_the_designs():
    assert rules("invoices")["in_progress"] == [{"field": "status", "op": "in", "value": ["Queued"]}]
    assert rules("orders")["in_progress"] == [{"field": "fulfillment_status", "op": "in", "value": ["940 Generated"]},
                                              {"field": "invoice_status", "op": "in", "value": ["Queued"]}]
    assert rules("transfers")["in_progress"] == [{"field": "status", "op": "in", "value": ["943 Generated"]}]
    assert rules("runs") == {"in_progress": [{"field": "status", "op": "eq", "value": "RUNNING"}], "every_seconds": 5,
                             "stop_after_quiet_minutes": None}
    for resource in ("invoices", "orders", "transfers"):
        assert (rules(resource)["every_seconds"], rules(resource)["stop_after_quiet_minutes"]) == (5, 3)
    assert {r for r in LISTS if rules(r) is not None} == {"invoices", "orders", "transfers", "runs"}


def test_the_guard_catches_a_default_on_a_field_the_rows_do_not_carry():
    svc = LISTS["invoices"]
    with pytest.raises(Exception, match="item_code"):
        check_doc({"schema": 1, "live": {"in_progress": [{"field": "item_code", "op": "in", "value": ["X"]}]}},
                  svc.repo_cls, in_row(svc))


# ── /table-settings and /meta ────────────────────────────────────────────────
async def test_reading_needs_the_lists_read_permission_and_a_known_list(http):
    r = await http.get(f"{URL}?resource=invoices", headers=READER)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["saved"] is None and s["stale"] is False and s["effective"] == s["default"] == default_doc(LISTS["invoices"].repo_cls)
    status = next(c for c in s["candidates"] if c["name"] == "status")
    assert status["ops"] == ["eq", "in", "is_null", "not_null"] and "Queued" in status["enum_values"] and status["label"]
    hidden = {c["name"] for c in (await http.get(f"{URL}?resource=orders", headers=READER)).json()["candidates"]}
    assert {"fulfillment_status", "invoice_status"} <= hidden and "customer_id" not in hidden  # meta_hidden in, gated out
    assert (await http.get(f"{URL}?resource=invoices", headers=NOBODY)).status_code == 403
    r = await http.get(f"{URL}?resource=../identity/users", headers=READER)
    assert r.status_code == 422 and r.json()["error"]["code"] == "table_settings.unknown_resource"


async def test_without_sales_config_a_change_is_refused_and_meta_says_so(http):
    r = await http.put(f"{URL}?resource=invoices", json={"doc": SENT}, headers=READER)
    assert r.status_code == 403, r.text
    assert (await http.delete(f"{URL}?resource=invoices", headers=READER)).status_code == 403
    meta = (await http.get("/api/v1/invoices/meta", headers=READER)).json()
    assert meta["capabilities"]["table_settings"] == {"allowed": False}
    assert meta["table_settings"] == default_doc(LISTS["invoices"].repo_cls)


async def test_with_sales_config_it_is_saved_and_every_lists_meta_carries_it(http):
    meta = (await http.get("/api/v1/invoices/meta", headers=ADMIN)).json()
    assert meta["capabilities"]["table_settings"] == {"allowed": True}
    r = await http.put(f"{URL}?resource=invoices", json={"doc": SENT}, headers=ADMIN)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["effective"] == SENT and s["saved"]["version"] == 1 and s["saved"]["doc"] == SENT and s["saved"]["updated_at"]
    assert s["default"] != SENT
    # /meta is per list and per person: a reader of the same list now gets the override too.
    assert (await http.get("/api/v1/invoices/meta", headers=READER)).json()["table_settings"] == SENT
    assert (await http.get("/api/v1/transfers/meta", headers=READER)).json()["table_settings"]["live"]["in_progress"][0]["value"] == ["943 Generated"]


async def test_saving_is_optimistic(http):
    assert (await http.put(f"{URL}?resource=invoices", json={"doc": SENT}, headers=ADMIN)).status_code == 200
    again = {**SENT, "live": {**SENT["live"], "every_seconds": 30}}
    for version in ("", "&version=7"):  # no version over a saved one, or an old one: changed elsewhere
        r = await http.put(f"{URL}?resource=invoices{version}", json={"doc": again}, headers=ADMIN)
        assert r.status_code == 409 and r.json()["error"]["code"] == "entity.stale", r.text
    r = await http.put(f"{URL}?resource=invoices&version=1", json={"doc": again}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["saved"]["version"] == 2 and r.json()["effective"]["live"]["every_seconds"] == 30
    r = await http.delete(f"{URL}?resource=invoices&version=1", headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "entity.stale"


@pytest.mark.parametrize("doc, field", [
    ({"schema": 1, "live": None, "colour": "red"}, "doc"),
    ({"schema": 1, "live": {"in_progress": [{"field": "gone", "op": "eq", "value": "x"}]}}, "doc.live.in_progress[0].field"),
    ({"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": ["Sending"]}]}}, "doc.live.in_progress[0].value"),
    ({"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": ["Queued"]}], "every_seconds": 1}}, "doc.live.every_seconds"),
])
async def test_a_bad_document_is_refused_naming_the_bad_part(http, doc, field):
    r = await http.put(f"{URL}?resource=invoices", json={"doc": doc}, headers=ADMIN)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == field, r.text
    r = await http.put(f"{URL}?resource=invoices", json={"doc": SENT, "extra": 1}, headers=ADMIN)
    assert r.status_code == 422


async def test_reset_goes_back_to_the_default_and_the_audit_keeps_each_change(http):
    await http.put(f"{URL}?resource=invoices", json={"doc": SENT}, headers=ADMIN)
    await http.put(f"{URL}?resource=invoices&version=1", json={"doc": {"schema": 1, "live": None}}, headers=ADMIN)
    assert (await http.get("/api/v1/invoices/meta", headers=READER)).json()["table_settings"] == {"schema": 1, "live": None}
    r = await http.delete(f"{URL}?resource=invoices&version=2", headers=ADMIN)
    assert r.status_code == 200 and r.json()["saved"] is None
    assert r.json()["effective"] == default_doc(LISTS["invoices"].repo_cls)
    assert (await http.get("/api/v1/invoices/meta", headers=READER)).json()["table_settings"] == default_doc(LISTS["invoices"].repo_cls)
    async with http.db.connect() as c:
        actions = (await c.execute(sa.text("SELECT action FROM sales_audit WHERE entity = 'sales_table_settings' ORDER BY id"))).scalars().all()
    assert actions == ["create", "update", "delete"]


async def test_a_saved_document_that_no_longer_fits_is_stale_and_the_default_applies(http):
    await http.put(f"{URL}?resource=invoices", json={"doc": SENT}, headers=ADMIN)
    async with http.db.begin() as c:  # a value the list's enum no longer has
        await c.execute(sa.text("""UPDATE sales_table_settings SET doc = jsonb_set(doc, '{live,in_progress,0,value}', '["Sending"]')"""))
    s = (await http.get(f"{URL}?resource=invoices", headers=READER)).json()
    assert s["stale"] is True and "Sending" in s["stale_reason"] and s["saved"]["doc"]["live"]["in_progress"][0]["value"] == ["Sending"]
    assert s["effective"] == s["default"]
    assert (await http.get("/api/v1/invoices/meta", headers=READER)).json()["table_settings"] == s["default"]


async def test_a_list_with_no_default_and_no_override_has_nothing_live(http):
    meta = (await http.get("/api/v1/config/partners/meta", headers=READER)).json()
    assert meta["table_settings"] == {"schema": 1, "live": None}
    assert meta["capabilities"]["table_settings"] == {"allowed": False}
