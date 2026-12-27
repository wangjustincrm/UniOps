"""Field access, P1.4 slice 1 (docs/design/p1-4-field-access.md): a record type declares the fields that may be
restricted; a role or a unit sets each one hidden / masked / read-only / editable; a person's plan (most visible among
the sources giving the key, never editable unless visible whole: F1) is applied on every read path — the row, the
list's query (filter, sort, group, search, suggest), /meta, export, history, the eye — and on writes; and nobody gives,
grants or logs in as more than they see. Each rule has a deny and an admit."""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from decimal import Decimal

from sqlalchemy import Numeric, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess, check_access_fields
from uniops_base.identity.field_access import compute_plans
from uniops_base.identity.models import FieldAccessLevel, IdentityBase, OrgUnit, Role, User, UserPermission
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.network import ZoneResolver
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.record_access import RECORD_ACCESS
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.sensitive import MaskedRead, declare
from uniops_base.bulk_actions import Action, ActionRegistry
from uniops_base.services import CrudService
from uniops_base.views import Preset, UserViewMixin, ViewService, views_router
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_access_events import events, said  # noqa: F401 — the events fixture

P = "/api/v1"
INSIDE, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders
T = "fa.card"
PHONE = "416-555-0101"  # placeholder


class CBase(DeclarativeBase):
    pass


class C(Record):
    __record_registry__ = Registry("field access test types")


class Card(C, FieldAccess, Audited, CBase, record_type=T, label="Card", read="fa.read", write="fa.write",
           access_fields={"email": AccessField("Email"), "phone": AccessField("Phone"), "note": AccessField("Note"),
                          "credit": AccessField("Credit")}):
    __tablename__ = "fa_cards"
    name: Mapped[str] = mapped_column(String(50), unique=True)
    email: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    note: Mapped[str | None] = mapped_column(String(100), nullable=True)
    credit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)  # summed in the list's totals


declare(Card, {"phone": "phone"}, reveal="fa.reveal")


class CardRead(MaskedRead):
    masks = Card
    id: int
    name: str
    email: str | None = None
    phone: str | None = None
    note: str | None = None
    credit: Decimal | None = None


class CardWrite(BaseModel):
    name: str
    email: str | None = None
    phone: str | None = None
    note: str | None = None


class CardUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    note: str | None = None


class CardRepository(Repository[Card]):
    model = Card
    search_fields = ("name", "phone", "note")
    list_fields = ("name", "email", "phone", "note", "credit")
    summable = ("credit",)
    suggestable = ("note", "phone")
    groupable = ("note", "phone", "name")
    presets = (Preset("by_phone", "By phone", {"sort": [{"field": "phone", "desc": False}],
                                               "filters": [{"field": "note", "op": "eq", "value": "x"},
                                                           {"field": "name", "op": "eq", "value": "Alpha"}]}),)
    default_sort = ("name",)


async def _scrub(uow, record, data) -> None:  # a record action that changes note
    record.note = None


async def _rename(uow, record, data) -> None:  # one that changes only the name
    record.name = record.name + " (renamed)"


CARD_ACTIONS = ActionRegistry(CardRepository, [Action("scrub", permission="fa.write", run=_scrub, label="Scrub",
                                                      versioned=False),
                                               Action("rename", permission="fa.write", run=_rename, label="Rename",
                                                      versioned=False)])


class CardService(CrudService[Card, CardRead, CardWrite, CardUpdate]):
    repo_cls = CardRepository
    read_schema = CardRead
    create_schema = CardWrite
    update_schema = CardUpdate
    read_permission = "fa.read"
    write_permission = "fa.write"
    resource = Resource(path="/cards", history=True, suggest=True, actions=CARD_ACTIONS)
    csv_columns = ("name", "email", "phone", "note")
    csv_key = "name"


class CardView(UserViewMixin, CBase):
    __tablename__ = "fa_views"


class CardViews(ViewService):
    model = CardView
    lists = {"cards": CardService}


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("fa", "Cards")
        g.add("fa.read", "View cards").child("fa.write", "Change cards")
        g.add("fa.reveal", "Reveal card phones")


def peer(scope) -> str | None:
    return dict(scope.get("headers", [])).get(b"x-test-peer", b"").decode() or None


NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, peer_override=peer)
DELEGATE = ["identity.users.read", "identity.users.roles", "identity.users.impersonate", "identity.roles.read",
            "identity.data_rules.read", "identity.data_rules.manage", "identity.org_units.read",
            "identity.org_units.members", "identity.org_units.manage", "identity.roles.manage", "fa.read", "fa.write",
            "fa.reveal"]


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="fields", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ={"IDENTITY_IMPERSONATION": "1"},
                  modules=[identity.MODULE, ModuleDef(name="fa", permissions=Keys(), services=(CardService,),
                                                     app_routers=(lambda a: views_router(CardViews, uow=a.get_uow),))])
    holder["app"] = app
    return app


