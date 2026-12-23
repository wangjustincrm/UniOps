"""Connections and the SFTP kind (uniops_base/connections, docs/design/connections.md §9 slice 1), over the in-memory
fake. Each refusal has its admission beside it:

- the keys: read sees, run tests and runs, manage changes; each one alone does no more;
- the secret is a NAME of the right form only (not the database's URL, not another feature's secret); its value is in
  no answer, history row, run row or log line; `secret_present` says whether it is set;
- Test: the host comes only from the server's list (a host not allowed is never contacted: the fake records no call),
  an unpinned key shows its fingerprint and Pin pins exactly that one, another key never logs in, the remote server's
  text and a planted secret never reach the answer, a refused login latches and a latched connection never logs in
  again until a manager clears it (its task closes);
- Write on says why; the folder rules; the window;
- the scheduler: due by its schedule, never when paused here or for all, never latched; what it writes on the
  connection is bookkeeping (no version, no audit row); a failure in words; Run now beside a running one is refused."""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.orm import DeclarativeBase

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.clock import FixedClock, clock, use_clock
from uniops_base.connections import (
    CONNECTIONS_MANAGE, CONNECTIONS_READ, CONNECTIONS_RUN, PAUSED_KEY, ConnectionMixin, SftpFields, check_secret_name,
    connections_module, sftp_kind,
)
from uniops_base.data_rules import DataRules
from uniops_base.entities import Audited
from uniops_base.errors import InvalidInput
from uniops_base.identity.models import IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.jobs import RunRecordMixin
from uniops_base.records import Record
from uniops_base.sensitive import HIDDEN, mask_parameters
from uniops_base.registry import Registry
from uniops_base.settings_registry import SettingRecordMixin
from uniops_base.sftp import FakeSftp, SftpAuthFailed
from uniops_base.tasks import DONE, OPEN, TASK_RULE_FIELDS, TASKS_MANAGE, TASKS_READ, TaskMixin, tasks_module
from tests import test_data_rules as dr
from tests.conftest import AuditRow
from tests.test_audit_log import AlAction, AlLog, al_tables  # noqa: F401 — the fixture (the audit log's tables)
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who = dr.P, dr.who
SECRET = "s3cr3t-Value-91"  # a throwaway value, planted to prove it never comes back
FAKE_HOST = "fake.sftp.invalid"
FAKE_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOYyzHbjnpUgsd3f+LSfKEJkQUehyBzwkRpZ0hBihPDh"
OTHER_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"


class CBase(DeclarativeBase):
    pass


class CR(Record):
    __record_registry__ = Registry("connections test types")


class Conn(CR, ConnectionMixin, SftpFields, CBase, record_type="ct.connection", label="Connection",
           read=CONNECTIONS_READ, write=CONNECTIONS_MANAGE, title="name"):
    __tablename__ = "ct_connections"


class Run(RunRecordMixin, CBase):
    __tablename__ = "ct_job_runs"


class SettingRow(SettingRecordMixin, Audited, CBase):
    __tablename__ = "ct_settings"


class Task(CR, DataRules, TaskMixin, CBase, record_type="ct.task", label="Task", read=TASKS_READ, write=TASKS_MANAGE,
           rule_fields=TASK_RULE_FIELDS):
    __tablename__ = "ct_tasks"


def environ() -> dict[str, str]:
    return {"CT_SFTP_ALLOWED_HOSTS": FAKE_HOST, "CT_SECRET_CONN_PARTNER": SECRET}


