"""Moving today's UniOps identity into the base (identity/move_from_uniops.py, docs/design/identity-migration-plan.md):
only against a FAKE source: today's identity-api tables (as origin/main has them) made here in the throwaway database
with made-up people. Every refusal has its admission beside it."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.identity import move_from_uniops as move
from uniops_base.identity.models import ExternalIdentity, IdentityBase, Role, RolePermission, User, UserRole
from uniops_base.identity.permissions import USERS_IMPERSONATE
from uniops_base.identity.provider import IdentityProvider, ProviderSettings, crypto, with_provider
from uniops_base.identity.provider.crypto import hash_password
from uniops_base.identity.provider.models import Credential
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.starting_roles import MOVE_LEAVES_OUT, StartingRole
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CALLBACK, ISSUER, KEY, SECURITY, authorize_params, client, events, pkce,
                                 password_page, submit)

WHY = "cut-over rehearsal"
KEYS = ("trade.",)  # the module's key prefix: the application that runs the move names it
T = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


class TradeKeys(PermissionDefinitionProvider):
    """Trade' eleven keys as a module declares them (app/core/permissions.py on origin/main)."""
    def define(self, ctx):
        read = ctx.group("trade", "Trade").add("trade.read", "View Trade")
        for key in ("trade.order.operate", "trade.file.retry", "trade.transfer.manage", "trade.inventory.adjust",
                    "trade.invoice.manage", "trade.config", "trade.settle", "trade.customer.read"):
            read.child(key, key)
        read.child("trade.order.create", "Create Manual Orders", included_in=("trade.order.operate",))
        read.child("trade.transfer.create", "Create and Send Transfers", included_in=("trade.transfer.manage",))


def build(admin_start=None, leaves_out=None) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    probe = BaseApp(name="probe", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                    grants=identity.grants,
                    modules=[with_provider(identity.MODULE), ModuleDef(name="trade", permissions=TradeKeys())])
    IdentityProvider(ProviderSettings(issuer=ISSUER, clients=(client(),), key=KEY)).bind(probe)
    out = MOVE_LEAVES_OUT if leaves_out is None else leaves_out
    wanted = sorted(k for k in probe.permissions.keys() if k.startswith(("trade.", "identity.")) and k not in out)
    start = StartingRole("admin", "Administrator", tuple(admin_start if admin_start is not None else wanted),
                         system=True, move_leaves_out=leaves_out)
    app = BaseApp(name="move", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants,
                  modules=[with_provider(identity.MODULE), ModuleDef(name="trade", permissions=TradeKeys()),
                           ModuleDef(name="roles", starting_roles=(start,))])
    provider = IdentityProvider(ProviderSettings(issuer=ISSUER, clients=(client(),), key=KEY))
    provider.bind(app)
    holder["app"] = app
    return app


# ── the fake source: identity-api's tables, as origin/main has them ─────────────────────────────────────────────

SOURCE_DDL = """
CREATE TABLE users (id uuid PRIMARY KEY, email varchar(255) NOT NULL, hashed_password varchar(255) NOT NULL,
  full_name varchar(255) NOT NULL, role varchar(50) NOT NULL, is_active boolean NOT NULL,
  mfa_enabled boolean NOT NULL DEFAULT false, must_change_password boolean NOT NULL DEFAULT false,
  password_changed_at timestamptz);
CREATE TABLE role_defs (code varchar(50) PRIMARY KEY, label varchar(100) NOT NULL, sort integer NOT NULL DEFAULT 0,
  is_active boolean NOT NULL DEFAULT true, assignable_as_primary boolean NOT NULL DEFAULT true);
CREATE TABLE permission_defs (key varchar(64) PRIMARY KEY, module varchar(20) NOT NULL, label varchar(120) NOT NULL,
  sort integer NOT NULL DEFAULT 0);
CREATE TABLE role_permissions (role_code varchar(50) REFERENCES role_defs(code) ON DELETE CASCADE,
  permission_key varchar(64) REFERENCES permission_defs(key) ON DELETE CASCADE, updated_by uuid,
  updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (role_code, permission_key));
CREATE TABLE role_permission_locks (role_code varchar(50) REFERENCES role_defs(code) ON DELETE CASCADE,
  permission_key varchar(64) REFERENCES permission_defs(key) ON DELETE CASCADE, PRIMARY KEY (role_code, permission_key));
CREATE TABLE user_roles (user_id uuid REFERENCES users(id) ON DELETE CASCADE,
  role_code varchar(50) REFERENCES role_defs(code) ON DELETE CASCADE, PRIMARY KEY (user_id, role_code));
CREATE TABLE company_config (id uuid PRIMARY KEY, mfa_enabled boolean NOT NULL DEFAULT true,
  password_expiry_days integer)
"""
SOURCE_TABLES = ("user_roles", "role_permission_locks", "role_permissions", "permission_defs", "role_defs", "users",
                 "company_config")
