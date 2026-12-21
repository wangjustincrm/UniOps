"""Where a step meets another request, a missing key or a parent (uniops_base/workflow.py, bulk_actions.py): two people's
selections, the read key, a child record. Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.bulk_actions import Action, ActionRegistry
from uniops_base.data_rules import RuleField
from uniops_base.identity.models import Role, RolePermission
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.workflow import State, Transition, Workflow
from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who = dr.P, dr.who
PAUSE = {"s": 0.0}  # how long a step's guard holds its record
RAN: list[int] = []  # the records, in the order they ran
AHEAD: list[list[int]] = []  # what `prepare` was given


async def pause(uow, row):  # noqa: ARG001 — a guard that takes its time
    await asyncio.sleep(PAUSE["s"])


class Memo(dr.R, dr.DataRules, dr.LBase, record_type="led.memo", label="Memo", read="led.read", write="led.write",
           rule_fields={"name": RuleField("Name")}):
    __tablename__ = "we_memos"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")


class Part(dr.R, dr.LBase, record_type="led.memo_part", label="Part", read="led.read", write="led.write",
           parent="led.memo", parent_key="memo_id"):
    __tablename__ = "we_parts"
    id: Mapped[int] = mapped_column(primary_key=True)
    memo_id: Mapped[int] = mapped_column(ForeignKey("we_memos.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")


class Plain(dr.R, dr.LBase, record_type="led.plain", label="Plain", read="led.read", write="led.write"):
    """A type without data rules."""
    __tablename__ = "we_plains"
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(10), default="open")


async def _both(uow, record, data) -> None:  # noqa: ARG001 — a module that locks a second record itself
    record.name = f"{record.name}, both"
    await uow.session.flush()
    await asyncio.sleep(0.3)
    other = select(Memo.id).where(Memo.id != record.id).order_by(Memo.id).limit(1).with_for_update()
    await uow.session.execute(other)


async def _ahead(uow, ids, ctx):  # noqa: ARG001
    AHEAD.append(ids)


async def _note(uow, record, data) -> None:  # noqa: ARG001
    RAN.append(record.id)


def service(m: type, path: str, *actions: Action) -> type:
    class Row(BaseModel):
        model_config = ConfigDict(from_attributes=True)
        id: int | None = None
        status: str | None = None

    class Rows(Repository[m]):
        model = m
        sortable = {"id": m.id}
        default_sort = ("id",)

    flow = Workflow(m, name=m.__name__.lower(), states=[State("open", "Open"), State("done", "Done", final=True)],
                    transitions=[Transition("close", "open", "done", key="memo.step", label="Close", guard=pause)])

    class Records(CrudService):
        repo_cls = Rows
        read_schema = create_schema = update_schema = Row
        read_permission = "led.read"
        write_permission = "led.write"
        resource = Resource(path=path, workflow=flow, actions=ActionRegistry(Rows, actions) if actions else None)
    return Records


SERVICES = (dr.LedgerService, service(Part, "/parts"), service(Plain, "/plains"),
            service(Memo, "/memos", Action("both", permission="led.write", run=_both, versioned=False),
                    Action("note", permission="led.write", run=_note, prepare=_ahead, versioned=False)))


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("led", "Ledgers").add("led.read", "View ledgers").child("led.write", "Change ledgers")
        ctx.group("memo", "Memos").add("memo.step", "Close memos")  # not under led.read


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    a = holder["app"] = BaseApp(
        name="edges", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor, environ={},
        grants=dr.identity.grants, network=dr.NETWORK,
        modules=[dr.identity.MODULE, ModuleDef(name="led", permissions=Keys(), services=SERVICES)])
    a.ids = await dr.seed(a)
    PAUSE["s"] = 0
    RAN.clear()
    AHEAD.clear()
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        assert await dr.opt_in(s, "led.memo") is True
        writer = await s.scalar(select(Role).where(Role.key == "writer"))
        s.add(RolePermission(role_ref=writer.id, permission_key="memo.step"))
        await ensure_role(s, a.permissions, "step_only", ["memo.step"])
        await ensure_user(s, "sol", "Sol Steponly", roles=["step_only"])
        memos = [Memo(name=f"m{i}") for i in range(3)]
        s.add_all([*memos, plain := Plain()])
        await s.flush()
        s.add(part := Part(memo_id=memos[0].id))
        await s.flush()
        a.memos, a.plain, a.part = [m.id for m in memos], plain.id, part.id
        await uow.commit()
    yield a
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def act(http, path: str, ids, *, login: str = "wes", action: str = "close", **body):
    return await http.post(f"{P}/{path}/actions/{action}", json={"ids": {i: None for i in ids}, **body},
                           headers=who(login))


def said(r) -> list[tuple[int, str]]:
    assert r.status_code == 200, r.text
    return [(x["id"], x["status"]) for x in r.json()["results"]]


# ── two people at once ───────────────────────────────────────────────────────
async def test_two_selections_in_opposite_orders_do_not_wait_for_each_other(app, http):
    a, b, _ = app.memos
    PAUSE["s"] = 0.3
    one, two = await asyncio.gather(act(http, "memos", [a, b]), act(http, "memos", [b, a], login="ava"))
    assert sorted([[x for _, x in said(one)], [x for _, x in said(two)]]) == [["done", "done"], ["failed", "failed"]]


async def test_the_records_run_by_id_and_are_answered_as_asked(app, http):
    a, b, c = app.memos
    r = await act(http, "memos", [b, c, a], action="note")
    assert said(r) == [(b, "done"), (c, "done"), (a, "done")]
    assert RAN == [a, b, c] and AHEAD == [[a, b, c]]


async def test_a_deadlock_over_a_module_s_own_locks_is_said_and_keeps_nothing(app, http):
    a, b, _ = app.memos
    rs = await asyncio.gather(act(http, "memos", [a], action="both"), act(http, "memos", [b], action="both"))
    won, lost = sorted(rs, key=lambda r: r.status_code)
    assert (won.status_code, lost.status_code) == (200, 409), lost.text
    assert lost.json()["error"]["code"] == "action.busy" and "try again" in lost.json()["error"]["message"]
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        names = list((await uow.session.scalars(select(Memo.name).order_by(Memo.id))).all())
    assert sorted(n.endswith(", both") for n in names) == [False, False, True]


# ── a step without the read key ──────────────────────────────────────────────
async def test_an_action_needs_the_read_key_and_answers_as_reading_does(app, http):
    """Sol may close memos and reads nothing: no word about a record, by id, by query, in a dry run or for a child."""
    read = await http.get(f"{P}/plains/{app.plain}", headers=who("sol"))
    assert read.status_code == 403
    query = {"json": {"query": "", "dry_run": True}, "headers": who("sol")}
    for r in (await act(http, "plains", [app.plain], login="sol"), await act(http, "plains", [app.plain], login="sol", dry_run=True),
              await act(http, "plains", [9999], login="sol", dry_run=True), await http.post(f"{P}/plains/actions/close", **query),
              await act(http, "memos", app.memos, login="sol", dry_run=True), await act(http, "parts", [app.part], login="sol")):
        assert (r.status_code, r.json()) == (403, read.json()), r.text
    assert said(await act(http, "plains", [app.plain])) == [(app.plain, "done")]  # admit: Wes holds both keys


# ── a child whose parent one may not change ──────────────────────────────────
async def test_a_child_step_says_its_parent_is_outside_what_one_may_change(app, http):
    """The save refused it already (a 403 at flush); the question and the dry run now say why before."""
    rid = await dr.role_id(app, "writer")
    r = await http.put(f"{P}/identity/roles/{rid}/data-rules/led.memo/write",
                       json={"mode": "none", "condition": None, "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    words = "You may not close this part: its memo is outside the memos you may change."
    opened = await http.get(f"{P}/parts/transitions", params={"ids": app.part}, headers=who("wes"))
    assert [(t["allowed"], t["why_not"]) for t in opened.json()[str(app.part)]] == [(False, words)]       # deny: asked
    dry = await act(http, "parts", [app.part], dry_run=True)
    assert words in dry.text, dry.text                                                            # deny: dry run
    run = await act(http, "parts", [app.part])
    assert run.status_code == 403 and run.json()["error"]["message"] == words, run.text           # deny: run
    plain = await http.get(f"{P}/plains/transitions", params={"ids": app.plain}, headers=who("wes"))
    assert [t["allowed"] for t in plain.json()[str(app.plain)]] == [True]                                 # admit: no parent
