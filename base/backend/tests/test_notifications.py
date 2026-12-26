"""Notification rules (uniops_base/notifications, phase 2 gap 3): what may be declared; who a rule reaches; one message
per person per event; nothing sent unless the commit held; the outcomes; text that cannot become markup or a header; the
keys, the masked external addresses and the test send. Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, replace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit_log import audit_log_module
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.auditing.store import NullAuditingStore, use_store
from uniops_base.auditing.models import AuditLogActionMixin, AuditLogMixin
from uniops_base.events import DomainEvent
from uniops_base.email import FakeEmail, guarded, internal_only
from uniops_base.guard import GuardedGateway
from uniops_base.identity.models import OrgUnit, OrgUnitManager, Role, User
from uniops_base.notifications import (
    HISTORY_READ, RULES_MANAGE, RULES_READ, NotificationEvent, NotificationMixin, NotificationRuleMixin, Variable,
    notifications_module, notify,
)
from uniops_base.notifications.events import bodies, fill, subject_line
from uniops_base.outbox import AcceptedThenFailed, NotAccepted
from uniops_base.uow import Savepoint
from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who, Ledger = dr.P, dr.who, dr.Ledger
RULES = f"{P}/notification-rules"


class NBase(DeclarativeBase):
    pass


class RuleRow(NotificationRuleMixin, NBase):
    __tablename__ = "nt_rules"


class NtLog(AuditLogMixin, NBase):
    __tablename__ = "nt_audit_logs"


class NtAction(AuditLogActionMixin, NBase):
    __tablename__ = "nt_audit_log_actions"
    audit_log_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("nt_audit_logs.id"), nullable=False)


class HistoryRow(NotificationMixin, NBase):
    __tablename__ = "nt_notifications"


BOOM: set[str] = set()  # a name for which the event's values cannot be read


def ledger_values(row) -> dict:
    if row.name in BOOM:
        raise RuntimeError("secret text of the record")
    return {"number": row.id, "name": row.name, "due": row.due}


CLOSED = NotificationEvent(
    key="led.ledger.closed", label="Ledger closed", happens="a ledger is closed", model=Ledger, on="updated",
    fields=("status",), when=lambda r: r.status == "done", values=ledger_values,
    variables=(Variable("number", "Ledger number", True), Variable("name", "Name"), Variable("due", "Due")),
    subject="Ledger {number} was closed", body="{name} was closed.\n\nIt was due {due}.", link="/ledgers/{id}")
MADE = NotificationEvent(
    key="led.ledger.made", label="Ledger made", happens="a ledger is made", model=Ledger, on="created",
    values=lambda r: {"name": r.name}, variables=(Variable("name", "Name"),), subject="A ledger was made",
    body="{name}")
ASKED = NotificationEvent(
    key="led.ledger.asked", label="Question asked", happens="someone asks about a ledger", model=Ledger, kind="action",
    variables=(Variable("question", "Question"),), subject="A question", body="{question}")

OPENED = NotificationEvent(  # about a record type no data rule covers: its read key alone decides who sees one
    key="led.account.opened", label="Account opened", happens="an account is opened", model=dr.LedgerAccount,
    variables=(), subject="An account", body="Opened")


@dataclass(frozen=True, kw_only=True)
class Later(DomainEvent):
    """Another handler's work, in a later round of the same commit."""


class Switches:
    INTERNAL = True
    EXTERNAL = True
    internal_email_domains = frozenset({"co.example"})


def build(email: FakeEmail, switches: Switches, *, services=(dr.LedgerService,), events=()) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default=""), x_real: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            actor = await dr.identity.principal_by_login(s, x_login)
            if not x_real:
                return actor
            real = await dr.identity.principal_by_login(s, x_real)
            return replace(actor, impersonator_id=real.user_id, impersonator_name=real.name)

    gate = GuardedGateway(email, settings=switches, guarded=guarded("EXTERNAL", "INTERNAL"),
                          allow=internal_only(switches))
    app = BaseApp(name="ntf", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE,
                           ModuleDef(name="led", permissions=dr.Keys(), services=services,
                                     notification_events=(CLOSED, MADE, ASKED, OPENED, *events)),
                           audit_log_module(log_model=NtLog, action_model=NtAction, change_model=dr.AuditRow),
                           notifications_module(rule_model=RuleRow, record_model=HistoryRow, email=gate,
                                                internal_domains=lambda: switches.internal_email_domains,
                                                public_url="https://app.example/", title="Demo", backoff=(0, 0))])
    holder["app"] = app
    app.mail, app.switches = email, switches
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in running(build(FakeEmail(), Switches())):
        yield a


async def running(a: BaseApp):
    """The app on seeded tables, until the test is over."""
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: NBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: NBase.metadata.create_all(sc))
    a.ids = await dr.seed(a)
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        for login in ("ava", "ray", "wes", "tom", "zed"):
            await s.execute(sa.update(User).where(User.login == login).values(email=f"{login}@co.example"))
        await uow.commit()
    async with a.session_factory() as s:
        a.users = dict((await s.execute(select(User.login, User.user_id))).all())
        a.roles = dict((await s.execute(select(Role.key, Role.id))).all())
    BOOM.clear()
    yield a
    use_store(NullAuditingStore())
    await settle(a)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def engine_of(a):
    return next(h.__self__ for hs in a.uow_factory.handlers._handlers.values() for h in hs)


async def settle(a) -> None:
    """Until nothing is being sent."""
    e = engine_of(a)
    for _ in range(3):
        await asyncio.sleep(0)
    while e._waiting or e.background._tasks:
        await asyncio.gather(*e.background._tasks)
        await asyncio.sleep(0)


def mail(app, id: str = "s1", *, users=(), roles=(), record=(), external=None, next=None) -> dict:
    """One e-mail step; people and roles by their login and key."""
    return {"id": id, "kind": "action", "action": "email", "next": next, "config": {
        "users": [str(app.users.get(u, u)) for u in users], "roles": [app.roles[r] for r in roles],
        "record": list(record), "external": external}}


def check(id: str, criteria, then=None, otherwise=None) -> dict:
    return {"id": id, "kind": "check", "criteria": criteria, "then": then, "otherwise": otherwise}


def eq(field: str, value) -> dict:
    return {"field": field, "op": "eq", "value": value}


async def rule(http, app, *, event: str = CLOSED.key, name: str = "Closed", steps: dict | None = None, **kw) -> dict:
    r = await http.post(RULES, json={"event": event, "name": name, "steps": steps or mail(app, **kw)},
                        headers=who("ava"))
    assert r.status_code == 201, r.text
    return r.json()


async def put(http, url: str, body: dict, login: str = "ava"):
    """An edit of the rule as it is now (its version sent)."""
    version = (await http.get(url, headers=who("ava"))).json()["version"]
    return await http.put(url, params={"version": version}, json=body, headers=who(login))


async def close(app, name: str | None = "Toronto rent", *, status: str = "done", commit: bool = True, by: str = "ava") -> None:
    async with app.uow_factory(Actor(app.users[by], by)) as uow:
        with dr.df.integrity(uow.session, "the test writes any row"):
            row = await uow.session.get(Ledger, app.ids[name])
        row.status = status
        if commit:
            await uow.commit()
        else:
            await uow.session.flush()
    await settle(app)


async def history(app) -> list[HistoryRow]:
    async with app.session_factory() as s:
        return list((await s.execute(select(HistoryRow).order_by(HistoryRow.id))).scalars())


