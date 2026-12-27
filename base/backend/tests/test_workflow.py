"""Workflow on records (uniops_base/workflow.py, docs/design/components.md §4): the declaration's checks; the transitions
as record actions; who may take which, from where, on which record (the Edit cell, checked on the server when it runs);
two people at once; /meta, /{id}/allowed and /transitions. Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import String, select
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base import security
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit_log import SECURITY_ACTIONS
from uniops_base.resource import Resource
from uniops_base.security import SecurityEvent
from uniops_base.security_log import describe
from uniops_base.workflow import NO_WAY_IN, State, Transition, TransitionConflict, Workflow
from tests import test_data_rules as dr
from tests.conftest import Thing
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, T, who = dr.P, dr.T, dr.who
Ledger = dr.Ledger


async def frozen(uow, row):  # noqa: ARG001 — the module's own rule
    return "Frozen for the audit." if row.name == "East one" else None


FLOW = Workflow(Ledger, name="ledger", states=[
    State("open", "Open", tone="info", help="Being worked on."),
    State("done", "Done", tone="success", final=True),
], transitions=[
    Transition("close", "open", "done", key="led.write", label="Close", reason="optional", guard=frozen,
               then=["the owner is told"]),
    Transition("expire", "open", "done", label="Expire", system=True),
])


class FlowService(dr.LedgerService):
    resource = Resource(path="/ledgers", history=True, workflow=FLOW)


def build(services=(FlowService,)) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default=""), x_real: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            actor = await dr.identity.principal_by_login(s, x_login)
            if not x_real:
                return actor
            real = await dr.identity.principal_by_login(s, x_real)
            return replace(actor, impersonator_id=real.user_id, impersonator_name=real.name)

    app = BaseApp(name="flow", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE, ModuleDef(name="led", permissions=dr.Keys(), services=services)])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    dr.use_clock(dr.FixedClock(dr.datetime(2026, 12, 15, 17, 0, tzinfo=dr.timezone.utc)))
    a = build()
    a.ids = await dr.seed(a)
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


@pytest.fixture
def events():
    """The security events written, captured at the sink (the app's own log writes them in production)."""
    seen: list[SecurityEvent] = []
    before = security.current_sink()

    async def sink(e, level):  # noqa: ARG001
        seen.append(e)

    security.use_sink(sink)
    yield seen
    security.use_sink(before)


async def status(app, name: str) -> str:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return await uow.session.scalar(select(Ledger.status).where(Ledger.id == app.ids[name]))


async def move(http, app, login: str, names, action="close", **body):
    ids = {app.ids[n]: None for n in ([names] if isinstance(names, str) else names)}
    return await http.post(f"{P}/ledgers/actions/{action}", json={"ids": ids, **body}, headers=who(login))


async def write_cell(http, app, condition):
    r = await http.put(f"{P}/identity/roles/{await dr.role_id(app, 'writer')}/data-rules/{T}/write",
                       json={"mode": "conditions", "condition": condition, "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text


# ── the declaration ─────────────────────────────────────────────────────────
OPEN, DONE = State("a", "A"), State("z", "Z", final=True)


@pytest.mark.parametrize(("states", "moves", "words"), [
    ([OPEN, DONE], [Transition("t", "a", "q", key="k")], "not declared"),
    ([OPEN, DONE], [Transition("t", "z", "a", key="k"), Transition("u", "a", "z", key="k")], "leaves a final state"),
    ([OPEN, State("b", "B"), DONE], [Transition("t", "a", "b", key="k")], "no way out, and not final: ['b']"),
    ([OPEN, DONE], [Transition("t", "a", "z", key="k", label="Go"), Transition("u", "a", "z", key="k", label="Go")],
     "same label"),
    ([OPEN, DONE], [Transition("t", "a", "z")], "has no key"),
    ([OPEN, DONE], [Transition("t", "a", "z", key="k", condition=True)], "criteria need a record type with data rules"),
    ([OPEN, DONE], [Transition("t", "a", "z", system=True, condition=True)], "the system's transitions have no criteria"),
    ([OPEN, DONE], [Transition("t", "a", "z", key="k"), Transition("t", "a", "z", key="k", label="Other")], "used twice"),
])
def test_a_declaration_that_cannot_work_is_refused_when_declared(states, moves, words):
    with pytest.raises(ValueError, match=words.replace("[", r"\[").replace("]", r"\]")):
        Workflow(Thing, name="bad", states=states, transitions=moves)


def test_a_state_with_no_way_in_is_a_warning_and_a_flag_and_the_first_state_never_is(caplog):
    wf = Workflow(Thing, name="orphan", states=[OPEN, State("lost", "Lost", final=True), DONE],
                  transitions=[Transition("t", "a", "z", key="k")])
    assert wf.warnings == [f"{NO_WAY_IN}: lost"] and "No transition leads here: lost" in caplog.text
    flags = {s["key"]: s["flags"] for s in wf.meta()["states"]}
    assert flags == {"a": [], "lost": [NO_WAY_IN], "z": []}
    ok = Workflow(Thing, name="fine", states=[OPEN, DONE], transitions=[Transition("t", "a", "z", key="k")])
    assert list(ok.labels) == [s["key"] for s in ok.meta()["states"]]
    assert ok.warnings == [] and all(not s["flags"] for s in ok.meta()["states"])


def test_the_state_is_never_an_access_field():
    """Hidden from a role, it would still be read in the steps offered and in "it is now Done"."""
    class Locked(dr.R, dr.FieldAccess, dr.LBase, record_type="led.locked", label="Locked", read="led.read",
                 write="led.write", access_fields={"status": dr.AccessField("Status"), "note": dr.AccessField("Note")}):
        __tablename__ = "we_locked"
        id: Mapped[int] = mapped_column(primary_key=True)
        status: Mapped[str] = mapped_column(String(10))
        note: Mapped[str] = mapped_column(String(10))
        phase: Mapped[str] = mapped_column(String(10))

    def flow(field: str) -> Workflow:
        return Workflow(Locked, name=f"locked_{field}", field=field, states=[OPEN, DONE],
                        transitions=[Transition("go", "a", "z", key="led.write")])
    with pytest.raises(ValueError, match="status is an access field"):
        flow("status")
    assert flow("phase").field == "phase"  # admit: another field of the type is one


def test_every_key_must_be_declared_when_the_app_is_built():
    FLOW.check_keys({"led.write"})
    with pytest.raises(ValueError, match="keys not declared by any module: \\['led.write'\\]"):
        FLOW.check_keys({"led.read"})

    class Typo(dr.LedgerService):
        resource = Resource(path="/ledgers", workflow=Workflow(Ledger, name="typo", states=FLOW.states, transitions=[
            Transition("t", "open", "done", key="led.wrte")]))
    with pytest.raises(ValueError, match="led.wrte"):
        build((Typo,))


def test_a_person_s_transitions_are_the_record_actions_and_a_system_one_is_not():
    reg = FLOW.registry(dr.LedgerRepository)
    assert list(reg.actions) == ["close"]
    a = reg["close"]
    assert (a.permission, a.label, a.reason, a.versioned) == ("led.write", "Close", "optional", False)


# ── /meta, /allowed, /transitions ──────────────────────────────────────────
async def test_meta_says_the_states_and_the_transitions_with_their_sentence_parts(app, http):
    r = await http.get(f"{P}/ledgers/meta", headers=who("wes"))
    assert r.status_code == 200, r.text
    cap = r.json()["capabilities"]
    wf = cap["workflow"]
    assert [s["key"] for s in wf["states"]] == ["open", "done"] and wf["states"][0]["help"] == "Being worked on."
    close, expire = wf["transitions"]
    assert close["parts"] == {"verb": "close", "one": "ledger", "many": "ledgers", "from": ["Open"], "criteria": None,
                              "reason": "optional", "then": ["the owner is told"], "system": False}
    assert expire["system"] is True and expire["key"] is None
    assert [a["id"] for a in cap["actions"]] == ["close"]                  # the system one is no button


async def test_allowed_says_each_open_transition_or_why_not(app, http):
    async def open_moves(login, name):
        r = await http.get(f"{P}/ledgers/{app.ids[name]}/allowed", headers=who(login))
        assert r.status_code == 200, r.text
        return [(t["id"], t["allowed"], t["why_not"]) for t in r.json()["transitions"]]
    assert await open_moves("wes", "Ottawa") == [("close", True, None)]
    assert await open_moves("ray", "Ottawa") == [("close", False, "Your role does not let you close a ledger.")]
    assert await open_moves("wes", "East one") == [("close", False, "Frozen for the audit.")]
    assert await open_moves("wes", "tor%_x") == []                         # done: final, nothing leads out


async def test_transitions_answers_a_page_of_rows_and_leaves_out_what_the_person_may_not_see(app, http):
    ids = ",".join(str(app.ids[n]) for n in ("Ottawa", "Toronto rent", "tor%_x"))
    r = await http.get(f"{P}/ledgers/transitions", params={"ids": ids}, headers=who("ray"))
    assert r.status_code == 200, r.text
    assert set(r.json()) == {str(app.ids[n]) for n in ("Ottawa", "Toronto rent", "tor%_x")}
    assert (await dr.set_cell(http, app, "ava", "conditions", dr.OTTAWA)).status_code == 200
    r = await http.get(f"{P}/ledgers/transitions", params={"ids": ids}, headers=who("ray"))
    assert set(r.json()) == {str(app.ids["Ottawa"])}                       # the reader no longer sees the others
    for bad in ("x", ",".join(str(i) for i in range(1, 102))):
        assert (await http.get(f"{P}/ledgers/transitions", params={"ids": bad}, headers=who("ray"))).status_code == 422


# ── running one ─────────────────────────────────────────────────────────────
async def test_a_transition_moves_the_record_with_its_reason_in_the_audit(app, http):
    r = await move(http, app, "wes", "Ottawa", reason="paid")
    assert r.status_code == 200 and r.json()["counts"]["done"] == 1, r.text
    assert await status(app, "Ottawa") == "done"
    audit = (await http.get(f"{P}/ledgers/{app.ids['Ottawa']}/audit", headers=who("wes"))).json()
    assert any(e.get("reason") == "Close: paid" for e in audit), audit
    assert (await move(http, app, "ray", "Toronto rent")).status_code == 403   # no key: the request is refused
    assert await status(app, "Toronto rent") == "open"
    assert (await move(http, app, "wes", "Toronto rent", action="expire")).status_code == 404


async def test_the_module_s_guard_skips_with_its_words(app, http):
    r = await move(http, app, "wes", "East one")
    [res] = r.json()["results"]
    assert (res["status"], res["reason"]) == ("skipped", "Frozen for the audit.")
    assert await status(app, "East one") == "open"


async def test_two_people_at_once_the_second_is_told_who_won(app, http):
    """components.md §4: the second of two people pressing at once gets a 409 in words."""
    one, two = await asyncio.gather(move(http, app, "wes", "Toronto rent"), move(http, app, "ava", "Toronto rent"))
    codes = sorted([one.status_code, two.status_code])
    assert codes == [200, 409], (one.text, two.text)
    lost = one if one.status_code == 409 else two
    assert lost.json()["error"]["message"] == "Someone else changed this record: it is now Done."
    assert await status(app, "Toronto rent") == "done"
    # among many, that record fails with the same words and the others go on
    r = await move(http, app, "wes", ["Toronto rent", "Ottawa"])
    by = {x["id"]: x for x in r.json()["results"]}
    assert by[app.ids["Toronto rent"]]["status"] == "failed"
    assert by[app.ids["Toronto rent"]]["reason"] == "Someone else changed this record: it is now Done."
    assert by[app.ids["Ottawa"]]["status"] == "done"


async def test_criteria_are_checked_when_it_runs_a_hand_built_request_is_refused_and_logged(app, http, events):
    """The Edit cell lets the writer change Ottawa only: Toronto rent is shown, never offered; a request built by hand
    is refused (403, naming the transition) and leaves a security log row; the dry run only says so."""
    await write_cell(http, app, dr.OTTAWA)
    events.clear()  # the setup's own data_access_changed (#14b): only what follows is asserted
    words = "You may not close this ledger: it is outside the ledgers you may change."
    r = await http.get(f"{P}/ledgers/{app.ids['Toronto rent']}/allowed", headers=who("wes"))
    assert r.json()["transitions"] == [{"id": "close", "label": "Close", "to": "done", "reason": "optional",
                                        "allowed": False, "why_not": words}]
    dry = await move(http, app, "wes", "Toronto rent", dry_run=True)
    assert dry.json()["results"][0]["status"] == "skipped" and dry.json()["results"][0]["reason"] == words
    assert events == []                                                    # a question logs nothing
    r = await move(http, app, "wes", "Toronto rent")
    assert r.status_code == 403 and r.json()["error"]["message"] == words, r.text
    assert await status(app, "Toronto rent") == "open"
    [e] = events
    assert (e.action, e.user_name, e.permission) == ("transition_refused", "Wes Writer", "led.write")
    assert e.detail == {"workflow": "ledger", "transition": "close", "label": "Close", "record_type": T,
                        "id": app.ids["Toronto rent"]}
    assert describe(e).startswith('refused: Wes Writer (') and '"Close" on led.ledger' in describe(e)
    assert "transition_refused" in SECURITY_ACTIONS                        # the audit log's filter offers it
    ok = await move(http, app, "wes", "Ottawa")                            # admission: inside the cell
    assert ok.status_code == 200 and ok.json()["counts"]["done"] == 1


async def test_a_step_refused_in_login_as_names_the_real_person(app, http, events):
    await write_cell(http, app, dr.OTTAWA)
    events.clear()  # the setup's own data_access_changed (#14b): only what follows is asserted
    body = {"json": {"ids": {app.ids["Toronto rent"]: None}}}
    for extra in ({"X-Real": "ava"}, {}):
        r = await http.post(f"{P}/ledgers/actions/close", headers={**who("wes"), **extra}, **body)
        assert r.status_code == 403, r.text
    acting, own = events
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        ava = await uow.session.scalar(select(dr.User.user_id).where(dr.User.login == "ava"))
    assert (acting.detail["login_as_by"], acting.detail["login_as_by_id"]) == ("Ava Admin", str(ava))
    assert describe(acting).startswith("refused: Ava Admin acting as Wes Writer (wes) tried")
    assert "login_as_by" not in own.detail and describe(own).startswith("refused: Wes Writer (wes) tried")


async def test_a_system_transition_moves_only_from_its_states(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        row = await uow.session.get(Ledger, app.ids["Ottawa"])
        await FLOW.move(uow, row, "expire", reason="past due")
        assert row.status == "done"
        with pytest.raises(TransitionConflict, match="It is now Done: Expire does not apply."):
            await FLOW.move(uow, row, "expire")
        await uow.commit()
    assert await status(app, "Ottawa") == "done"