TRADE = ("trade.read", "trade.order.operate", "trade.file.retry", "trade.transfer.manage", "trade.inventory.adjust",
         "trade.invoice.manage", "trade.config", "trade.settle", "trade.customer.read", "trade.order.create",
         "trade.transfer.create")
# what origin/main's migrations leave (0023, 0027–0031): system_admin holds every Trade key but config and
# customer.read, which it passes only by its short-circuit
GRANTS = {"system_admin": [k for k in TRADE if k not in ("trade.config", "trade.customer.read")],
          "trade_operator": ["trade.read", "trade.order.operate", "trade.file.retry", "trade.transfer.manage",
                             "trade.inventory.adjust", "trade.invoice.manage", "trade.customer.read",
                             "trade.order.create", "trade.transfer.create"],
          "trade_finance": ["trade.read", "trade.settle", "trade.customer.read"],
          "trade_viewer": ["trade.read", "trade.customer.read"],
          "finance_manager": [], "requester": []}
ID = {n: uuid.uuid5(uuid.NAMESPACE_DNS, f"{n}.move.test") for n in ("ann", "bob", "cat", "dan", "eve", "gus", "hal")}
PW = {"ann": "ann-pass-1", "bob": "bob-pass-1", "gus": "initial-1"}


async def fake_source(app: BaseApp) -> None:
    async with app.engine.begin() as c:
        for t in SOURCE_TABLES:
            await c.execute(sa.text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        for stmt in SOURCE_DDL.split(";"):
            await c.execute(sa.text(stmt))
        for code in GRANTS:
            await c.execute(sa.text("INSERT INTO role_defs(code,label) VALUES (:c,:l)"),
                            {"c": code, "l": code.replace("_", " ").title()})
        for key in TRADE:
            await c.execute(sa.text("INSERT INTO permission_defs(key,module,label) VALUES (:k,'trade',:k)"), {"k": key})
        await c.execute(sa.text("INSERT INTO permission_defs(key,module,label) VALUES ('po.read','other','POs')"))
        for code, keys in GRANTS.items():
            for key in keys:
                await c.execute(sa.text("INSERT INTO role_permissions(role_code,permission_key) VALUES (:c,:k)"),
                                {"c": code, "k": key})
        await c.execute(sa.text("INSERT INTO role_permissions(role_code,permission_key) VALUES "
                                "('finance_manager','po.read')"))  # not Trade: not moved

        def pw(n):
            return hash_password(PW.get(n, f"{n}-pass-1"), rounds=4)
        people = [  # name, address, primary role, active, extra
            ("ann", "Ann Admin", "ann@co.test", "system_admin", True, {}),
            ("bob", "Bob Operator", " Bob@Co.test ", "requester", True, {}),  # capitals and spaces
            ("cat", "Cat Viewer", "cat@co.test", "requester", False, {}),  # inactive: moved too (Q1)
            ("dan", "Dan Finance", "", "requester", True, {}),  # no address (Q2): skipped
            ("eve", "Eve Extra", "eve@co.test", "finance_manager", True, {}),  # system_admin ADDITIONAL only (G1)
            ("gus", "Gus New", "gus@co.test", "requester", True, {"must": True}),  # the initial password (Q7)
        ]
        for n, name, email, role, active, extra in people:
            await c.execute(sa.text(
                "INSERT INTO users(id,email,hashed_password,full_name,role,is_active,must_change_password,"
                "password_changed_at,mfa_enabled) VALUES (:id,:e,:h,:n,:r,:a,:m,:t,:mfa)"),
                {"id": ID[n], "e": email, "h": pw(n), "n": name, "r": role, "a": active, "m": extra.get("must", False),
                 "t": T, "mfa": n == "ann"})
        for n, code in (("bob", "trade_operator"), ("cat", "trade_viewer"), ("dan", "trade_finance"),
                        ("eve", "system_admin")):
            await c.execute(sa.text("INSERT INTO user_roles(user_id,role_code) VALUES (:u,:c)"), {"u": ID[n], "c": code})
        await c.execute(sa.text("INSERT INTO company_config(id,mfa_enabled,password_expiry_days) "
                                "VALUES (gen_random_uuid(), true, NULL)"))


async def source_sql(app: BaseApp, sql: str, **params) -> None:
    async with app.engine.begin() as c:
        await c.execute(sa.text(sql), params)


async def source_rows(app: BaseApp) -> list:
    async with app.engine.connect() as c:
        return [tuple(r) for t in SOURCE_TABLES for r in
                (await c.execute(sa.text(f"SELECT * FROM {t} ORDER BY 1"))).all()]


@pytest_asyncio.fixture
async def app(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:  # the application's seed: the Administrator, from its starting set
        await ensure_role(uow.session, a.permissions, "admin", a.starting_roles["admin"].keys, system=True)
        await uow.commit()
    await fake_source(a)
    yield a
    async with a.engine.begin() as c:
        for t in SOURCE_TABLES:
            await c.execute(sa.text(f"DROP TABLE IF EXISTS {t} CASCADE"))
    await a.engine.dispose()


def source(app):
    return move.SqlSource(app.engine)


async def people(app, **kw):
    return (await move.move_people(app, source(app), keys=KEYS, **kw)).as_dict()


async def grants(app, **kw):
    return (await move.move_grants(app, source(app), keys=KEYS, **kw)).as_dict()


async def count(app, model) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(sa.func.count()).select_from(model))


def ids(entries) -> set[str]:
    return {e["user_id"] for e in entries}


# ── people ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_dry_run_changes_nothing_and_says_what_the_apply_would_do(app):
    before, users = await source_rows(app), await count(app, User)
    r = await people(app)
    assert r["applied"] is False and r["refusals"] == []
    assert ids(r["create"]) == {str(ID[n]) for n in ("ann", "bob", "cat", "eve", "gus")}
    [skipped] = r["skip"]  # Q2: no usable address, and it holds a Trade role (C1)
    assert skipped == {"user_id": str(ID["dan"]), "name": "Dan Finance", "email": None,
                       "reason": "no e-mail address", "holds_moved_role": True}
    bob = next(e for e in r["create"] if e["user_id"] == str(ID["bob"]))
    assert bob["login"] == "bob@co.test" and bob["email"] == "B…@Co.test"  # masked, never the whole address
    assert bob["changes"] == {"created": {"active": True, "ask_sign_in_code": False}, "password": "copied",
                              "sign_in_link": "added"}
    assert r["settings"]["issuer"] == ISSUER
    assert r["settings"]["email_code"] == {"server": False, "mailer": False, "company_today": True, "mode_now": None,
                                           "mode_after": "everyone"}
    assert r["settings"]["password_expiry_days"] == {"server": 0, "company_today": None}
    assert await count(app, User) == users and await count(app, Credential) == 0  # deny: nothing written
    assert await count(app, ExternalIdentity) == 0 and await source_rows(app) == before


async def test_the_apply_moves_everyone_with_an_address_audited_and_running_it_again_changes_nothing(app, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    before = await source_rows(app)
    with pytest.raises(move.MoveRefused):
        await people(app, apply=True)  # deny: an apply needs a reason
    r = await people(app, apply=True, reason=WHY)
    assert r["applied"] is True and r["counts"]["create"] == 5
    async with app.session_factory() as s:
        moved = {u.user_id: u for u in (await s.scalars(sa.select(User))).all()}
        assert set(moved) == {ID[n] for n in ("ann", "bob", "cat", "eve", "gus")}  # dan is not moved
        assert moved[ID["bob"]].login == "bob@co.test" and moved[ID["bob"]].email == "Bob@Co.test"
        assert moved[ID["cat"]].active is False and moved[ID["ann"]].ask_sign_in_code is True
        links = (await s.scalars(sa.select(ExternalIdentity))).all()
        assert {(e.issuer, e.subject, e.user_id) for e in links} == {(ISSUER, str(u), u) for u in moved}
        creds = {c.user_id: c for c in (await s.scalars(sa.select(Credential))).all()}
        assert creds[ID["gus"]].must_change is True and creds[ID["ann"]].must_change is False
        assert creds[ID["ann"]].changed_at == T
        reasons = set((await s.scalars(sa.select(AuditRow.reason).where(AuditRow.entity == "identity_users"))).all())
    assert reasons == {f"moved from identity-api: {WHY}"}
    [said] = events(caplog, "identity_moved")
    assert "'command': 'people'" in said and "'create': 5" in said
    assert await source_rows(app) == before  # the source is read only

    audit_rows = await count(app, AuditRow)
    again = await people(app, apply=True, reason=WHY)  # idempotent
    assert again["create"] == [] and again["update"] == [] and again["unchanged"] == 5
    assert await count(app, AuditRow) == audit_rows and await count(app, ExternalIdentity) == 5


async def test_a_moved_person_signs_in_with_their_password_and_the_initial_one_must_be_changed(app):
    await people(app, apply=True, reason=WHY)
    api = app.create()
    hosted = move_provider(app)
    hosted.mount(api)
    async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url=BASE) as http:
        _, challenge = pkce()
        r = await submit(http, await password_page(http, authorize_params(challenge)), "ann@co.test", "wrong")
        assert r.status_code == 401  # deny
        r = await submit(http, await password_page(http, authorize_params(challenge)), "ANN@co.test", PW["ann"])
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")  # admit: the same hash
    async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url=BASE) as http:
        r = await submit(http, await password_page(http, authorize_params(pkce()[1])), "gus@co.test", PW["gus"])
        assert r.status_code == 200 and "New password" in r.text  # Q7: must choose a new one first


