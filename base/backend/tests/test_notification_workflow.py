"""A workflow's steps as notification events (uniops_base/notifications/flow_events.py): each step of the ledger's
flow is offered and tells its rules once; what the mail may say; a refused, held or rolled-back step tells nobody."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import String, select
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import clock
from uniops_base.data_rules import RuleField
from uniops_base.email import FakeEmail
from uniops_base.notifications import RULES_READ, notify, workflow_events
from uniops_base.identity.models import FieldAccessLevel, Role
from uniops_base.notifications.events import BEFORE
from uniops_base.notifications.steps import given
from uniops_base.sentences import format_day
from uniops_base.workflow import State, Transition, Workflow
from tests import test_notifications as tn
from tests import test_workflow as tw
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

dr, who, Ledger = tn.dr, tn.who, tn.Ledger


class Ticket(dr.R, dr.DataRules, dr.FieldAccess, dr.LBase, record_type="led.ticket", label="Ticket", read="led.read",
             write="led.write", title="name", access_fields={"name": dr.AccessField("Name")},
             rule_fields={"name": RuleField("Name"),
                          "status": RuleField("Status", kind="enum", role="state", choices=(
                              ("new", "New"), ("held", "Held"), ("shut", "Shut")))}):
    """A record with a step that may leave two states."""
    __tablename__ = "pt_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(10), default="new", index=True)


TICKETS = Workflow(Ticket, name="ticket", states=[State("new", "New"), State("held", "Held"), State("shut", "Shut", final=True)],
                   transitions=[Transition("hold", "new", "held", system=True),
                                Transition("shut", ["new", "held"], "shut", system=True)])
TICKET_EVENTS = workflow_events(TICKETS, name=lambda t: t.name)
CLOSE, EXPIRE = "led.ledger.close", "led.ledger.expire"
EVENTS = workflow_events(tw.FLOW, name=lambda r: r.name, link="/ledgers/{id}", happens={"close": "a ledger is closed"})


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in tn.running(tn.build(FakeEmail(), tn.Switches(), services=(tw.FlowService,), events=(*EVENTS, *TICKET_EVENTS))):
        async with a.uow_factory(SYSTEM_ACTOR) as uow:
            assert await dr.opt_in(uow.session, "led.ticket") is True
            await uow.commit()
        yield a


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def step(http, app, name="Toronto rent", login="wes", **body):
    r = await tw.move(http, app, login, name, **body)
    await tn.settle(app)
    return r


async def test_each_step_is_offered_with_its_words(app, http):
    o = (await http.get(f"{tn.RULES}/options", headers=who("ava"))).json()["events"]
    said = {e["key"]: e["happens"] for e in o}
    assert said[CLOSE] == "a ledger is closed" and said[EXPIRE] == "a ledger becomes Done (Expire)"
    r = await tn.rule(http, app, event=EXPIRE, users=["ray"])
    assert r["sentence"] == "When a ledger becomes Done (Expire), send e-mail to Ray Reader."


async def test_a_step_tells_its_own_rules_with_who_when_from_and_to(app, http):
    await tn.rule(http, app, event=CLOSE, users=["ray"])
    await tn.rule(http, app, event=EXPIRE, users=["tom"])
    r = await step(http, app, reason="Paid <b>in full</b>\r\nBcc: x@y.z")
    assert r.status_code == 200, r.text
    [m] = app.mail.sent  # the same two states, another step: Tom is not told
    id = app.ids["Toronto rent"]
    assert m.to == ("ray@co.example",) and m.subject == f"Demo: Ledger {id} is now Done"
    assert m.body_text.startswith(f"Ledger {id}, Toronto rent, went from Open to Done.\n\nWes Writer did this on "
                                  f"{format_day(clock().today().isoformat())}.\n\nReason: Paid <b>in full</b> Bcc: x@y.z")
    assert "&lt;b&gt;in full&lt;/b&gt;" in m.body_html and "<b>in" not in m.body_html
    [h] = await tn.history(app)
    assert (h.event, h.record_id, h.status) == (CLOSE, str(id), "SENT")
    assert "Paid" not in str((h.subject, h.detail))


async def test_a_step_taken_in_login_as_names_both_people(app, http):
    await tn.rule(http, app, event=CLOSE, users=["ray"])
    for name, real in (("Toronto rent", "ava"), ("Ottawa", None)):
        r = await http.post(f"{tn.P}/ledgers/actions/close", json={"ids": {app.ids[name]: None}},
                            headers={**who("wes"), **({"X-Real": real} if real else {})})
        assert r.status_code == 200, r.text
        await tn.settle(app)
    both, own = (m.body_text for m in app.mail.sent)
    assert "\n\nAva Admin acting as Wes Writer did this on " in both
    assert "\n\nWes Writer did this on " in own and "acting as" not in own


async def test_the_system_s_step_tells_too_and_no_reason_reads_as_a_dash(app, http):
    await tn.rule(http, app, event=EXPIRE, users=["ray"])
    await tn.rule(http, app, event=CLOSE, users=["tom"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await tw.FLOW.move(uow, await uow.session.get(Ledger, app.ids["Ottawa"], with_for_update=True), "expire")
        await uow.commit()
    await tn.settle(app)
    assert tn.to(app) == [("ray@co.example",)] and "Reason" not in app.mail.sent[0].body_text
    assert "\n\nThe system did this on " in app.mail.sent[0].body_text
    await step(http, app)
    assert "Reason: —" in app.mail.sent[1].body_text


async def test_a_step_refused_held_tried_or_undone_tells_nobody(app, http):
    await tn.rule(http, app, event=CLOSE, users=["ray"])
    await tn.rule(http, app, event=EXPIRE, users=["ray"])
    held = await step(http, app, "East one")  # the module's guard
    gone = await step(http, app, "tor%_x")  # already done
    dry = await step(http, app, dry_run=True)
    no_key = await step(http, app, login="ray")
    assert held.status_code == dry.status_code == 200 and gone.status_code == 409 and no_key.status_code == 403
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # taken, never committed
        await tw.FLOW.move(uow, await uow.session.get(Ledger, app.ids["Ottawa"], with_for_update=True), "expire")
        await uow.session.flush()
    await tn.settle(app)
    assert app.mail.sent == [] and await tn.history(app) == []
    assert (await step(http, app)).status_code == 200 and len(app.mail.sent) == 1  # admit


async def test_the_rule_s_checks_see_the_record_after_the_step_and_many_share_a_mail(app, http):
    tn.engine_of(app).mails_per_commit = 1
    await tn.rule(http, app, event=CLOSE, steps=tn.check("c", tn.eq("status", "done"), tn.mail(app, "y", users=["ray"]),
                                                         tn.mail(app, "n", users=["tom"])))
    await step(http, app, ["Toronto rent", "Ottawa"])
    assert tn.to(app) == [("ray@co.example",)] * 2 and "1 more" in app.mail.sent[1].subject


async def test_a_name_that_cannot_be_read_never_stops_the_step(app, http):
    broken = next(e for e in EVENTS if e.key == CLOSE)
    before = broken.values
    object.__setattr__(broken, "values", lambda r: 1 / 0)
    try:
        await tn.rule(http, app, event=CLOSE, users=["ray"])
        assert (await step(http, app)).status_code == 200 and await tw.status(app, "Toronto rent") == "done"
        assert [h.status for h in await tn.history(app)] == ["FAILED"]
    finally:
        object.__setattr__(broken, "values", before)


async def test_a_step_is_raised_by_its_workflow_only(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        row = await uow.session.get(Ledger, app.ids["Ottawa"])
        with pytest.raises(ValueError, match="raised by the base"):
            notify(uow, EVENTS[0], row, number=1)
    assert RULES_READ and all(e.on is None and e.step for e in EVENTS)


def test_what_a_mail_may_not_tell_is_refused_when_declared(monkeypatch):
    with pytest.raises(ValueError, match="does not have"):
        workflow_events(tw.FLOW, happens={"open": "x"})
    for e in (*EVENTS, *TICKET_EVENTS):
        safe = {v.name for v in e.variables if v.safe_for_subject}
        assert safe == {"number", "from", "to", "date"}  # never what a person typed
    monkeypatch.setattr("uniops_base.notifications.flow_events.access_fields_of", lambda rt: {"status": 1})
    with pytest.raises(ValueError, match="may be denied status"):
        workflow_events(tw.FLOW)


# ── the state before ─────────────────────────────────────────────────────────
def before(op: str, value) -> dict:
    return {"field": BEFORE, "op": op, "value": value}


@pytest.mark.parametrize("node, answer", [
    (before("eq", "new"), True), (before("eq", "held"), False), (before("in", ["held", "new"]), True),
    ({"not": before("eq", "new")}, False), ({"not": before("eq", "held")}, True),
    ({"all": [before("eq", "new"), tn.eq("name", "A")]}, {"all": [tn.eq("name", "A")]}),
    ({"all": [before("eq", "held"), tn.eq("name", "A")]}, False),
    ({"any": [before("eq", "new"), tn.eq("name", "A")]}, True),
    ({"any": [before("eq", "held"), tn.eq("name", "A")]}, {"any": [tn.eq("name", "A")]}),
    ({"not": {"any": [before("eq", "held"), tn.eq("name", "A")]}}, {"not": {"any": [tn.eq("name", "A")]}}),
    ({"field": BEFORE, "op": "is_empty"}, False), (tn.eq("name", "A"), tn.eq("name", "A"))])
def test_the_state_before_is_answered_and_the_rest_is_left(node, answer):
    assert given(node, "new") == answer and type(given(node, "new")) is type(answer)


async def ticket(app, name: str, status: str) -> int:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        t = Ticket(name=name)
        uow.session.add(t)
        await uow.session.flush()
        if status != "new":
            await TICKETS.move(uow, t, "hold")
        await uow.commit()
        return t.id


async def shut(app, *ids: int) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for i in ids:
            await TICKETS.move(uow, await uow.session.get(Ticket, i, with_for_update=True), "shut")
        await uow.commit()
    await tn.settle(app)


async def test_a_check_asks_for_the_state_before_the_step(app, http):
    """Two tickets shut in one commit, from different states: each goes its own way; the state now is Shut for both."""
    r = await tn.rule(http, app, event="led.ticket.shut", steps=tn.check(
        "c", {"all": [before("eq", "held"), tn.eq("status", "shut")]}, tn.mail(app, "h", users=["ray"]),
        tn.mail(app, "n", users=["tom"])))
    assert "if State before is Held, and Status is Shut, send" in r["sentence"], r["sentence"]
    ids = [await ticket(app, "A", "held"), await ticket(app, "B", "new")]
    await tn.settle(app)
    await shut(app, *ids)
    assert [(h.record_id, h.people) for h in await tn.history(app)] == [(str(ids[0]), "Ray Reader"),
                                                                       (str(ids[1]), "Tom Toronto")]


async def test_the_state_before_is_offered_only_where_a_step_may_leave_several(app, http):
    o = {e["key"]: {f["name"]: f for f in e["fields"]}
         for e in (await http.get(f"{tn.RULES}/options", headers=who("ava"))).json()["events"]}
    f = o["led.ticket.shut"][BEFORE]
    assert [c["value"] for c in f["choices"]] == ["new", "held"] and f["ops"] == ["eq", "in"]
    assert BEFORE not in o["led.ticket.hold"] and BEFORE not in o[tn.CLOSED.key]  # one state; a plain change
    for event, value in (("led.ticket.hold", "new"), (tn.CLOSED.key, "new"), ("led.ticket.shut", "nowhere")):
        r = await http.post(tn.RULES, json={"event": event, "name": "x", "steps": tn.check(
            "c", before("eq", value), tn.mail(app, users=["ray"]))}, headers=who("ava"))
        assert r.status_code == 422 and [p["node"] for p in tn.problems(r)] == ["c"], (event, r.text)


async def test_try_takes_the_step_on_paper(app, http):
    """The record as it would be after the step, the state it has now as the state before; nothing is changed."""
    r = await tn.rule(http, app, event="led.ticket.shut", steps=tn.check(
        "c", {"all": [before("eq", "held"), tn.eq("status", "shut")]}, tn.mail(app, "h", users=["ray"])))
    held, new = await ticket(app, "A", "held"), await ticket(app, "B", "new")
    await tn.settle(app)

    async def tried(i: int):
        return await http.get(f"{tn.RULES}/{r['id']}/try", params={"record": i}, headers=who("ava"))
    ra, rb = await tried(held), await tried(new)
    assert (ra.status_code, rb.status_code) == (200, 200), (ra.text, rb.text)
    a, b = ra.json(), rb.json()
    assert a["told"] is True and a["path"][0]["lines"][0] == "State before is Held", a
    assert len(a["path"][0]["lines"]) == 2 and "status is Shut" in a["path"][0]["lines"][1], a
    assert b["told"] is False and b["path"][0]["lines"] == ["State before is New"], b
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        assert (await uow.session.get(Ticket, held)).status == "held"
    await shut(app, held)
    no = await tried(held)
    assert dr.code(no) == "notification.step_not_open" and "it is Shut" in no.text


# ── finding the record to try ────────────────────────────────────────────────
async def test_a_record_is_found_by_name_or_number_among_those_one_may_read(app, http):
    r = await tn.rule(http, app, event="led.ticket.shut", users=["ray"])
    a, b, c = await ticket(app, "Ali 100%", "held"), await ticket(app, "Ali 100%", "new"), await ticket(app, "Mona", "new")
    for login in ("tom", "nia"):
        await tn.give(app, login, tn.RULES_READ, tn.RULES_MANAGE)

    async def found(login: str, q: str, id: int = r["id"]) -> dict:
        got = await http.get(f"{tn.RULES}/{id}/records", params={"q": q}, headers=who(login))
        assert got.status_code == 200, got.text
        return got.json()

    def ids(x: dict) -> list[int]:
        return [int(i["id"]) for i in x["items"]]
    assert await found("ava", "ali") == {"by_name": True, "items": [  # one name, told apart
        {"id": str(a), "name": "Ali 100%", "hint": f"#{a} · Held"}, {"id": str(b), "name": "Ali 100%", "hint": f"#{b} · New"}]}
    assert ids(await found("ava", "")) == [a, b, c] and ids(await found("ava", f" {c} ")) == [c]
    assert ids(await found("ava", "0%")) == [a, b] and ids(await found("ava", "A_i")) == []  # as typed, no wildcard
    assert ids(await found("ava", "9" * 30)) == []
    assert ids(await found("tom", "ali")) == [a, b]  # admit: through NORTH
    assert await found("nia", "ali") == {"by_name": False, "items": []}  # no key of the record's
    ledger = await tn.rule(http, app, event=CLOSE, users=["ray"])
    assert await found("ava", "Ottawa", ledger["id"]) == {"by_name": False, "items": []}  # its type names no title
    plain = await tn.rule(http, app, event=tn.OPENED.key, users=["ray"])  # a type with neither data nor field rules
    assert [(await found(x, "Ontario", plain["id"]))["by_name"] for x in ("ava", "nia")] == [True, False]
    cut = await http.put(f"{tn.P}/identity/roles/{app.roles['reader']}/data-rules/led.ticket/read", headers=who("ava"),
                         json={"mode": "conditions", "condition": tn.eq("name", "Mona"), "reason": "test"})
    assert cut.status_code == 200, cut.text
    assert ids(await found("tom", "")) == [c]  # the data rules are on the search


@pytest.mark.parametrize("level", ["hidden", "masked"])
async def test_a_name_not_seen_whole_is_neither_shown_nor_searched(app, http, level):
    r = await tn.rule(http, app, event="led.ticket.shut", users=["ray"])
    await ticket(app, "Ali", "new")
    await tn.give(app, "tom", tn.RULES_READ, tn.RULES_MANAGE)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for key in ("reader", "r_tom"):
            uow.session.add(FieldAccessLevel(role_ref=await uow.session.scalar(
                select(Role.id).where(Role.key == key)), record_type="led.ticket", field="name", level=level))
        await uow.commit()
    got = {x: (await http.get(f"{tn.RULES}/{r['id']}/records", params={"q": "Ali"}, headers=who(x))).json()
           for x in ("tom", "ava")}
    assert got["tom"] == {"by_name": False, "items": []} and len(got["ava"]["items"]) == 1