async def seed(a: BaseApp) -> None:
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: CBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: CBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", list(d.keys()), system=True)
        roles = {k: await ensure_role(s, d, k, keys) for k, keys in {
            "reader": ["fa.read", "fa.reveal"], "writer": ["fa.read", "fa.write", "fa.reveal"], "plain": ["fa.read"],
            "zoned": ["fa.read"], "delegate": DELEGATE, "zoned_writer": ["fa.read", "fa.write"],
            "no_credit": ["fa.read"]}.items()}
        roles["zoned"].zone = roles["zoned_writer"].zone = "intranet"
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "ray", "Ray Reader", roles=["reader"])
        await ensure_user(s, "wes", "Wes Writer", roles=["writer"])
        await ensure_user(s, "pia", "Pia Plain", roles=["plain"])
        await ensure_user(s, "zed", "Zed Zoned", roles=["reader", "zoned"])
        await ensure_user(s, "del", "Del Delegate", roles=["delegate"])
        await ensure_user(s, "nia", "Nia Nobody")
        await ensure_user(s, "zoe", "Zoe Zoned delegate", roles=["delegate", "zoned_writer"])
        await ensure_user(s, "cal", "Cal No credit", roles=["no_credit"])
        dan = await ensure_user(s, "dan", "Dan Direct", roles=["reader"])
        dex = await ensure_user(s, "dex", "Dex Direct")
        await ensure_org_unit(s, "EAST", "East", roles=["plain"])
        await ensure_org_unit(s, "WEST", "West")
        await s.flush()
        s.add(UserPermission(user_ref=dan.id, permission_key="fa.write"))  # F1: a write key, from a source with no
        # levels
        s.add(UserPermission(user_ref=dex.id, permission_key="fa.read"))   # a read key alone: no levels, the default
        levels = [("reader", "note", "hidden"), ("reader", "phone", "masked"), ("writer", "email", "read_only"),
                  ("delegate", "note", "hidden"), ("delegate", "phone", "masked"), ("no_credit", "credit", "hidden")]
        s.add_all(FieldAccessLevel(role_ref=roles[r].id, record_type=T, field=f, level=lv) for r, f, lv in levels)
        s.add_all([Card(name="Alpha", email="a@example.com", phone=PHONE, note="secret one", credit=Decimal("1200.00"),
                        created_by_name="seed"),
                   Card(name="Beta", email="b@example.com", phone="416-555-0102", note="secret two",
                        credit=Decimal("300.50"), created_by_name="seed")])
        await uow.commit()


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    await seed(a)
    yield a
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str, at: str = INSIDE) -> dict[str, str]:
    return {"X-Login": login, "X-Test-Peer": at}


def code(r) -> str:
    return r.json()["error"]["code"]


async def card(http, login: str, name: str = "Alpha", at: str = INSIDE) -> dict:
    r = await http.get(f"{P}/cards", params={"search": name}, headers=who(login, at))
    assert r.status_code == 200, r.text
    return next(i for i in r.json()["items"] if i["name"] == name)


async def card_id(app, name: str = "Alpha") -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(Card.id).where(Card.name == name))


async def role_id(app, key: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(Role.id).where(Role.key == key))


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(User.id).where(User.login == login))


async def access(http, app, role: str, fields: list[dict], login: str = "ava"):
    r = await http.get(f"{P}/identity/roles/{await role_id(app, role)}/access", headers=who("ava"))
    return await http.patch(f"{P}/identity/roles/{await role_id(app, role)}/access", headers=who(login),
                            json={"reason": "test", "base_version": r.json()["version"], "fields": fields})


# ── the row ───────────────────────────────────────────────────────────────────
async def test_a_hidden_field_is_absent_from_the_row_and_nothing_set_changes_nothing(app, http):
    ray = await card(http, "ray")
    assert "note" not in ray and ray["phone"] == "••• ••• 0101"                     # deny: hidden, masked
    pia = await card(http, "pia")
    assert pia["note"] == "secret one" and pia["email"] == "a@example.com"          # admit: nothing set, as before
    r = await http.get(f"{P}/cards/{await card_id(app)}", headers=who("ray"))
    assert r.status_code == 200 and "note" not in r.json()
    assert "note" in (await http.get(f"{P}/cards/{await card_id(app)}", headers=who("ava"))).json()


async def test_a_row_with_no_plan_attached_loses_every_declared_field():
    row = CardRead(id=1, name="x", email="e", phone=None, note="n")
    assert set(row.model_dump(mode="json")) == {"id", "name"}                     # fail closed
    assert row.model_dump()["note"] == "n"                                         # server code: the real value


