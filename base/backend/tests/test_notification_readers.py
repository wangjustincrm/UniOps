"""Who is told is who may read the record (#3): the record type's read key and its parents', and the person's data
rules, judged as the record's own read route judges them, in the change's transaction; a field the reader may not see
is left out of their mail, a sensitive one is masked; a rule's author must hold the read key of what it is about.
Each refusal has its admission beside it."""
from __future__ import annotations

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.email import FakeEmail
from uniops_base.identity.field_access import set_level
from uniops_base.identity.models import User, UserPermission
from uniops_base.notifications import RULES_MANAGE, RULES_READ, NotificationEvent, Variable
from uniops_base.notifications.events import shown, variant
from uniops_base.notifications.models import NO_RECIPIENT
from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_notifications import (
    MADE, RULES, Switches, build, close, give, history, mail, running, settle, to,
)

P, who, Ledger, T = dr.P, dr.who, dr.Ledger, dr.T

AMOUNTED = NotificationEvent(  # a variable that shows a field: the reader's level for it decides
    key="led.ledger.amounted", label="Ledger closed with its amount", happens="a ledger is closed", model=Ledger,
    on="updated", fields=("status",), when=lambda r: r.status == "done",
    values=lambda r: {"number": r.id, "name": r.name, "amount": r.amount},
    variables=(Variable("number", "Ledger number", True), Variable("name", "Name"),
               Variable("amount", "Amount", field="amount")),
    subject="Ledger {number} was closed", body="{name} was closed. Amount: {amount}.")


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in running(build(FakeEmail(), Switches(), events=(AMOUNTED,))):
        async with a.uow_factory(SYSTEM_ACTOR) as uow:  # Nia holds nothing; she has an address
            await uow.session.execute(sa.update(User).where(User.login == "nia").values(email="nia@co.example"))
            await uow.commit()
        yield a


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def rule(http, app, event: str = AMOUNTED.key, login: str = "ava", **kw):
    return await http.post(RULES, json={"event": event, "name": "Closed", "steps": mail(app, **kw)}, headers=who(login))


async def bodies(app) -> dict[str, str]:
    return {a: m.body_text for m in app.mail.sent for a in m.to}


# ── the read key ─────────────────────────────────────────────────────────────
async def test_a_person_without_the_read_key_is_not_told_and_one_with_it_is(app, http):
    assert (await rule(http, app, users=["ray", "nia"])).status_code == 201
    await close(app)
    assert to(app) == [("ray@co.example",)]  # admit: Ray reads ledgers; deny: Nia does not
    assert "nia" not in str([(h.people, h.external) for h in await history(app)])


async def test_a_rule_whose_people_may_not_read_the_record_tells_nobody_and_says_so(app, http):
    assert (await rule(http, app, users=["nia"])).status_code == 201
    await close(app)
    rows = await history(app)
    assert to(app) == [] and [h.status for h in rows] == [NO_RECIPIENT]
    assert rows[0].detail == "Nobody to tell: no active person with an e-mail address"


# ── the data rules, as the read route ─────────────────────────────────────────
async def test_the_data_rules_decide_as_the_read_route_does(app, http):
    only = {"field": "name", "op": "eq", "value": "Ottawa"}
    assert (await dr.set_cell(http, app, "ava", "conditions", only)).status_code == 200  # the reader role: Ottawa only
    assert await dr.ids_of(http, "ray") == [app.ids["Ottawa"]]  # what Ray's own list reads
    assert (await rule(http, app, users=["ray", "wes"])).status_code == 201
    await close(app)  # Toronto rent
    assert to(app) == [("wes@co.example",)]  # deny: Ray may not read it, Wes may
    app.mail.sent.clear()
    await close(app, "Ottawa")
    assert to(app) == [("ray@co.example", "wes@co.example")]  # admit: both read Ottawa


async def test_a_record_made_in_the_change_counts_for_whoever_may_read_it(app, http):
    r = await http.post(RULES, json={"event": MADE.key, "name": "Made", "steps": mail(app, users=["ray", "nia"])},
                        headers=who("ava"))
    assert r.status_code == 201, r.text
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # not committed while the rule is applied
        uow.session.add(Ledger(name="Brand new", status="open"))
        await uow.commit()
    await settle(app)
    assert to(app) == [("ray@co.example",)]


