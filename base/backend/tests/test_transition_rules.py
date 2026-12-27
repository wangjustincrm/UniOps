"""A transition's own criteria (`Transition(condition=True)`, docs/design/components.md §4, slice 5b): one more action of
the record type's data rules, `move:<workflow>.<transition>`, set per role or unit, always inside the Edit cell and
checked when the transition runs. No rule for it: the Edit cell alone. Each refusal has its admission beside it."""
from __future__ import annotations

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import identity, security
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.data_rules import ACTION_MAX, DataRules, Move, RuleField, declare_moves, moves_of
from uniops_base.entities import Audited
from uniops_base.health import broken_reason, rule_action, unapplied
from uniops_base.identity.data_rules import _judged
from uniops_base.identity.models import DataRule, IdentityBase, OrgUnit, Role, User
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.records import Record, record_type_of
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.workflow import State, Transition, Workflow
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_data_rules import INSIDE, NETWORK, OUTSIDE, code, who
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, T, MOVE = "/api/v1", "tr.voucher", "move:voucher.approve"


class VBase(DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("transition rules test types")


class Voucher(R, DataRules, Audited, VBase, record_type=T, label="Voucher", read="tr.read", write="tr.write",
              rule_fields={"city": RuleField("City", kind="text")}):
    __tablename__ = "pt_tr_vouchers"
    name: Mapped[str] = mapped_column(String(20))
    city: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(10), default="draft")


FLOW = Workflow(Voucher, name="voucher", states=[
    State("draft", "Draft"), State("done", "Done", final=True), State("void", "Void", final=True),
], transitions=[
    Transition("approve", "draft", "done", key="tr.approve", label="Approve", condition=True),
    Transition("cancel", "draft", "void", key="tr.write", label="Cancel"),
])


class VoucherRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class VoucherRepository(Repository[Voucher]):
    model = Voucher
    sortable = {"name": Voucher.name}
    default_sort = ("name",)


class VoucherService(CrudService[Voucher, VoucherRead, VoucherRead, VoucherRead]):
    repo_cls = VoucherRepository
    read_schema = create_schema = update_schema = VoucherRead
    read_permission, write_permission = "tr.read", "tr.write"
    resource = Resource(path="/vouchers", workflow=FLOW)


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        read = ctx.group("tr", "Vouchers").add("tr.read", "View vouchers")
        read.child("tr.write", "Change vouchers")
        read.child("tr.approve", "Approve vouchers")


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="vouchers", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ={},
                  modules=[identity.MODULE, ModuleDef(name="tr", permissions=Keys(), services=(VoucherService,))])
    holder["app"] = app
    return app


ROWS = (("Ott", "Ottawa"), ("Tor", "Toronto"), ("Tor2", "Toronto"))
OTTAWA = {"field": "city", "op": "eq", "value": "Ottawa"}
TORONTO = {"field": "city", "op": "eq", "value": "Toronto"}
RULES = ["identity.roles.read", "identity.roles.manage", "identity.data_rules.read", "identity.data_rules.manage",
         "tr.read", "tr.write", "tr.approve"]


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: VBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: VBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", [k for k in d.keys() if k != "identity.users.impersonate"], system=True)
        await ensure_role(s, d, "editor", ["tr.read", "tr.write"])
        await ensure_role(s, d, "approver", ["tr.approve"])          # the transition alone: no rows of its own
        await ensure_role(s, d, "second", ["tr.approve"])
        await ensure_role(s, d, "delegate", RULES)
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "wes", "Wes Writer", roles=["editor", "approver"])
        await ensure_user(s, "del", "Del Delegate", roles=["delegate"])
        await ensure_org_unit(s, "EAST", "East", members=["wes"], roles=["second"])
        await s.flush()
        await s.execute(sa.update(OrgUnit).values(active=False))  # only where a test asks for it
        roles = dict((await s.execute(select(Role.key, Role.id))).all())
        s.add_all(DataRule(role_ref=roles[r], record_type=T, action="read", mode="all")
                  for r in ("admin", "editor", "delegate"))
        rows = [Voucher(name=n, city=c, status="draft", created_by_name="seed") for n, c in ROWS]
        s.add_all(rows)
        await s.flush()
        a.ids, a.roles = {v.name: v.id for v in rows}, roles
        a.users = dict((await s.execute(select(User.login, User.id))).all())
        await uow.commit()
    yield a
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