def test_the_start_refuses_a_masked_default_on_a_field_that_is_not_sensitive():
    assert not any(p.startswith(T) for p in check_access_fields())                  # admit: the test type
    with pytest.raises(TypeError, match="never restricted"):
        class Bad(C, FieldAccess, CBase, record_type="fa.bad", label="Bad", read="fa.read",
                  access_fields={"id": AccessField("Id")}):
            __tablename__ = "fa_bad"
            id: Mapped[int] = mapped_column(primary_key=True)


# ── the list's query (§4.3) ──────────────────────────────────────────────────
async def test_a_hidden_field_cannot_be_filtered_sorted_grouped_or_searched(app, http):
    made_up = await http.get(f"{P}/cards", params={"filter": "nothing:eq:x"}, headers=who("ray"))
    for params in ({"filter": "note:eq:secret one"}, {"sort": "note"}, {"group": "note"}):
        r = await http.get(f"{P}/cards", params=params, headers=who("ray"))
        assert r.status_code == 422 and code(r) in ("query.unknown_field", "query.not_groupable"), r.text  # deny
        assert "note" not in str(r.json()["error"]["details"].get("allowed"))
        a = await http.get(f"{P}/cards", params=params, headers=who("pia"))
        assert a.status_code == 200, a.text                                                 # admit
    assert made_up.status_code == 422 and code(made_up) == "query.unknown_field"
    found = (await http.get(f"{P}/cards", params={"search": "secret"}, headers=who("ray"))).json()["total"]
    assert found == 0                                                                        # deny: not searched
    assert (await http.get(f"{P}/cards", params={"search": "secret"}, headers=who("pia"))).json()["total"] == 2
    r = await http.get(f"{P}/cards/suggest", params={"field": "note"}, headers=who("ray"))
    assert r.status_code == 422
    assert (await http.get(f"{P}/cards/suggest", params={"field": "note"}, headers=who("pia"))).status_code == 200


async def test_a_hidden_number_is_not_searched(app, http, monkeypatch):
    monkeypatch.setattr(CardRepository, "search_numbers", ("credit",))
    found = lambda login: http.get(f"{P}/cards", params={"search": "1200"}, headers=who(login))
    assert (await found("cal")).json()["total"] == 0                                         # deny: credit hidden
    assert (await found("pia")).json()["total"] == 1                                         # admit
    monkeypatch.setattr(CardRepository, "search_fields", ("note",))
    assert (await http.get(f"{P}/cards", params={"search": "secret"}, headers=who("ray"))).json()["total"] == 0  # none left


async def test_a_sensitive_field_is_matched_only_by_its_whole_value_for_everyone(app, http):
    # Q8: phone is sensitive (masked in answers) — Pia (nothing set) and Ava (all keys) alike
    for login in ("pia", "ava"):
        for params in ({"filter": "phone:contains:416"}, {"sort": "phone"}, {"group": "phone"}):
            r = await http.get(f"{P}/cards", params=params, headers=who(login))
            assert r.status_code == 422, (login, params, r.text)                             # deny: bisection
        assert (await http.get(f"{P}/cards/suggest", params={"field": "phone"}, headers=who(login))).status_code == 422
        r = await http.get(f"{P}/cards", params={"filter": f"phone:eq:{PHONE}"}, headers=who(login))
        assert r.status_code == 200 and r.json()["total"] == 1                                # admit: the whole value
        assert (await http.get(f"{P}/cards", params={"search": "0101"}, headers=who(login))).json()["total"] == 0
        assert (await http.get(f"{P}/cards", params={"search": PHONE}, headers=who(login))).json()["total"] == 1


async def test_meta_leaves_out_a_hidden_field_and_says_the_whole_value_fields(app, http):
    ray = {f["name"]: f for f in (await http.get(f"{P}/cards/meta", headers=who("ray"))).json()["fields"]}
    assert "note" not in ray and ray["phone"]["sortable"] is False                           # deny
    assert set(ray["phone"]["operators"]) <= {"eq", "in"}
    pia = {f["name"]: f for f in (await http.get(f"{P}/cards/meta", headers=who("pia"))).json()["fields"]}
    assert "note" in pia and pia["note"]["sortable"] is True                                 # admit
    wes = {f["name"]: f for f in (await http.get(f"{P}/cards/meta", headers=who("wes"))).json()["fields"]}
    assert wes["email"]["editable"] is False and "editable" not in wes["name"]