def move_provider(app):
    from uniops_base.identity.provider.endpoints import hosted_provider
    return hosted_provider(app)


async def test_a_shared_address_in_any_case_refuses_the_whole_apply(app):
    await source_sql(app, "INSERT INTO users(id,email,hashed_password,full_name,role,is_active) "
                          "VALUES (:id,'ANN@co.test','x','Hal Twin','requester',true)", id=ID["hal"])
    r = await people(app, apply=True, reason=WHY)
    assert r["applied"] is False and await count(app, User) == 0  # deny: nothing written
    assert {(x["code"], x["name"]) for x in r["refusals"]} == {("shared_email", "Ann Admin"), ("shared_email", "Hal Twin")}
    assert {x["email"] for x in r["refusals"]} == {"a…@co.test", "A…@co.test"} and all(x["message"] for x in r["refusals"])
    await source_sql(app, "UPDATE users SET email = 'hal@co.test' WHERE id = :id", id=ID["hal"])
    assert (await people(app, apply=True, reason=WHY))["counts"]["create"] == 6  # admit, once fixed


async def test_an_address_that_is_someone_else_s_login_is_refused(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # a person of the base whose login looks like an address
        uow.session.add(User(login="eve@co.test", display_name="Base Eve"))
        await uow.commit()
    r = await people(app, apply=True, reason=WHY)
    assert r["applied"] is False
    assert ("email_is_login", str(ID["eve"])) in {(x["code"], x["user_id"]) for x in r["refusals"]}
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "eve@co.test").values(login="base-eve"))
        await uow.commit()
    assert (await people(app, apply=True, reason=WHY))["applied"] is True  # admit


