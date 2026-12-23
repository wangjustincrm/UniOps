"""Connections in the demo (docs/design/connections.md §8): three on the in-memory fake, the Connections manager (Dan)
and the administrator see, test and change them; nobody else does. The demo has no route to a real network gateway:
nothing it builds is the asyncssh gateway, and with asyncssh's own calls made to fail, every Test and run still ends
without touching it. The scheduler runs the one that is due; the seed adds each once."""
from __future__ import annotations

import ast
import os
import pathlib

import pytest
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.sftp import FakeSftp

import demo_app
from demo_app import connections as dc
from demo_app.connections import Connection
from demo_app.seed import seed_connections

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
APP = pathlib.Path(demo_app.__file__).resolve().parent
REAL = {"AsyncsshSftp", "sftp_from_env", "asyncssh"}


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


@pytest.fixture(autouse=True)
def _fresh_fake():
    dc.GATEWAY.files = dc.sample_files()
    dc.GATEWAY.calls.clear()
    dc.GATEWAY.fail.clear()
    yield


async def by_name(http) -> dict[str, dict]:
    r = await http.get("/connections", params={"page_size": 50}, headers=as_("dan"))
    assert r.status_code == 200, r.text
    return {c["name"]: c for c in r.json()["items"]}


def states(t: dict) -> list[tuple[str, str]]:
    return [(s["key"], s["state"]) for s in t["steps"]]


async def run_test(http, cid: int) -> dict:
    r = await http.post(f"/connections/{cid}/test", headers=as_("dan"))
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_three_seeded_connections_answer_their_tests(http):
    c = await by_name(http)
    assert set(c) == {"Partner SFTP (fake)", "Carrier SFTP (fake, no secret)", "Old partner (key changed)"}
    partner, carrier, old = (c["Partner SFTP (fake)"], c["Carrier SFTP (fake, no secret)"],
                             c["Old partner (key changed)"])
    assert partner["secret_present"] is True and carrier["secret_present"] is False
    t = await run_test(http, partner["id"])
    folders = {x["label"]: x["text"] for x in t["steps"] if x["key"] == "folder"}
    assert t["ok"] and folders == {"Folder /out/partner": "4 files", "Folder /out/partner/archive": "0 files"}
    t = await run_test(http, carrier["id"])
    assert states(t) == [("secret", "failed")] and "DEMO_SECRET_CONN_CARRIER is not set" in t["steps"][0]["text"]
    dc.GATEWAY.calls.clear()
    t = await run_test(http, old["id"])
    assert states(t)[-1] == ("host_key", "failed") and [n for n, _ in dc.GATEWAY.calls] == ["host_key"]
    assert os.environ["DEMO_SECRET_CONN_PARTNER"] not in str(await by_name(http))  # the value: never


async def test_the_connections_manager_and_the_administrator_see_them_and_nobody_else(http):
    for login in ("dan", "ava"):  # admit
        assert (await http.get("/connections", headers=as_(login))).status_code == 200
    partner = (await by_name(http))["Partner SFTP (fake)"]
    for login in ("ray", "nia", "cam", "ada"):  # deny: no connections key
        assert (await http.get("/connections", headers=as_(login))).status_code == 403, login
        assert (await http.post(f"/connections/{partner['id']}/test", headers=as_(login))).status_code == 403
    assert dc.GATEWAY.calls == []


def test_the_demo_builds_no_real_network_gateway():
    assert isinstance(dc.GATEWAY, FakeSftp)
    for f in APP.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        named = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | \
                {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                 for a in n.names} | \
                {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        assert not named & REAL, f"{f.relative_to(APP)} names {sorted(named & REAL)}"


async def test_whatever_host_is_typed_nothing_reaches_the_network(http, demo, monkeypatch):
    import asyncssh

    reached: list[str] = []

    def never(*a, **k):
        reached.append("asyncssh")
        raise AssertionError("the demo reached for the network")
    for name in ("connect", "get_server_host_key", "get_server_auth_methods"):
        monkeypatch.setattr(asyncssh, name, never, raising=False)
    partner = (await by_name(http))["Partner SFTP (fake)"]
    r = await http.put(f"/connections/{partner['id']}?version={partner['version']}",
                       json={"host": "sftp.example.com", "port": 22}, headers=as_("dan"))
    assert r.status_code == 200, r.text
    t = await run_test(http, partner["id"])
    assert states(t) == [("secret", "ok"), ("host", "failed")] and "DEMO_SFTP_ALLOWED_HOSTS" in t["steps"][1]["text"]
    run = await demo.connections.connection(partner["id"]).tick(trigger="MANUAL", force=True)
    assert run.status == "FAILED" and "not in DEMO_SFTP_ALLOWED_HOSTS" in run.error
    assert dc.GATEWAY.calls == []  # the moved one never contacted, not even the fake
    for c in (await by_name(http)).values():  # every one, tested and run: the fake at most, never asyncssh
        await run_test(http, c["id"])
        await demo.connections.connection(c["id"]).tick(trigger="MANUAL", force=True)
    assert reached == []


async def test_the_due_one_runs_and_its_last_run_reads_in_words(http, demo):
    runs = await demo.connections.tick()  # the seed turned automatic runs on; only the partner is not paused
    assert [r.status for r in runs] == ["SUCCEEDED"]
    partner = (await by_name(http))["Partner SFTP (fake)"]
    assert (partner["last_run_status"], partner["last_run_summary"]) == (
        "SUCCEEDED", "4 listed: 2 stored, 1 duplicate, 1 not ours")  # read into the file register (test_files.py)
    assert partner["schedule_text"] == "every 5 min"
    r = await http.get(f"/connections/{partner['id']}/runs", headers=as_("ava"))
    assert [x["trigger"] for x in r.json()] == ["SCHEDULE"]
    assert await demo.connections.tick() == []  # not due again yet
    assert {n for n, _ in dc.GATEWAY.calls} == {"list", "get"}  # reads only: each move after read refused


async def test_the_seed_adds_each_once_and_leaves_a_changed_one(http, demo):
    partner = (await by_name(http))["Partner SFTP (fake)"]
    r = await http.put(f"/connections/{partner['id']}?version={partner['version']}", json={"schedule_minutes": 9},
                       headers=as_("dan"))
    assert r.status_code == 200
    assert await seed_connections(demo) == 0
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        assert await uow.session.scalar(sa.select(sa.func.count()).select_from(Connection)) == 3
        assert await uow.session.scalar(sa.select(Connection.schedule_minutes)
                                        .where(Connection.id == partner["id"])) == 9