async def test_a_total_over_a_field_you_cannot_see_whole_is_withheld(app, http, monkeypatch):
    totals = lambda r: r.json()["totals"]  # noqa: E731
    r = await http.get(f"{P}/cards", headers=who("cal"))                               # deny: credit hidden from Cal
    assert r.status_code == 200 and "credit" not in r.text                             # no sum, no word, no column
    assert totals(r) == [{"currency": None, "count": 2, "sums": {}, "withheld": None}]
    r = await http.get(f"{P}/cards", headers=who("pia"))                               # admit: nothing set
    assert totals(r) == [{"currency": None, "count": 2, "sums": {"credit": "1500.50"}, "withheld": None}]
    r = await http.get(f"{P}/cards", params={"group": "name"}, headers=who("cal"))      # a group's totals too
    assert r.status_code == 200 and "credit" not in r.text and "1200" not in r.text
    # Masked: a level only of a sensitive path, and the sensitive kinds are words, so a money field is never masked
    # by a role today; the rule is held all the same, with the plan as it would read.
    monkeypatch.setattr(CardRepository, "_plan", lambda self: {"credit": "masked"})
    r = await http.get(f"{P}/cards", headers=who("pia"))
    assert totals(r) == [{"currency": None, "count": 2, "sums": {},
                          "withheld": {"credit": "Not totalled: you see this field only in part"}}]


# ── export, history, the eye ─────────────────────────────────────────────────
async def test_export_has_no_hidden_column_and_a_masked_one_stays_masked(app, http):
    r = await http.get(f"{P}/cards/export.csv", params={"columns": "note"}, headers=who("ray"))
    assert r.status_code == 422 and code(r) == "export.unknown_column"                     # deny
    full = (await http.get(f"{P}/cards/export.csv", headers=who("ray"))).text
    assert "note" not in full.splitlines()[0] and "secret" not in full and PHONE not in full  # reveal key, masked level
    r = await http.get(f"{P}/cards/export.csv", params={"columns": "note"}, headers=who("pia"))
    assert r.status_code == 200 and "secret one" in r.text                                    # admit
    assert PHONE in (await http.get(f"{P}/cards/export.csv", headers=who("wes"))).text      # reveal key, read-only