async def test_active_only_goes_off_from_the_source(app):
    await people(app, apply=True, reason=WHY)
    async with app.session_factory() as s:  # the base deactivated Ann after the move
        await s.execute(sa.update(User).where(User.user_id == ID["ann"]).values(active=False))
        await s.commit()
    await source_sql(app, "UPDATE users SET is_active = false WHERE id = :id", id=ID["bob"])  # the source deactivated Bob
    r = await people(app, apply=True, reason=WHY)
    assert [(c["user_id"], c["code"]) for c in r["conflicts"]] == [(str(ID["ann"]), "deactivated_here")]
    bob = next(u for u in r["update"] if u["user_id"] == str(ID["bob"]))
    assert bob["changes"] == {"active": [True, False]}
    async with app.session_factory() as s:
        active = dict((await s.execute(sa.select(User.user_id, User.active))).all())
    assert active[ID["ann"]] is False  # deny: not turned back on
    assert active[ID["bob"]] is False  # admit: off from the source


async def test_a_password_changed_in_the_base_is_kept_and_a_newer_one_from_the_source_is_copied(app):
    await people(app, apply=True, reason=WHY)
    later = T + timedelta(days=3)
    new_base, new_src = hash_password("ann-chose-this", rounds=4), hash_password("bob-new-2", rounds=4)
    async with app.session_factory() as s:  # Ann chose a new password in the base
        await s.execute(sa.update(Credential).where(Credential.user_id == ID["ann"]).values(
            password_hash=new_base, changed_at=later))
        await s.commit()
    await source_sql(app, "UPDATE users SET hashed_password = :h, password_changed_at = :t WHERE id = :id",
                     h=new_src, t=later, id=ID["bob"])  # Bob's was reset in the source
    r = await people(app, apply=True, reason=WHY)
    assert [(k["user_id"], k["reason"]) for k in r["kept"]] == [(str(ID["ann"]), "password kept: changed in the base")]
    assert next(u for u in r["update"] if u["user_id"] == str(ID["bob"]))["changes"] == {
        "password": "copied (changed in the source)"}
    async with app.session_factory() as s:
        creds = {c.user_id: c.password_hash for c in (await s.scalars(sa.select(Credential))).all()}
    assert creds[ID["ann"]] == new_base  # deny: never overwritten
    assert creds[ID["bob"]] == new_src  # admit
    # Gus's initial password: changed in the base, it stays changed, run after run (Q7 does not loop)
    async with app.session_factory() as s:
        await s.execute(sa.update(Credential).where(Credential.user_id == ID["gus"]).values(
            password_hash=hash_password("gus-own-1", rounds=4), must_change=False, changed_at=later))
        await s.commit()
    for _ in range(2):
        r = await people(app, apply=True, reason=WHY)
        assert (str(ID["gus"]), "password kept: changed in the base") in [(k["user_id"], k["reason"]) for k in r["kept"]]