@pytest.fixture
def events():
    seen: list = []
    before = security.current_sink()

    async def sink(e, level):  # noqa: ARG001
        seen.append(e)

    security.use_sink(sink)
    yield seen
    security.use_sink(before)


async def cell(http, app, role: str, action: str, condition=None, *, by="ava", mode=None, **block):
    body = {"mode": mode or "conditions", "reason": "test"}
    body |= {"blocks": [{"condition": condition, **block}]} if block else {"condition": condition}
    return await http.put(f"{P}/identity/roles/{app.roles[role]}/data-rules/{T}/{action}", json=body, headers=who(by))


async def ok(call):
    r = await call
    assert r.status_code == 200, r.text
    return r


async def allowed(http, app, login="wes", at=INSIDE) -> dict[str, str | None]:
    """Per voucher: why the person may not approve it (None: they may), as /transitions says."""
    r = await ok(http.get(f"{P}/vouchers/transitions", params={"ids": ",".join(map(str, app.ids.values()))},
                          headers=who(login, at)))
    names = {str(i): n for n, i in app.ids.items()}
    return {names[i]: next(t["why_not"] for t in ts if t["id"] == "approve") for i, ts in r.json().items()}


async def move(http, app, name: str, action="approve", login="wes", **body):
    return await http.post(f"{P}/vouchers/actions/{action}", json={"ids": {app.ids[name]: None}, **body},
                           headers=who(login))


async def status(app, name: str) -> str:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        return await uow.session.scalar(select(Voucher.status).where(Voucher.id == app.ids[name]))


EDIT = "You may not approve this voucher: it is outside the vouchers you may change."
OWN = "You may not approve this voucher: it is outside the vouchers you may approve."


# ── what counts ─────────────────────────────────────────────────────────────
async def test_with_no_rule_for_the_transition_the_edit_cell_alone_counts(app, http):
    assert await allowed(http, app) == {"Ott": None, "Tor": None, "Tor2": None}
    await ok(cell(http, app, "editor", "write", TORONTO))
    assert await allowed(http, app) == {"Ott": EDIT, "Tor": None, "Tor2": None}
    r = await move(http, app, "Ott")
    assert r.status_code == 403 and r.json()["error"]["message"] == EDIT  # deny
    assert (await move(http, app, "Tor")).status_code == 200 and await status(app, "Tor") == "done"  # admit


async def test_the_criteria_are_checked_when_it_runs_a_hand_built_request_is_refused_and_logged(app, http, events):
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    events.clear()  # the setup's own data_access_changed (#14b): only what follows is asserted
    assert await allowed(http, app) == {"Ott": None, "Tor": OWN, "Tor2": OWN}
    dry = (await ok(move(http, app, "Tor", dry_run=True))).json()["results"][0]
    assert (dry["status"], dry["reason"]) == ("skipped", OWN) and events == []  # a question logs nothing
    r = await move(http, app, "Tor")
    assert r.status_code == 403 and r.json()["error"]["message"] == OWN  # deny, naming the transition
    assert r.json()["error"]["details"]["transition"] == "approve" and await status(app, "Tor") == "draft"
    [e] = events
    assert (e.action, e.user_name, e.permission) == ("transition_refused", "Wes Writer", "tr.approve")
    assert e.detail["transition"] == "approve" and e.detail["id"] == app.ids["Tor"]
    assert (await move(http, app, "Ott")).status_code == 200 and await status(app, "Ott") == "done"  # admit
    # the workflow's other transition keeps to the Edit cell: Toronto may still be cancelled
    assert (await move(http, app, "Tor", "cancel")).status_code == 200 and await status(app, "Tor") == "void"