def build(fake: FakeSftp, env: dict[str, str]) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    sftp = sftp_kind(gateway=fake, environ=env, prefix="CT")
    app = BaseApp(name="conn", database_url=dr.ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE, tasks_module(task_model=Task),
                           connections_module(connection_model=Conn, run_model=Run, settings_model=SettingRow,
                                              kinds=(sftp,), prefix="CT", environ=env, latch_role="conn_manager",
                                              loop_seconds=None)])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    fake = FakeSftp({"/out/partner/a.txt": b"one", "/out/partner/b.txt": b"two"})
    env = environ()
    a = build(fake, env)
    a.fake, a.env = fake, env
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: CBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: CBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    use_clock(FixedClock(datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)))
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "reader", [CONNECTIONS_READ])
        await ensure_role(s, d, "runner", [CONNECTIONS_READ, CONNECTIONS_RUN])
        await ensure_role(s, d, "editor", [CONNECTIONS_READ, CONNECTIONS_MANAGE])
        await ensure_role(s, d, "conn_manager", [CONNECTIONS_READ, CONNECTIONS_RUN, CONNECTIONS_MANAGE])
        await ensure_user(s, "ray", "Ray Reader", roles=["reader"])
        await ensure_user(s, "rob", "Rob Runner", roles=["runner"])
        await ensure_user(s, "eve", "Eve Editor", roles=["editor"])
        await ensure_user(s, "max", "Max Manager", roles=["conn_manager"])
        await ensure_user(s, "nia", "Nia Nobody")
        await uow.commit()
    yield a
    use_clock(None)
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def partner(**kw) -> dict:
    return {"name": "Partner", "kind": "SFTP", "host": FAKE_HOST, "username": "demo",
            "secret_name": "CT_SECRET_CONN_PARTNER", "inbound_folder": "/out/partner", **kw}


async def made(http, **kw) -> dict:
    r = await http.post(f"{P}/connections", json=partner(**kw), headers=who("max"))
    assert r.status_code == 201, r.text
    return r.json()


async def row(app, id: int) -> Conn:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return (await uow.session.execute(select(Conn).where(Conn.id == id))).scalar_one()


async def set_row(app, id: int, **values) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(Conn.__table__).where(Conn.__table__.c.id == id).values(**values))
        await uow.commit()


async def runs_on(app) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        reg = app.connections.registry
        await reg.set(uow.session, next(s for s in reg.declared if s.key == PAUSED_KEY), False)
        await uow.commit()
    app.connections.registry.invalidate()


async def tasks(app) -> list[Task]:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return list((await uow.session.execute(select(Task).order_by(Task.id))).scalars())


async def run_test(http, id: int, login: str = "rob") -> dict:
    r = await http.post(f"{P}/connections/{id}/test", headers=who(login))
    assert r.status_code == 200, r.text
    return r.json()


def states(t: dict) -> list[tuple[str, str]]:
    return [(s["key"], s["state"]) for s in t["steps"]]


# ── keys ─────────────────────────────────────────────────────────────────────

async def test_each_key_does_what_it_says_and_no_more(app, http):
    c = await made(http)
    cid, v = c["id"], c["version"]
    for login in ("ray", "rob", "eve", "max"):  # every holder of read sees it
        assert (await http.get(f"{P}/connections/{cid}", headers=who(login))).status_code == 200
    assert (await http.get(f"{P}/connections/{cid}", headers=who("nia"))).status_code == 403
    # Test and Run now: the run key; reading or managing alone is not enough
    for login in ("ray", "eve"):
        assert (await http.post(f"{P}/connections/{cid}/test", headers=who(login))).status_code == 403
        assert (await http.post(f"{P}/connections/{cid}/run", headers=who(login))).status_code == 403
    assert (await http.post(f"{P}/connections/{cid}/test", headers=who("rob"))).status_code == 200
    # changes: the manage key; running alone is not enough
    for login in ("ray", "rob"):
        h = who(login)
        assert (await http.post(f"{P}/connections", json=partner(name="Other"), headers=h)).status_code == 403
        assert (await http.put(f"{P}/connections/{cid}?version={v}", json={"host": "x"}, headers=h)).status_code == 403
        assert (await http.post(f"{P}/connections/{cid}/pin-host-key", json={"fingerprint": "SHA256:fake",
                                                                             "version": v}, headers=h)).status_code == 403
        assert (await http.post(f"{P}/connections/{cid}/clear-latch", json={"version": v},
                                headers=h)).status_code == 403
        assert (await http.put(f"{P}/connections-settings", json={"paused": True}, headers=h)).status_code == 403
    r = await http.put(f"{P}/connections/{cid}?version={v}", json={"username": "other"}, headers=who("eve"))
    assert r.status_code == 200, r.text
    assert (await http.get(f"{P}/connections-settings", headers=who("ray"))).json() == {"paused": True}


# ── the secret ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["DATABASE_URL", "CT_DATABASE_URL", "CT_SECRET_SMTP", "CT_SECRET_CONN_",
                                  "ct_secret_conn_partner", "CT_SECRET_CONN_A-B", "OTHER_SECRET_CONN_X",
                                  "CT_SECRET_CONN_X\n"])