async def test_try_says_the_same_as_the_mail(app, http):
    one = (await rule(http, app, users=["ray", "nia"])).json()
    got = await http.get(f"{RULES}/{one['id']}/try", params={"record": app.ids["Toronto rent"]}, headers=who("ava"))
    assert got.status_code == 200, got.text
    assert [p["people"] for p in got.json()["path"] if p["kind"] == "action"] == [["Ray Reader"]]


# ── what each reader's mail says ──────────────────────────────────────────────
async def test_a_field_hidden_from_a_reader_is_left_out_of_their_mail_only(app, http):
    async with app.uow_factory(Actor(app.users["ava"], "ava")) as uow:
        assert await set_level(uow.session, uow.actor, "role", app.roles["reader"], T, "amount", "hidden")
        await uow.commit()
    assert (await rule(http, app, users=["ray", "wes"])).status_code == 201
    await close(app)
    got = await bodies(app)
    assert "Amount: —." in got["ray@co.example"] and "100" not in got["ray@co.example"]  # deny: hidden from Ray
    assert "Amount: 100." in got["wes@co.example"]                                       # admit: Wes sees it
    assert len(app.mail.sent) == 2  # two readers who see different fields: a mail each


async def test_readers_who_see_the_same_fields_share_a_mail(app, http):
    assert (await rule(http, app, users=["ray", "wes"])).status_code == 201
    await close(app)
    assert to(app) == [("ray@co.example", "wes@co.example")]
    assert "Amount: 100." in app.mail.sent[0].body_text


def test_a_sensitive_field_is_masked_for_every_reader_and_a_hidden_one_left_out():
    from tests.test_record_print import Case
    ev = NotificationEvent(key="pr.case.x", label="X", happens="x", model=Case, subject="A case",
                           variables=(Variable("phone", "Phone", field="phone"), Variable("name", "Name")),
                           body="{name}: {phone}")
    assert shown(ev, {"phone": "416-555-0123", "name": "Ann"}, {}) == {"phone": "••• ••• 0123", "name": "Ann"}
    assert shown(ev, {"phone": "416-555-0123", "name": "Ann"}, {"phone": "hidden"})["phone"] is None
    assert variant(ev, {"phone": "hidden"}) == ("phone",) and variant(ev, {}) == ()


def test_a_variable_names_a_column_of_the_record():
    with pytest.raises(ValueError, match="not columns"):
        NotificationEvent(key="led.y", label="Y", happens="y", model=Ledger, subject="Y", body="{a}",
                          variables=(Variable("a", "A", field="nope"),))


# ── the rule's author ─────────────────────────────────────────────────────────
async def test_a_rule_s_author_must_read_what_it_is_about(app, http):
    await give(app, "nia", RULES_READ, RULES_MANAGE)  # may change rules, may not read ledgers
    r = await rule(http, app, users=["ray"], login="nia")
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == "led.read"  # deny
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        nia = await uow.session.scalar(select(User).where(User.login == "nia"))
        uow.session.add(UserPermission(user_ref=nia.id, permission_key="led.read"))
        await uow.commit()
    assert (await rule(http, app, users=["ray"], login="nia")).status_code == 201  # admit


async def test_changing_a_rule_s_steps_also_needs_the_read_key(app, http):
    one = (await rule(http, app, users=["ray"])).json()
    await give(app, "nia", RULES_READ, RULES_MANAGE)
    url = f"{RULES}/{one['id']}"
    version = (await http.get(url, headers=who("ava"))).json()["version"]
    body = {"steps": mail(app, users=["wes"])}
    r = await http.put(url, params={"version": version}, json=body, headers=who("nia"))
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == "led.read"  # deny
    r = await http.put(url, params={"version": version}, json={"name": "Renamed"}, headers=who("nia"))
    assert r.status_code == 200, r.text  # admit: a new name tells nobody anything new