async def test_the_criteria_never_reach_past_the_edit_cell(app, http):
    await ok(cell(http, app, "editor", "write", TORONTO))
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    assert await allowed(http, app) == {"Ott": EDIT, "Tor": OWN, "Tor2": OWN}  # deny: nothing is in both
    assert (await move(http, app, "Ott")).status_code == 403 and await status(app, "Ott") == "draft"
    await ok(cell(http, app, "approver", MOVE, TORONTO))
    assert await allowed(http, app) == {"Ott": EDIT, "Tor": None, "Tor2": None}  # admit: in both
    await ok(cell(http, app, "approver", MOVE, mode="same"))
    assert await allowed(http, app) == {"Ott": EDIT, "Tor": None, "Tor2": None}  # back to the Edit cell


async def test_each_role_or_unit_that_gives_the_transition_adds_its_rows(app, http):
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # East now gives "second", which sets no criteria
        await uow.session.execute(sa.update(OrgUnit).values(active=True))
        unit = await uow.session.scalar(select(OrgUnit.id))
        await uow.commit()
    assert await allowed(http, app) == {"Ott": None, "Tor": None, "Tor2": None}  # so the Edit cell alone, through it
    r = await http.put(f"{P}/identity/org-units/{unit}/data-rules/{T}/{MOVE}",
                       json={"mode": "none", "reason": "t"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    assert await allowed(http, app) == {"Ott": None, "Tor": OWN, "Tor2": OWN}  # deny: the unit's cell gives none


async def test_none_and_a_block_outside_its_zone_give_nothing(app, http):
    await ok(cell(http, app, "approver", MOVE, mode="none"))
    assert set((await allowed(http, app)).values()) == {OWN}
    await ok(cell(http, app, "approver", MOVE, TORONTO, zones=["intranet"]))
    assert await allowed(http, app, at=OUTSIDE) == {"Ott": OWN, "Tor": OWN, "Tor2": OWN}  # deny: not "no rule"
    assert await allowed(http, app, at=INSIDE) == {"Ott": OWN, "Tor": None, "Tor2": None}  # admit


# ── what the service takes ──────────────────────────────────────────────────
@pytest.mark.parametrize("action", ["move:voucher.cancel", "move:voucher.gone", "move:other.approve", "move:"])
async def test_only_a_transition_declared_with_criteria_is_taken_anywhere(app, http, action):
    words = f"Voucher has no transition with criteria of its own called '{action}'"
    body = {"mode": "conditions", "condition": OTTAWA, "record_type": T, "action": action}
    refused = [await cell(http, app, "approver", action, OTTAWA),
               await http.post(f"{P}/identity/data-rules/preview", headers=who("ava"),
                               json={**body, "owner": "role", "owner_id": app.roles["approver"]}),
               await http.post(f"{P}/identity/data-rules/explain", headers=who("ava"), json={
                   "user_id": app.users["wes"], "record_type": T, "record_id": app.ids["Ott"], "action": action})]
    for r in refused:
        assert r.status_code == 422 and code(r) == "data_rule.action_unknown", r.text
        assert r.json()["error"]["message"] == words
    r = await patch(http, app, "approver", action)
    assert r.status_code == 422 and r.json()["error"]["details"]["cells"][0]["message"] == words
    async with app.session_factory() as s:
        assert not (await s.execute(select(DataRule).where(DataRule.action.like("move:%")))).all()


async def test_the_declared_one_is_taken_and_never_as_all(app, http):
    r = await cell(http, app, "approver", MOVE, mode="all")
    assert r.status_code == 422 and "Same as Edit" in r.json()["error"]["message"]  # deny
    r = await cell(http, app, "approver", MOVE, {"field": "status", "op": "eq", "value": "draft"})
    assert r.status_code == 422 and "not a rule field" in r.json()["error"]["message"]
    await ok(patch(http, app, "approver", MOVE))  # admit: in the role's one change too
    assert await allowed(http, app) == {"Ott": None, "Tor": OWN, "Tor2": OWN}


async def patch(http, app, role: str, action: str):
    async with app.session_factory() as s:
        version = await s.scalar(select(Role.version).where(Role.key == role))
    return await http.patch(f"{P}/identity/roles/{app.roles[role]}/access", headers=who("ava"), json={
        "reason": "a transition test", "base_version": version,
        "scopes": [{"record_type": T, "action": action, "mode": "conditions", "condition": OTTAWA}]})


async def test_the_screens_read_it_in_the_transition_s_own_words(app, http):
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    [t] = [t for t in (await ok(http.get(f"{P}/identity/data-rules/types", headers=who("ava")))).json() if t["key"] == T]
    assert [a["action"] for a in t["actions"]] == ["read", "write", "delete", "export", MOVE]
    assert t["actions"][-1] == {"action": MOVE, "key": "tr.approve", "key_label": "Approve vouchers", "live": True,
                                "label": "Approve", "verb": "approve"}

    async def scope(path: str) -> dict:
        read = (await ok(http.get(f"{P}/identity/{path}/access", headers=who("ava")))).json()
        [e] = [e for m in read["modules"] for e in m["entities"] if e["record_type"] == T]
        return e["scope"]
    s = await scope(f"roles/{app.roles['approver']}")
    assert s["moves"] == [{"action": MOVE, "label": "Approve", "verb": "approve", "key": "tr.approve",
                           "key_label": "Approve vouchers"}]
    assert s["actions"][MOVE]["mode"] == "conditions" and s["actions"][MOVE]["blocks"][0]["condition"] == OTTAWA
    assert (await scope(f"roles/{app.roles['editor']}"))["actions"][MOVE]["mode"] == "same"
    s = await scope(f"users/{app.users['wes']}")
    assert [(x["role_label"], len(x["blocks"])) for x in s["actions"][MOVE]["sources"]] == [("Approver", 1)]
    r = await ok(http.get(f"{P}/identity/roles/{app.roles['approver']}/data-rules", headers=who("ava")))
    assert MOVE in [c["action"] for c in r.json()["cells"] if c["record_type"] == T]


async def test_the_preview_counts_inside_the_edit_rows(app, http):
    async def count(for_user=None):
        r = await ok(http.post(f"{P}/identity/data-rules/preview", headers=who("ava"), json={
            "owner": "role", "owner_id": app.roles["approver"], "record_type": T, "action": MOVE,
            "mode": "conditions", "condition": TORONTO, "for_user": for_user}))
        return r.json()["rows"], r.json()["of"]
    assert await count() == (2, 3)  # the role gives no rows of its own: counted among yours
    assert await count(app.users["wes"]) == (2, 3)
    await ok(cell(http, app, "editor", "write", OTTAWA))
    assert await count(app.users["wes"]) == (0, 3)  # nothing of Toronto is in what Wes may edit


async def test_the_explainer_says_the_transition_and_which_criteria(app, http):
    async def why(name: str) -> dict:
        r = await ok(http.post(f"{P}/identity/data-rules/explain", headers=who("ava"), json={
            "user_id": app.users["wes"], "record_type": T, "record_id": app.ids[name], "action": MOVE}))
        return r.json()
    assert (await why("Tor"))["summary"] == "Wes Writer may approve this voucher, through Approver."
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    said = await why("Tor")
    assert said["sees"] is False and said["summary"].startswith("Wes Writer does not approve this voucher. Approver: ")
    assert "City is" in said["summary"] and "Toronto" in said["summary"]
    assert (await why("Ott"))["sees"] is True
    await ok(cell(http, app, "editor", "write", TORONTO))
    said = await why("Ott")
    assert said["sees"] is False and said["summary"].startswith(
        "Wes Writer may approve only what they may edit. Wes Writer does not edit this voucher.")


# ── who may set it ──────────────────────────────────────────────────────────
async def test_nobody_gives_criteria_wider_than_their_own_edit_rows(app, http):
    await ok(cell(http, app, "delegate", "write", TORONTO))
    r = await cell(http, app, "approver", MOVE, OTTAWA, by="del")
    assert r.status_code == 403 and code(r) == "data_rule.escalation"  # deny: Del edits Toronto only
    await ok(cell(http, app, "approver", MOVE, TORONTO, by="del"))  # admit: Del's own rule, verbatim
    await ok(cell(http, app, "delegate", MOVE, mode="none"))  # and with criteria of their own that give nothing:
    r = await cell(http, app, "second", MOVE, TORONTO, by="del")
    assert r.status_code == 403 and code(r) == "data_rule.escalation"


async def test_your_own_criteria_are_given_on_only_when_you_edit_every_row(app, http):
    await ok(cell(http, app, "delegate", MOVE, OTTAWA))
    await ok(cell(http, app, "approver", MOVE, OTTAWA, by="del"))  # admit: Del edits all, so these are Del's rows
    await ok(cell(http, app, "delegate", "write", TORONTO))
    r = await cell(http, app, "second", MOVE, OTTAWA, by="del")  # Del now approves nothing in Ottawa
    assert r.status_code == 403 and code(r) == "data_rule.escalation"  # deny, though they are Del's criteria word for word


async def test_a_clone_copies_the_criteria_only_for_who_may_give_them(app, http):
    await ok(cell(http, app, "approver", MOVE, OTTAWA))
    await ok(cell(http, app, "delegate", "write", TORONTO))
    body = {"key": "copy", "label": "Copy", "reason": "a transition test"}
    r = await http.post(f"{P}/identity/roles/{app.roles['approver']}/clone", json=body, headers=who("del"))
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["action"] == MOVE  # deny
    r = await ok(http.post(f"{P}/identity/roles/{app.roles['approver']}/clone", json=body, headers=who("ava")))
    async with app.session_factory() as s:
        assert (await s.execute(select(DataRule.action, DataRule.condition).where(
            DataRule.role_ref == r.json()["id"]))).all() == [(MOVE, OTTAWA)]  # admit


# ── declared, stale, health ─────────────────────────────────────────────────
def test_a_name_that_does_not_fit_or_a_second_declaration_is_refused():
    rt = record_type_of(Voucher)
    for action, words in ((MOVE, "declared twice"), ("move:a b.c", "letters, digits and _"),
                          (f"move:v.{'x' * ACTION_MAX}", "at most 94 characters")):
        with pytest.raises(ValueError, match=words):
            declare_moves(rt, [Move(action, "X", "x", "k")])
    assert list(moves_of(rt)) == [MOVE]


async def test_a_rule_whose_transition_takes_criteria_no_more_is_not_applied_and_health_says_so(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(DataRule(role_ref=app.roles["approver"], record_type=T, action="move:voucher.gone",
                                 mode="conditions", condition=OTTAWA))
        await uow.commit()
    rt, types = record_type_of(Voucher), {T: record_type_of(Voucher)}
    async with app.session_factory() as s:
        stale = await s.scalar(select(DataRule).where(DataRule.action == "move:voucher.gone"))
    assert unapplied(stale, rt) and broken_reason(stale, types) == (
        "its transition no longer has criteria of its own, so this rule is not applied")
    good = DataRule(record_type=T, action=MOVE, mode="conditions", condition=OTTAWA)
    assert broken_reason(good, types) is None and rule_action(good, types) == "Approve"  # admit
    bad = DataRule(record_type=T, action=MOVE, mode="conditions", condition={"field": "nope", "op": "eq", "value": 1})
    assert "'nope' is no longer offered" in broken_reason(bad, types) and not unapplied(bad, rt)
    assert await allowed(http, app) == {"Ott": None, "Tor": None, "Tor2": None}  # the Edit cell alone
    # judged as Edit when the role is given on; the declared one as itself
    assert (_judged(T, "move:voucher.gone"), _judged(T, MOVE), _judged(T, "delete")) == ("write", MOVE, "delete")
    r = await http.get(f"{P}/identity/roles/{app.roles['approver']}/data-rules", headers=who("ava"))
    assert "move:voucher.gone" not in [c["action"] for c in r.json()["cells"]]
