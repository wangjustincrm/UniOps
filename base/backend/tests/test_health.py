"""Health (uniops_base/health.py, phase 2 gap 11): who may read it; what each check says; an app without an outbox or
scheduled jobs says so and it never counts; nothing secret on the page (a value of the environment, a switch's value, an
error's message). Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import DeclarativeBase

from uniops_base import documents, jobs, pdf
from uniops_base.documents.reportlab_renderer import ReportLabRenderer
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.data_filter import CORE_BYPASS, MISSING
from uniops_base.health import HEALTH_READ, NO_JOBS, NO_OUTBOX, broken_reason, health_module
from uniops_base.identity.models import DataRule
from uniops_base.jobs import Background, RunRecordMixin
from uniops_base.outbox import OutboxRecordMixin
from uniops_base.security_log import SecurityLog
from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, T, who = dr.P, dr.T, dr.who
NOW = dr.datetime(2026, 12, 18, 12, 0, tzinfo=dr.timezone.utc)
ENV = {"DB_PASSWORD": "hunter2-value", "API_TOKEN": "tok-value", "PLAIN": "plain-value", "GPG_KEY": "public-id"}


class HBase(DeclarativeBase):
    pass


class Outbox(OutboxRecordMixin, HBase):
    __tablename__ = "ht_outbox"


class Run(RunRecordMixin, HBase):
    __tablename__ = "ht_runs"


def build(**health) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    app = BaseApp(name="hlt", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE, ModuleDef(name="led", permissions=dr.Keys(), services=(dr.LedgerService,)),
                           health_module(environ=ENV, **health)])
    holder["app"] = app
    return app


@pytest.fixture(autouse=True)
def quiet_process():
    """The process-wide counters and task list, empty for each test (other tests may have filled them)."""
    saved = (MISSING.count, MISSING.sites.copy(), CORE_BYPASS.sites.copy(), dict(jobs.SEEN))
    MISSING.count = 0
    MISSING.sites.clear()
    CORE_BYPASS.sites.clear()
    jobs.SEEN.clear()
    yield
    MISSING.count = saved[0]
    MISSING.sites.clear(), MISSING.sites.update(saved[1])
    CORE_BYPASS.sites.clear(), CORE_BYPASS.sites.update(saved[2])
    jobs.SEEN.clear(), jobs.SEEN.update(saved[3])


async def _start(a: BaseApp) -> BaseApp:
    dr.use_clock(dr.FixedClock(NOW))
    a.ids = await dr.seed(a)
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: HBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: HBase.metadata.create_all(sc))
    return a


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await _start(build())
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def tables_app(identity_tables, clean):  # noqa: F811
    a = await _start(build(outbox_model=Outbox, run_model=Run))
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


async def read(a: BaseApp, login: str = "ava"):
    async with AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        return await c.get(f"{P}/system/health", headers=who(login))


def check(body: dict, key: str) -> dict:
    return next(c for c in body["checks"] if c["key"] == key)


async def test_only_a_holder_of_the_key_reads_health(app):
    assert HEALTH_READ in app.permissions.keys()
    r = await read(app, "ray")  # a reader: no system.health.read
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": HEALTH_READ}, r.text
    assert (await read(app, "nia")).status_code == 403
    ok = await read(app, "ava")  # the administrator holds every key
    assert ok.status_code == 200, ok.text
    assert ok.json()["app"] == "hlt"


def test_the_app_decides_where_the_key_counts_from():
    assert health_module().zones is None  # the base leaves it open
    assert health_module(zones=("intranet",)).zones == ("intranet",)


async def test_an_app_without_outbox_or_jobs_says_so_and_it_never_counts(app):
    body = (await read(app)).json()
    assert check(body, "outbox") == {"key": "outbox", "label": "Outgoing sends", "result": "NOT_APPLICABLE",
                                     "detail": NO_OUTBOX, "count": None}
    assert check(body, "jobs")["result"] == "NOT_APPLICABLE" and check(body, "jobs")["detail"] == NO_JOBS
    assert check(body, "background")["result"] == "NOT_APPLICABLE"  # nothing spawned in this test
    assert {c["result"] for c in body["checks"]} == {"PASSED", "NOT_APPLICABLE"}
    assert body["result"] == "PASSED"  # not applicable is neither a pass that hides nor a warning


async def test_nothing_secret_is_on_the_page(app):
    async def leaks():
        raise RuntimeError("could not reach smtp://mailer:hunter2-value@mail.example.com")
    async def done():
        return None
    log = SecurityLog(dr.AuditRow, switches=lambda: {"WRITES": True, "MODE": "secret-mode-value", "OFF": False})
    log.app = app  # its switches, as an installed log gives them (not installed: no listener in this test)
    prev, SecurityLog._current = SecurityLog._current, log
    try:
        bg = Background()
        bg.spawn(leaks(), name="mailer")
        bg.spawn(done(), name="tick")
        await asyncio.sleep(0.01)
        r = await read(app)
    finally:
        SecurityLog._current = prev
    text, body = r.text, r.json()
    for value in ("hunter2-value", "tok-value", "plain-value", "secret-mode-value", "smtp://", "mail.example.com"):
        assert value not in text, value
    assert body["secrets_set"] == ["API_TOKEN", "DB_PASSWORD"]  # names only; GPG_KEY is known public
    assert body["switches"] == [{"name": "MODE", "value": "set"}, {"name": "OFF", "value": "off"},
                                {"name": "WRITES", "value": "on"}]
    tasks = {t["name"]: t for t in body["tasks"]}
    assert tasks["mailer"]["state"] == "failed" and tasks["mailer"]["error_type"] == "RuntimeError"
    assert tasks["tick"]["state"] == "finished" and tasks["tick"]["error_type"] is None
    bgc = check(body, "background")
    assert bgc["result"] == "WARNING" and bgc["detail"] == "failed: mailer (RuntimeError)" and bgc["count"] == 1
    assert body["result"] == "WARNING"


async def test_the_data_filter_warnings_are_counted_with_their_call_sites(app):
    MISSING.count = 3
    MISSING.sites.update({"svc.py:10": 2, "job.py:4": 1})
    CORE_BYPASS.sites.update({"report.py:7": 1})
    body = (await read(app)).json()
    ds, cb = check(body, "data_scope"), check(body, "core_bypass")
    assert ds["result"] == "WARNING" and ds["count"] == 3 and "(at svc.py:10, job.py:4)" in ds["detail"]
    assert cb["result"] == "WARNING" and cb["count"] == 1 and "report.py:7" in cb["detail"]


async def test_a_broken_rule_and_an_old_expired_block_are_listed_and_live_ones_are_not(app):
    rid = await dr.role_id(app, "reader")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        s.add_all([
            DataRule(role_ref=rid, record_type=T, action="read", mode="conditions",
                     condition={"all": [dr.OTTAWA, {"field": "salary", "op": "eq", "value": 1}]}),
            DataRule(role_ref=rid, record_type=T, action="write", mode="conditions",
                     condition={"field": "name", "op": "between", "value": [1, 2]}),
            DataRule(role_ref=rid, record_type="gone.type", action="read", mode="all"),
            DataRule(role_ref=rid, record_type=T, action="export", mode="all", valid_until=NOW - timedelta(days=31)),
            DataRule(role_ref=rid, record_type=T, action="delete", mode="all", valid_until=NOW - timedelta(days=5)),
            DataRule(role_ref=rid, record_type=T, action="read", mode="conditions", condition=dr.OTTAWA,
                     revoked_at=NOW, valid_until=NOW - timedelta(days=90)),  # retired: neither listed
        ])
        await uow.commit()
    body = (await read(app)).json()
    b = check(body, "broken_rules")
    assert b["result"] == "WARNING" and b["count"] == 3, b
    assert "led.ledger · read: the field 'salary' is no longer offered" in b["detail"]
    assert "led.ledger · write: 'name' no longer offers 'between'" in b["detail"]
    assert "gone.type · read: its record type no longer has data rules" in b["detail"]
    e = check(body, "expired_rules")
    assert e["result"] == "WARNING" and e["count"] == 1 and e["label"] == "Data rules expired over 30 days ago"


def test_broken_reason_is_none_for_a_rule_that_names_what_exists():
    class R:
        record_type, action, mode = T, "read", "conditions"
        condition = {"any": [dr.OTTAWA, {"not": {"field": "name", "op": "eq", "value": "x"}}]}
    assert broken_reason(R, {T: dr.Ledger.__record_type__}) is None
    R.condition = {"any": [dr.OTTAWA, {"not": {"field": "nope", "op": "eq", "value": "x"}}]}
    assert broken_reason(R, {T: dr.Ledger.__record_type__}) == "the field 'nope' is no longer offered"


async def test_the_pdf_font_missing_is_a_warning_in_words(app, monkeypatch):
    assert check((await read(app)).json(), "pdf")["result"] == "NOT_APPLICABLE"   # no renderer bound
    monkeypatch.setattr(documents.port, "_renderer", ReportLabRenderer(pdf.Company("Health", [])))
    monkeypatch.setattr(pdf, "cjk_font_status", lambda: {"ok": False, "path": "/x", "says": "Chinese text will not print"})
    c = check((await read(app)).json(), "pdf")
    assert c["result"] == "WARNING" and c["detail"].startswith("No CJK font: Chinese text will not print.")
    assert "/x" not in c["detail"]
    monkeypatch.setattr(pdf, "cjk_font_status", lambda: {"ok": True, "path": "/x", "says": None})
    assert check((await read(app)).json(), "pdf")["result"] == "PASSED"


async def test_log_levels_are_listed_with_the_root_and_the_quiet_loggers(app):
    levels = {x["logger"]: x["level"] for x in (await read(app)).json()["log_levels"]}
    assert "" in levels and "hlt" in levels and "uniops_base" in levels and "asyncssh" in levels
    assert set(levels.values()) <= {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"}


async def test_with_an_outbox_failed_and_long_waiting_sends_warn(tables_app):
    async with tables_app.session_factory() as s:
        s.add_all([Outbox(kind="mail", payload={}, status="FAILED"),
                   Outbox(kind="mail", payload={}, status="PENDING", created_at=NOW - timedelta(hours=2)),
                   Outbox(kind="mail", payload={}, status="PENDING", created_at=NOW - timedelta(minutes=5)),
                   Outbox(kind="mail", payload={}, status="SUPPRESSED")])
        await s.commit()
    c = check((await read(tables_app)).json(), "outbox")
    assert c == {"key": "outbox", "label": "Outgoing sends", "result": "WARNING", "count": 2,
                 "detail": "1 failed, 1 waiting longer than 30 minutes, 1 refused by the write guard"}


async def test_with_an_empty_outbox_and_no_runs_it_passes(tables_app):
    body = (await read(tables_app)).json()
    assert check(body, "outbox")["result"] == "PASSED"
    assert check(body, "jobs") == {"key": "jobs", "label": "Scheduled jobs", "result": "PASSED", "count": 0,
                                   "detail": "0 jobs, none failing; no successful run yet"}


def _run(job, status, minutes_ago, scope=None, heartbeat_ago=None):
    at = NOW - timedelta(minutes=minutes_ago)
    return Run(job=job, trigger="SCHEDULE", status=status, started_at=at, scope=scope,
               heartbeat_at=NOW - timedelta(minutes=heartbeat_ago if heartbeat_ago is not None else minutes_ago),
               finished_at=None if status == "RUNNING" else at + timedelta(minutes=1))


@pytest.mark.parametrize(("rows", "result", "words"), [
    ([("sync", "SUCCEEDED", 60), ("sync", "FAILED", 10), ("pull", "SUCCEEDED", 5)], "WARNING",
     "last run failed: sync; last successful run Dec 18, 2026, 6:56 a.m."),
    ([("sync", "FAILED", 60), ("sync", "SUCCEEDED", 10)], "PASSED", "1 job, none failing"),
    ([("sync", "SUCCEEDED", 10), ("pull", "SUCCEEDED", 5)], "PASSED", "2 jobs, none failing"),  # the plural stays
    ([("sync", "RUNNING", 50, None, 45)], "FAILED", "sync has had no heartbeat since Dec 18, 2026, 6:15 a.m."),
    ([("sync", "RUNNING", 5, "a"), ("sync", "RUNNING", 3, "a"), ("sync", "RUNNING", 3, "b")], "FAILED",
     "running twice at once: sync · a"),
])
async def test_scheduled_jobs(tables_app, rows, result, words):
    async with tables_app.session_factory() as s:
        s.add_all([_run(*r) for r in rows])
        await s.commit()
    body = (await read(tables_app)).json()
    c = check(body, "jobs")
    assert c["result"] == result and c["detail"].startswith(words), c
    assert body["result"] == result
    assert all(r["scope_label"] is None for r in body["last_runs"])  # deny: a scope no connection names stays unnamed


async def test_a_permission_nobody_holds_is_a_warning_with_its_count(app):
    from sqlalchemy import update
    from uniops_base.identity.models import RolePermission
    from uniops_base.clock import utc_now
    body = (await read(app)).json()
    assert check(body, "identity.unheld") == {"key": "identity.unheld", "label": "Permissions nobody holds",
                                              "result": "PASSED", "detail": "Every permission has a holder",
                                              "count": 0}  # admit: the seed gave every key
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:  # as after a release: only the admin role had led.write
        s = uow.session
        await s.execute(update(RolePermission).where(RolePermission.permission_key == "led.write").values(
            revoked_at=utc_now()))
        await uow.commit()
    body = (await read(app)).json()
    assert check(body, "identity.unheld") == {
        "key": "identity.unheld", "label": "Permissions nobody holds", "result": "WARNING", "count": 1,
        "detail": "1 permission no role or person holds yet: a release added it. The Roles screen names it."}
    assert body["result"] == "WARNING"