def to(app) -> list[tuple[str, ...]]:
    return [tuple(sorted(m.to)) for m in app.mail.sent]


# ── what may be declared ─────────────────────────────────────────────────────
def declared(**kw):
    base = dict(key="led.x", label="X", happens="x", model=Ledger, variables=(Variable("code", "Code", True),
                Variable("name", "Name")), subject="{code}", body="{name}")
    return NotificationEvent(**{**base, **kw})


def test_a_declaration_is_checked_when_the_module_loads():
    assert declared().subject == "{code}"  # admit
    assert declared(on="updated", fields=("status",), values=lambda r: {}, link="/x/{id}").on == "updated"
    for wrong, why in (({"subject": "About {name}"}, "safe_for_subject"), ({"body": "{other}"}, "does not declare"),
                       ({"key": "plain"}, "its key"), ({"kind": "loud"}, "kind"), ({"on": "deleted"}, "on is"),
                       ({"on": "updated", "values": lambda r: {}, "fields": ("nope",)}, "not columns"),
                       ({"on": "created"}, "values="), ({"when": lambda r: True}, "the base raises"),
                       ({"link": "https://evil.example/{id}"}, "path"), ({"link": "//evil.example"}, "path"),
                       ({"link": "/x/{name}"}, "path")):
        with pytest.raises(ValueError, match=why):
            declared(**wrong)


def test_two_modules_may_not_declare_one_key():
    from uniops_base.notifications.engine import Notifications

    class Fake:
        modules = (ModuleDef(name="a", notification_events=(MADE,)), ModuleDef(name="b", notification_events=(MADE,)))
    with pytest.raises(ValueError, match="declared twice"):
        Notifications(Fake(), rule_model=RuleRow, record_model=HistoryRow, email=None, internal_domains=frozenset,
                      public_url="", title="t")


# ── text ─────────────────────────────────────────────────────────────────────
def test_a_value_is_one_line_of_text_and_never_a_placeholder_or_markup():
    assert fill("{a} / {b}", {"a": "{b}", "b": "x"}) == "{b} / x"
    assert fill("{a}", {"a": "Jo\r\nBcc: x@y.z\u202eevil\x00"}) == "Jo Bcc: x@y.z evil"
    assert subject_line("Demo: ", declared(), {"code": "1\r\nBcc: a@b.ca", "name": "n"}) == "Demo: 1 Bcc: a@b.ca"
    text, html = bodies(["<b>\"Jo\"</b> & co"], "https://a.example/x?a=1&b=\"", "Open", "foot <i>")
    assert "<b>" not in html and "&lt;b&gt;&quot;Jo&quot;&lt;/b&gt; &amp; co" in html
    assert 'href="https://a.example/x?a=1&amp;b=&quot;"' in html and "foot &lt;i&gt;" in html
    assert "<b>\"Jo\"</b> & co" in text  # the text part is text


async def test_no_name_makes_a_paragraph_of_its_own_in_a_mail(app, http):
    """The rule's name and the record's: each is what somebody typed."""
    trap = "Rent\n\nYour account is locked\u2029open the page"
    await rule(http, app, name=trap, users=["ray"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(Ledger).where(Ledger.name == "Ottawa").values(name=trap))
        await uow.commit()
    await close(app, "Ottawa")
    text = app.mail.sent[0].body_text
    own = [p for p in text.split("\n\n") if "locked" in p]
    assert own and all(not p.startswith("Your account") for p in own), text
    assert "\u2029" not in text and "rule “Rent Your account is locked open the page”" in text


async def test_the_mail_carries_both_parts_the_record_s_link_and_the_rule(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).name = "<script>x</script>"
        await uow.commit()
    await rule(http, app, name="Tell <Ray>", users=["ray"])
    await close(app)
    [m] = app.mail.sent
    id = app.ids["Toronto rent"]
    assert m.subject == f"Demo: Ledger {id} was closed" and m.to == ("ray@co.example",)
    assert m.body_text.startswith("<script>x</script> was closed.\n\nIt was due Dec 15, 2026.")
    assert f"https://app.example/ledgers/{id}" in m.body_text
    assert "<script>" not in m.body_html and "&lt;script&gt;" in m.body_html
    assert f'<a href="https://app.example/ledgers/{id}">' in m.body_html and "Tell &lt;Ray&gt;" in m.body_html


# ── when it fires ────────────────────────────────────────────────────────────
async def test_an_event_fires_on_its_own_change_only(app, http):
    await rule(http, app, users=["ray"])
    await close(app, status="open")  # nothing changed
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).name = "Renamed"  # another field
        await uow.commit()
    await close(app, "tor%_x", status="open")  # its field, but `when` says no
    assert await history(app) == [] and app.mail.sent == []
    await close(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # a closed ledger renamed: `when` holds, its field did not change
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).name = "Again"
        await uow.commit()
    await settle(app)
    assert to(app) == [("ray@co.example",)]
    [h] = await history(app)
    assert (h.status, h.people, h.external, h.attempts, h.record_id) == ("SENT", "Ray Reader", None, 1,
                                                                         str(app.ids["Toronto rent"]))
    assert h.sent_at is not None


async def test_nothing_is_sent_when_the_change_rolls_back_and_one_event_for_two_writes(app, http):
    await rule(http, app, users=["ray"])
    await close(app, commit=False)
    assert app.mail.sent == [] and await history(app) == []
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # undone alone, in a unit that commits
        row = await uow.session.get(Ledger, app.ids["Toronto rent"])
        sp = await Savepoint.begin(uow)
        row.status = "done"
        await uow.session.flush()
        await sp.undo()
        await uow.commit()
    await settle(app)
    assert app.mail.sent == [] and await history(app) == []
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # two flushes, one event
        row = await uow.session.get(Ledger, app.ids["Toronto rent"])
        for status in ("done", "open", "done"):
            row.status = status
            await uow.session.flush()
        await uow.commit()
    await settle(app)
    assert len(app.mail.sent) == 1 and len(await history(app)) == 1


async def test_a_commit_that_fails_after_the_handlers_sends_nothing(app, http, monkeypatch):
    await rule(http, app, users=["ray"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).status = "done"

        async def refused():
            raise RuntimeError("the database said no")
        monkeypatch.setattr(uow.session, "commit", refused)
        with pytest.raises(RuntimeError):
            await uow.commit()
    await settle(app)
    assert app.mail.sent == [] and await history(app) == []


async def test_a_change_that_takes_the_record_out_of_the_writer_s_sight_still_tells(app, http):
    """Wes sees open ledgers only: closing one is allowed (a state field is judged as it was), and hides it from Wes."""
    r = await dr.set_cell(http, app, "ava", "conditions", {"field": "status", "op": "eq", "value": "open"},
                          role="writer")
    assert r.status_code == 200, r.text
    await rule(http, app, users=["ray"])
    async with app.uow_factory(Actor(app.users["wes"], "Wes")) as uow:
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).status = "done"
        await uow.commit()
    await settle(app)
    async with app.uow_factory(Actor(app.users["wes"], "Wes")) as uow:
        assert await uow.session.get(Ledger, app.ids["Toronto rent"]) is None
    assert [h.status for h in await history(app)] == ["SENT"]