def test_the_secret_is_a_name_of_its_own_form_only(name):
    with pytest.raises(InvalidInput) as e:
        check_secret_name("CT", name)
    assert e.value.code == "connection.secret_name"
    assert name.strip() == "CT_SECRET_CONN_" or name.strip() not in e.value.message  # the rule names the prefix


def test_a_name_of_the_form_is_taken():
    check_secret_name("CT", "CT_SECRET_CONN_PARTNER_2")
    check_secret_name("CT", None)


async def test_a_secret_name_that_names_another_variable_is_refused_and_not_repeated(app, http):
    r = await http.post(f"{P}/connections", json=partner(secret_name="CT_SECRET_SMTP"), headers=who("max"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "connection.secret_name"
    assert "CT_SECRET_SMTP" not in r.text and "CT_SECRET_CONN_" in r.json()["error"]["message"]  # the rule, in words
    meta = (await http.get(f"{P}/connections/meta", headers=who("ray"))).json()
    assert "starts with CT_SECRET_CONN_" in meta["secret_name_help"]


async def test_the_secret_value_is_in_no_answer_history_run_or_log(app, http, caplog):
    caplog.set_level(logging.DEBUG)
    c = await made(http, host_key=FAKE_KEY)
    cid = c["id"]
    assert c["secret_name"] == "CT_SECRET_CONN_PARTNER" and c["secret_present"] is True
    await runs_on(app)
    app.fake.fail["check"] = RuntimeError(f"server said: password {SECRET} expired")
    bodies = [(await http.get(f"{P}/connections/{cid}", headers=who("ray"))).text,
              (await http.get(f"{P}/connections", headers=who("ray"))).text,
              (await http.post(f"{P}/connections/{cid}/test", headers=who("rob"))).text,
              (await http.get(f"{P}/connections/{cid}/audit", headers=who("ray"))).text]
    app.fake.fail = {"list": RuntimeError(f"server said: {SECRET}")}
    await app.connections.connection(cid).tick(trigger="MANUAL", force=True)
    bodies.append((await http.get(f"{P}/connections/{cid}/runs", headers=who("ray"))).text)
    bodies.append((await http.get(f"{P}/connections/{cid}", headers=who("ray"))).text)
    for b in bodies:
        assert SECRET not in b
    assert "server said" not in bodies[2] and "server said" not in bodies[-1]  # the server's own text neither
    assert SECRET not in caplog.text and "server said" not in caplog.text
    del app.env["CT_SECRET_CONN_PARTNER"]  # unset on the server: said, by its name
    r = (await http.get(f"{P}/connections/{cid}", headers=who("ray"))).json()
    assert r["secret_present"] is False
    t = await run_test(http, cid)
    assert states(t) == [("secret", "failed")] and "CT_SECRET_CONN_PARTNER is not set" in t["steps"][0]["text"]


async def test_a_password_typed_into_secret_name_stays_out_of_the_audit_log(app, http, al_tables, caplog):  # noqa: F811
    """Refused, and not kept: the audit log's action parameters hold the request body, and audit.requests.read
    readers see them. The name is hidden there when written (raw rows read), and still saved and shown on the
    record."""
    caplog.set_level(logging.DEBUG)
    planted = "hunter2-PLANTED"
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    try:
        r = await http.post(f"{P}/connections", json=partner(secret_name=planted), headers=who("max"))
        assert r.status_code == 422 and r.json()["error"]["code"] == "connection.secret_name"
        c = await made(http)  # admit: a valid name is saved, and a manager sees it on the record
        r = await http.put(f"{P}/connections/{c['id']}?version={c['version']}", json={"secret_name": planted},
                           headers=who("max"))
        assert r.status_code == 422 and r.json()["error"]["code"] == "connection.secret_name"
        got = (await http.get(f"{P}/connections/{c['id']}", headers=who("max"))).json()
        assert got["secret_name"] == "CT_SECRET_CONN_PARTNER"
    finally:
        use_store(NullAuditingStore())
    async with app.session_factory() as s:
        raw = [x for t in ("al_audit_log_actions", "al_audit_logs", "pt_audit")
               for x in (await s.execute(text(f"SELECT t::text FROM {t} t"))).scalars()]
    assert raw and all(planted not in x for x in raw)
    assert any("connection.secret_name" in x for x in raw)  # positive: the refused writes were kept, as failures
    # CrudService's create / update note no action today, so their bodies are not stored at all. The hiding is what
    # the middleware and the SQL store both apply when an action's body is stored (a later one, or a module's own):
    body = {**partner(secret_name=planted), "reason": "why"}
    hidden = mask_parameters("ConnectionService", body)
    assert hidden["secret_name"] == HIDDEN and {k: v for k, v in hidden.items() if k != "secret_name"} == {
        k: v for k, v in body.items() if k != "secret_name"}
    assert mask_parameters("ConnectionService", {"fingerprint": "SHA256:x"}) == {"fingerprint": "SHA256:x"}
    assert planted not in caplog.text


# ── Test ─────────────────────────────────────────────────────────────────────

async def test_a_host_not_on_the_servers_list_is_never_contacted_and_an_allowed_one_is(app, http):
    c = await made(http, host_key=FAKE_KEY)
    r = await http.put(f"{P}/connections/{c['id']}?version={c['version']}", json={"host": "evil.example.com"},
                       headers=who("max"))
    assert r.status_code == 200  # a manager may type any host: the server's list decides what is reached
    t = await run_test(http, c["id"])
    assert states(t) == [("secret", "ok"), ("host", "failed")] and not t["ok"]
    assert "CT_SFTP_ALLOWED_HOSTS" in t["steps"][1]["text"]
    assert app.fake.calls == []  # nothing was contacted
    run = await app.connections.connection(c["id"]).tick(trigger="MANUAL", force=True)  # a run neither
    assert run.status == "FAILED" and app.fake.calls == []
    r = await http.put(f"{P}/connections/{c['id']}?version={r.json()['version']}", json={"host": FAKE_HOST},
                       headers=who("max"))
    t = await run_test(http, c["id"])
    assert t["ok"] and states(t) == [("secret", "ok"), ("host", "ok"), ("host_key", "ok"), ("login", "ok"),
                                     ("folder", "ok")]
    assert t["steps"][-1]["text"] == "2 files"


async def test_an_empty_server_list_allows_no_host(app, http):
    c = await made(http, host_key=FAKE_KEY)
    app.env["CT_SFTP_ALLOWED_HOSTS"] = ""
    assert states(await run_test(http, c["id"]))[-1] == ("host", "failed") and app.fake.calls == []


async def test_an_unpinned_key_shows_its_fingerprint_and_pin_takes_exactly_that_one(app, http):
    c = await made(http)
    t = await run_test(http, c["id"])
    assert states(t)[-1] == ("host_key", "failed") and t["host_key"]["fingerprint"] == "SHA256:fake"
    assert "SHA256:fake" in t["steps"][-1]["text"] and [n for n, _ in app.fake.calls] == ["host_key"]  # no login
    r = await http.post(f"{P}/connections/{c['id']}/pin-host-key",
                        json={"fingerprint": "SHA256:other", "version": c["version"]}, headers=who("max"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "connection.host_key_changed"
    r = await http.post(f"{P}/connections/{c['id']}/pin-host-key",
                        json={"fingerprint": "SHA256:fake", "version": c["version"]}, headers=who("max"))
    assert r.status_code == 200 and r.json()["host_key"] == FAKE_KEY
    history = (await http.get(f"{P}/connections/{c['id']}/audit", headers=who("ray"))).json()
    assert "host key pinned: SHA256:fake" in [h["reason"] for h in history]
    assert (await run_test(http, c["id"]))["ok"]


async def test_another_key_than_the_pinned_one_never_logs_in(app, http):
    c = await made(http, host_key=OTHER_KEY)
    t = await run_test(http, c["id"])
    assert states(t)[-1] == ("host_key", "failed") and t["host_key"]["matches"] is False
    assert "different host key" in t["steps"][-1]["text"]
    assert [n for n, _ in app.fake.calls] == ["host_key"]


async def test_the_remote_servers_text_never_reaches_the_answer(app, http):
    c = await made(http, host_key=FAKE_KEY)
    app.fake.fail["check"] = RuntimeError(f"550 /out/partner: user demo, password {SECRET}")
    t = await run_test(http, c["id"])
    assert states(t)[-1] == ("login", "failed")
    assert t["steps"][-1]["text"] == "The connection failed (RuntimeError)."
    assert SECRET not in str(t) and "550" not in str(t)


async def test_a_refused_login_latches_and_a_latched_connection_never_logs_in_again(app, http):
    c = await made(http, host_key=FAKE_KEY)
    app.fake.fail["check"] = SftpAuthFailed(f"login refused by {FAKE_HOST}: bad password {SECRET}")
    t = await run_test(http, c["id"])
    assert t["latched"] and states(t)[-1] == ("login", "failed") and SECRET not in str(t)
    assert "refused the login" in t["steps"][-1]["text"]
    (task,) = await tasks(app)
    assert task.kind == "connections.login_refused" and task.state == OPEN and task.record_id == str(c["id"])
    assert (await row(app, c["id"])).auth_failed_at is not None
    for _ in range(3):  # pressing Test again and again: no login is tried
        app.fake.calls.clear()
        t = await run_test(http, c["id"])
        assert states(t)[-1] == ("login", "not_tried") and "check" not in [n for n, _ in app.fake.calls]
    r = await http.post(f"{P}/connections/{c['id']}/run", headers=who("rob"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "connection.latched"
    assert await app.connections.connection(c["id"]).tick() is None  # nor a scheduled run
    now = (await http.get(f"{P}/connections/{c['id']}", headers=who("ray"))).json()
    r = await http.post(f"{P}/connections/{c['id']}/clear-latch", json={"version": now["version"]},
                        headers=who("max"))
    assert r.status_code == 200 and r.json()["auth_failed_at"] is None
    assert [x.state for x in await tasks(app)] == [DONE]
    history = (await http.get(f"{P}/connections/{c['id']}/audit", headers=who("ray"))).json()
    assert {"login refused: latched", "login latch cleared"} <= {h["reason"] for h in history}
    app.fake.fail.clear()
    assert (await run_test(http, c["id"]))["ok"]


# ── the form's rules ─────────────────────────────────────────────────────────

async def test_writing_on_says_why_and_is_audited(app, http):
    c = await made(http, outbound_folder="/in/partner")
    r = await http.put(f"{P}/connections/{c['id']}?version={c['version']}", json={"can_write": True},
                       headers=who("max"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "connection.write_reason"
    r = await http.put(f"{P}/connections/{c['id']}?version={c['version']}",
                       json={"can_write": True, "reason": "partner ready for files"}, headers=who("max"))
    assert r.status_code == 200 and r.json()["can_write"] is True
    history = (await http.get(f"{P}/connections/{c['id']}/audit", headers=who("ray"))).json()
    assert "writing turned on: partner ready for files" in [h["reason"] for h in history]
    r = await http.post(f"{P}/connections", json=partner(name="W", can_write=True, outbound_folder="/in/w"),
                        headers=who("max"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "connection.write_reason"


@pytest.mark.parametrize("values, field", [
    ({"inbound_folder": None}, "inbound_folder"),
    ({"can_write": True, "reason": "go"}, "outbound_folder"),
    ({"outbound_folder": "/out/partner/"}, "inbound_folder"),
    ({"after_read": "move"}, "processed_folder"),
    ({"host": None}, "host"),
    ({"active_from": "06:00"}, "active_to"),
    ({"kind": "FTP"}, "kind"),
])
async def test_the_kinds_rules_and_the_window(app, http, values, field):
    r = await http.post(f"{P}/connections", json=partner(**values), headers=who("max"))
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == field, r.text


async def test_days_are_kept_in_week_order_and_described(app, http):
    c = await made(http, active_days="fri,mon", active_from="06:00", active_to="22:00", schedule_minutes=5)
    assert c["active_days"] == "Mon,Fri" and c["schedule_text"] == "every 5 min, Mon Fri 06:00–22:00 (paused)"
    r = await http.post(f"{P}/connections", json=partner(name="Bad", active_days="Funday"), headers=who("max"))
    assert r.status_code == 422
    r = await http.put(f"{P}/connections/{c['id']}?version={c['version']}", json={"active_days": ["Wed", "Mon"]},
                       headers=who("max"))  # the form's day chips
    assert r.status_code == 200 and r.json()["active_days"] == "Mon,Wed"
    assert (await http.put(f"{P}/connections/{c['id']}?version={r.json()['version']}", json={"active_days": []},
                           headers=who("max"))).json()["active_days"] is None  # none: every day


# ── the scheduler ────────────────────────────────────────────────────────────

async def test_a_due_connection_runs_and_its_last_run_is_bookkeeping(app, http):
    c = await made(http, host_key=FAKE_KEY, schedule_paused=False, schedule_minutes=5)
    assert await app.connections.tick() == []  # automatic runs are paused for all until someone turns them on
    r = await http.put(f"{P}/connections-settings", json={"paused": False}, headers=who("max"))
    assert r.status_code == 422  # turning them on says why
    r = await http.put(f"{P}/connections-settings", json={"paused": False, "reason": "partner live"},
                       headers=who("max"))
    assert r.status_code == 200 and r.json() == {"paused": False}
    app.connections.registry.invalidate()
    before = len((await http.get(f"{P}/connections/{c['id']}/audit", headers=who("ray"))).json())
    (run,) = await app.connections.tick()
    assert run.scope == f"connection:{c['id']}" and run.status == "SUCCEEDED"
    got = (await http.get(f"{P}/connections/{c['id']}", headers=who("ray"))).json()
    assert (got["last_run_status"], got["last_run_summary"], got["last_error"]) == ("SUCCEEDED", "2 files waiting", None)
    assert got["next_run_at"] is not None and got["version"] == c["version"]  # no new version …
    assert len((await http.get(f"{P}/connections/{c['id']}/audit", headers=who("ray"))).json()) == before  # … no row
    assert await app.connections.tick() == []  # not due again yet
    clock().set(clock().now() + timedelta(minutes=5))
    assert len(await app.connections.tick()) == 1
    runs = (await http.get(f"{P}/connections/{c['id']}/runs", headers=who("ray"))).json()
    assert [x["trigger"] for x in runs] == ["SCHEDULE", "SCHEDULE"]


async def test_paused_here_inactive_or_outside_its_window_it_does_not_run(app, http):
    c = await made(http, host_key=FAKE_KEY)
    await runs_on(app)
    assert await app.connections.tick() == []  # a new connection starts paused
    await set_row(app, c["id"], schedule_paused=False, active_from=time(0, 0), active_to=time(0, 1))
    assert await app.connections.tick() == []
    await set_row(app, c["id"], active_from=None, active_to=None, active=False)
    assert await app.connections.tick() == []
    await set_row(app, c["id"], active=True)
    assert len(await app.connections.tick()) == 1


async def test_a_failed_run_is_said_in_words_and_a_refused_login_latches(app, http):
    c = await made(http, host_key=FAKE_KEY)
    app.fake.fail["list"] = RuntimeError("disk full on /srv/partner")
    run = await app.connections.connection(c["id"]).tick(trigger="MANUAL", force=True)
    assert run.status == "FAILED"
    got = await row(app, c["id"])
    assert got.last_error == "The connection failed (RuntimeError)." and "disk" not in (got.last_run_summary or "")
    app.fake.fail["list"] = SftpAuthFailed("login refused")
    await app.connections.connection(c["id"]).tick(trigger="MANUAL", force=True)
    got = await row(app, c["id"])
    assert got.auth_failed_at is not None and "refused the login" in got.last_error
    assert [t.state for t in await tasks(app)] == [OPEN]


async def test_run_now_is_refused_beside_a_running_one(app, http):
    c = await made(http, host_key=FAKE_KEY)
    job = app.connections.connection(c["id"])
    held = await job.claim()
    assert held is not None
    r = await http.post(f"{P}/connections/{c['id']}/run", headers=who("rob"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "run.already_running"
    await job.execute(held)
    r = await http.post(f"{P}/connections/{c['id']}/run", headers=who("rob"))
    assert r.status_code == 200 and r.json()["run_id"] > held
    await app.connections.background.drain()
    runs = (await http.get(f"{P}/connections/{c['id']}/runs", headers=who("ray"))).json()
    assert [x["status"] for x in runs] == ["SUCCEEDED", "SUCCEEDED"]