async def test_history_withholds_a_hidden_change_and_says_how_many(app, http):
    cid = await card_id(app)
    r = await http.put(f"{P}/cards/{cid}", json={"note": "changed"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    ray = (await http.get(f"{P}/cards/{cid}/audit", headers=who("ray"))).json()[0]
    assert "note" not in (ray["after"] or {}) and ray["withheld"] == 1                       # deny
    pia = (await http.get(f"{P}/cards/{cid}/audit", headers=who("pia"))).json()[0]
    assert pia["after"]["note"] == "changed" and pia["withheld"] == 0                        # admit


async def test_the_eye_is_not_offered_on_a_masked_field(app, http, monkeypatch):
    monkeypatch.setattr(RECORD_ACCESS, "types", C.__record_registry__)  # the reveal's row check finds the test type
    cid = await card_id(app)
    r = await http.post(f"{P}/cards/{cid}/reveal", params={"field": "phone"}, headers=who("ray"))
    assert r.status_code == 403 and code(r) == "field_access.denied"                         # deny: masked level
    r = await http.post(f"{P}/cards/{cid}/reveal", params={"field": "phone"}, headers=who("wes"))
    assert r.status_code == 200 and r.json()["value"] == PHONE, r.text                        # admit
    sens = (await http.get(f"{P}/cards/meta", headers=who("ray"))).json()["sensitive"]
    assert sens == [{"path": "phone", "kind": "phone", "revealable": False}]


# ── writes (§4.2, F1) ────────────────────────────────────────────────────────
async def test_a_read_only_field_is_not_changed_and_an_unchanged_one_is_fine(app, http):
    cid = await card_id(app)
    r = await http.put(f"{P}/cards/{cid}", json={"email": "new@example.com"}, headers=who("wes"))
    assert r.status_code == 403 and code(r) == "field_access.denied"                         # deny
    assert r.json()["error"]["details"]["field"] == "email"
    r = await http.put(f"{P}/cards/{cid}", json={"email": "a@example.com", "name": "Alpha 2"}, headers=who("wes"))
    assert r.status_code == 200, r.text                                                       # admit: unchanged
    r = await http.post(f"{P}/cards", json={"name": "Gamma", "email": "g@example.com"}, headers=who("wes"))
    assert r.status_code == 403 and code(r) == "field_access.denied"
    r = await http.post(f"{P}/cards", json={"name": "Gamma"}, headers=who("wes"))
    assert r.status_code == 201, r.text


async def test_f1_a_write_key_without_levels_does_not_edit_a_field_you_cannot_see(app, http):
    cid = await card_id(app)
    r = await http.put(f"{P}/cards/{cid}", json={"note": "blind"}, headers=who("dan"))
    assert r.status_code == 403 and code(r) == "field_access.denied"                         # deny: read side hidden
    assert r.json()["error"]["details"]["field"] == "note" and "hidden" not in r.text
    r = await http.put(f"{P}/cards/{cid}", json={"name": "Alpha D"}, headers=who("dan"))
    assert r.status_code == 200, r.text                                                       # admit: a visible field
    r = await http.put(f"{P}/cards/{cid}", json={"note": "by ava"}, headers=who("ava"))
    assert r.status_code == 200, r.text


async def test_an_import_with_a_hidden_column_is_refused(app, http):
    files = {"file": ("c.csv", b"name,note\nAlpha,x\n", "text/csv")}
    r = await http.post(f"{P}/cards/import.csv", files=files, headers=who("dan"))
    assert r.status_code == 200 and r.json()["errors"][0]["code"] == "csv.unknown_column"     # deny
    r = await http.post(f"{P}/cards/import.csv", files=files, headers=who("ava"))
    assert r.status_code == 200 and r.json()["ok"] is True                                     # admit


# ── combining sources (§1.3), zones ──────────────────────────────────────────
async def test_most_visible_wins_among_the_sources_and_a_zoned_source_counts_only_from_its_zone(app, http):
    assert "note" in await card(http, "zed", at=INSIDE)                                        # admit: zoned "plain"
    assert "note" not in await card(http, "zed", at=OUTSIDE)                                   # deny: only reader
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        ray = Actor((await uow.session.execute(select(User.user_id).where(User.login == "ray"))).scalar_one(), "Ray")
        plans = await compute_plans(uow.session, ray)
    assert plans[T] == {"note": "hidden", "phone": "masked", "email": "read_only", "credit": "read_only"}             # no write key: read-only


# ── setting a level (§6.1) ───────────────────────────────────────────────────
async def test_nobody_sets_a_level_above_their_own(app, http):
    r = await access(http, app, "plain", [{"record_type": T, "field": "note", "level": "editable"}], login="del")
    assert r.status_code == 403 and code(r) == "role_access.refused"                    # deny: Del sees it hidden
    cell = r.json()["error"]["details"]["cells"][0]
    assert cell["code"] == "field_access.escalation" and cell["field"] == "note"
    r = await access(http, app, "plain", [{"record_type": T, "field": "note", "level": "hidden"}], login="del")
    assert r.status_code == 403                                                                  # nor take it away
    r = await access(http, app, "plain", [{"record_type": T, "field": "email", "level": "read_only"}], login="del")
    assert r.status_code == 200, r.text                                                          # admit: within his own
    r = await access(http, app, "plain", [{"record_type": T, "field": "note", "level": "hidden"}])
    assert r.status_code == 200, r.text                                                          # admit: Ava
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    assert {f["name"]: f["level"] for f in ent["fields"]} == {"email": "read_only", "phone": None, "note": "hidden", "credit": None}
    assert "note" not in await card(http, "pia")


async def test_a_level_is_checked_and_your_own_role_is_not_changed(app, http):
    r = await access(http, app, "plain", [{"record_type": T, "field": "email", "level": "masked"}])
    assert r.status_code == 422 and r.json()["error"]["details"]["cells"][0]["code"] == "field_access.invalid"
    r = await access(http, app, "plain", [{"record_type": T, "field": "name", "level": "hidden"}])
    assert r.status_code == 422                                                                   # not declared
    r = await access(http, app, "delegate", [{"record_type": T, "field": "email", "level": "read_only"}], login="del")
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "data_rule.self"
    r = await access(http, app, "reader", [{"record_type": T, "field": "phone", "level": "read_only"}])
    assert r.status_code == 200, r.text                                                          # admit: sensitive


async def test_your_own_level_is_the_one_you_hold_from_here(app, http):
    # §6 rule 5: Zoe sees note only through an intranet role
    change = [{"record_type": T, "field": "note", "level": "hidden"}]
    r = await access(http, app, "plain", change, login="zoe")
    assert r.status_code == 200, r.text                                                          # admit: inside
    r = await http.get(f"{P}/identity/roles/{await role_id(app, 'plain')}/access", headers=who("ava"))
    r = await http.patch(f"{P}/identity/roles/{await role_id(app, 'plain')}/access", headers=who("zoe", OUTSIDE),
                         json={"reason": "test", "base_version": r.json()["version"],
                               "fields": [{"record_type": T, "field": "note", "level": None}]})
    assert r.status_code == 403, r.text                                                          # deny: outside
    assert r.json()["error"]["details"]["cells"][0]["code"] == "field_access.escalation"


async def test_a_units_levels_follow_the_same_rules(app, http):
    async with app.session_factory() as s:
        west = await s.scalar(select(OrgUnit.id).where(OrgUnit.code == "WEST"))
        version = await s.scalar(select(OrgUnit.version).where(OrgUnit.id == west))
    change = {"reason": "test", "base_version": version,
              "fields": [{"record_type": T, "field": "note", "level": "editable"}]}
    r = await http.patch(f"{P}/identity/org-units/{west}/access", json=change, headers=who("del"))
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "field_access.escalation"
    r = await http.patch(f"{P}/identity/org-units/{west}/access", json=change, headers=who("ava"))
    assert r.status_code == 200, r.text                                                          # admit
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    assert next(f for f in ent["fields"] if f["name"] == "note")["level"] == "editable"


async def test_giving_a_unit_a_role_that_shows_more_fields_is_refused(app, http):
    async with app.session_factory() as s:
        west = await s.scalar(select(OrgUnit.id).where(OrgUnit.code == "WEST"))
    r = await http.post(f"{P}/identity/org-units/{west}/roles", json={"role_id": await role_id(app, "plain")},
                        headers=who("del"))
    assert r.status_code == 403 and code(r) == "org_unit_role.field_escalation"                 # deny
    r = await http.post(f"{P}/identity/org-units/{west}/roles", json={"role_id": await role_id(app, "reader")},
                        headers=who("del"))
    assert r.status_code == 200, r.text                                                           # admit


async def test_a_clone_copies_the_levels(app, http):
    # each copied level is set as rule 1 sets it: from the default — Del (note hidden) may not set note at all
    r = await http.post(f"{P}/identity/roles/{await role_id(app, 'reader')}/clone", headers=who("del"),
                        json={"key": "reader_del", "label": "Reader del", "reason": "test"})
    assert r.status_code == 403 and code(r) == "role_access.refused", r.text                    # deny
    r = await http.post(f"{P}/identity/roles/{await role_id(app, 'reader')}/clone", headers=who("ava"),
                        json={"key": "reader_two", "label": "Reader two", "reason": "test"})
    assert r.status_code in (200, 201), r.text
    r = await http.get(f"{P}/identity/roles/{r.json()['id']}/access", headers=who("ava"))
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    assert {f["name"]: f["level"] for f in ent["fields"]} == {"email": None, "phone": "masked", "note": "hidden", "credit": None}


# ── granting (§6.2) and Login-as (§4.8, F4) ──────────────────────────────────
async def test_granting_a_role_that_shows_more_fields_is_refused(app, http):
    nia = await user_id(app, "nia")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": await role_id(app, "plain")},
                        headers=who("del"))
    assert r.status_code == 403 and code(r) == "user_role.field_escalation"                     # deny: note visible
    assert {"record_type": T, "field": "note", "yours": "hidden"} in r.json()["error"]["details"]["fields"]
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": await role_id(app, "reader")},
                        headers=who("del"))
    assert r.status_code == 200, r.text                                                           # admit
    async with app.session_factory() as s:
        east = await s.scalar(select(OrgUnit.id).where(OrgUnit.code == "EAST"))
    r = await http.post(f"{P}/identity/org-units/{east}/members", json={"user_id": nia}, headers=who("del"))
    assert r.status_code == 403 and code(r) == "org_unit_member.field_escalation"


