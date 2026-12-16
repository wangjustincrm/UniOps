"""The audit log in the base, slice 1 (docs/design/audit-log.md §3.1–§3.4, Requests tab): the SQL store (a failed
request kept, Login-as columns, parameters masked), the keys (deny and admit), the detail's changes (a table that is no
record type: audit.read_all only), and append-only tables with a recorded break-glass."""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.append_only import install
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit import AuditRecordMixin
from uniops_base.audit_log import AUDIT_READ, AUDIT_READ_ALL, AUDIT_REQUESTS_READ, audit_log_module
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.models import AuditLogActionMixin, AuditLogMixin
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.conftest import ASYNC_URL, SYNC_URL
from tests.test_identity import identity_tables  # noqa: F401 — the fixture (the identity tables, once per module)
from tests.test_impersonation import INSIDE, NETWORK, ON, Shop, seed, uid, widgets

P = "/api/v1"


class AlBase(DeclarativeBase):
    pass


class AlLog(AuditLogMixin, AlBase):
    __tablename__ = "al_audit_logs"


class AlAction(AuditLogActionMixin, AlBase):
    __tablename__ = "al_audit_log_actions"
    audit_log_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("al_audit_logs.id"),
                                                    nullable=False, index=True)


class AlChange(AuditRecordMixin, AlBase):
    __tablename__ = "al_audit"
    audit_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)


@pytest.fixture
def al_tables():
    eng = sa.create_engine(SYNC_URL)
    AlBase.metadata.drop_all(eng)
    AlBase.metadata.create_all(eng)
    yield
    AlBase.metadata.drop_all(eng)  # DROP is not refused by the triggers (only UPDATE / DELETE / TRUNCATE)
    with eng.begin() as c:
        c.execute(sa.text("DROP FUNCTION IF EXISTS al_refuse_change() CASCADE"))
        c.execute(sa.text("DROP FUNCTION IF EXISTS al_break_glass(text, text)"))
    eng.dispose()


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="al", database_url=ASYNC_URL, audit_model=AlChange, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ=ON,
                  modules=[identity.MODULE, ModuleDef(name="shop", permissions=Shop(), routers=(widgets,)),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AlChange)])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean, al_tables):  # noqa: F811
    a = build()
    await seed(a)
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "auditor", [AUDIT_READ, AUDIT_READ_ALL, AUDIT_REQUESTS_READ])
        await ensure_role(s, d, "request_reader", [AUDIT_REQUESTS_READ])
        await ensure_role(s, d, "shop_clerk", ["shop.read", "shop.operate"])
        await ensure_user(s, "aud", "Aud Auditor", roles=["auditor", "shop_clerk"])
        await ensure_user(s, "req", "Req Reader", roles=["request_reader"])
        await uow.commit()
    use_store(SqlAuditingStore(a.session_factory, AlLog, AlAction))
    try:
        yield a
    finally:
        use_store(NullAuditingStore())
        await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str, session: str | None = None) -> dict[str, str]:
    h = {"X-Login": login, "X-Test-Peer": INSIDE}
    if session:
        h["X-Impersonation"] = session
    return h


async def logs(app) -> list[AlLog]:
    async with app.session_factory() as s:
        return list((await s.execute(sa.select(AlLog).order_by(AlLog.execution_time))).scalars())


async def test_writes_and_failures_are_saved_reads_are_not(app, http):
    assert (await http.post(f"{P}/widgets?code=W1", headers=who("cal"))).status_code == 200
    assert (await http.get(f"{P}/me", headers=who("cal"))).status_code == 200  # a GET: not saved
    r = await http.post(f"{P}/widgets?code=W2", headers=who("nia"))  # Nia may not: refused, still saved
    assert r.status_code == 403
    rows = await logs(app)
    assert [(r.http_method, r.route, r.http_status, r.user_name) for r in rows] == [
        ("POST", f"{P}/widgets", 200, "Cal Clerk"), ("POST", f"{P}/widgets", 403, "Nia Nobody")]
    assert rows[0].entity_changes == 1 and rows[1].error_code is not None
    assert (rows[0].client_ip, rows[0].network_zones) == (INSIDE, ["intranet"])  # where it came from, as resolved
    async with app.session_factory() as s:
        change = (await s.execute(sa.select(AlChange).where(AlChange.entity == "pt_widgets"))).scalar_one()
    assert change.audit_log_id == rows[0].id  # the change points at its request


