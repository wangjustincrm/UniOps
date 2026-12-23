"""The file register in the demo (docs/design/file-register.md §8): the partner's run reads the fake's folder into it
(stored and linked to the contacts the rows name, a duplicate, one not ours), each move after read refused and said;
the files clerk (Dan) and the administrator see the files, the runs and the run log, nobody else does; a file's
original downloads as an attachment; a link names its contact only for whom may open it; Health counts the run; the
migration's downgrade refuses while a file is there. Each refusal has its admission beside it."""
from __future__ import annotations

import os

import pytest
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR

from demo_app import connections as dc
from demo_app.connections import Connection
from demo_app.files import LogEntry, StoredFile

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


@pytest.fixture(autouse=True)
def _fresh_fake():
    dc.GATEWAY.files = dc.sample_files()
    dc.GATEWAY.calls.clear()
    dc.GATEWAY.fail.clear()
    yield


async def partner_run(demo):
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        cid = await uow.session.scalar(sa.select(Connection.id).where(Connection.name == "Partner SFTP (fake)"))
    return await demo.connections.connection(cid).tick(trigger="MANUAL", force=True)


async def stored(demo) -> dict[str, StoredFile]:
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        return {f.remote_name: f for f in (await uow.session.execute(sa.select(StoredFile))).scalars()}


async def test_the_partners_run_fills_the_register_and_writes_nothing(http, demo):
    run = await partner_run(demo)
    assert run.status == "SUCCEEDED" and run.summary["text"] == "4 listed: 2 stored, 1 duplicate, 1 not ours"
    got = await stored(demo)
    assert {n: f.status for n, f in got.items()} == {"notes-1.csv": "PROCESSED", "notes-2.csv": "PROCESSED",
                                                     "notes-copy.csv": "DUPLICATE", "readme.txt": "SKIPPED"}
    assert [n for n, _ in dc.GATEWAY.calls if n in ("move", "put", "delete")] == []  # nothing written to the fake
    assert set(dc.GATEWAY.files) == set(dc.sample_files())
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        lines = list((await uow.session.execute(sa.select(LogEntry.message))).scalars())
    assert any("would have written: move notes-1.csv to /out/partner/archive" in m for m in lines)
    again = await partner_run(demo)
    assert again.summary["already_here"] == 4 and len(await stored(demo)) == 4


async def test_the_files_clerk_and_the_administrator_see_them_and_nobody_else(http, demo):
    await partner_run(demo)
    fid = (await stored(demo))["notes-1.csv"].id
    for path in ("/files", f"/files/{fid}", "/runs", "/run-log"):
        for login in ("dan", "ava"):  # admit
            assert (await http.get(path, headers=as_(login))).status_code == 200, (path, login)
        for login in ("ray", "nia", "cam", "ada"):  # deny
            assert (await http.get(path, headers=as_(login))).status_code == 403, (path, login)
    r = await http.get(f"/files/{fid}/original", headers=as_("dan"))
    assert r.status_code == 200 and r.content.startswith(b"contact,note")
    assert r.headers["content-disposition"].startswith("attachment;")
    assert (r.headers["content-type"], r.headers["x-content-type-options"]) == ("application/octet-stream", "nosniff")
    assert (await http.get(f"/files/{fid}/original", headers=as_("ray"))).status_code == 403
    # the pages' saved views: each list's key is its path (the web asks /views?resource=run-log)
    for key in ("files", "runs", "run-log"):
        assert (await http.get("/views", params={"resource": key}, headers=as_("dan"))).status_code == 200, key
        assert (await http.get("/views", params={"resource": key}, headers=as_("ray"))).status_code == 403, key
    h = await http.get(f"/files/{fid}/audit", headers=as_("dan"))  # a file's History (files.read)
    assert h.status_code == 200, h.text
    # its PENDING -> PROCESSED step, by the system (the state machine binds the status to the audit trail; the insert
    # itself is no audit row, design §6)
    assert [(e["action"], e["user_name"], e["before"], e["after"]) for e in h.json()] == [
        ("update", "SYSTEM", {"status": "PENDING"}, {"status": "PROCESSED"})]
    assert (await http.get(f"/files/{fid}/audit", headers=as_("ray"))).status_code == 403


async def test_a_link_names_its_contact_only_for_whom_may_open_it(http, demo):
    await partner_run(demo)
    fid = (await stored(demo))["notes-1.csv"].id
    mine = (await http.get(f"/files/{fid}", headers=as_("ava"))).json()["links"]
    assert [(x["type"], x["key"], x["open"]) for x in mine] == [("contacts.contact", "1", True), ("contacts.contact", "2", True)]
    assert all(not x["title"].startswith("#") for x in mine)  # admit: named
    dans = (await http.get(f"/files/{fid}", headers=as_("dan"))).json()["links"]
    assert [(x["title"], x["open"]) for x in dans] == [("#1", False), ("#2", False)]  # deny: no contacts key, no name


async def test_health_counts_the_run(http, demo):
    await partner_run(demo)
    body = (await http.get("/system/health", headers=as_("ava"))).json()
    checks = {c["key"]: c for c in body["checks"]}
    assert checks["jobs"]["result"] == "PASSED" and checks["files"]["result"] == "PASSED"
    assert [(r["job"], r["status"], r["trigger"]) for r in body["last_runs"]] == [("connection", "SUCCEEDED", "MANUAL")]


async def test_the_migrations_downgrade_refuses_while_a_file_is_there(http, demo):
    from uniops_base.migrations import runner
    from demo_app.migrations import DEMO
    url = os.environ["DEMO_DATABASE_URL"]
    runner.downgrade(url, DEMO, "demo04_connections")  # admit: nothing read yet, the three tables empty
    db = sa.create_engine(runner.sync_url(url))
    try:
        with db.connect() as c:
            assert c.execute(sa.text("SELECT to_regclass('demo_files')")).scalar() is None
        runner.migrate(url, (DEMO,))
        await partner_run(demo)
        with pytest.raises(Exception, match="nothing was changed: rows in demo_file_links, demo_files, demo_run_log"):
            runner.downgrade(url, DEMO, "demo04_connections")  # deny
        with db.connect() as c:
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_demo")).scalar() == runner.head(DEMO)
            with pytest.raises(sa.exc.DBAPIError):  # the run log is append-only
                c.execute(sa.text("DELETE FROM demo_run_log"))
    finally:
        db.dispose()