async def test_login_as_someone_who_sees_or_changes_more_fields_is_refused(app, http):
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'dex')}/impersonate", json={"reason": "support"},
                        headers=who("del"))
    assert r.status_code == 403 and code(r) == "impersonation.field_escalation"                 # deny: note visible
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'ray')}/impersonate", json={"reason": "support"},
                        headers=who("del"))
    assert r.status_code == 200, r.text                                                           # admit


async def test_login_as_compares_the_write_side_too(app, http):
    # F4: Del reads email whole but may not change it (his role: read-only); Dan reads it whole too, and changes it
    # (his direct fa.write gives the default, editable) — the read side alone would let Del in
    r = await access(http, app, "delegate", [{"record_type": T, "field": "email", "level": "read_only"}])
    assert r.status_code == 200, r.text
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'dan')}/impersonate", json={"reason": "support"},
                        headers=who("del"))
    assert r.status_code == 403 and code(r) == "impersonation.field_escalation"                 # deny: Dan edits email
    assert r.json()["error"]["details"]["fields"] == [{"record_type": T, "field": "email"}]
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'ray')}/impersonate", json={"reason": "support"},
                        headers=who("del"))
    assert r.status_code == 200, r.text                                                          # admit: Ray reads it


async def test_11_a_running_login_as_ends_when_the_target_comes_to_see_more_fields(app, http):
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'ray')}/impersonate", json={"reason": "support"},
                        headers=who("del"))
    sid = r.json()["session_id"]
    as_ray = {**who("del"), "X-Impersonation": sid}
    assert (await http.get(f"{P}/me", headers=as_ray)).json()["name"] == "Ray Reader"
    r = await access(http, app, "reader", [{"record_type": T, "field": "phone", "level": "hidden"}])
    assert r.status_code == 200, r.text
    assert (await http.get(f"{P}/me", headers=as_ray)).status_code == 200  # admit: Ray sees less, still allowed
    r = await access(http, app, "reader", [{"record_type": T, "field": "note", "level": "editable"}])
    assert r.status_code == 200, r.text
    r = await http.get(f"{P}/me", headers=as_ray)
    assert r.status_code == 403 and code(r) == "impersonation.ended"  # deny: Ray now sees the note, Del does not
    assert r.json()["error"]["details"]["cause"] == "fields_changed"
    assert (await http.get(f"{P}/me", headers=who("del"))).json()["name"] == "Del Delegate"