async def test_without_a_provider_the_move_says_so(app):
    plain = BaseApp(name="plain", database_url=ASYNC_URL, audit_model=AuditRow, actor=lambda: None,
                    grants=identity.grants, modules=[identity.MODULE])
    try:
        with pytest.raises(move.MoveRefused, match="does not host the identity provider"):
            await move.move_people(plain, move.SqlSource(plain.engine), keys=KEYS)
    finally:
        await plain.engine.dispose()


# ── grants: the cut-over ────────────────────────────────────────────────────────────────────────────────────────

async def live(app, role_key: str) -> set[str]:
    async with app.session_factory() as s:
        return set((await s.execute(sa.select(RolePermission.permission_key).join(Role, Role.id == RolePermission.role_ref)
                                    .where(Role.key == role_key, RolePermission.revoked_at.is_(None)))).scalars())


async def holders(app, role_key: str) -> set[uuid.UUID]:
    async with app.session_factory() as s:
        return set((await s.execute(sa.select(User.user_id).join(UserRole, UserRole.user_ref == User.id)
                                    .join(Role, Role.id == UserRole.role_ref)
                                    .where(Role.key == role_key, UserRole.revoked_at.is_(None)))).scalars())


async def test_the_cut_over_gives_the_trade_roles_and_the_administrator_to_primary_system_admin_only(app, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    await people(app, apply=True, reason=WHY)
    dry = await grants(app)
    assert dry["applied"] is False and dry["refusals"] == [] and await holders(app, "trade_operator") == set()
    r = await grants(app, apply=True, reason=WHY)
    assert r["applied"] is True and r["refusals"] == []
    assert await holders(app, "admin") == {ID["ann"]}  # G1: primary system_admin
    admin = await live(app, "admin")
    assert {"trade.config", "trade.customer.read"} <= admin and set(TRADE) <= admin  # Q3: explicitly
    assert USERS_IMPERSONATE not in admin and move.PROVIDER_ROTATE not in admin  # G5
    assert await holders(app, "system_admin") == {ID["eve"]}  # additional only: that role's own rows
    assert await live(app, "system_admin") == set(GRANTS["system_admin"])
    assert "trade.config" not in await live(app, "system_admin")  # deny: no short-circuit for Eve
    assert await holders(app, "trade_operator") == {ID["bob"]} and await holders(app, "trade_viewer") == {ID["cat"]}
    assert await live(app, "trade_finance") == set(GRANTS["trade_finance"])
    assert await holders(app, "trade_finance") == set()  # Dan was not moved: listed by name (C1)
    assert [(x["name"], x["role"], x["key"]) for x in r["skip"]] == [("Dan Finance", "trade_finance", None)]
    assert {"role": "trade_finance", "key": "trade.settle"} in r["create"]  # a grant row
    assert {(x["role"], x.get("name")) for x in r["create"] if x["key"] is None} == {
        ("admin", "Ann Admin"), ("system_admin", "Eve Extra"), ("trade_operator", "Bob Operator"),
        ("trade_viewer", "Cat Viewer")}  # holder rows: the grant row and the person
    async with app.session_factory() as s:
        assert await s.scalar(sa.select(Role.id).where(Role.key.in_(("finance_manager", "requester")))) is None
    assert len(events(caplog, "identity_moved")) == 2
    again = await grants(app, apply=True, reason=WHY)  # idempotent
    assert again["create"] == [] and again["update"] == [] and again["refusals"] == []


async def test_a_retired_primary_role_with_trade_keys_is_refused_naming_what_would_be_lost(app):
    await source_sql(app, "INSERT INTO role_defs(code,label,is_active) VALUES ('old_trade','Old Trade',false)")
    await source_sql(app, "INSERT INTO role_permissions(role_code,permission_key) VALUES ('old_trade','trade.read')")
    await source_sql(app, "UPDATE users SET role = 'old_trade' WHERE id = :id", id=ID["gus"])
    await people(app, apply=True, reason=WHY)
    r = await grants(app, apply=True, reason=WHY)
    assert r["applied"] is False and await holders(app, "admin") == set()  # deny: nothing written
    [refused] = r["refusals"]
    assert (refused["code"], refused["role"], refused["name"], refused["keys"]) == (
        "retired_primary_role", "old_trade", "Gus New", ["trade.read"])
    await source_sql(app, "UPDATE users SET role = 'requester' WHERE id = :id", id=ID["gus"])
    assert (await grants(app, apply=True, reason=WHY))["applied"] is True  # admit


async def test_the_move_is_refused_when_nobody_with_an_address_could_manage_roles(app):
    await source_sql(app, "UPDATE users SET role = 'requester' WHERE id = :id", id=ID["ann"])
    await people(app, apply=True, reason=WHY)
    for dry in (await grants(app), await grants(app, apply=True, reason=WHY)):  # the plan says what the apply does
        assert dry["applied"] is False
        assert [(x["code"], x["keys"]) for x in dry["refusals"]] == [("no_manager", ["identity.roles.manage"])]
    assert await holders(app, "trade_operator") == set()  # deny: nothing written
    await source_sql(app, "UPDATE users SET role = 'system_admin' WHERE id = :id", id=ID["ann"])
    assert (await grants(app, apply=True, reason=WHY))["applied"] is True  # admit


@pytest.mark.parametrize("change, keys", [
    (lambda keys: [*keys, USERS_IMPERSONATE], [USERS_IMPERSONATE]),
    (lambda keys: [k for k in keys if k != "trade.config"], ["trade.config"]),
])
async def test_the_administrator_s_starting_set_must_be_the_moved_list(app, change, keys):
    """C3: one list. A starting set that gives a left-out key would be undone by Apply the starting set; one that
    lacks a key would show the move's grant as extra."""
    other = build(admin_start=change(list(app.starting_roles["admin"].keys)))
    try:
        r = (await move.move_grants(other, move.SqlSource(other.engine), keys=KEYS)).as_dict()
        assert [(x["code"], x["keys"]) for x in r["refusals"] if x["code"] == "starting_set_mismatch"] == [
            ("starting_set_mismatch", keys)], r["refusals"]
    finally:
        await other.engine.dispose()
    assert not [x for x in (await grants(app))["refusals"] if x["code"] == "starting_set_mismatch"]  # admit


async def test_the_plan_sees_a_manager_made_by_a_key_the_move_adds_to_a_role_held_today(app):
    """C2 from reads: Bob holds the Administrator role in the base, which lacks identity.roles.manage until the move
    gives it its starting set; nobody gets the role from the source."""
    await source_sql(app, "UPDATE users SET role = 'requester' WHERE id = :id", id=ID["ann"])
    await people(app, apply=True, reason=WHY)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        admin = await s.scalar(sa.select(Role).where(Role.key == "admin"))
        await s.execute(sa.update(RolePermission).where(RolePermission.role_ref == admin.id,
                                                         RolePermission.permission_key == "identity.roles.manage")
                        .values(revoked_at=sa.func.now()))
        bob = await s.scalar(sa.select(User).where(User.user_id == ID["bob"]))
        s.add(UserRole(user_ref=bob.id, role_ref=admin.id))
        await s.flush()
        held = await s.scalar(sa.select(UserRole).where(UserRole.user_ref == bob.id, UserRole.role_ref == admin.id))
        await uow.commit()
    r = await grants(app)
    assert r["refusals"] == [] and {"role": "admin", "key": "identity.roles.manage"} in r["create"]
    async with app.session_factory() as s:  # deny: without Bob's role, nobody would
        await s.execute(sa.update(UserRole).where(UserRole.id == held.id).values(revoked_at=sa.func.now()))
        await s.commit()
    assert [x["code"] for x in (await grants(app))["refusals"]] == ["no_manager"]


async def test_a_dry_run_writes_and_locks_nothing_and_the_apply_does_write(app):
    """The plan screen runs the dry run beside sign-ins and edits: not one INSERT, UPDATE, DELETE or row lock."""
    seen: list[str] = []

    def record(conn, cursor, statement, *a):
        seen.append(" ".join(statement.split()).upper())

    def writes() -> list[str]:
        return [x for x in seen if x.startswith(("INSERT", "UPDATE", "DELETE", "LOCK")) or " FOR UPDATE" in x or
                " FOR SHARE" in x or " FOR NO KEY" in x or " FOR KEY SHARE" in x]

    sa.event.listen(app.engine.sync_engine, "before_cursor_execute", record)
    try:
        await people(app, apply=True, reason=WHY)
        await source_sql(app, "UPDATE users SET full_name = 'Bob Renamed', is_active = false WHERE id = :id",
                         id=ID["bob"])
        seen.clear()
        p, g = await people(app), await grants(app)
        assert p["update"] and g["create"] and p["refusals"] == g["refusals"] == []  # there is work to do
        assert any(x.startswith("SELECT") for x in seen) and writes() == []
        await source_sql(app, "INSERT INTO users(id,email,hashed_password,full_name,role,is_active) "
                              "VALUES (:id,'ANN@co.test','x','Hal Twin','requester',true)", id=ID["hal"])
        seen.clear()
        assert (await people(app, apply=True, reason=WHY))["refusals"]  # a refused apply writes nothing either
        assert writes() == []
        await source_sql(app, "DELETE FROM users WHERE id = :id", id=ID["hal"])
        seen.clear()
        assert (await grants(app, apply=True, reason=WHY))["applied"] is True  # admit: the apply writes
        assert any(x.startswith("INSERT INTO IDENTITY_USER_ROLES") for x in writes())
    finally:
        sa.event.remove(app.engine.sync_engine, "before_cursor_execute", record)


async def test_the_application_declares_what_a_move_never_gives(app):
    """One declaration, on the Administrator's starting role: the C3 check and the moved grant both read it."""
    assert move.left_out(app) == frozenset(MOVE_LEAVES_OUT)  # unset: the default
    await people(app, apply=True, reason=WHY)
    mine = build(leaves_out=(USERS_IMPERSONATE,))  # this application lets the moved Administrator rotate the key
    try:
        async with mine.uow_factory(SYSTEM_ACTOR) as uow:
            await ensure_role(uow.session, mine.permissions, "admin", mine.starting_roles["admin"].keys,
                              system=True)
            await uow.commit()
        assert move.PROVIDER_ROTATE in mine.starting_roles["admin"].keys
        r = (await move.move_grants(mine, move.SqlSource(mine.engine), keys=KEYS, apply=True,
                                    reason=WHY)).as_dict()
        assert r["applied"] is True and r["refusals"] == []
        admin = await live(mine, "admin")
        assert move.PROVIDER_ROTATE in admin and USERS_IMPERSONATE not in admin
    finally:
        await mine.engine.dispose()
    # deny: the same starting set under the default declaration is refused, naming rotate
    other = build(admin_start=list(mine.starting_roles["admin"].keys))
    try:
        r = (await move.move_grants(other, move.SqlSource(other.engine), keys=KEYS)).as_dict()
        assert [(x["code"], x["keys"]) for x in r["refusals"] if x["code"] == "starting_set_mismatch"] == [
            ("starting_set_mismatch", [move.PROVIDER_ROTATE])]
    finally:
        await other.engine.dispose()
    with pytest.raises(ValueError, match="move_leaves_out names no permission"):  # a typo is refused at start
        build(leaves_out=("identity.users.impersonat",))


def test_the_command_line_needs_its_command():
    import io
    import json
    import sys
    out = io.StringIO()
    old, sys.stdout = sys.stdout, out
    try:
        code = move.main(["tests.test_move_from_uniops:build", "everything", "--keys", "trade."])
    finally:
        sys.stdout = old
    assert code == 1 and json.loads(out.getvalue().strip().splitlines()[-1])["error"] == "MoveRefused"


# ── the report screen's endpoint: the dry run only ──────────────────────────────────────────────────────────────

P = "/api/v1/identity/move-from-uniops"


@pytest_asyncio.fixture
async def http(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # Ava manages users and roles; Uma only users
        s = uow.session
        await ensure_role(s, app.permissions, "user_admin", ["identity.users.read", "identity.users.manage"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "uma", "Uma Users", roles=["user_admin"])
        await ensure_user(s, "nia", "Nia Nobody")
        await uow.commit()
    move.use_source(app, move.SqlSource(app.engine), keys=KEYS)
    try:
        async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                               base_url="http://t") as c:
            yield c
    finally:
        move.use_source(app, None)


async def test_the_plan_endpoint_gives_the_dry_run_to_whom_manages_users_and_roles(app, http):
    for login in ("uma", "nia"):  # deny: both keys are needed
        r = await http.get(f"{P}/people/plan", headers={"X-Login": login})
        assert r.status_code == 403, (login, r.text)
    r = await http.get(f"{P}/people/plan", headers={"X-Login": "ava"})  # admit
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["command"] == "people" and body["applied"] is False and body["counts"]["create"] == 5
    assert body["skip"][0]["holds_moved_role"] is True and body["settings"]["email_code"]["company_today"] is True
    assert await count(app, ExternalIdentity) == 0 and await count(app, Credential) == 0  # a dry run: nothing kept
    r = await http.get(f"{P}/grants/plan", headers={"X-Login": "ava"})
    assert r.status_code == 200 and r.json()["command"] == "grants"
    assert (await http.get(f"{P}/everything/plan", headers={"X-Login": "ava"})).status_code == 404
    assert (await http.get(f"{P}/everything/plan", headers={"X-Login": "nia"})).status_code == 403  # keys first


async def test_without_a_source_the_endpoint_says_so_and_there_is_no_apply_route(app, http):
    move.use_source(app, None)
    r = await http.get(f"{P}/people/plan", headers={"X-Login": "ava"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "move.no_source"
    routes = [x for x in app.create().routes if getattr(x, "path", "").startswith(P)]
    assert [(x.path, sorted(x.methods)) for x in routes] == [(f"{P}/{{command}}/plan", ["GET"])]
    assert getattr(routes[0].endpoint, "__auditing__", None) is True  # always kept in the audit log, never the rows


async def test_a_role_retired_in_the_base_or_no_administrator_role_is_refused_with_its_own_code(app):
    await people(app, apply=True, reason=WHY)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # a role the base retired: never brought back
        uow.session.add(Role(key="trade_viewer", label="Trade Viewer", active=False))
        await uow.commit()
    r = await grants(app, apply=True, reason=WHY)
    assert r["applied"] is False and await holders(app, "trade_operator") == set()  # deny: nothing written
    assert [(x["code"], x["role"]) for x in r["refusals"]] == [("retired_here", "trade_viewer")]
    async with app.session_factory() as s:
        await s.execute(sa.delete(Role).where(Role.key == "trade_viewer"))
        admin = await s.scalar(sa.select(Role.id).where(Role.key == "admin"))
        await s.execute(sa.delete(RolePermission).where(RolePermission.role_ref == admin))
        await s.execute(sa.delete(Role).where(Role.id == admin))
        await s.commit()
    r = await grants(app, apply=True, reason=WHY)
    assert r["applied"] is False and ("no_admin_role", "admin") in [(x["code"], x.get("role")) for x in r["refusals"]]