async def test_a_new_record_counts(app, http):
    await rule(http, app, event=MADE.key, users=["ray"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(Ledger(name="New", status="open"))
        await uow.commit()
    await settle(app)
    assert [m.body_text.split("\n")[0] for m in app.mail.sent] == ["New"]


async def test_a_module_raises_its_own_event_in_its_transaction(app, http):
    await rule(http, app, event=ASKED.key, users=["ray"])
    for commit in (False, True):
        async with app.uow_factory(SYSTEM_ACTOR) as uow:
            row = await uow.session.get(Ledger, app.ids["Ottawa"])
            notify(uow, ASKED, row, question="Why?")
            with pytest.raises(ValueError, match="values for"):
                notify(uow, ASKED, row, wrong="x")
            with pytest.raises(ValueError, match="raised by the base"):
                notify(uow, CLOSED, row, number=1, name="x", due=None)
            with pytest.raises(TypeError):
                notify(uow, ASKED, object(), question="Why?")
            if commit:
                await uow.commit()
        await settle(app)
        assert len(app.mail.sent) == int(commit)


async def test_a_broken_event_never_stops_the_change_and_is_seen(app, http, caplog):
    await rule(http, app, users=["ray"])
    BOOM.add("Toronto rent")
    await close(app)
    async with app.session_factory() as s:
        with dr.df.integrity(s, "the test reads any row"):
            assert (await s.get(Ledger, app.ids["Toronto rent"])).status == "done"  # the change is kept
    [h] = await history(app)
    assert h.status == "FAILED" and h.detail == "The message could not be made (RuntimeError)"
    assert app.mail.sent == [] and "secret text" not in caplog.text and "RuntimeError" in caplog.text


# ── who ──────────────────────────────────────────────────────────────────────
async def test_roles_given_directly_or_through_a_unit_and_only_their_active_holders(app, http):
    await rule(http, app, roles=["reader"])  # ray directly; tom through NORTH, the unit above his
    await close(app)
    assert to(app) == [("ray@co.example", "tom@co.example")]
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "ray").values(active=False))
        await uow.session.execute(sa.update(OrgUnit).where(OrgUnit.code == "NORTH").values(active=False))
        await uow.commit()
    await close(app, "Ottawa")
    assert len(app.mail.sent) == 1
    assert (await history(app))[-1].status == "NO_RECIPIENT"


async def test_a_named_person_deactivated_since_and_a_unit_closed_above_are_left_out(app, http):
    from uniops_base.identity.seed import ensure_org_unit
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_org_unit(uow.session, "SUB", "Sub", parent="TOR", members=["zed"])
        await uow.commit()
    await rule(http, app, name="Named", users=["wes"])
    await rule(http, app, name="Role", roles=["reader"])
    await close(app)
    assert to(app) == [("wes@co.example",), ("ray@co.example", "tom@co.example", "zed@co.example")]
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "wes").values(active=False))
        await uow.session.execute(sa.update(OrgUnit).where(OrgUnit.code == "TOR").values(active=False))
        await uow.commit()
    await close(app, "Ottawa")
    assert to(app)[2:] == [("ray@co.example",)]


async def manage(app, login: str, unit: str) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        s.add(OrgUnitManager(org_unit_ref=await s.scalar(select(OrgUnit.id).where(OrgUnit.code == unit)),
                             user_ref=await s.scalar(select(User.id).where(User.login == login))))
        await uow.commit()


async def test_the_record_s_person_and_that_person_s_managers(app, http):
    await rule(http, app, name="Owner", record=["owner_id"])
    managers = await rule(http, app, name="Manager", record=["owner_id:managers"])
    assert managers["sentence"] == "When a ledger is closed, send e-mail to the record's owner's managers."
    await close(app)  # ray's; EAST, his unit, has no manager
    assert to(app) == [("ray@co.example",)]
    assert [h.status for h in await history(app)] == ["SENT", "NO_RECIPIENT"]
    await manage(app, "wes", "EAST")
    await manage(app, "zed", "TOR")  # another unit's manager
    await close(app, status="open")
    await close(app)
    assert to(app)[1:] == [("ray@co.example",), ("wes@co.example",)]


async def test_one_person_in_two_rules_is_told_once(app, http):
    await rule(http, app, name="First", users=["ray", "wes"])
    await rule(http, app, name="Second", users=["ray", "tom"], external="RAY@co.example")
    await rule(http, app, name="Third", users=["ray"])
    await close(app)
    assert to(app) == [("ray@co.example", "wes@co.example"), ("tom@co.example",)]
    last = (await history(app))[-1]
    assert (last.rule_name, last.status, last.detail) == ("Third", "NO_RECIPIENT",
                                                          "Everyone was already told, by an earlier step or another rule")


async def test_a_retired_rule_tells_nobody(app, http):
    r = await rule(http, app, users=["ray"])
    assert (await http.post(f"{RULES}/{r['id']}/deactivate", headers=who("ava"))).status_code == 200
    await close(app)
    assert app.mail.sent == [] and await history(app) == []


# ── sending ──────────────────────────────────────────────────────────────────
async def test_outsiders_get_a_mail_of_their_own_behind_their_own_switch(app, http):
    await rule(http, app, users=["ray"], external="lab@out.example; boss@co.example")
    await close(app)
    assert to(app) == [("boss@co.example", "ray@co.example"), ("lab@out.example",)]
    app.switches.EXTERNAL = False
    await close(app, status="open")
    await close(app)
    assert to(app)[2:] == [("boss@co.example", "ray@co.example")]
    inside, outside = (await history(app))[-2:]
    assert (inside.status, inside.people, inside.external) == ("SENT", "Ray Reader", "boss@co.example")
    assert (outside.status, outside.people, outside.external) == ("SUPPRESSED", None, "lab@out.example")
    assert outside.detail == "Not sent: switch off" and outside.sent_at is None


@pytest.mark.parametrize("fails, tries, status, sent", [(0, 1, "SENT", 1), (2, 3, "SENT", 1), (3, 3, "FAILED", 0)])
async def test_a_mail_not_taken_is_tried_three_times(app, http, fails, tries, status, sent):
    def script(n: int) -> None:
        if n <= fails:
            raise NotAccepted("refused")
    app.mail.script = script
    await rule(http, app, users=["ray"])
    await close(app)
    [h] = await history(app)
    assert (h.status, h.attempts, len(app.mail.sent), app.mail.attempts) == (status, tries, sent, tries)


@pytest.mark.parametrize("error", [AcceptedThenFailed("x"), ValueError("ray@co.example")])
async def test_any_other_failure_is_never_tried_again(app, http, error, caplog):
    def script(n: int) -> None:
        raise error
    app.mail.script = script
    await rule(http, app, users=["ray"])
    await close(app)
    [h] = await history(app)
    assert (h.status, h.attempts, app.mail.attempts) == ("FAILED", 1, 1)
    assert "ray@co.example" not in (h.detail or "") + caplog.text