# ── a person's levels and their sources ──────────────────────────────────────
async def test_a_persons_access_says_each_fields_level_and_where_it_comes_from(app, http):
    r = await http.get(f"{P}/identity/users/{await user_id(app, 'zed')}/access", headers=who("ava"))
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    note = next(f for f in ent["fields"] if f["name"] == "note")
    assert note["level"] == "read_only"                                                           # Ava asks from inside
    assert {(s["role_label"], s["level"], s["counts_here"]) for s in note["sources"]} == {
        ("Reader", "hidden", True), ("Zoned", "editable", True)}
    r = await http.get(f"{P}/identity/users/{await user_id(app, 'zed')}/access", headers=who("ava", OUTSIDE))
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    note = next(f for f in ent["fields"] if f["name"] == "note")
    assert note["level"] == "hidden"                                                              # from outside
    assert {(s["role_label"], s["counts_here"]) for s in note["sources"]} == {("Reader", True), ("Zoned", False)}


# ── slice 2: /allowed, /meta, record actions, views ──────────────────────────
async def test_allowed_says_each_field_below_editable_with_its_reason(app, http):
    cid = await card_id(app)
    wes = (await http.get(f"{P}/cards/{cid}/allowed", headers=who("wes"))).json()
    assert wes["fields"] == {"email": {"level": "read_only", "reason":
                                       "You may see Email but not change it: Writer gives Email read-only."}}  # deny
    dan = (await http.get(f"{P}/cards/{cid}/allowed", headers=who("dan"))).json()["fields"]
    assert dan["note"] == {"level": "hidden", "reason": None} and dan["phone"]["level"] == "masked"
    assert "Reader gives Phone masked" in dan["phone"]["reason"]
    assert "fields" not in (await http.get(f"{P}/cards/{cid}/allowed", headers=who("ava"))).json()     # admit


async def test_a_refused_change_names_the_role(app, http):
    r = await http.put(f"{P}/cards/{await card_id(app)}", json={"email": "x@example.com"}, headers=who("wes"))
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == \
        "You may see Email but not change it: Writer gives Email read-only."
    r = await http.put(f"{P}/cards/{await card_id(app)}", json={"note": "x"}, headers=who("dan"))
    assert r.json()["error"]["details"]["reason"] == "You may not change this field."   # hidden: never says why


async def test_meta_says_the_levels_the_search_fields_and_whether_one_may_create(app, http, monkeypatch):
    ray = (await http.get(f"{P}/cards/meta", headers=who("ray"))).json()
    assert ray["field_access"]["note"] == {"level": "hidden", "reason": None}
    assert ray["search_fields"] == ["name", "phone"]                                          # deny: no note
    pia = (await http.get(f"{P}/cards/meta", headers=who("pia"))).json()
    assert pia["search_fields"] == ["name", "phone", "note"]                                  # admit
    # UX round 4 H1: the masked phone is searched by its whole value only, and the meta says so (the hint and chip)
    assert ray["search_whole"] == ["phone"]                                                   # deny: whole value
    assert "name" not in ray["search_whole"]                                                  # admit: a part matches
    assert pia["field_access"]["note"]["level"] == "read_only"  # no write key: she reads every field, changes none
    assert "field_access" not in (await http.get(f"{P}/cards/meta", headers=who("ava"))).json()
    wes = (await http.get(f"{P}/cards/meta", headers=who("wes"))).json()
    assert wes["capabilities"]["create"] == {"allowed": True, "reason": None}                 # email is optional

    class Strict(CardWrite):
        email: str
    monkeypatch.setattr(CardService, "create_schema", Strict)
    wes = (await http.get(f"{P}/cards/meta", headers=who("wes"))).json()
    assert wes["capabilities"]["create"] == {"allowed": False, "reason": "You cannot create a card: Email is required, "
                                             "and you may not set it (Writer gives Email read-only)."}  # deny
    assert (await http.get(f"{P}/cards/meta", headers=who("ava"))).json()["capabilities"]["create"]["allowed"] is True
    assert (await http.get(f"{P}/cards/meta", headers=who("pia"))).json()["capabilities"]["create"]["allowed"] is False


async def test_a_record_action_that_changes_a_field_you_may_not_change_fails_that_record(app, http):
    cid = await card_id(app)
    r = await http.post(f"{P}/cards/actions/scrub", json={"ids": {str(cid): None}}, headers=who("dan"))
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["status"] == "failed" and res["code"] == "field_access.denied"               # deny: note hidden
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        assert (await uow.session.get(Card, cid)).note == "secret one"                       # undone
    r = await http.post(f"{P}/cards/actions/rename", json={"ids": {str(cid): None}}, headers=who("dan"))
    assert r.json()["results"][0]["status"] == "done"                     # admit: a field he may change
    r = await http.post(f"{P}/cards/actions/scrub", json={"ids": {str(cid): None}}, headers=who("ava"))
    assert r.json()["results"][0]["status"] == "done"                                       # admit