async def test_the_requests_tab_needs_its_key(app, http):
    await http.post(f"{P}/widgets?code=W1", headers=who("cal"))
    for login in ("cal", "nia"):  # deny: a clerk, someone with nothing (the test seed's admin takes every key)
        r = await http.get(f"{P}/audit-logs", headers=who(login))
        assert r.status_code == 403, login
    for login in ("req", "aud"):  # admit
        r = await http.get(f"{P}/audit-logs", headers=who(login))
        assert r.status_code == 200, login
    # the write, and the two refused reads above (a failure is always saved; an allowed GET never is)
    assert sorted(i["http_status"] for i in r.json()["items"]) == [200, 403, 403]
    assert (await http.get(f"{P}/audit-logs/export.csv", headers=who("aud"))).status_code in (404, 405)  # no export
    meta = (await http.get(f"{P}/audit-logs/meta", headers=who("aud"))).json()
    assert {v["key"] for v in meta["views"]} >= {"all", "failed", "changed", "background", "login_as"}


async def test_the_detail_shows_a_widget_change_only_to_read_all(app, http):
    """A widget is no record type: its change is audit.read_all's only (§3.5); the Changes tab's rules in full are
    tests/test_audit_changes.py."""
    await http.post(f"{P}/widgets?code=W1", headers=who("cal"))
    log_id = (await logs(app))[0].id
    r = await http.get(f"{P}/audit-logs/{log_id}/detail", headers=who("req"))
    body = r.json()
    assert r.status_code == 200 and body["changes"] == [] and body["changes_hidden"] == 1  # deny: counted only
    assert body["actions"] == [] or all("parameters" in a for a in body["actions"])
    body = (await http.get(f"{P}/audit-logs/{log_id}/detail", headers=who("aud"))).json()
    assert body["changes_hidden"] == 0 and [(c["entity"], c["action"]) for c in body["changes"]] == [
        ("pt_widgets", "create")]  # admit: with its values, its table named (no record to open)
    assert body["changes"][0]["after"]["code"] == "W1" and body["changes"][0]["record"] is None
    r = await http.get(f"{P}/audit-logs/{log_id}/detail", headers=who("cal"))
    assert r.status_code == 403
    r = await http.get(f"{P}/audit-logs/{uuid.uuid4()}/detail", headers=who("aud"))
    assert r.status_code == 404


async def test_login_as_rows_carry_both_people_and_have_their_filter(app, http):
    r = await http.post(f"{P}/identity/users/{await uid(app, 'cal')}/impersonate", json={"reason": "ticket 5"},
                        headers=who("ivy"))
    sid = r.json()["session_id"]
    assert (await http.post(f"{P}/widgets?code=W1", headers=who("ivy", sid))).status_code == 200
    await http.post(f"{P}/widgets?code=W2", headers=who("cal"))  # Cal himself
    rows = [r for r in await logs(app) if r.route == f"{P}/widgets"]
    assert [(r.user_name, r.impersonator_name) for r in rows] == [("Cal Clerk", "Ivy Impersonator"),
                                                                  ("Cal Clerk", None)]
    r = await http.get(f"{P}/audit-logs", params={"filter": "login_as:eq:true"}, headers=who("aud"))
    assert r.status_code == 200, r.text
    assert {(i["user_name"], i["impersonator_name"]) for i in r.json()["items"]} == {
        ("Cal Clerk", "Ivy Impersonator")}  # the Login-as write only (the start itself was Ivy as herself)


async def test_the_tables_are_append_only_except_through_a_recorded_break_glass(app, http):
    await http.post(f"{P}/widgets?code=W1", headers=who("cal"))
    async with app.engine.begin() as c:
        await install(c, "al", ["al_audit", "al_audit_logs", "al_audit_log_actions"], "al_audit_logs")
    for statement in ("UPDATE al_audit_logs SET user_name = 'someone else'", "DELETE FROM al_audit",
                      "TRUNCATE al_audit_log_actions, al_audit_logs CASCADE"):
        with pytest.raises(DBAPIError, match="append-only"):
            async with app.engine.begin() as c:
                await c.execute(sa.text(statement))
    assert (await http.post(f"{P}/widgets?code=W2", headers=who("cal"))).status_code == 200
    with pytest.raises(DBAPIError, match="reason and who"):
        async with app.engine.begin() as c:
            await c.execute(sa.text("SELECT al_break_glass('', 'amir')"))
    async with app.engine.begin() as c:  # the break-glass: this transaction only, and recorded
        await c.execute(sa.text("SELECT al_break_glass('remove a test row', 'amir')"))
        await c.execute(sa.text("DELETE FROM al_audit WHERE entity = 'pt_widgets' AND entity_id IS NULL"))
    with pytest.raises(DBAPIError, match="append-only"):  # the next transaction is refused again
        async with app.engine.begin() as c:
            await c.execute(sa.text("DELETE FROM al_audit"))
    glass = [r for r in await logs(app) if r.kind == "cli"]
    assert [(g.name, g.user_name, g.extra["reason"]) for g in glass] == [("break-glass", "amir", "remove a test row")]