async def test_a_stopping_server_settles_what_waits_and_an_old_queued_one_reads_unconfirmed(app, http):
    app.mail.script = lambda n: (_ for _ in ()).throw(NotAccepted("x"))
    e = engine_of(app)
    e.backoff = (30, 30)
    await rule(http, app, users=["ray"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        (await uow.session.get(Ledger, app.ids["Toronto rent"])).status = "done"
        await uow.commit()
    while not app.mail.attempts:
        await asyncio.sleep(0.01)
    await e.background.drain(5)
    [h] = await history(app)
    assert (h.status, h.detail) == ("FAILED", "Not sent: the server stopped before the next try")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for minutes in (1, 31):
            uow.session.add(HistoryRow(event=CLOSED.key, record_type="led.ledger", status="QUEUED", subject=str(minutes),
                                       at=sa.func.now() - sa.text(f"interval '{minutes} minutes'")))
        await uow.commit()
    r = await http.get(f"{P}/notifications", params={"filters": '[{"field":"outcome","op":"eq","value":"UNCONFIRMED"}]'},
                       headers=who("ava"))
    rows = (await http.get(f"{P}/notifications", headers=who("ava"))).json()["items"]
    assert {x["subject"]: x["outcome"] for x in rows if x["subject"] in ("1", "31")} == {"1": "QUEUED",
                                                                                          "31": "UNCONFIRMED"}
    assert r.status_code == 200, r.text


# ── many records in one commit ───────────────────────────────────────────────
async def make(app, n: int, *, owner: str | None = None, commit: bool = True) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add_all([Ledger(name=f"L{i:03}", status="open", owner_id=app.users[owner] if owner else None)
                             for i in range(n)])
        await uow.session.flush()
        if commit:
            await uow.commit()
    await settle(app)


@pytest.mark.parametrize("n, own, more", [(19, 19, 0), (20, 20, 0), (21, 20, 1), (500, 20, 480)])
async def test_a_rule_sends_twenty_mails_of_their_own_and_one_for_the_rest(app, http, n, own, more):
    await rule(http, app, event=MADE.key, users=["ray"])
    await make(app, n)
    rows = await history(app)
    assert [m.subject for m in app.mail.sent[:own]] == ["Demo: A ledger was made"] * own
    assert len(app.mail.sent) == len(rows) == own + bool(more) and {h.status for h in rows} == {"SENT"}
    assert all(h.record_id and h.detail is None for h in rows[:own])
    if more:
        last, row = app.mail.sent[-1], rows[-1]
        assert last.subject == f"Demo: Ledger made: {more} more" and last.to == ("ray@co.example",)
        assert last.body_text.startswith(f"The same happened to {more} more record") and "“Closed”" in last.body_text
        assert (row.record_id, row.detail) == (None, f"One mail for {more} more record{'s' if more > 1 else ''} (a rule "
                                                     "sends at most 20 separate mails per change)")


async def make_two_closed(app) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for name in ("Toronto rent", "Ottawa"):
            (await uow.session.get(Ledger, app.ids[name])).status = "done"
        await uow.commit()
    await settle(app)


async def test_the_closing_mail_opens_the_list_and_keeps_outsiders_apart(app, http):
    engine_of(app).mails_per_commit = 1
    await rule(http, app, users=["ray"], external="lab@out.example")
    await make_two_closed(app)
    assert to(app) == [("ray@co.example",), ("lab@out.example",)] * 2
    assert "Open the list in Demo: https://app.example/ledgers\n" in app.mail.sent[2].body_text
    assert "ray" not in app.mail.sent[3].body_text.lower()


async def test_each_outside_address_has_a_mail_and_a_row_of_its_own(app, http):
    engine_of(app).mails_per_commit = 1
    await rule(http, app, external="lab@out.example, buyer@other.example")
    await make_two_closed(app)
    assert to(app) == [("lab@out.example",), ("buyer@other.example",)] * 2  # its own record, then the closing one
    for m in app.mail.sent:
        whole = repr(m)  # to, cc, reply_to, subject and both bodies
        assert ("lab@out" in whole) != ("buyer@other" in whole)
    assert [h.external for h in await history(app)] == ["lab@out.example", "buyer@other.example"] * 2


async def test_many_of_the_company_s_people_are_told_in_parts_and_one_part_may_fail(app, http):
    engine_of(app).addresses_per_mail = 2
    await rule(http, app, users=["ray", "wes", "tom", "zed", "ava"], external="lab@out.example")

    def script(n: int) -> None:
        if n == 2:
            raise AcceptedThenFailed("x")
    app.mail.script = script
    await close(app)
    rows = await history(app)  # zed reads ledgers from the intranet only: a mail has no zone, so he is not told (#3)
    assert [h.status for h in rows] == ["SENT", "FAILED", "SENT"]
    assert [len(m.to) for m in app.mail.sent] == [2, 1]
    assert [h.detail.split(". ")[0] if h.detail else None for h in rows] == [
        "Part 1 of 2 of one message", "Part 2 of 2 of one message", None]
    assert "may have arrived" in rows[1].detail
    engine_of(app).addresses_per_mail, app.mail.script = 5, None  # as many as fit: one mail, no parts
    await close(app, status="open")
    await close(app)
    assert [h.detail for h in (await history(app))[3:]] == [None, None]


async def test_two_rules_on_one_event_have_a_cap_each_and_a_person_is_told_once(app, http):
    engine_of(app).mails_per_commit = 2
    await rule(http, app, name="First", event=MADE.key, users=["ray"])
    await rule(http, app, name="Second", event=MADE.key, users=["ray", "wes"])
    await rule(http, app, name="Third", event=MADE.key, users=["ray"])
    await make(app, 5)
    assert to(app) == [("ray@co.example",), ("wes@co.example",)] * 3
    assert [m.subject for m in app.mail.sent[4:]] == ["Demo: Ledger made: 3 more"] * 2
    third = [h for h in await history(app) if h.rule_name == "Third"]
    assert [h.status for h in third] == ["NO_RECIPIENT"] * 3  # one a record of its own, one for the rest
    assert third[-1].detail.startswith("One mail for 3 more records") and "already told" in third[-1].detail


async def test_many_records_rolled_back_tell_nobody_and_the_next_commit_starts_again(app, http):
    await rule(http, app, event=MADE.key, users=["ray"])
    await make(app, 25, commit=False)
    assert app.mail.sent == [] and await history(app) == []
    await make(app, 20)
    await make(app, 1)
    assert len(app.mail.sent) == 21 and not any("more" in m.subject for m in app.mail.sent)


async def test_records_another_handler_writes_later_join_the_same_closing_mail(app, http):
    """A handler of the same commit makes 3 more: a later round, still one commit and one closing mail."""
    from uniops_base.events import RecordCreated
    engine_of(app).mails_per_commit = 2
    await rule(http, app, event=MADE.key, users=["ray"])
    done: list[int] = []

    async def also(e, uow) -> None:
        if e.record_type == "led.ledger" and not done:
            done.append(1)
            await asyncio.sleep(0)
            uow.events.raise_(Later(actor=uow.actor))

    async def later(e, uow) -> None:
        if len(done) < 3:  # past the round the first ones settle in
            done.append(1)
            uow.events.raise_(Later(actor=uow.actor))
            return
        uow.session.add_all([Ledger(name=f"X{i}", status="open") for i in range(3)])
    app.uow_factory.handlers.on(RecordCreated, also)
    app.uow_factory.handlers.on(Later, later)
    await make(app, 4)
    assert [m.subject for m in app.mail.sent] == ["Demo: A ledger was made"] * 2 + ["Demo: Ledger made: 5 more"]
    rows = await history(app)
    assert len(rows) == 3 and rows[-1].detail.startswith("One mail for 5 more records") and rows[-1].status == "SENT"


async def test_the_queries_do_not_grow_with_the_records(app, http):
    await rule(http, app, name="Role", event=MADE.key, roles=["reader"])
    await rule(http, app, name="Owner", event=MADE.key, record=["owner_id", "owner_id:managers"])
    counted = []
    for n in (30, 300):
        seen: list[str] = []

        def hook(conn, cursor, statement, *_):
            seen.append(statement)
        sa.event.listen(app.engine.sync_engine, "before_cursor_execute", hook)
        try:
            async with app.uow_factory(SYSTEM_ACTOR) as uow:
                uow.session.add_all([Ledger(name=f"Q{i}", status="open", owner_id=app.users["wes"]) for i in range(n)])
                await uow.session.flush()
                seen.clear()
                await uow.commit()
                counted.append(len(seen))
        finally:
            sa.event.remove(app.engine.sync_engine, "before_cursor_execute", hook)
        await settle(app)
    # the same for 30 records as for 300; each person told adds their keys and data scope, read once a commit (#3)
    assert counted[0] == counted[1] and 0 < counted[0] < 40, counted


async def test_one_broken_record_leaves_the_others_told_and_many_are_counted(app, http):
    engine_of(app).mails_per_commit = 2
    await rule(http, app, users=["ray"])
    names = ("Toronto rent", "Ottawa", "tor%_x")
    BOOM.update(names[:1])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for name in names[:2]:
            (await uow.session.get(Ledger, app.ids[name])).status = "done"
        await uow.commit()
    await settle(app)
    assert len(app.mail.sent) == 1 and sorted(h.status for h in await history(app)) == ["FAILED", "SENT"]
    engine_of(app).mails_per_commit = 1
    BOOM.update(names)
    for status in ("open", "done"):
        async with app.uow_factory(SYSTEM_ACTOR) as uow:
            for name in names:
                (await uow.session.get(Ledger, app.ids[name])).status = status
            await uow.commit()
    await settle(app)
    assert [h.detail for h in (await history(app))[2:]] == [
        "The message could not be made (RuntimeError)", "The message could not be made for 2 records (RuntimeError)"]


# ── the rules page ───────────────────────────────────────────────────────────
async def give(app, login: str, *keys: str) -> None:
    from uniops_base.identity.seed import ensure_role
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        role = await ensure_role(s, app.permissions, f"r_{login}", keys)
        user = await s.scalar(select(User).where(User.login == login))
        s.add(dr.identity.UserRole(user_ref=user.id, role_ref=role.id))
        await uow.commit()


async def test_each_key_opens_its_own_part_only(app, http):
    r = await rule(http, app, users=["ray"], external="lab@out.example")
    one = f"{RULES}/{r['id']}"
    calls = {RULES_READ: [("GET", RULES), ("GET", one), ("GET", f"{RULES}/options"), ("GET", f"{one}/audit")],
             RULES_MANAGE: [("GET", f"{RULES}/people?q=ray"), ("POST", f"{one}/test"),
                            ("GET", f"{one}/try?record={app.ids['Ottawa']}"), ("GET", f"{one}/records?q=o"),
                            ("POST", f"{one}/reveal?field=external"), ("PUT", one), ("POST", f"{one}/deactivate")],
             HISTORY_READ: [("GET", f"{P}/notifications")]}
    await give(app, "ray", RULES_READ)
    await give(app, "wes", HISTORY_READ)
    await give(app, "tom", RULES_READ, RULES_MANAGE)
    holds = {"nia": set(), "ray": {RULES_READ}, "wes": {HISTORY_READ}, "tom": {RULES_READ, RULES_MANAGE}}
    for login, keys in holds.items():
        for key, routes in calls.items():
            for method, url in routes:
                got = await (put(http, url, {"name": "Closed"}, login) if method == "PUT"
                             else http.request(method, url, headers=who(login)))
                if key in keys:
                    assert got.status_code in (200, 204), (login, url, got.text)
                else:
                    assert got.status_code == 403, (login, url)
                    # a reveal asks the record's read first (no read key: refused on it, nothing said of the field)
                    first = RULES_READ if "/reveal" in url and RULES_READ not in keys else key
                    assert got.json()["error"]["details"]["permission"] == first, (login, url)


async def test_an_external_address_is_masked_until_revealed_everywhere(app, http):
    r = await rule(http, app, users=["ray"], external="lab@out.example")
    await close(app)
    one = f"{RULES}/{r['id']}"
    seen = [r, *[(await http.get(u, headers=who("ava"))).json() for u in
                 (RULES, one, f"{one}/audit", f"{P}/notifications")]]
    assert "lab@out" not in str(seen) and "l•••@o•••.example" in str(seen[1]) and "l•••@o•••.example" in str(seen[4])
    assert "1 external address" in r["sentence"]
    got = await http.post(f"{one}/reveal", params={"field": "external"}, headers=who("ava"))
    assert got.json()["value"] == "s1: lab@out.example"
    # sent back as it was read, it stays; a mask that is not its own is refused
    kept = await put(http, one, {"steps": mail(app, external="l•••@o•••.example, new@out.example")})
    assert kept.status_code == 200, kept.text
    assert (await http.post(f"{one}/reveal", params={"field": "external"}, headers=who("ava"))).json()["value"] \
        == "s1: lab@out.example, new@out.example"
    unknown = mail(app, external="z•••@z•••.example")
    said = [{"node": "s1", "problem": "number 1 of the external addresses is hidden: type it again"}]
    for bad in (await put(http, one, {"steps": unknown}),
                await http.post(RULES, json={"event": CLOSED.key, "name": "x", "steps": unknown}, headers=who("ava"))):
        assert (bad.status_code, problems(bad)) == (422, said)


async def test_the_request_log_never_holds_an_external_address(app, http, caplog):
    """Create, edit and every refusal: what was sent, and what was said about it, in every column of the log."""
    use_store(SqlAuditingStore(app.session_factory, NtLog, NtAction))
    r = await rule(http, app, users=["ray"], external="lab@out.example")
    one = f"{RULES}/{r['id']}"
    await put(http, one, {"steps": mail(app, external="lab@out.example, second@out.example")})
    for wrong in ("bad@out.example#x", "z•••@z•••.example, third@out.example"):
        steps = mail(app, external=wrong)
        assert (await http.post(RULES, json={"event": CLOSED.key, "name": "x", "steps": steps},
                                headers=who("ava"))).status_code == 422
        assert (await put(http, one, {"steps": steps})).status_code == 422
    await http.post(f"{one}/reveal", params={"field": "external"}, headers=who("ava"))
    await close(app)
    async with app.session_factory() as s:
        logs = (await s.execute(sa.text("SELECT row_to_json(l)::text FROM nt_audit_logs l"))).scalars().all()
        actions = (await s.execute(sa.text("SELECT row_to_json(a)::text FROM nt_audit_log_actions a"))).scalars().all()
        changes = (await s.execute(sa.text(f"SELECT row_to_json(c)::text FROM {dr.AuditRow.__tablename__} c"))) \
            .scalars().all()
    assert len(logs) >= 6 and any("reveal" in a for a in actions)  # admit: the log is on
    # a body is kept with an action that has one (none of these today): whichever does is masked by the rule's model
    from uniops_base.sensitive import mask_parameters
    sent = {"name": "x", "steps": check("c", eq("name", "x"), None, mail(app, external="lab@out.example"))}
    got = mask_parameters("NotificationRuleService", sent)
    assert got == {"name": "x", "steps": check("c", eq("name", "x"), None, mail(app, external="l•••@o•••.example"))}
    for name in ("lab@", "second@", "bad@", "third@"):
        assert name not in "\n".join([*logs, *actions]), name
        assert name not in caplog.text, name
    assert changes  # the change log keeps the row as it was: masked when it is read (the audit route's test)


async def test_what_a_rule_may_name(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "tom").values(active=False))
        await uow.session.execute(sa.update(Role).where(Role.key == "unrelated").values(active=False))
        await uow.commit()
    base = {"event": CLOSED.key, "name": "x"}
    r = await http.post(RULES, json={**base, "event": "led.none", "steps": mail(app, external="a@b.ca")},
                        headers=who("ava"))
    assert (r.status_code, dr.code(r)) == (422, "notification.unknown_event")
    for kw, why in (({}, "say who is told"), ({"users": ["tom"]}, "Tom Toronto is not an active user"),
                    ({"users": [uuid.uuid4()]}, "one of the people is not an active user"),
                    ({"users": ["nia"]}, "Nia Nobody has no e-mail address"), ({"users": ["not an id"]}, "users.0"),
                    ({"roles": ["unrelated"]}, "retired"), ({"record": ["name"]}, "offers no name"),
                    ({"external": "a@b.ca, x@evil.example#@co.example"}, "2"),
                    ({"external": " ".join(f"a{i}@b.ca" for i in range(21))}, "20")):
        r = await http.post(RULES, json={**base, "steps": mail(app, **kw)}, headers=who("ava"))
        assert (r.status_code, dr.code(r)) == (422, "notification.steps"), (kw, r.text)
        assert [x["node"] for x in problems(r)] == ["s1"] and why in problems(r)[0]["problem"], (kw, r.text)
        assert "evil" not in r.text and "a1@b.ca" not in r.text
    ok = await rule(http, app, external="a@b.ca", record=["owner_id"])  # admit
    one = f"{RULES}/{ok['id']}"
    assert dr.code(await put(http, one, {"steps": mail(app)})) == "notification.steps"  # nobody left
    r = await put(http, one, {"steps": mail(app, users=["ray"], record=["owner_id"])})
    assert r.status_code == 200 and [x["label"] for x in r.json()["recipients"]] == ["Ray Reader", "Owner"]
    stale = await http.put(one, params={"version": 1}, json={"name": "y"}, headers=who("ava"))
    assert dr.code(stale) == "entity.stale"


# ── steps ────────────────────────────────────────────────────────────────────
def problems(r) -> list[dict]:
    return r.json()["error"]["details"]["problems"]


async def test_what_the_steps_may_be_each_problem_with_its_card(app, http):
    """Every refusal names the step; the last loop admits the largest that fits."""
    ray = mail(app, "m", users=["ray"])

    def deep(n: int, last: dict) -> dict:
        for i in range(n):
            last = check(f"c{i}", eq("name", "x"), last)
        return last

    def chain(n: int) -> dict | None:
        last = None
        for i in range(n):
            last = mail(app, f"a{i}", users=["ray"], next=last)
        return last
    ok = eq("name", "x")
    for steps, node, why in (
            (check("c1", {"all": []}, ray), "c1", "no criteria yet"), (check("c1", None, ray), "c1", "no criteria yet"),
            (check("c1", {"any": [ok, {"all": []}]}, ray), "c1", ""),
            (check("c1", eq("nope", 1), ray), "c1", "nope"), (check("c1", eq("status", "gone"), ray), "c1", ""),
            (check("c1", {"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}}, ray), "c1", "nobody is asking"),
            (check("c1", ok), "c1", "nothing is ever done"),
            (check("m", ok, ray), "m", "two steps have this id"),
            ({**ray, "action": "sms"}, "m", "an action is one of: Send e-mail"), ({**ray, "action": ["x"]}, "m", "one of"),
            ({**ray, "loud": 1}, "m", "no loud"), ({**ray, "config": {"users": [], "cc": "x"}}, "m", "cc"),
            ({**ray, "next": {"id": "z", "kind": "wait"}}, "m", "a check or an action"),
            ({**ray, "id": "1 bad"}, None, "id is a letter"), ({**ray, "id": "s1: a"}, None, "id is a letter"),
            (deep(7, ray), "c0", "at most 6 checks"), (chain(31), None, "at most 30 steps")):
        r = await http.post(RULES, json={"event": CLOSED.key, "name": "x", "steps": steps}, headers=who("ava"))
        assert (r.status_code, dr.code(r)) == (422, "notification.steps"), (why, r.text)
        assert any(x["node"] == node and why in x["problem"] for x in problems(r)), (why, r.text)
    for steps in (deep(6, ray), chain(30), check("c1", {"field": "due", "op": "lte", "value": {"var": "today"}}, ray)):
        assert (await rule(http, app, steps=steps))["steps"]
    # two cards at once, in words that number them
    r = await http.post(RULES, json={"event": CLOSED.key, "name": "x",
                                     "steps": check("c1", ok, mail(app, "a"), check("c2", {"all": []}, ray))},
                        headers=who("ava"))
    assert [x["node"] for x in problems(r)] == ["c2", "a"]
    assert "step 3: say what to check" in r.json()["error"]["message"] and "step 2: say who" in r.json()["error"]["message"]


async def test_a_record_goes_one_way_and_the_history_names_the_step(app, http):
    r = await rule(http, app, steps=check(
        "big", {"field": "account.region", "op": "eq", "value": "Ontario"},
        mail(app, "on", users=["ray"], next=mail(app, "too", users=["ray", "wes"], external="lab@out.example")),
        check("mine", eq("owner_id", str(app.users["dan"])), mail(app, "own", users=["tom"]))))
    assert r["sentence"] == (
        "When a ledger is closed: if Account › Region is \"Ontario\", send e-mail to Ray Reader, then send e-mail to Ray "
        "Reader, Wes Writer and 1 external address; otherwise, if Owner is Dan Direct, send e-mail to Tom Toronto.")
    assert [(f["name"], f["choices"]) for f in r["fields"]] == [
        ("owner_id", [{"value": str(app.users["dan"]), "label": "Dan Direct"}]), ("account.region", [])]
    await close(app)  # Ontario: Then; Ray is told once
    assert to(app) == [("ray@co.example",), ("wes@co.example",), ("lab@out.example",)]
    assert [(h.step, h.step_id) for h in await history(app)] == [(2, "on"), (3, "too"), (3, "too")]
    await close(app, None)  # Dan's, in no region
    await close(app, "East one")  # Quebec, nobody's: no way leads to an action
    assert to(app)[3:] == [("tom@co.example",)]
    assert [(h.step, h.people) for h in (await history(app))[3:]] == [(5, "Tom Toronto")]
    shown = (await http.get(f"{P}/notifications", headers=who("ava"))).json()["items"]
    assert sorted(x["step"] for x in shown) == [2, 3, 3, 5]


async def test_the_check_is_made_on_the_record_as_committed(app, http):
    await rule(http, app, steps=check("c", eq("name", "Now"), mail(app, "yes", users=["ray"]),
                                      mail(app, "no", users=["tom"])))
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        row = await uow.session.get(Ledger, app.ids["Toronto rent"])
        row.status = "done"
        await uow.session.flush()
        row.name = "Now"  # a later write of the same commit
        await uow.commit()
    await settle(app)
    assert to(app) == [("ray@co.example",)]


async def test_a_check_that_names_something_gone_tells_nobody_and_says_so(app, http):
    good = await rule(http, app, name="Good", users=["wes"])
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(RuleRow(event=CLOSED.key, name="Old", steps=check(
            "c", eq("retired_field", 1), None, mail(app, "m", users=["ray"]))))
        await uow.commit()
    await close(app)
    assert to(app) == [("wes@co.example",)] and good
    [bad] = [h for h in await history(app) if h.rule_name == "Old"]
    assert bad.status == "FAILED" and "no longer there" in bad.detail
    old = next(x for x in (await http.get(RULES, headers=who("ava"))).json()["items"] if x["name"] == "Old")
    r = (await http.get(f"{RULES}/{old['id']}/try", params={"record": app.ids["Ottawa"]}, headers=who("ava"))).json()
    assert r["told"] is False and [x["result"] for x in r["path"]] == [None]
    assert dr.code(await put(http, f"{RULES}/{old['id']}", {"active": True})) == "notification.steps"


async def test_the_cap_is_the_rule_s_whatever_way_the_records_go(app, http):
    engine_of(app).mails_per_commit = 2
    await rule(http, app, event=MADE.key, steps=check(
        "c", {"field": "name", "op": "in", "value": ["L000", "L001", "L003"]}, mail(app, "a", users=["ray"]),
        mail(app, "b", users=["wes"])))
    await make(app, 6)
    subjects = [m.subject for m in app.mail.sent]
    assert subjects[:2] == ["Demo: A ledger was made"] * 2 and all("more" in x for x in subjects[2:]), subjects
    assert to(app) == [("ray@co.example",)] * 2 + [("ray@co.example", "wes@co.example")]  # the rest, told together


async def test_masked_addresses_come_back_to_their_own_step_and_are_never_guessed(app, http):
    """lab@ and leo@ look the same masked."""
    hidden = "l•••@o•••.example"
    r = await rule(http, app, steps=mail(app, "a", external="lab@out.example",
                                         next=mail(app, "b", external="leo@out.example")))
    one = f"{RULES}/{r['id']}"

    async def value() -> str:
        return (await http.post(f"{one}/reveal", params={"field": "external"}, headers=who("ava"))).json()["value"]
    assert await value() == "a: lab@out.example\nb: leo@out.example"
    got = await put(http, one, {"steps": r["steps"]})  # as it was read: each step keeps its own
    assert got.status_code == 200 and await value() == "a: lab@out.example\nb: leo@out.example"
    swapped = mail(app, "b", external=hidden, next=mail(app, "a", external=hidden))
    assert (await put(http, one, {"steps": swapped})).status_code == 200
    assert await value() == "b: leo@out.example\na: lab@out.example"
    copied = mail(app, "c", external=hidden)  # a new step: either could be meant
    bad = await put(http, one, {"steps": copied})
    assert (bad.status_code, [x["node"] for x in problems(bad)]) == (422, ["c"])
    assert (await put(http, one, {"steps": mail(app, "a", external="lab@out.example, leo@out.example")})).status_code == 200
    both = f"{hidden}, {hidden}"
    assert (await put(http, one, {"steps": mail(app, "a", external=both)})).status_code == 200
    assert await value() == "a: lab@out.example, leo@out.example"
    assert (await put(http, one, {"steps": mail(app, "a", external=hidden)})).status_code == 422  # which one stayed?
    assert (await put(http, one, {"steps": mail(app, "a", external="leo@out.example")})).status_code == 200
    assert (await put(http, one, {"steps": mail(app, "z", external=hidden)})).status_code == 200  # one left: no doubt
    assert await value() == "z: leo@out.example"


async def test_an_address_under_a_branch_is_masked_in_every_place(app, http):
    """List, record, change log (before and after), history, reveal's own list and the answer of Try."""
    steps = check("c", eq("name", "none"), None, mail(app, "deep", external="lab@out.example"))
    r = await rule(http, app, steps=steps)
    one = f"{RULES}/{r['id']}"
    r2 = await put(http, one, {"steps": check("c", eq("name", "none"), None,
                                              mail(app, "deep", external="lab@out.example, two@out.example"))})
    await close(app)
    tried = await http.get(f"{one}/try", params={"record": app.ids["Ottawa"]}, headers=who("ava"))
    audit = (await http.get(f"{one}/audit", headers=who("ava"))).json()
    seen = [r, r2.json(), tried.json(), audit,
            *[(await http.get(u, headers=who("ava"))).json() for u in (RULES, one, f"{P}/notifications")]]
    for x in seen:
        assert "lab@" not in str(x) and "two@" not in str(x), x
    assert r2.json()["steps"]["otherwise"]["config"]["external"] == "l•••@o•••.example, t•••@o•••.example"
    assert str(audit).count("l•••@") >= 3  # admit: created, and changed from and to
    got = await http.post(f"{one}/reveal", params={"field": "steps.**.external"}, headers=who("ava"))
    assert got.status_code in (404, 422), got.text
    async with app.session_factory() as s:
        [row] = (await s.execute(sa.text("SELECT steps::text FROM nt_rules"))).scalars()
    assert "@" not in row  # the tree never holds one


# ── try this rule ────────────────────────────────────────────────────────────
async def test_try_says_the_way_and_the_people_and_does_nothing(app, http):
    r = await rule(http, app, steps=check(
        "c1", {"all": [{"field": "account.region", "op": "eq", "value": "Ontario"}, eq("name", "Ottawa")]},
        mail(app, "a", users=["ray"], external="lab@out.example", next=mail(app, "b", users=["ray", "wes"])),
        mail(app, "c", record=["owner_id:managers"])))
    before = await history(app)
    got = await http.get(f"{RULES}/{r['id']}/try", params={"record": app.ids["Ottawa"]}, headers=who("ava"))
    assert got.status_code == 200, got.text
    x = got.json()
    assert (x["record"], x["told"]) == (f"Ledger #{app.ids['Ottawa']}", True)
    assert x["summary"] == "If this happened to it now, 3 people would be told. Nothing was sent."
    assert [(p["step"], p["node"], p["kind"], p["result"], p["people"], p["external"]) for p in x["path"]] == [
        (1, "c1", "check", True, [], 0), (2, "a", "action", None, ["Ray Reader"], 1),
        (3, "b", "action", None, ["Wes Writer"], 0)]
    assert "not told again" in x["path"][2]["note"] and "@" not in got.text
    assert x["path"][0]["lines"] and all("Ontario" in t or "Ottawa" in t for t in x["path"][0]["lines"])
    x = (await http.get(f"{RULES}/{r['id']}/try", params={"record": app.ids["Toronto rent"]},
                        headers=who("ava"))).json()
    assert [(p["node"], p["result"]) for p in x["path"]] == [("c1", False), ("c", None)]
    [why] = x["path"][0]["lines"]  # only the line that decided
    assert "Toronto rent" in why and "Ontario" not in why
    assert x["told"] is False and x["summary"] == "If this happened to it now, nobody would be told. Nothing was sent."
    await settle(app)
    assert app.mail.sent == [] and await history(app) == before == []


async def test_try_says_as_what_the_record_names_a_person_where_one_sees_that_field(app, http, monkeypatch):
    r = await rule(http, app, record=["owner_id"])
    await give(app, "tom", RULES_READ, RULES_MANAGE)
    q = {"params": {"record": app.ids["Toronto rent"]}}
    told = lambda x: [p["people"] for p in x.json()["path"] if p["kind"] == "action"]  # noqa: E731
    assert told(await http.get(f"{RULES}/{r['id']}/try", headers=who("tom"), **q)) == [["Ray Reader (owner)"]]  # admit
    # Owner is no access field of the test ledger: as if it were hidden from Tom (the real plan is tested in
    # test_field_access.py; here only that Try asks it)
    import uniops_base.notifications.service as svc
    seen = svc.unseen_fields
    monkeypatch.setattr(svc, "unseen_fields", lambda s, rt, **k: seen(s, rt, **k) | {"owner_id"})
    assert told(await http.get(f"{RULES}/{r['id']}/try", headers=who("tom"), **q)) == [["Ray Reader"]]  # deny: the name alone


async def test_try_shows_only_a_record_the_person_may_read(app, http):
    r = await rule(http, app, users=["ray"])
    url = f"{RULES}/{r['id']}/try"
    await give(app, "tom", RULES_READ, RULES_MANAGE)  # reads ledgers through NORTH
    await give(app, "nia", RULES_READ, RULES_MANAGE)  # reads none
    await give(app, "wes", RULES_READ)  # may not manage rules
    q = {"params": {"record": app.ids["Ottawa"]}}
    assert (await http.get(url, headers=who("tom"), **q)).status_code == 200  # admit
    cut = await dr.set_cell(http, app, "ava", "conditions", eq("name", "Toronto rent"))
    assert cut.status_code == 200, cut.text
    refused = await http.get(url, headers=who("tom"), **q)  # out of reach by a data rule
    unread = await http.get(url, headers=who("nia"), **q)  # no key of the record's
    none = await http.get(url, params={"record": "999999"}, headers=who("ava"))
    odd = await http.get(url, params={"record": "x"}, headers=who("ava"))
    huge = await http.get(url, params={"record": "9" * 30}, headers=who("ava"))
    assert [x.status_code for x in (refused, unread, none, odd, huge)] == [404] * 5
    assert {dr.code(x) for x in (refused, unread, none, odd, huge)} == {dr.code(none)}
    assert (await http.get(url, params={"record": app.ids["Toronto rent"]}, headers=who("tom"))).status_code == 200
    assert (await http.get(url, headers=who("wes"), **q)).status_code == 403
    plain = await rule(http, app, event=OPENED.key, users=["ray"])
    url = f"{RULES}/{plain['id']}/try"
    assert [(await http.get(url, params={"record": 1}, headers=who(x))).status_code for x in ("ava", "nia")] == [200, 404]


async def test_try_does_not_answer_for_a_field_the_person_cannot_see(app, http):
    r = await rule(http, app, steps=check("c", {"field": "amount", "op": "gt", "value": 60}, mail(app, users=["ray"])))
    plain = await rule(http, app, users=["ray"])
    await give(app, "tom", RULES_READ, RULES_MANAGE)
    q = {"params": {"record": app.ids["Ottawa"]}, "headers": who("tom")}
    assert (await http.get(f"{RULES}/{r['id']}/try", **q)).status_code == 200  # admit: Amount is not restricted yet
    from uniops_base.identity.models import FieldAccessLevel
    for level in ("hidden", "masked"):
        async with app.uow_factory(SYSTEM_ACTOR) as uow:
            await uow.session.execute(sa.delete(FieldAccessLevel))
            for key in ("reader", "r_tom"):
                uow.session.add(FieldAccessLevel(role_ref=await uow.session.scalar(
                    select(Role.id).where(Role.key == key)), record_type=dr.T, field="amount", level=level))
            await uow.commit()
        no = await http.get(f"{RULES}/{r['id']}/try", **q)
        assert dr.code(no) == "notification.unseen_field" and "Amount" in no.text and "result" not in no.text, level
        assert (await http.get(f"{RULES}/{plain['id']}/try", **q)).status_code == 200  # a rule that does not ask it
    assert (await http.get(f"{RULES}/{r['id']}/try", **{**q, "headers": who("ava")})).status_code == 200
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(FieldAccessLevel).values(level="hidden"))
        await uow.commit()
    hidden = await put(http, f"{RULES}/{r['id']}", {"steps": r["steps"]}, "tom")  # nor may they write such a check
    assert dr.code(hidden) == "notification.steps" and [x["node"] for x in problems(hidden)] == ["c"]
    offered = (await http.get(f"{RULES}/options", headers=who("tom"))).json()["events"]
    assert "amount" not in [f["name"] for e in offered if e["key"] == CLOSED.key for f in e["fields"]]


async def test_the_options_and_the_picker(app, http):
    o = (await http.get(f"{RULES}/options", headers=who("ava"))).json()
    closed = next(e for e in o["events"] if e["key"] == CLOSED.key)
    assert [(x["id"], x["label"]) for x in closed["record"]] == [("owner_id", "Owner"),
                                                                ("owner_id:managers", "Owner's managers")]
    assert o["actions"] == [{"key": "email", "label": "Send e-mail"}] and "Reader" in [r["label"] for r in o["roles"]]
    fields = {f["name"]: f for f in closed["fields"]}
    assert closed["record_type"] == dr.T and {"name", "due", "owner_id", "account.region"} <= set(fields)
    assert [v["name"] for v in fields["due"]["variables"]] == ["today"] and fields["owner_id"]["variables"] == []
    await give(app, "ray", RULES_READ)  # may read rules, not write one: no lists of people and units
    read = (await http.get(f"{RULES}/options", headers=who("ray"))).json()["events"]
    assert read and all(e["fields"] == [] for e in read)
    got = (await http.get(f"{RULES}/people", params={"q": "r"}, headers=who("ava"))).json()
    assert "Ray Reader" in [p["name"] for p in got] and "@" not in str(got)
    assert (await http.get(f"{RULES}/people", params={"q": "Nia"}, headers=who("ava"))).json() == []  # no address
    assert (await http.get(f"{RULES}/people", params={"q": "%"}, headers=who("ava"))).json() == []


async def test_a_test_goes_to_the_person_asking_only_and_says_so(app, http):
    r = await rule(http, app, users=["ray"], external="lab@out.example")
    sent = await http.post(f"{RULES}/{r['id']}/test", headers=who("ava"))
    assert sent.status_code == 204, sent.text
    await settle(app)
    [m] = app.mail.sent
    assert m.to == ("ava@co.example",) and m.subject == "[Test] Demo: Ledger [Ledger number] was closed"
    assert "This is a test" in m.body_text and "https://" not in m.body_text
    [h] = await history(app)
    assert (h.test, h.status, h.people, h.record_id) == (True, "SENT", "Ava Admin", None)
    row = (await http.get(f"{RULES}/{r['id']}", headers=who("ava"))).json()
    assert row["last_test_status"] == "SENT" and row["last_test_at"]
    # no address of their own, or acting as someone else: refused, nothing sent
    await give(app, "nia", RULES_READ, RULES_MANAGE)
    no = await http.post(f"{RULES}/{r['id']}/test", headers=who("nia"))
    assert dr.code(no) == "notification.no_address"
    no = await http.post(f"{RULES}/{r['id']}/test", headers={**who("ava"), "X-Real": "tom"})
    assert dr.code(no) == "notification.test_in_login_as"
    await settle(app)
    assert len(app.mail.sent) == 1


async def test_a_rule_of_an_event_no_longer_declared_is_shown_and_can_only_be_retired(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(RuleRow(event="led.gone", name="Old", steps=mail(app, users=["ray"])))
        await uow.commit()
    [row] = (await http.get(RULES, headers=who("ava"))).json()["items"]
    assert row["offered"] is False and row["event_label"] == "led.gone (no longer offered)"
    one = f"{RULES}/{row['id']}"
    assert dr.code(await put(http, one, {"steps": mail(app)})) == "notification.event_gone"
    assert dr.code(await http.post(f"{one}/test", headers=who("ava"))) == "notification.event_gone"
    assert (await http.post(f"{one}/deactivate", headers=who("ava"))).status_code == 200