async def test_a_view_loses_for_this_person_what_they_may_not_run_and_keeps_the_rest(app, http):
    state = {"version": 1, "sort": [{"field": "phone", "desc": False}, {"field": "name", "desc": False}],
             "filters": [{"field": "note", "op": "eq", "value": "secret one"},
                         {"field": "phone", "op": "contains", "value": "416"},
                         {"field": "phone", "op": "eq", "value": PHONE}],
             "group": [{"field": "phone"}]}
    r = await http.post(f"{P}/views", json={"resource": "cards", "name": "Mine", "state": state}, headers=who("ray"))
    assert r.status_code == 201, r.text
    got = r.json()
    assert got["stale"] is True and got["state"]["sort"] == [{"field": "name", "desc": False}]  # sort on phone dropped
    assert got["state"]["filters"] == [{"field": "phone", "op": "eq", "value": PHONE}] and got["state"]["group"] == []
    # the rest of the view runs; the dropped parts asked directly are still refused
    params = {"sort": "name", "filter": f"phone:eq:{PHONE}"}
    assert (await http.get(f"{P}/cards", params=params, headers=who("ray"))).json()["total"] == 1
    assert (await http.get(f"{P}/cards", params={"sort": "phone"}, headers=who("ray"))).status_code == 422
    # Pia (nothing set) keeps her note filter; the sensitive sort goes for everyone (Q8)
    r = await http.post(f"{P}/views", json={"resource": "cards", "name": "Hers", "state": state}, headers=who("pia"))
    assert {f["field"] for f in r.json()["state"]["filters"]} == {"note", "phone"}
    assert r.json()["state"]["sort"] == [{"field": "name", "desc": False}]
    # a system view too
    ray = (await http.get(f"{P}/cards/meta", headers=who("ray"))).json()["views"][0]["state"]
    assert ray["sort"] == [] and ray["filters"] == [{"field": "name", "op": "eq", "value": "Alpha"}]
    pia = (await http.get(f"{P}/cards/meta", headers=who("pia"))).json()["views"][0]["state"]
    assert len(pia["filters"]) == 2



# ── changing another person's e-mail (security read 2026-12-23): as Login-as, no fields past your own ─────────────
async def test_changing_the_e_mail_of_someone_who_sees_more_fields_is_refused(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        mgr = await ensure_role(s, d, "mail_mgr", ["identity.users.read", "identity.users.manage", "fa.read"])
        hid = await ensure_role(s, d, "note_hidden", ["fa.read"])
        await ensure_user(s, "moe", "Moe Mail", email="moe@example.com", roles=["mail_mgr"])
        await ensure_user(s, "hal", "Hal Hidden", email="hal@example.com", roles=["note_hidden"])
        await s.flush()
        s.add_all(FieldAccessLevel(role_ref=r.id, record_type=T, field="note", level="hidden") for r in (mgr, hid))
        await uow.commit()

    async def put(login: str, by: str, new: str):
        async with app.session_factory() as s:
            uid, version = (await s.execute(select(User.id, User.version).where(User.login == login))).one()
        return await http.put(f"{P}/identity/users/{uid}?version={version}", json={"email": new}, headers=who(by))

    r = await put("pia", "moe", "moe-owns@evil.test")  # Pia: the same key, the note visible
    assert r.status_code == 403 and code(r) == "impersonation.field_escalation", r.text            # deny
    assert {"record_type": T, "field": "note"} in r.json()["error"]["details"]["fields"]
    r = await put("hal", "moe", "hal-new@example.com")
    assert r.status_code == 200, r.text                                                           # admit: the same
    r = await put("moe", "moe", "moe-new@example.com")
    assert r.status_code == 200, r.text                                                           # admit: your own


async def test_14b_a_field_level_change_says_from_and_to_and_a_refused_one_says_nothing(app, http, events):
    async with app.session_factory() as s:
        west = await s.scalar(select(OrgUnit.id).where(OrgUnit.code == "WEST"))
        version = await s.scalar(select(OrgUnit.version).where(OrgUnit.id == west))
    change = {"reason": "west desk", "base_version": version,
              "fields": [{"record_type": T, "field": "note", "level": "editable"}]}
    r = await http.patch(f"{P}/identity/org-units/{west}/access", json=change, headers=who("del"))
    assert r.status_code == 403 and said(events, "field_access_changed") == []  # deny: refused, nothing said
    r = await http.patch(f"{P}/identity/org-units/{west}/access", json=change, headers=who("ava"))
    assert r.status_code == 200, r.text
    [e] = said(events, "field_access_changed")
    assert (e["org_unit"], e["record_type"], e["field"], e["level_from"], e["level_to"], e["reason"]) == (
        "WEST", T, "note", "default", "editable", "west desk")
