"""The file register, the run log and the runs (uniops_base/file_register, docs/design/file-register.md §9 slice 1), over
the in-memory fake. Each refusal has its admission beside it:

- the intake pass: stored, duplicate, not ours, a file the module cannot read (FAILED, a task), already here on the
  next pass (nothing downloaded), the report balances; a file over the size cap is never downloaded (listed size) or
  cut at a bounded read (a size that lied); a refused move writes nothing and says "would have written"; a planted
  secret in the server's error is in no log line, summary or log record;
- the keys: files.read sees, not the bytes; files.content.read downloads (recorded in the audit log, always an
  attachment, nosniff, octet-stream, a safe name); files.retry reads again and ignores; runs.read the runs and the log;
- Ignore needs a reason, kept in one line and cut; Read again; a file belongs to a record once;
- the run log is append-only; Health counts latched connections, stuck files and lists the last runs in words."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp
from uniops_base.append_only import install
from uniops_base.audit_log import AUDIT_READ, AUDIT_REQUESTS_READ, audit_log_module
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.clock import FixedClock, use_clock
from uniops_base.connections import (
    CONNECTIONS_MANAGE, CONNECTIONS_READ, CONNECTIONS_RUN, PAUSED_KEY, ConnectionMixin, SftpFields, connections_module,
    sftp_kind,
)
from uniops_base.data_rules import DataRules
from uniops_base.entities import Audited
from uniops_base.file_register import (
    FILES_CONTENT_READ, FILES_READ, FILES_RETRY, IN_FILE, PROCESSED, RUNS_READ, Classified, FileLinkMixin,
    FileRecordMixin, FileRegister, RunLogMixin, files_module, link, unreadable_task_kind,
)
from uniops_base.health import HEALTH_READ, health_module
from uniops_base.identity.models import IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.jobs import RunRecordMixin
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.settings_registry import SettingRecordMixin
from uniops_base.sftp import FakeSftp, RemoteFile
from uniops_base.tasks import OPEN, TASK_RULE_FIELDS, TASKS_MANAGE, TASKS_READ, TaskMixin, tasks_module
from tests import test_data_rules as dr
from tests.test_audit_log import AlAction, AlChange, AlLog, al_tables  # noqa: F401 — the fixture
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who = dr.P, dr.who
SECRET = "s3cr3t-Value-27"
FAKE_HOST = "fake.sftp.invalid"
FAKE_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOYyzHbjnpUgsd3f+LSfKEJkQUehyBzwkRpZ0hBihPDh"
CAP = 64
OURS = b"code,name\nT1,Thing one\n"


class FBase(DeclarativeBase):
    pass


class Fake(FakeSftp):
    """The fake, able to list a size smaller than the bytes (a server that lies, or a file still growing)."""
    lie = False

    async def list(self, conn, folder):
        out = await super().list(conn, folder)
        return [RemoteFile(path=f.path, name=f.name, size=1, modified_at=f.modified_at) for f in out] if self.lie else out


class FR(Record):
    __record_registry__ = Registry("file register test types")


class Conn(FR, ConnectionMixin, SftpFields, FBase, record_type="ft.connection", label="Connection",
           read=CONNECTIONS_READ, write=CONNECTIONS_MANAGE, title="name"):
    __tablename__ = "ft_connections"


class Run(RunRecordMixin, FBase):
    __tablename__ = "ft_job_runs"


class SettingRow(SettingRecordMixin, Audited, FBase):
    __tablename__ = "ft_settings"


class Task(FR, DataRules, TaskMixin, FBase, record_type="ft.task", label="Task", read=TASKS_READ, write=TASKS_MANAGE,
           rule_fields=TASK_RULE_FIELDS):
    __tablename__ = "ft_tasks"


class Thing(FR, Audited, FBase, record_type="ft.thing", label="Thing", read=FILES_READ, write=FILES_RETRY, title="name"):
    __tablename__ = "ft_things"
    code: Mapped[str] = mapped_column(sa.String(20), unique=True)
    name: Mapped[str] = mapped_column(sa.String(80))


class StoredFile(FR, FileRecordMixin, FBase, record_type="ft.file", label="File", read=FILES_READ, write=FILES_RETRY,
                 title="remote_name"):
    __tablename__ = "ft_files"


class FileLink(FileLinkMixin, FBase):
    __tablename__ = "ft_file_links"
    files_table = "ft_files"


class LogEntry(RunLogMixin, FBase):
    __tablename__ = "ft_run_log"
    files_table = "ft_files"


FIX = {"bad": True}  # Read again: the module's reader fixed meanwhile


def classify(data: bytes, name: str) -> Classified:  # noqa: ARG001
    if data.startswith(b"code,name"):
        return Classified("CSV")
    if data.startswith(b"BAD"):
        return Classified("CSV") if not FIX["bad"] else Classified("CSV", readable=False, problem="its rows have no comma")
    return Classified("OTHER", ours=False)


async def process(uow, f, data: bytes, c: Classified) -> None:  # noqa: ARG001
    for line in data.decode().splitlines()[1:]:
        code = line.split(",")[0]
        thing = (await uow.session.execute(select(Thing).where(Thing.code == code))).scalar_one_or_none()
        if thing is not None:
            await link(uow.session, FileLink, f.id, "ft.thing", thing.id)
    IN_FILE.transition(f, PROCESSED, actor=uow.actor, events=uow.events)


def environ() -> dict[str, str]:
    return {"FT_SFTP_ALLOWED_HOSTS": FAKE_HOST, "FT_SECRET_CONN_PARTNER": SECRET, "FT_FILES_MAX_BYTES": str(CAP)}


def build(fake: Fake, env: dict[str, str]) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    register = FileRegister(file_model=StoredFile, link_model=FileLink, log_model=LogEntry, classify=classify,
                            environ=env, prefix="FT", process=process,
                            unreadable_kind=unreadable_task_kind(StoredFile, "clerk"))
    sftp = sftp_kind(gateway=fake, environ=env, prefix="FT", run=register.intake)
    app = BaseApp(name="ft", database_url=dr.ASYNC_URL, audit_model=AlChange, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE, tasks_module(task_model=Task),
                           connections_module(connection_model=Conn, run_model=Run, settings_model=SettingRow,
                                              kinds=(sftp,), prefix="FT", environ=env, loop_seconds=None),
                           files_module(register=register, run_model=Run, link_types=(Thing,), connection_model=Conn),
                           health_module(run_model=Run, connection_model=Conn, file_model=StoredFile, environ={}),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AlChange)])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean, al_tables):  # noqa: F811
    FIX["bad"] = True
    fake = Fake({"/out/a.csv": OURS, "/out/b.csv": OURS, "/out/c.txt": b"hello", "/out/d.csv": b"BAD rows\nx\n",
                     "/out/big.csv": b"code,name\n" + b"x" * (CAP + 10)})
    env = environ()
    a = build(fake, env)
    a.fake, a.env = fake, env
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: FBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: FBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    use_clock(FixedClock(datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)))
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "viewer", [FILES_READ])
        await ensure_role(s, d, "clerk", [FILES_READ, FILES_CONTENT_READ, FILES_RETRY, RUNS_READ, TASKS_READ])
        await ensure_role(s, d, "operator", [RUNS_READ])
        await ensure_role(s, d, "admin", [HEALTH_READ, AUDIT_READ, AUDIT_REQUESTS_READ])
        await ensure_role(s, d, "watcher", [HEALTH_READ, CONNECTIONS_READ])
        await ensure_role(s, d, "runner", [RUNS_READ, CONNECTIONS_READ])
        await ensure_user(s, "vic", "Vic Viewer", roles=["viewer"])
        await ensure_user(s, "cal", "Cal Clerk", roles=["clerk"])
        await ensure_user(s, "opi", "Opi Operator", roles=["operator"])
        await ensure_user(s, "ada", "Ada Admin", roles=["admin"])
        await ensure_user(s, "wes", "Wes Watcher", roles=["watcher"])
        await ensure_user(s, "rob", "Rob Runner", roles=["runner"])
        s.add(Thing(code="T1", name="Thing one"))
        s.add(Conn(name="Partner", kind="SFTP", host=FAKE_HOST, username="demo", secret_name="FT_SECRET_CONN_PARTNER",
                   host_key=FAKE_KEY, inbound_folder="/out", schedule_paused=False))
        reg = a.connections.registry
        await reg.set(s, next(x for x in reg.declared if x.key == PAUSED_KEY), False)
        await uow.commit()
    a.connections.registry.invalidate()
    yield a
    use_clock(None)
    use_store(NullAuditingStore())
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def run_pass(app) -> Run:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        cid = (await uow.session.execute(select(Conn.id))).scalar_one()
    await app.connections.connection(cid).tick(trigger="MANUAL", force=True)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return (await uow.session.execute(select(Run).order_by(Run.id.desc()).limit(1))).scalar_one()


async def files(app) -> dict[str, StoredFile]:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return {f.remote_name: f for f in (await uow.session.execute(select(StoredFile))).scalars()}


async def log_lines(app) -> list[str]:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return list((await uow.session.execute(select(LogEntry.message).order_by(LogEntry.id))).scalars())


async def by_name(app, name: str) -> int:
    return (await files(app))[name].id


def gets(fake: FakeSftp) -> list[str]:
    return [a[0] for m, a in fake.calls if m == "get"]


# ── the pass ─────────────────────────────────────────────────────────────────

async def test_a_pass_stores_each_outcome_once_and_balances(app):
    run = await run_pass(app)
    got = await files(app)
    assert {n: (f.status, f.has_content) for n, f in got.items()} == {
        "a.csv": ("PROCESSED", True), "b.csv": ("DUPLICATE", False), "c.txt": ("SKIPPED", False),
        "d.csv": ("FAILED", True), "big.csv": ("FAILED", False)}
    assert "too large" in got["big.csv"].error and got["big.csv"].sha256 is None
    assert "/out/big.csv" not in gets(app.fake)  # deny: over the cap by its listed size, never downloaded
    assert "/out/a.csv" in gets(app.fake)        # admit: under the cap, downloaded
    c = run.summary
    assert (c["listed"], c["stored"], c["duplicates"], c["not_ours"], c["failed"]) == (5, 2, 1, 1, 1)
    assert c["listed"] == sum(c[k] for k in ("too_new", "already_here", "not_ours", "stored", "duplicates", "failed"))
    assert run.status == "PARTIAL" and c["text"].startswith("5 listed: 2 stored")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        links = (await uow.session.execute(select(FileLink.record_type, FileLink.record_key))).all()
        open_tasks = (await uow.session.execute(select(Task.kind, Task.record_id).where(Task.state == OPEN))).all()
    assert links == [("ft.thing", "1")]
    assert sorted(open_tasks) == sorted([("files.unreadable", str(got["d.csv"].id)), ("files.unreadable", str(got["big.csv"].id))])
    app.fake.calls.clear()
    again = await run_pass(app)  # the next pass: every file already here, nothing downloaded
    assert again.summary["already_here"] == 5 and gets(app.fake) == []
    assert len(await files(app)) == 5


async def test_a_size_that_lied_is_cut_at_the_bounded_read(app):
    app.fake.files = {"/out/grew.csv": b"code,name\n" + b"y" * 10_000}
    app.fake.lie = True
    await run_pass(app)
    f = (await files(app))["grew.csv"]
    assert (f.status, f.has_content) == ("FAILED", False) and "too large" in f.error
    assert gets(app.fake) == ["/out/grew.csv"]  # one bounded read, refused on its length


async def test_a_refused_move_writes_nothing_and_says_would_have_written(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Conn.__table__).values(after_read="move", processed_folder="/archive"))
        await uow.commit()
    await run_pass(app)
    assert [m for m, _ in app.fake.calls if m in ("move", "put", "delete")] == []
    lines = await log_lines(app)
    assert any("would have written: move a.csv to /archive" in m for m in lines)
    assert not any("d.csv" in m and "would have written" in m for m in lines)  # unreadable, no error folder: left
    assert "/out/a.csv" in app.fake.files and "/out/d.csv" in app.fake.files  # the files stay
    app.fake.calls.clear()
    again = await run_pass(app)  # every 5 minutes on the live demo: already here, so nothing is done or said again
    assert again.summary["already_here"] == 5 and gets(app.fake) == []
    assert [m for m, _ in app.fake.calls if m in ("move", "put", "delete")] == []
    assert len([m for m in await log_lines(app) if "would have written" in m]) == len(
        [m for m in lines if "would have written" in m])


async def test_a_move_that_fails_while_writing_is_allowed_leaves_the_file_and_says_words(app, caplog):
    caplog.set_level(logging.DEBUG)
    app.env.update({"FT_SFTP_WRITES": "1", "FT_SFTP_WRITE_HOSTS": FAKE_HOST})  # read at call time
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Conn.__table__).values(after_read="move", processed_folder="/archive",
                                                                   error_folder="/errors", can_write=True))
        await uow.commit()
    app.fake.fail["move"] = RuntimeError(f"server said: {SECRET}")
    run = await run_pass(app)
    # admit: the guard let each move through: a read file and a duplicate to the archive, the unreadable one to errors
    assert [a for m, a in app.fake.calls if m == "move"] == [
        ("/out/a.csv", "/archive/a.csv"), ("/out/b.csv", "/archive/b.csv"), ("/out/d.csv", "/errors/d.csv")]
    assert "/out/a.csv" in app.fake.files and (await files(app))["a.csv"].status == "PROCESSED"  # stored; it stays
    lines = await log_lines(app)
    moved = [m for m in lines if "could not be moved" in m]
    assert moved == [f"Partner: {n} could not be moved to {d}: The connection failed (RuntimeError)."
                     for n, d in (("a.csv", "/archive"), ("b.csv", "/archive"), ("d.csv", "/errors"))]
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        contexts = [str(c) for c in (await uow.session.execute(select(LogEntry.context))).scalars()]
    for where in (*lines, *contexts, str(run.summary), str(run.error), caplog.text):
        assert SECRET not in where and "server said" not in where
    app.fake.calls.clear()
    again = await run_pass(app)  # the next pass: already here, not fetched, not moved, nothing new said
    assert again.summary["already_here"] == 5 and gets(app.fake) == []
    assert [m for m, _ in app.fake.calls if m in ("move", "put", "delete")] == []
    assert [m for m in await log_lines(app) if "could not be moved" in m] == moved


async def test_an_unreadable_file_goes_to_the_error_folder_never_the_archive(app):
    app.env.update({"FT_SFTP_WRITES": "1", "FT_SFTP_WRITE_HOSTS": FAKE_HOST})
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Conn.__table__).values(after_read="move", processed_folder="/archive",
                                                                   error_folder="/errors", can_write=True))
        await uow.commit()
    await run_pass(app)
    assert "/errors/d.csv" in app.fake.files and "/archive/d.csv" not in app.fake.files  # deny: never "done"
    assert "/archive/a.csv" in app.fake.files and "/errors/a.csv" not in app.fake.files  # admit: a read file is
    assert "/out/c.txt" in app.fake.files and "/out/big.csv" in app.fake.files  # not ours, too large: left
    lines = await log_lines(app)
    assert "Partner: d.csv moved to /errors" in lines
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        d = (await files(app))["d.csv"]
        tied = (await uow.session.execute(select(LogEntry.file_id).where(LogEntry.message == "Partner: d.csv moved to /errors"))).scalar_one()
    assert tied == d.id and d.status == "FAILED" and d.has_content  # still there to Read again
    app.fake.calls.clear()
    again = await run_pass(app)  # what stayed is already here: nothing fetched, moved or said
    assert again.summary["already_here"] == 2 and gets(app.fake) == []
    assert [m for m, _ in app.fake.calls if m in ("move", "put", "delete")] == []
    assert await log_lines(app) == lines


async def test_without_an_error_folder_an_unreadable_file_is_left_where_it_is(app):
    app.env.update({"FT_SFTP_WRITES": "1", "FT_SFTP_WRITE_HOSTS": FAKE_HOST})
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Conn.__table__).values(after_read="move", processed_folder="/archive",
                                                                   error_folder=None, can_write=True))
        await uow.commit()
    await run_pass(app)
    assert "/out/d.csv" in app.fake.files and "/archive/d.csv" not in app.fake.files  # deny: not archived
    assert "/archive/a.csv" in app.fake.files  # admit: moves work here
    assert [a for m, a in app.fake.calls if m == "move" and a[0] == "/out/d.csv"] == []
    lines = await log_lines(app)
    app.fake.calls.clear()
    again = await run_pass(app)
    assert again.summary["already_here"] == 3 and gets(app.fake) == []  # d.csv, c.txt and big.csv stayed
    assert [m for m, _ in app.fake.calls if m in ("move", "put", "delete")] == []
    assert await log_lines(app) == lines


async def test_a_planted_secret_in_the_servers_error_is_nowhere(app, http, caplog):
    caplog.set_level(logging.DEBUG)
    app.fake.fail["get"] = RuntimeError(f"server said: {SECRET}")
    run = await run_pass(app)
    lines = await log_lines(app)
    assert run.summary["failed"] == 5 and run.summary["not_ours"] == 0  # four downloads failed, big.csv by size
    assert any("could not be downloaded: The connection failed (RuntimeError)" in m for m in lines)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        contexts = [str(c) for c in (await uow.session.execute(select(LogEntry.context))).scalars()]
    for where in (*lines, *contexts, str(run.summary), str(run.error), caplog.text):
        assert SECRET not in where and "server said" not in where
    assert set(await files(app)) == {"big.csv"}  # a failed download makes no row: tried again next pass


# ── keys, the original ───────────────────────────────────────────────────────

async def test_each_key_does_what_it_says_and_no_more(app, http):
    await run_pass(app)
    fid = await by_name(app, "a.csv")
    for login in ("vic", "cal"):
        assert (await http.get(f"{P}/files/{fid}", headers=who(login))).status_code == 200
    for login in ("opi", "ada"):
        assert (await http.get(f"{P}/files/{fid}", headers=who(login))).status_code == 403
    assert (await http.get(f"{P}/runs", headers=who("vic"))).status_code == 403
    assert (await http.get(f"{P}/run-log", headers=who("vic"))).status_code == 403
    for login in ("opi", "cal"):
        assert (await http.get(f"{P}/runs", headers=who(login))).status_code == 200
        assert (await http.get(f"{P}/run-log", headers=who(login))).status_code == 200
    bad = await by_name(app, "d.csv")
    r = await http.post(f"{P}/files/actions/ignore", json={"ids": {str(bad): None}, "reason": "a test file"},
                        headers=who("vic"))
    assert r.status_code == 403  # deny: reading is not retrying
    body = (await http.get(f"{P}/files/{fid}", headers=who("vic"))).json()
    assert [(x["type"], x["title"], x["open"]) for x in body["links"]] == [("ft.thing", "Thing one", True)]
    assert "content" not in body


async def test_the_run_log_names_its_file_as_a_ref_readable_only_with_the_files_key(app, http):
    """End of v1 item 3: /run-log/meta declares file_id a ref to the register's file type, and says per reader
    whether it may read it: the clerk (files.read) may, the operator (runs.read only) may not."""
    metas = {login: (await http.get(f"{P}/run-log/meta", headers=who(login))).json() for login in ("cal", "opi")}
    for m in metas.values():
        field = next(x for x in m["fields"] if x["name"] == "file_id")
        assert field["ref"] == {"type": "ft.file", "key": "file_id"}
        assert next(x for x in m["fields"] if x["name"] == "run_id").get("ref") is None  # a run is no record type
    assert metas["cal"]["refs"] == {"ft.file": {"readable": True}}    # admit
    assert metas["opi"]["refs"] == {"ft.file": {"readable": False}}   # deny: the text only


async def test_the_run_log_says_its_file_by_name_only_to_whom_may_open_it_and_its_run_by_job(app, http):
    """UX 9: a line's file by its name for a reader who may open files (the clerk), "#id" kept for the operator
    (runs.read only: no name in the answer at all); its run by job and start for both."""
    run = await run_pass(app)
    rows = {login: (await http.get(f"{P}/run-log?page_size=200", headers=who(login))).json()["items"] for login in ("cal", "opi")}
    names = {f.id: f.remote_name for f in (await files(app)).values()}
    filed = [x for x in rows["cal"] if x["file_id"] is not None]
    assert filed and all(x["file_title"] == names[x["file_id"]] for x in filed)                     # admit
    assert all(x["file_title"] is None for x in rows["opi"])                                       # deny
    assert not any(n in str([{k: v for k, v in x.items() if k != "message"} for x in rows["opi"]]) for n in names.values())
    ran = [x for x in rows["cal"] + rows["opi"] if x["run_id"] == run.id]
    assert ran and all(x["run_job"] == run.job and x["run_started_at"] for x in ran)


async def test_the_run_logs_names_cost_the_same_statements_for_one_line_or_a_page(app, http):
    from tests.test_directory import Statements
    await run_pass(app)
    await run_pass(app)
    await http.get(f"{P}/run-log?page_size=1", headers=who("cal"))  # warm
    counts = {}
    for size in (1, 200):
        with Statements(app.engine) as st:
            r = await http.get(f"{P}/run-log?page_size={size}", headers=who("cal"))
        assert r.status_code == 200
        counts[size] = (st.n, len(r.json()["items"]))
    assert counts[200][1] > counts[1][1] >= 1, counts
    assert counts[200][0] == counts[1][0], counts


async def test_the_runs_say_their_connection_by_name_only_to_whom_may_open_connections(app, http):
    """A run's "connection:<id>" in words on the Runs list and a run's own read: the connection's name for a reader who
    may open connections (rob: runs.read + connections.read); the clerk (runs.read only) keeps the raw scope and the
    name is nowhere in its answer."""
    run = await run_pass(app)
    for login, want in (("rob", "Partner"), ("cal", None)):
        items = (await http.get(f"{P}/runs?page_size=50", headers=who(login))).json()["items"]
        one = (await http.get(f"{P}/runs/{run.id}", headers=who(login))).json()
        mine = [x for x in items if x["id"] == run.id]
        assert mine and mine[0]["scope"].startswith("connection:") and mine[0]["scope_label"] == want, login
        assert one["scope_label"] == want, login
        if want is None:                                                                      # deny
            assert "Partner" not in str(items) + str(one)


async def test_the_runs_names_cost_the_same_statements_for_one_run_or_a_page(app, http):
    from tests.test_directory import Statements
    await run_pass(app)
    await run_pass(app)
    await http.get(f"{P}/runs?page_size=1", headers=who("rob"))  # warm
    counts = {}
    for size in (1, 50):
        with Statements(app.engine) as st:
            r = await http.get(f"{P}/runs?page_size={size}", headers=who("rob"))
        assert r.status_code == 200 and all(x["scope_label"] == "Partner" for x in r.json()["items"])
        counts[size] = (st.n, len(r.json()["items"]))
    assert counts[50][1] > counts[1][1] >= 1, counts
    assert counts[50][0] == counts[1][0], counts


async def test_the_original_needs_its_key_and_each_download_is_recorded(app, http):
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    await run_pass(app)
    fid = await by_name(app, "a.csv")
    r = await http.get(f"{P}/files/{fid}/original", headers=who("vic"))
    assert r.status_code == 403 and OURS not in r.content  # deny: no bytes
    r = await http.get(f"{P}/files/{fid}/original", headers=who("cal"))
    assert r.status_code == 200 and r.content == OURS  # admit
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"] == 'attachment; filename="a.csv"'  # a normal name comes through readable
    async with app.session_factory() as s:
        rows = (await s.execute(select(AlLog.user_name, AlLog.url, AlLog.http_status, AlAction.method_name)
                                .join(AlAction, AlAction.audit_log_id == AlLog.id)
                                .where(AlAction.method_name == "original"))).all()
    assert rows == [("Cal Clerk", f"{P}/files/{fid}/original", 200, "original")]  # who, which file, when (its row)


async def test_a_hostile_name_gives_a_safe_attachment(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        f = StoredFile(direction="IN", origin="CONNECTION", connection_id=None, kind="OTHER", status="PENDING",
                       remote_name='a"b\r\nSet-Cookie: x=1\r\n../../evil.html', size=5, sha256="0" * 64,
                       content=b"<script>", has_content=True)
        uow.session.add(f)
        await uow.session.flush()
        fid = f.id
        await uow.commit()
    r = await http.get(f"{P}/files/{fid}/original", headers=who("cal"))
    assert r.status_code == 200
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment; ") and "inline" not in cd
    assert "\r" not in cd and "\n" not in cd and "/" not in cd.split("filename*=")[0] and '"b' not in cd
    assert "set-cookie" not in {k.lower() for k in r.headers}
    assert r.headers["content-type"] == "application/octet-stream"  # never text/html from the ".html"
    assert r.headers["x-content-type-options"] == "nosniff"


# ── Read again, Ignore ───────────────────────────────────────────────────────

async def test_ignore_needs_a_reason_kept_in_one_line(app, http):
    await run_pass(app)
    bad = await by_name(app, "d.csv")
    r = await http.post(f"{P}/files/actions/ignore", json={"ids": {str(bad): None}}, headers=who("cal"))
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "reason"
    long = "a test file\r\nfrom the partner\n" + "x" * 400
    r = await http.post(f"{P}/files/actions/ignore", json={"ids": {str(bad): None}, "reason": long}, headers=who("cal"))
    assert r.status_code == 200 and r.json()["counts"]["done"] == 1, r.text
    f = (await files(app))["d.csv"]
    assert f.status == "SKIPPED" and "\n" not in f.error and "\r" not in f.error
    assert f.error.startswith("Ignored by Cal Clerk: a test file from the partner x") and len(f.error) < 400
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        audit = (await uow.session.execute(select(AlChange.reason).where(
            AlChange.entity == "ft_files", AlChange.entity_id == str(bad)))).scalars().all()
        state = (await uow.session.execute(select(Task.state).where(Task.record_id == str(bad)))).scalar_one()
    assert len(audit) == 1 and audit[0].startswith("ignored: a test file from the partner") and "\n" not in audit[0]
    assert state != OPEN  # its task closed
    h = await http.get(f"{P}/files/{bad}/audit", headers=who("vic"))  # admit: files.read sees its History
    assert h.status_code == 200 and h.json()[0]["reason"].startswith("ignored: a test file"), h.text
    assert "SKIPPED" in str(h.json()[0])
    assert (await http.get(f"{P}/files/{bad}/audit", headers=who("opi"))).status_code == 403  # deny: runs.read only
    r = await http.post(f"{P}/files/actions/ignore", json={"ids": {str(bad): None}, "reason": "again"}, headers=who("cal"))
    assert r.json()["results"][0]["status"] == "skipped"  # no longer stuck


async def test_read_again_reads_the_stored_bytes_and_links_once(app, http):
    await run_pass(app)
    bad, good = await by_name(app, "d.csv"), await by_name(app, "a.csv")
    r = await http.post(f"{P}/files/actions/read_again", json={"ids": {str(bad): None}}, headers=who("cal"))
    assert r.json()["results"][0]["problem"].startswith("It still cannot be read")  # still unreadable: said
    assert (await files(app))["d.csv"].status == "FAILED"
    FIX["bad"] = False
    calls = len(app.fake.calls)
    r = await http.post(f"{P}/files/actions/read_again", json={"ids": {str(bad): None}}, headers=who("cal"))
    assert r.json()["results"][0]["status"] == "done"
    assert (await files(app))["d.csv"].status == "PROCESSED" and len(app.fake.calls) == calls  # nothing downloaded
    r = await http.post(f"{P}/files/actions/read_again", json={"ids": {str(good): None}}, headers=who("cal"))
    assert r.json()["results"][0]["status"] == "skipped"  # a processed file is not read again
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        assert await link(uow.session, FileLink, good, "ft.thing", 1) is False  # already linked: once
        n = (await uow.session.execute(select(sa.func.count()).select_from(FileLink))).scalar_one()
    assert n == 1


# ── the run log, Health ──────────────────────────────────────────────────────

async def test_the_run_log_is_append_only(app):
    await run_pass(app)
    async with app.engine.begin() as c:
        await install(c, "ft_runlog", ["ft_run_log"], "al_audit_logs")
    with pytest.raises(DBAPIError):
        async with app.engine.begin() as c:
            await c.execute(text("UPDATE ft_run_log SET message = 'changed'"))
    with pytest.raises(DBAPIError):
        async with app.engine.begin() as c:
            await c.execute(text("DELETE FROM ft_run_log"))
    async with app.engine.begin() as c:  # admit: a new line is still written
        await c.execute(text("INSERT INTO ft_run_log (level, step, message) VALUES ('INFO', 'x', 'a line')"))
        await c.execute(text("DROP FUNCTION IF EXISTS ft_runlog_refuse_change() CASCADE"))
        await c.execute(text("DROP FUNCTION IF EXISTS ft_runlog_break_glass(text, text)"))


async def test_health_counts_connections_files_and_lists_the_last_runs(app, http):
    r = (await http.get(f"{P}/system/health", headers=who("ada"))).json()
    checks = {c["key"]: c for c in r["checks"]}
    assert checks["connections"]["result"] == "PASSED" and checks["files"]["result"] == "PASSED"
    await run_pass(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Conn.__table__).values(auth_failed_at=datetime(2026, 12, 15, tzinfo=timezone.utc)))
        await uow.commit()
    r = (await http.get(f"{P}/system/health", headers=who("ada"))).json()
    checks = {c["key"]: c for c in r["checks"]}
    assert (checks["connections"]["result"], checks["connections"]["count"]) == ("WARNING", 1)
    assert "1 login refused" in checks["connections"]["detail"]
    assert (checks["files"]["result"], checks["files"]["count"]) == ("WARNING", 2)
    assert "2 received not read" in checks["files"]["detail"]
    assert [(x["job"], x["status"]) for x in r["last_runs"]] == [("connection", "PARTIAL")]
    # UX 16: the run's scope in words (the connection's name) only for a reader who may open connections
    assert [(x["scope"].split(":")[0], x["scope_label"]) for x in r["last_runs"]] == [("connection", None)]  # deny: Health key only
    w = (await http.get(f"{P}/system/health", headers=who("wes"))).json()
    assert [(x["scope"].split(":")[0], x["scope_label"]) for x in w["last_runs"]] == [("connection", "Partner")]  # admit
    assert (await http.get(f"{P}/system/health", headers=who("cal"))).status_code == 403
