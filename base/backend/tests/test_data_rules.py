"""Data access, P1.2 slice 1 (docs/design/p1-2-data-rules.md): a record type that opts in is deny by default, and a
person sees the rows their roles' and units' Read rules give — through every surface (list, count, search, suggest,
export, by id, history, ORM UPDATE / DELETE, the identity map, a child type), never past the one 404. Each rule has a
deny and an admit; the operators' SQL side agrees with their Python side on every row. The editor's operations: the
types, a cell set and retired, the preview, and who may change what (R1, keys first, no wider rows than your own)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from pydantic import ConfigDict
from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, Numeric, String, delete, event, select, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import FixedClock, use_clock
from uniops_base.data_rules import ORG_UNIT_TREE, Bindings, DataRules, RuleField, Through, compile_block, validate
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.identity.data_rules import RuleScopePolicy, opt_in
from uniops_base.identity.models import DataRule, IdentityBase, OrgUnit, Role, User, UserPermission
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.network import ZoneResolver
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule
from uniops_base.records import Record, finalize_record_types
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.sensitive import MaskedRead
from uniops_base.services import CrudService
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P = "/api/v1"
INSIDE, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders
T = "led.ledger"


class LBase(DeclarativeBase):
    pass


class R(Record):
    __record_registry__ = Registry("data rules test types")


class LedgerAccount(R, LBase, record_type="led.account", label="Account", read="led.read", write="led.write",
                    title="region"):
    """The related record of slice 3's one hop (§4): a ledger's account, in a region. Not opted in itself."""
    __tablename__ = "pt_ledger_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    region: Mapped[str] = mapped_column(String(30), index=True)


# FieldAccess (P1.4): Amount may be restricted; no level is set here, so every test but the field ones sees it.
class Ledger(R, DataRules, FieldAccess, Audited, LBase, record_type=T, label="Ledger", read="led.read",
             write="led.write", access_fields={"amount": AccessField("Amount")},
             rule_fields={"name": RuleField("Name", kind="text"),
                          "owner_id": RuleField("Owner", kind="person"),
                          "org_unit_id": RuleField("Organization unit", kind="tree", tree=ORG_UNIT_TREE),
                          "amount": RuleField("Amount", kind="number", currency="CAD",
                                              help="The ledger line's total, before tax."),
                          "due": RuleField("Due", kind="date"),
                          "status": RuleField("Status", kind="enum", choices=(("open", "Open"), ("done", "Done")),
                                              role="state"),
                          "account.region": RuleField("Account › Region", kind="text",
                                                      through=Through("led.account", "account_id"))}):
    __tablename__ = "pt_ledgers"
    name: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True, index=True)
    due: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("pt_ledger_accounts.id"), nullable=True, index=True)


class LedgerNote(R, LBase, record_type="led.note", label="Ledger note", read="led.read", parent=T,
                 parent_key="ledger_id"):
    __tablename__ = "pt_ledger_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    ledger_id: Mapped[int] = mapped_column(ForeignKey("pt_ledgers.id"), index=True)
    text: Mapped[str] = mapped_column(String(50))


class LedgerRead(MaskedRead):  # a MaskedRead: Ledger declares access fields (P1.4)
    model_config = ConfigDict(from_attributes=True)
    masks = Ledger
    id: int
    name: str | None


class LedgerRepository(Repository[Ledger]):
    model = Ledger
    search_fields = ("name",)
    filterable = {"name": FilterRule(Ledger.name, ops=frozenset({"eq", "contains"}))}
    suggestable = ("name",)
    sortable = {"id": Ledger.id}
    default_sort = ("id",)


class LedgerService(CrudService[Ledger, LedgerRead, LedgerRead, LedgerRead]):
    repo_cls = LedgerRepository
    read_schema = LedgerRead
    create_schema = LedgerRead
    update_schema = LedgerRead
    read_permission = "led.read"
    write_permission = "led.write"
    resource = Resource(path="/ledgers", history=True)
    csv_columns = ("name",)


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("led", "Ledgers").add("led.read", "View ledgers").child("led.write", "Change ledgers")


def peer(scope) -> str | None:
    return dict(scope.get("headers", [])).get(b"x-test-peer", b"").decode() or None


NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, peer_override=peer)
IMPERSONATE = "identity.users.impersonate"


def build(environ: dict[str, str] | None = None) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="rules", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ=environ or {},
                  modules=[identity.MODULE, ModuleDef(name="led", permissions=Keys(), services=(LedgerService,))])
    holder["app"] = app
    return app


TODAY = date(2026, 12, 15)
# (name, owner login, unit code, amount, due, status)
ROWS = [
    ("Toronto rent", "ray", "TOR", "100", "2026-12-15", "open"),
    ("tor%_x", "tom", "TOR", "101", "2026-12-14", "done"),
    ("Ottawa", None, "NORTH", "50", "2026-09-16", "open"),
    ("East one", None, "EAST", None, "2026-09-15", "open"),
    ("", None, None, "0", None, "done"),
    (None, "dan", None, "7.5", "2027-01-01", "open"),
]


async def seed(a: BaseApp) -> dict[str, int]:
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: LBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: LBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", [k for k in d.keys() if k != IMPERSONATE], system=True)
        await ensure_role(s, d, "reader", ["led.read"])
        await ensure_role(s, d, "writer", ["led.read", "led.write"])
        zoned = await ensure_role(s, d, "intranet_reader", ["led.read"])
        zoned.zone = "intranet"
        # a lesser administrator: may change data access of roles holding only led.read
        await ensure_role(s, d, "delegate", ["identity.roles.read", "identity.data_rules.read",
                                             "identity.data_rules.manage", "led.read"])
        await ensure_role(s, d, "nobody_rules", ["identity.roles.read", "identity.data_rules.read", "led.read"])
        await ensure_role(s, d, "unrelated", ["identity.users.read"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "ray", "Ray Reader", roles=["reader"])
        await ensure_user(s, "wes", "Wes Writer", roles=["writer"])
        await ensure_user(s, "tom", "Tom Toronto")
        await ensure_user(s, "zed", "Zed Intranet", roles=["intranet_reader"])
        await ensure_user(s, "del", "Del Delegate", roles=["delegate"])
        await ensure_user(s, "vic", "Vic Viewer", roles=["nobody_rules"])
        await ensure_user(s, "nia", "Nia Nobody")
        dan = await ensure_user(s, "dan", "Dan Direct")
        s.add(UserPermission(user_ref=dan.id, permission_key="led.read"))
        await ensure_org_unit(s, "NORTH", "North", roles=["reader"])
        await ensure_org_unit(s, "TOR", "Toronto", parent="NORTH", members=["tom"])
        await ensure_org_unit(s, "EAST", "East", members=["ray"])
        await s.flush()
        users = dict((await s.execute(select(User.login, User.user_id))).all())
        units = dict((await s.execute(select(OrgUnit.code, OrgUnit.id))).all())
        ontario, quebec = LedgerAccount(region="Ontario"), LedgerAccount(region="Quebec")
        s.add_all([ontario, quebec])
        await s.flush()
        account = {"Toronto rent": ontario.id, "Ottawa": ontario.id, "East one": quebec.id}  # slice 3's one hop
        ids = {}
        for name, owner, unit, amount, due, status in ROWS:
            row = Ledger(name=name, owner_id=users.get(owner), org_unit_id=units.get(unit),
                         account_id=account.get(name),
                         amount=Decimal(amount) if amount else None, due=date.fromisoformat(due) if due else None,
                         status=status, created_by_name="seed")
            s.add(row)
            await s.flush()
            ids[name] = row.id
            s.add(LedgerNote(ledger_id=row.id, text=f"note of {name}"))
        assert await opt_in(s, T) is True
        assert await opt_in(s, T) is False  # once
        await uow.commit()
    return ids


async def started(environ: dict[str, str] | None = None) -> BaseApp:
    use_clock(FixedClock(datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)))
    a = build(environ)
    a.ids = await seed(a)
    return a


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await started()
    yield a
    use_clock(None)
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str, at: str = INSIDE) -> dict[str, str]:
    return {"X-Login": login, "X-Test-Peer": at}


async def ids_of(http, login: str, at: str = INSIDE, **params) -> list[int]:
    r = await http.get(f"{P}/ledgers", params={"page_size": 100, **params}, headers=who(login, at))
    assert r.status_code == 200, r.text
    return sorted(i["id"] for i in r.json()["items"])


async def role_id(app, key: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(Role.id).where(Role.key == key))


async def unit_id(app, code: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(OrgUnit.id).where(OrgUnit.code == code))


async def set_cell(http, app, login: str, mode: str, condition=None, *, role="reader", unit=None, reason="test"):
    path = f"org-units/{await unit_id(app, unit)}" if unit else f"roles/{await role_id(app, role)}"
    return await http.put(f"{P}/identity/{path}/data-rules/{T}/read",
                          json={"mode": mode, "condition": condition, "reason": reason}, headers=who(login))


def code(r) -> str:
    return r.json()["error"]["code"]


OTTAWA = {"field": "name", "op": "eq", "value": "Ottawa"}


# ── opting in, deny by default, All ─────────────────────────────────────────
async def test_opting_in_seeds_all_for_the_roles_with_the_read_key_and_all_adds_no_where(app, http):
    async with app.session_factory() as s:
        seeded = {r for r, in (await s.execute(select(Role.key).join(DataRule, DataRule.role_ref == Role.id)))}
    assert seeded == {"admin", "reader", "writer", "intranet_reader", "delegate", "nobody_rules"}  # not "unrelated"
    every = sorted(app.ids.values())
    seen: list[str] = []
    hook = lambda *a: seen.append(a[2])  # noqa: E731
    event.listen(app.engine.sync_engine, "before_cursor_execute", hook)
    try:
        assert await ids_of(http, "ray") == every
    finally:
        event.remove(app.engine.sync_engine, "before_cursor_execute", hook)
    listing = [q for q in seen if "FROM pt_ledgers" in q and "count(" not in q.lower()]  # account_id: no
    assert listing and all("WHERE" not in q for q in listing)  # All: no condition at all


async def test_a_role_with_the_key_and_no_read_rule_sees_no_row_on_any_surface(app, http):
    hidden = app.ids["Toronto rent"]
    assert (await set_cell(http, app, "ava", "none")).status_code == 200
    h = who("ray")
    assert await ids_of(http, "ray") == []
    assert (await http.get(f"{P}/ledgers/count", headers=h)).json() == {"total": 0}
    assert (await http.get(f"{P}/ledgers", params={"q": "Toronto"}, headers=h)).json()["items"] == []
    assert (await http.get(f"{P}/ledgers/suggest", params={"field": "name", "q": "T"}, headers=h)).json() == []
    export = await http.get(f"{P}/ledgers/export.csv", headers=h)
    assert export.status_code == 200 and "Toronto" not in export.text
    by_id = await http.get(f"{P}/ledgers/{hidden}", headers=h)
    missing = await http.get(f"{P}/ledgers/999999", headers=h)
    assert by_id.status_code == missing.status_code == 404
    assert by_id.json()["error"]["code"] == missing.json()["error"]["code"]
    assert (await http.get(f"{P}/ledgers/{hidden}/audit", headers=h)).status_code == 404
    # the admit: the administrator's All, on the same surfaces
    a = who("ava")
    assert (await http.get(f"{P}/ledgers/{hidden}", headers=a)).status_code == 200
    assert (await http.get(f"{P}/ledgers/count", headers=a)).json() == {"total": len(ROWS)}
    assert "Toronto" in (await http.get(f"{P}/ledgers/export.csv", headers=a)).text
    assert (await http.get(f"{P}/ledgers/suggest", params={"field": "name", "q": "T"}, headers=a)).json()


async def test_a_key_given_directly_carries_no_rows_and_a_role_rule_does(app, http):
    assert await ids_of(http, "dan") == []  # led.read held directly: deny by default
    assert (await http.get(f"{P}/ledgers", headers=who("nia"))).status_code == 403
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        dan = await uow.session.scalar(select(User).where(User.login == "dan"))
        await uow.session.execute(sa.insert(identity.UserRole.__table__).values(
            user_ref=dan.id, role_ref=await role_id(app, "reader"), created_by_name="t"))
        await uow.commit()
    assert await ids_of(http, "dan") == sorted(app.ids.values())


async def test_the_key_must_count_from_here_for_its_rules_to_count(app, http):
    every = sorted(app.ids.values())
    assert await ids_of(http, "zed", INSIDE) == every
    r = await http.get(f"{P}/ledgers", headers=who("zed", OUTSIDE))
    assert r.status_code == 403  # the role counts only from the intranet: its key, and so its rows


# ── operators: SQL side == Python side, deny and admit ──────────────────────
CASES = [
    ({"field": "name", "op": "eq", "value": "Ottawa"}, {"Ottawa"}),
    ({"field": "name", "op": "in", "value": ["Ottawa", "East one"]}, {"Ottawa", "East one"}),
    ({"field": "name", "op": "contains", "value": "TOR"}, {"Toronto rent", "tor%_x"}),  # any case
    ({"field": "name", "op": "contains", "value": "%_"}, {"tor%_x"}),  # % and _ are plain characters
    ({"field": "name", "op": "starts_with", "value": "east"}, {"East one"}),
    ({"field": "name", "op": "is_empty"}, {"", None}),  # NULL and ''
    ({"field": "amount", "op": "lte", "value": 100}, {"Toronto rent", "Ottawa", "", None}),  # 101 out, boundary in
    ({"field": "amount", "op": "gt", "value": 100}, {"tor%_x"}),
    ({"field": "amount", "op": "between", "value": [50, None]}, {"Toronto rent", "tor%_x", "Ottawa"}),
    ({"field": "amount", "op": "is_empty"}, {"East one"}),
    ({"field": "due", "op": "gte", "value": {"var": "today", "days": -90}}, {"Toronto rent", "tor%_x", "Ottawa", None}),
    ({"field": "due", "op": "lt", "value": {"var": "today"}}, {"tor%_x", "Ottawa", "East one"}),
    ({"field": "status", "op": "eq", "value": "done"}, {"tor%_x", ""}),
    ({"not": {"field": "amount", "op": "gt", "value": 50}}, {"Ottawa", "East one", "", None}),  # NULL amount: not > 50
    ({"any": [{"field": "name", "op": "eq", "value": "Ottawa"}, {"field": "status", "op": "eq", "value": "done"}]},
     {"Ottawa", "tor%_x", ""}),
    ({"all": [{"field": "status", "op": "eq", "value": "open"}, {"not": {"field": "name", "op": "is_empty"}}]},
     {"Toronto rent", "Ottawa", "East one"}),
    ({"not": {"any": [{"field": "status", "op": "eq", "value": "open"}, {"field": "name", "op": "is_empty"}]}},
     {"tor%_x"}),
    ({"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}}, {"Toronto rent"}),  # as Ray
    ({"field": "org_unit_id", "op": "under", "value": {"var": "me.org_units"}}, {"East one"}),  # Ray is in East
    ({"field": "org_unit_id", "op": "in", "value": {"var": "me.org_units"}}, {"East one"}),
]


@pytest.mark.parametrize("condition,names", CASES)
async def test_each_operator_admits_exactly_its_rows_in_sql_and_in_python(app, http, condition, names):
    assert not validate(condition, Ledger.__record_type__.capabilities["rules"])
    r = await set_cell(http, app, "ava", "conditions", condition)
    assert r.status_code == 200, r.text
    want = sorted(app.ids[n] for n in names)
    assert await ids_of(http, "ray") == want  # SQL side
    async with app.session_factory() as s:
        ray = await s.scalar(select(User.user_id).where(User.login == "ray"))
        east = await unit_id(app, "EAST")
        b = Bindings(ray, (east,), (), TODAY, {ORG_UNIT_TREE: {east: frozenset({east})}})
        cond = compile_block("conditions", condition, Ledger.__record_type__, b)
        df.grant_system(s, "compare the two sides")
        rows = (await s.execute(select(Ledger))).scalars().all()
        assert sorted(x.id for x in rows if cond.admits(x)) == want  # Python side


async def test_under_a_node_covers_it_and_below_and_a_moved_or_missing_node_follows(app, http):
    north, east = await unit_id(app, "NORTH"), await unit_id(app, "EAST")
    under_north = {"field": "org_unit_id", "op": "under", "value": [north]}
    assert (await set_cell(http, app, "ava", "conditions", under_north)).status_code == 200
    assert await ids_of(http, "ray") == sorted([app.ids["Toronto rent"], app.ids["tor%_x"], app.ids["Ottawa"]])
    assert (await set_cell(http, app, "ava", "conditions", {"field": "org_unit_id", "op": "under",
                                                             "value": [east]})).status_code == 200
    assert await ids_of(http, "ray") == [app.ids["East one"]]  # East's, not North's
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # a node that no longer exists names nothing
        await uow.session.execute(update(DataRule).where(DataRule.revoked_at.is_(None), DataRule.mode == "conditions")
                                  .values(condition={"field": "org_unit_id", "op": "under", "value": [987654]}))
        await uow.commit()
    assert await ids_of(http, "ray") == []


async def test_source_org_unit_is_the_unit_that_gives_the_role(app, http):
    cond = {"field": "org_unit_id", "op": "under", "value": {"var": "source.org_unit"}}
    assert (await set_cell(http, app, "ava", "conditions", cond)).status_code == 200
    north_rows = sorted([app.ids["Toronto rent"], app.ids["tor%_x"], app.ids["Ottawa"]])
    assert await ids_of(http, "tom") == north_rows  # reader given by North: North and below
    assert await ids_of(http, "ray") == []  # reader given to Ray directly: no unit, no rows


async def test_a_unit_cell_adds_to_what_its_roles_give_its_members_and_the_members_below(app, http):
    own = {"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}}
    assert (await set_cell(http, app, "ava", "conditions", own)).status_code == 200
    assert await ids_of(http, "tom") == [app.ids["tor%_x"]]
    east_rows = {"field": "name", "op": "eq", "value": "East one"}
    r = await set_cell(http, app, "ava", "conditions", east_rows, unit="NORTH")
    assert r.status_code == 200, r.text
    assert await ids_of(http, "tom") == sorted([app.ids["tor%_x"], app.ids["East one"]])  # OR across the blocks
    assert await ids_of(http, "ray") == [app.ids["Toronto rent"]]  # not in North: its cell adds nothing for him
    assert (await set_cell(http, app, "ava", "none", unit="NORTH")).status_code == 200
    assert await ids_of(http, "tom") == [app.ids["tor%_x"]]


async def test_a_broken_block_denies_and_the_other_blocks_still_count(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        rid = await role_id(app, "reader")
        await s.execute(update(DataRule).where(DataRule.role_ref == rid).values(revoked_at=sa.func.now()))
        s.add(DataRule(role_ref=rid, record_type=T, action="read", mode="conditions",
                       condition={"field": "salary", "op": "eq", "value": 1}))
        await uow.commit()
    assert await ids_of(http, "ray") == []
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(DataRule(role_ref=rid, record_type=T, action="read", mode="conditions",
                                 condition={"field": "name", "op": "eq", "value": "Ottawa"}))
        await uow.commit()
    assert await ids_of(http, "ray") == [app.ids["Ottawa"]]


async def test_a_retired_role_or_an_archived_unit_gives_no_rows(app, http):
    assert await ids_of(http, "tom") == sorted(app.ids.values())
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        unit = await uow.session.scalar(select(OrgUnit).where(OrgUnit.code == "NORTH"))
        unit.active = False
        await uow.commit()
    assert (await http.get(f"{P}/ledgers", headers=who("tom"))).status_code == 403  # no key, no rows


# ── the bypass routes ───────────────────────────────────────────────────────
async def person(app, login: str) -> Actor:
    async with app.session_factory() as s:
        a = await identity.principal_by_login(s, login)
    from uniops_base.network import RequestNetwork
    return Actor(a.user_id, a.name, role=a.role, network=RequestNetwork(INSIDE, frozenset({"intranet"})))


async def test_orm_update_and_delete_by_query_reach_only_the_visible_rows(app, http):
    assert (await set_cell(http, app, "ava", "conditions", OTTAWA, role="writer")).status_code == 200
    async with app.uow_factory(await person(app, "wes")) as uow:
        r = await uow.session.execute(update(Ledger).values(status="x").execution_options(synchronize_session=False))
        assert r.rowcount == 1
        r = await uow.session.execute(delete(LedgerNote).execution_options(synchronize_session=False))
        assert r.rowcount == 1  # a child follows its parent: only the visible ledger's note
        await uow.rollback()
    async with app.uow_factory(await person(app, "ray")) as uow:  # sees every row, holds no write key: writes none
        r = await uow.session.execute(update(Ledger).values(status="x").execution_options(synchronize_session=False))
        assert r.rowcount == 0
        await uow.rollback()
    async with app.uow_factory(await person(app, "ava")) as uow:
        r = await uow.session.execute(update(Ledger).values(status="x").execution_options(synchronize_session=False))
        assert r.rowcount == len(ROWS)
        await uow.rollback()


async def test_children_follow_and_the_identity_map_hands_back_nothing_hidden(app, http):
    assert (await set_cell(http, app, "ava", "conditions", OTTAWA)).status_code == 200
    hidden, shown = app.ids["Toronto rent"], app.ids["Ottawa"]
    async with app.uow_factory(await person(app, "ray")) as uow:
        s = uow.session
        notes = (await s.execute(select(LedgerNote))).scalars().all()
        assert [n.ledger_id for n in notes] == [shown]
        with df.integrity(s, "load every row into the identity map"):
            every = (await s.execute(select(Ledger))).scalars().all()
        assert len(every) == len(ROWS)  # integrity sees all (bookkeeping: never from api/)
        assert await s.get(Ledger, hidden) is None  # held in the identity map, still not handed back
        assert (await s.get(Ledger, shown)).id == shown


async def test_a_session_with_no_scope_context_is_refused_on_an_opted_in_type_whatever_the_mode(app):
    old = df.MISSING.mode
    df.MISSING.mode = df.WARN
    try:
        async with app.session_factory() as s:
            with pytest.raises(df.DataScopeMissing):
                await s.execute(select(Ledger))
            with pytest.raises(df.DataScopeMissing):
                await s.execute(select(LedgerNote))  # its child too
            assert (await s.execute(select(User))).scalars().first() is not None  # another type: the mode (WARN)
            df.grant_system(s, "a script that says so")
            assert len((await s.execute(select(Ledger))).scalars().all()) == len(ROWS)
    finally:
        df.MISSING.mode = old


async def test_a_unit_of_work_not_prepared_denies_rather_than_shows_everything(app):
    plain = df.ScopeContext(await person(app, "ray"), df.POLICY)  # no rules read
    assert RuleScopePolicy().spec(plain, T) is not None and not RuleScopePolicy().spec(plain, T).admits(object())
    assert RuleScopePolicy().spec(plain, "identity.user") is None  # not opted in: unrestricted


# ── the editor's operations ─────────────────────────────────────────────────
async def test_the_types_list_fields_operators_variables_and_choices(app, http):
    r = await http.get(f"{P}/identity/data-rules/types", headers=who("ava"))
    assert r.status_code == 200, r.text
    led = next(t for t in r.json() if t["key"] == T)
    fields = {f["name"]: f for f in led["fields"]}
    assert set(fields) == {"name", "owner_id", "org_unit_id", "amount", "due", "status", "account.region"}
    assert "under" in fields["org_unit_id"]["ops"] and "contains" not in fields["org_unit_id"]["ops"]
    assert {v["name"] for v in fields["org_unit_id"]["variables"]} == {
        "me.org_units", "me.managed_units", "source.org_unit"}
    assert {c["label"] for c in fields["org_unit_id"]["choices"]} == {"North", "Toronto", "East"}
    assert "Ray Reader" in {c["label"] for c in fields["owner_id"]["choices"]}
    assert [(a["action"], a["key"]) for a in led["actions"] if a["live"]] == [
        ("read", "led.read"), ("write", "led.write"), ("delete", "led.write"), ("export", "led.read")]
    assert fields["status"]["role"] == "state" and fields["owner_id"]["role"] == "scope"
    # components.md §1: money is a number with its currency; the note under a field is its help
    assert (fields["amount"]["kind"], fields["amount"]["currency"]) == ("number", "CAD")
    assert fields["amount"]["help"] == "The ledger line's total, before tax."
    assert (fields["due"]["currency"], fields["due"]["help"]) == (None, None)
    assert (await http.get(f"{P}/identity/data-rules/types", headers=who("ray"))).status_code == 403


async def test_a_cell_shows_its_blocks_whether_the_role_gives_the_key_and_its_history(app, http):
    rid = await role_id(app, "reader")
    assert (await set_cell(http, app, "ava", "conditions", {"field": "name", "op": "eq", "value": "Ottawa"},
                           reason="narrow it")).status_code == 200
    cells = (await http.get(f"{P}/identity/roles/{rid}/data-rules", headers=who("ava"))).json()
    cell = next(c for c in cells["cells"] if c["record_type"] == T)
    assert cell["gives_key"] is True and [b["mode"] for b in cell["blocks"]] == ["conditions"]
    assert [b["mode"] for b in cell["history"]] == ["conditions", "all"] and cell["history"][1]["revoked_at"]
    unrelated = await role_id(app, "unrelated")
    other = (await http.get(f"{P}/identity/roles/{unrelated}/data-rules", headers=who("ava"))).json()
    assert next(c for c in other["cells"] if c["record_type"] == T)["gives_key"] is False


async def test_an_invalid_condition_is_refused_with_where_and_why(app, http):
    for bad in [{"field": "salary", "op": "eq", "value": 1}, {"field": "name", "op": "under", "value": [1]},
                {"field": "amount", "op": "eq", "value": "lots"}, {"all": []},
                {"field": "owner_id", "op": "eq", "value": {"var": "me.org_units"}},
                {"field": "status", "op": "eq", "value": "lost"}, {"field": "name", "op": "is_empty", "value": "x"}]:
        r = await set_cell(http, app, "ava", "conditions", bad)
        assert r.status_code == 422 and code(r) == "data_rule.invalid", (bad, r.text)
    r = await set_cell(http, app, "ava", "conditions", {"field": "status", "op": "eq", "value": "open"})
    assert r.status_code == 200
    # write / delete / export are at most read: no "all" (Same as read is "same"); read has no "same"
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/write",
                       json={"mode": "all", "reason": "x"}, headers=who("ava"))
    assert r.status_code == 422 and code(r) == "data_rule.invalid"
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/read",
                       json={"mode": "same", "reason": "x"}, headers=who("ava"))
    assert r.status_code == 422 and code(r) == "data_rule.invalid"
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/approve",
                       json={"mode": "none", "reason": "x"}, headers=who("ava"))
    assert r.status_code == 422 and code(r) == "data_rule.action_unknown"
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/read",
                       json={"mode": "all", "reason": ""}, headers=who("ava"))
    assert r.status_code == 422  # a reason is required


async def test_who_may_change_a_cell(app, http):
    # the manage key
    assert (await set_cell(http, app, "vic", "all")).status_code == 403
    # R1: not a role you hold
    r = await set_cell(http, app, "ava", "none", role="admin")
    assert r.status_code == 403 and code(r) == "data_rule.self"
    # keys first: every key of the role (the delegate lacks the admin's keys)
    r = await set_cell(http, app, "del", "none", role="unrelated")
    assert r.status_code == 403 and code(r) == "data_rule.key_escalation"
    # R1 on a unit: not a unit you are in
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_org_unit(uow.session, "ADM", "Admins", members=["ava"])
        await uow.commit()
    r = await set_cell(http, app, "ava", "conditions", {"field": "name", "op": "eq", "value": "x"}, unit="ADM")
    assert r.status_code == 403 and code(r) == "data_rule.self"
    # the admits: the full administrator gives All; the delegate (All on ledgers) narrows the reader
    assert (await set_cell(http, app, "ava", "all")).status_code == 200
    assert (await set_cell(http, app, "del", "conditions", OTTAWA)).status_code == 200


async def test_no_rows_wider_than_your_own(app, http):
    mine = {"field": "status", "op": "eq", "value": "open"}
    assert (await set_cell(http, app, "ava", "conditions", mine, role="delegate")).status_code == 200
    # the delegate now sees only open ledgers: no All, no literal block of their own making, no retiring All
    r = await set_cell(http, app, "del", "all")
    assert r.status_code == 403 and code(r) == "data_rule.escalation"
    r = await set_cell(http, app, "del", "conditions", {"field": "name", "op": "eq", "value": "Ottawa"})
    assert r.status_code == 403 and code(r) == "data_rule.escalation"  # also: the reader's live All is wider
    assert (await set_cell(http, app, "ava", "conditions", mine)).status_code == 200  # the reader: open ones
    narrower = {"all": [mine, {"field": "name", "op": "eq", "value": "Ottawa"}]}
    assert (await set_cell(http, app, "del", "conditions", narrower)).status_code == 200  # all: [own, X]
    assert await ids_of(http, "ray") == [app.ids["Ottawa"]]
    assert (await set_cell(http, app, "del", "conditions", mine)).status_code == 200  # own, verbatim
    r = await set_cell(http, app, "del", "conditions", {"any": [mine, OTTAWA]})
    assert r.status_code == 403  # wider than own


async def test_an_inactive_owner_is_not_changed(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        role = await uow.session.scalar(select(Role).where(Role.key == "reader"))
        role.active = False
        await uow.commit()
    r = await set_cell(http, app, "ava", "none")
    assert r.status_code == 409 and code(r) == "data_rule.owner_inactive"


async def test_the_preview_counts_the_block_within_what_the_editor_sees(app, http):
    body = {"owner": "role", "owner_id": await role_id(app, "reader"), "record_type": T, "mode": "conditions",
            "condition": {"field": "status", "op": "eq", "value": "open"}}
    r = await http.post(f"{P}/identity/data-rules/preview", json=body, headers=who("ava"))
    assert r.json() == {"rows": 4, "of": len(ROWS), "for": None, "action": "read", "within": None}
    assert (await set_cell(http, app, "ava", "conditions", {"field": "amount", "op": "gte", "value": 100},
                           role="delegate")).status_code == 200
    r = await http.post(f"{P}/identity/data-rules/preview", json=body, headers=who("del"))
    # the delegate sees 2 rows; 1 of them is open
    assert r.json() == {"rows": 1, "of": 2, "for": None, "action": "read", "within": None}
    r = await http.post(f"{P}/identity/data-rules/preview", json={**body, "mode": "all", "condition": None},
                        headers=who("del"))
    assert r.json() == {"rows": 2, "of": 2, "for": None, "action": "read", "within": None}
    assert (await http.post(f"{P}/identity/data-rules/preview", json=body, headers=who("ray"))).status_code == 403


# ── the start's checks ──────────────────────────────────────────────────────
def test_the_start_refuses_a_rule_field_that_cannot_be_one():
    reg = Registry("bad rule fields")

    class B(DeclarativeBase):
        pass

    class Rx(Record):
        __record_registry__ = reg

    def make(name, **fields):
        cols = {"__tablename__": f"pt_bad_{name}", "id": mapped_column(Integer, primary_key=True),
                "plain": mapped_column(String(10)), "code": mapped_column(String(10), index=True),
                "n": mapped_column(Integer, index=True), "secret": mapped_column(String(10), index=True),
                "__audit_redacted__": ("secret",)}
        return type(f"Bad{name}", (Rx, DataRules, B), cols,
                    record_type=f"bad.{name}", label="Bad", read="bad.read", rule_fields=fields)

    for name, fields, why in [("nocol", {"nope": RuleField("X")}, "not a column"),
                              ("kind", {"n": RuleField("N", kind="text")}, "the column is"),
                              ("noindex", {"plain": RuleField("P")}, "no index"),
                              ("personal", {"secret": RuleField("S")}, "personal data"),
                              ("enum", {"code": RuleField("C", kind="enum")}, "lists its choices"),
                              ("tree", {"n": RuleField("N", kind="tree")}, "names its tree"),
                              ("money_text", {"code": RuleField("C", currency="CAD")}, "a currency is a number"),
                              ("money_code", {"n": RuleField("N", kind="number", currency="dollars")},
                               "3-letter code")]:
        with pytest.raises(TypeError, match=why):
            make(name, **fields)
    assert make("money", n=RuleField("N", kind="number", currency="EUR")).__record_type__  # the money admit
    ok = make("fine", code=RuleField("Code"))  # the admit
    assert ok.__record_type__.capabilities["rules"]["code"].label == "Code"

    class Child(Rx, DataRules, B, record_type="bad.child", label="Child", read="bad.read", parent="bad.fine",
                parent_key="fine_id", rule_fields={"fine_id": RuleField("Fine", kind="number")}):
        __tablename__ = "pt_bad_child"
        id: Mapped[int] = mapped_column(primary_key=True)
        fine_id: Mapped[int] = mapped_column(ForeignKey("pt_bad_fine.id"), index=True)

    with pytest.raises(TypeError, match="a child type has no rule fields"):
        finalize_record_types(reg)
    from uniops_base import data_rules
    data_rules._RULE_MODELS[:] = [m for m in data_rules._RULE_MODELS if m.__record_registry__ is not reg]
    assert Child  # (kept out of the opted-in types above)


def test_the_policy_refuses_a_child_rule_at_install_as_before():
    assert df.use_scope_policy(RuleScopePolicy()) is not None  # no rule for a child type: installed
    df.use_scope_policy(df.Unrestricted())
    assert DateTime and Index  # imported for the models above
