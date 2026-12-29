"""Login-as (P1.1b slice 4: R11, R12, Q3, Q4, Q9) through the whole app: the env-ceiling feature, the start's rules,
the session re-checked on every request (from that request's network), identity writes refused, both people on the
audit rows, "Back to my account" and the expiry. Every refusal has its admission beside it."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest_asyncio
import sqlalchemy as sa
from fastapi import Depends, Header
from httpx import ASGITransport, AsyncClient

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.authorization import authorize
from uniops_base.clock import FixedClock, use_clock
from uniops_base.identity.models import IdentityBase, Impersonation, Role, User
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.network import ZoneResolver
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.routes import Router
from tests.conftest import ASYNC_URL, AuditRow, Widget
from tests.test_identity import identity_tables  # noqa: F401 — the fixture (the identity tables, once per module)

P = "/api/v1"
INSIDE, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders
ON = {"IDENTITY_IMPERSONATION": "1"}
KEY = "identity.users.impersonate"


class Shop(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("shop", "Shop").add("shop.read", "View the shop").child("shop.operate", "Operate the shop")


def widgets(get_uow):
    """A write outside identity: a widget, made by whoever the request acts as (audited by the trail)."""
    r = Router(prefix="/widgets", tags=["pt"])

    @r.post("")
    async def make(code: str, u=Depends(get_uow)):  # noqa: B008
        await authorize(u, "shop.operate")
        u.session.add(Widget(code=code, name=code))
        return {"ok": True}

    return r


def peer(scope) -> str | None:
    return dict(scope.get("headers", [])).get(b"x-test-peer", b"").decode() or None


NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, peer_override=peer)


def build(environ=None) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="imp", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ=ON if environ is None else environ,
                  modules=[identity.MODULE, ModuleDef(name="shop", permissions=Shop(), routers=(widgets,))])
    holder["app"] = app
    return app


async def seed(a: BaseApp) -> None:
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        # Q9: the administrator holds every key but Login-as; the Impersonator role carries it alone
        await ensure_role(s, d, "admin", [k for k in d.keys() if k != KEY], system=True)
        await ensure_role(s, d, "impersonator", ["identity.users.read", KEY])
        await ensure_role(s, d, "clerk", ["shop.read", "shop.operate"])
        await ensure_role(s, d, "reader", ["shop.read"])
        zoned = await ensure_role(s, d, "intranet_clerk", ["shop.read", "shop.operate"])
        zoned.zone = "intranet"
        await ensure_user(s, "ivy", "Ivy Impersonator", roles=["admin", "impersonator"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "ike", "Ike Reader", roles=["reader", "impersonator"])
        await ensure_user(s, "zed", "Zed Intranet", roles=["intranet_clerk", "impersonator"])
        await ensure_user(s, "cal", "Cal Clerk", roles=["clerk"])
        await ensure_user(s, "nia", "Nia Nobody")
        await uow.commit()


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    await seed(a)
    yield a
    await a.engine.dispose()


async def client(a: BaseApp):
    return AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False), base_url="http://t")


@pytest_asyncio.fixture
async def http(app):
    async with await client(app) as c:
        yield c


def who(login: str, session: str | None = None, at: str = INSIDE) -> dict[str, str]:
    h = {"X-Login": login, "X-Test-Peer": at}
    if session:
        h["X-Impersonation"] = session
    return h


async def uid(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(User.id).where(User.login == login))


async def start(http, app, actor: str, target: str, reason: str = "ticket 42", at: str = INSIDE):
    return await http.post(f"{P}/identity/users/{await uid(app, target)}/impersonate", json={"reason": reason},
                           headers=who(actor, at=at))


def code(r) -> str:
    return r.json()["error"]["code"]


async def session_row(app, sid: str) -> Impersonation:
    async with app.session_factory() as s:
        return await s.get(Impersonation, uuid.UUID(sid))


async def test_the_feature_is_off_unless_the_environment_turns_it_on(identity_tables, clean):  # noqa: F811
    off = build(environ={})
    await seed(off)
    try:
        async with await client(off) as c:
            r = await start(c, off, "ivy", "cal")
            assert r.status_code == 403 and code(r) == "auth.forbidden"  # deny: the key counts for nobody
            me = (await c.get(f"{P}/me", headers=who("ivy"))).json()["permissions"]
            assert KEY not in me
            tree = (await c.get(f"{P}/identity/permissions", headers=who("ivy"))).json()
            assert KEY not in {p["key"] for g in tree for n in g["permissions"] for p in [n, *n["children"]]}
    finally:
        await off.engine.dispose()
    on = build()
    try:
        async with await client(on) as c:
            assert KEY in (await c.get(f"{P}/me", headers=who("ivy"))).json()["permissions"]  # admit: on
            assert (await start(c, on, "ivy", "cal")).status_code == 200
    finally:
        await on.engine.dispose()


async def test_the_administrator_does_not_hold_login_as_the_impersonator_does(http, app):
    r = await start(http, app, "ava", "cal")
    assert r.status_code == 403 and code(r) == "auth.forbidden"  # Q9: the admin role lacks it
    assert (await start(http, app, "ivy", "cal")).status_code == 200


async def test_not_yourself_a_reason_and_an_active_target(http, app):
    r = await start(http, app, "ivy", "ivy")
    assert r.status_code == 403 and code(r) == "impersonation.self"
    r = await start(http, app, "ivy", "cal", reason="   ")
    assert r.status_code == 422 and code(r) == "impersonation.reason_required"
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "cal").values(active=False))
        await uow.commit()
    r = await start(http, app, "ivy", "cal")
    assert r.status_code == 409 and code(r) == "user.inactive"
    r = await start(http, app, "ivy", "nia")
    assert r.status_code == 200 and r.json()["target_name"] == "Nia Nobody"  # admit: someone else, a reason, active


async def test_only_someone_holding_no_key_you_lack(http, app):
    r = await start(http, app, "ike", "cal")  # Cal operates the shop; Ike only reads it
    assert r.status_code == 403 and code(r) == "impersonation.escalation"
    assert r.json()["error"]["details"]["keys"] == ["shop.operate"]
    assert (await start(http, app, "ike", "nia")).status_code == 200  # admit: Nia holds nothing


async def test_the_session_acts_as_the_target_with_both_people_on_the_audit_rows(http, app):
    sid = (await start(http, app, "ivy", "cal")).json()["session_id"]
    me = (await http.get(f"{P}/me", headers=who("ivy", sid))).json()
    assert me["name"] == "Cal Clerk" and me["permissions"] == ["shop.operate", "shop.read"]
    assert me["impersonator"]["name"] == "Ivy Impersonator" and me["impersonator"]["session_id"] == sid
    plain = (await http.get(f"{P}/me", headers=who("ivy"))).json()
    assert plain["name"] == "Ivy Impersonator" and plain["impersonator"] is None  # no header: yourself
    assert (await http.post(f"{P}/widgets?code=W1", headers=who("ivy", sid))).status_code == 200
    assert (await http.post(f"{P}/widgets?code=W2", headers=who("ivy"))).status_code == 200
    async with app.session_factory() as s:
        rows = {r.after["code"]: r for r in (await s.execute(sa.select(AuditRow).where(
            AuditRow.entity == "pt_widgets"))).scalars()}
        cal = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
        ivy = await s.scalar(sa.select(User.user_id).where(User.login == "ivy"))
    assert (rows["W1"].user_id, rows["W1"].impersonator_user_id, rows["W1"].impersonator_name) == (
        cal, ivy, "Ivy Impersonator")  # Q3: as the target, with the real person
    assert (rows["W2"].user_id, rows["W2"].impersonator_user_id) == (ivy, None)


async def test_no_identity_writes_and_no_nesting_during_a_session(http, app):
    sid = (await start(http, app, "ivy", "ava")).json()["session_id"]  # Ava holds the identity keys
    async with app.session_factory() as s:
        reader = await s.scalar(sa.select(Role.id).where(Role.key == "reader"))
    nia = await uid(app, "nia")
    grant = {"role_id": reader}
    r = await http.post(f"{P}/identity/users/{nia}/roles", json=grant, headers=who("ivy", sid))
    assert r.status_code == 403 and code(r) == "impersonation.identity_write"  # R12, though Ava may
    r = await http.post(f"{P}/identity/users/{await uid(app, 'cal')}/impersonate", json={"reason": "x"},
                        headers=who("ivy", sid))
    assert r.status_code == 403 and code(r) == "impersonation.identity_write"  # another Login-as, from inside
    assert (await http.get(f"{P}/identity/users", headers=who("ivy", sid))).status_code == 200  # reads still work
    r = await start(http, app, "ivy", "cal")  # without the header, but a session is live
    assert r.status_code == 409 and code(r) == "impersonation.nested"
    assert (await http.post(f"{P}/identity/users/{nia}/roles", json=grant, headers=who("ivy"))).status_code == 200
    r = await http.post(f"{P}/identity/impersonation/end", headers=who("ivy", sid))
    assert r.status_code == 200 and r.json() == {"ended": 1}
    assert (await session_row(app, sid)).end_cause == "back"
    r = await http.get(f"{P}/me", headers=who("ivy", sid))
    assert r.status_code == 409 and code(r) == "impersonation.ended" and r.json()["error"]["details"]["cause"] == "back"
    assert (await start(http, app, "ivy", "cal")).status_code == 200  # admit: after Back, a new one


async def test_thirty_minutes_never_extended(http, app):
    at = FixedClock(datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc))
    use_clock(at)
    try:
        r = await start(http, app, "ivy", "cal")
        sid = r.json()["session_id"]
        assert r.json()["expires_at"].startswith("2026-12-15T09:30:00")
        at.advance(timedelta(minutes=29))
        assert (await http.get(f"{P}/me", headers=who("ivy", sid))).json()["name"] == "Cal Clerk"
        at.advance(timedelta(minutes=1))
        r = await http.get(f"{P}/me", headers=who("ivy", sid))
        assert r.status_code == 409 and r.json()["error"]["details"]["cause"] == "expired"
        assert (await session_row(app, sid)).end_cause == "expired"
    finally:
        use_clock(None)


async def test_the_target_gaining_a_key_ends_it_on_the_next_request(http, app):
    sid = (await start(http, app, "ike", "nia")).json()["session_id"]
    assert (await http.get(f"{P}/me", headers=who("ike", sid))).status_code == 200  # admit: before the change
    nia = await uid(app, "nia")  # shop.operate counts only with its parent
    r = await http.patch(f"{P}/identity/users/{nia}/permissions", json={"add": ["shop.read", "shop.operate"]},
                         headers=who("ava"))
    assert r.status_code == 200
    r = await http.get(f"{P}/me", headers=who("ike", sid))
    assert r.status_code == 403 and r.json()["error"]["details"]["cause"] == "rights_changed"  # #11: no longer allowed


async def test_the_actor_losing_login_as_ends_it(http, app):
    sid = (await start(http, app, "ike", "nia")).json()["session_id"]
    ike = await uid(app, "ike")
    roles = (await http.get(f"{P}/identity/users/{ike}/roles", headers=who("ivy"))).json()["live"]
    grant = next(g["id"] for g in roles if g["role_key"] == "impersonator")
    assert (await http.get(f"{P}/me", headers=who("ike", sid))).status_code == 200
    assert (await http.post(f"{P}/identity/users/{ike}/roles/{grant}/revoke", headers=who("ivy"))).status_code == 200
    r = await http.get(f"{P}/me", headers=who("ike", sid))
    assert r.status_code == 403 and r.json()["error"]["details"]["cause"] == "rights_changed"  # #11: no longer allowed


async def test_keys_are_compared_as_held_from_this_requests_network(http, app):
    # Zed operates the shop only from the intranet (a zoned role); Cal anywhere
    r = await start(http, app, "zed", "cal", at=OUTSIDE)
    assert r.status_code == 403 and code(r) == "impersonation.escalation"  # deny: from outside Zed holds less
    sid = (await start(http, app, "zed", "cal")).json()["session_id"]  # admit: from the intranet
    assert (await http.get(f"{P}/me", headers=who("zed", sid))).status_code == 200
    r = await http.get(f"{P}/me", headers=who("zed", sid, at=OUTSIDE))
    assert r.status_code == 403 and r.json()["error"]["details"]["cause"] == "rights_changed"  # #11: no longer allowed


async def test_a_session_is_the_real_persons_own(http, app):
    sid = (await start(http, app, "ivy", "cal")).json()["session_id"]
    r = await http.get(f"{P}/me", headers=who("ava", sid))  # Ava sends Ivy's session
    assert r.status_code == 409 and r.json()["error"]["details"]["cause"] == "unknown"
    assert (await session_row(app, sid)).ended_at is None  # not hers to end
    assert (await http.get(f"{P}/me", headers=who("ivy", sid))).json()["name"] == "Cal Clerk"


async def test_the_sessions_log_needs_the_key(http, app):
    await start(http, app, "ivy", "cal", reason="checking Cal's screen")
    r = await http.get(f"{P}/identity/impersonations", headers=who("ava"))
    assert r.status_code == 403
    r = await http.get(f"{P}/identity/impersonations", headers=who("ivy"))
    assert r.status_code == 200 and r.json()[0]["reason"] == "checking Cal's screen"
    assert r.json()[0]["target_name"] == "Cal Clerk" and r.json()[0]["ended_at"] is None


async def test_every_tab_of_the_real_person_learns_of_the_live_session_and_no_one_else(http, app):
    """ux §7 H5: a tab that does not carry the session (no header) still learns of it, to say so and end it. M3: the
    start names the person's record (`target_id`), where "Back to my account" returns."""
    mine = f"{P}/identity/impersonation/mine"
    r = await http.get(mine, headers=who("ivy"))
    assert r.status_code == 200 and r.json() is None  # no session yet: nothing
    started = (await start(http, app, "ivy", "cal")).json()
    assert started["target_id"] == await uid(app, "cal") and started["target_name"] == "Cal Clerk"
    other_tab = (await http.get(mine, headers=who("ivy"))).json()  # admit: the real person, without the header
    assert (other_tab["target_name"], other_tab["target_id"]) == ("Cal Clerk", started["target_id"])
    assert other_tab["expires_at"] == started["expires_at"] and "session_id" not in other_tab  # end it, not take it
    this_tab = (await http.get(mine, headers=who("ivy", started["session_id"]))).json()
    assert this_tab["target_id"] == started["target_id"]  # admit: the tab that carries it too
    for someone_else in ("ava", "cal"):  # deny: another administrator, and the target, see no session of Ivy's
        assert (await http.get(mine, headers=who(someone_else))).json() is None
    r = await http.post(f"{P}/identity/impersonation/end", headers=who("ivy"))  # "End that session", from the other tab
    assert r.status_code == 200 and r.json() == {"ended": 1}
    assert (await http.get(mine, headers=who("ivy"))).json() is None
    r = await http.get(f"{P}/me", headers=who("ivy", started["session_id"]))  # the tab that held it: ended
    assert r.status_code == 409 and code(r) == "impersonation.ended" and r.json()["error"]["details"]["cause"] == "back"


async def test_an_expired_session_is_not_reported(http, app):
    at = FixedClock(datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc))
    use_clock(at)
    try:
        sid = (await start(http, app, "ivy", "cal")).json()["session_id"]
        at.advance(timedelta(minutes=29))
        assert (await http.get(f"{P}/identity/impersonation/mine", headers=who("ivy"))).json() is not None  # admit
        at.advance(timedelta(minutes=1))
        assert (await http.get(f"{P}/identity/impersonation/mine", headers=who("ivy"))).json() is None  # deny
        r = await http.get(f"{P}/me", headers=who("ivy", sid))  # the tab that held it: closed as expired, as before
        assert r.status_code == 409 and r.json()["error"]["details"]["cause"] == "expired"
    finally:
        use_clock(None)


async def test_mine_is_a_read_so_it_works_during_the_session_and_r12_still_holds(http, app):
    sid = (await start(http, app, "ivy", "ava")).json()["session_id"]
    assert (await http.get(f"{P}/identity/impersonation/mine", headers=who("ivy", sid))).status_code == 200
    r = await http.patch(f"{P}/identity/users/{await uid(app, 'nia')}/permissions", json={"add": ["shop.read"]},
                         headers=who("ivy", sid))
    assert r.status_code == 403 and code(r) == "impersonation.identity_write"  # R12 unchanged beside it


# ── #11: the start's rules on every request, at the cost of one small read ─────────────────────────────────────────
async def test_the_target_deactivated_behind_the_service_s_back_ends_it_as_no_longer_allowed(http, app):
    sid = (await start(http, app, "ike", "nia")).json()["session_id"]
    assert (await http.get(f"{P}/me", headers=who("ike", sid))).json()["name"] == "Nia Nobody"  # admit
    async with app.engine.begin() as c:  # not through UserService (which ends it itself, as user_deactivated)
        await c.execute(sa.update(User).where(User.login == "nia").values(active=False))
    r = await http.get(f"{P}/me", headers=who("ike", sid))
    assert r.status_code == 403 and code(r) == "impersonation.ended"  # deny
    assert r.json()["error"]["details"]["cause"] == "target_inactive"
    assert (await session_row(app, sid)).end_cause == "target_inactive"  # ended, on the row
    assert (await http.get(f"{P}/me", headers=who("ike"))).json()["name"] == "Ike Reader"  # himself again


async def test_a_change_no_row_records_is_seen_within_recheck(http, app):
    """The stamp misses an edit that keeps each table's counts, versions and times (a key changed in place, behind
    the screens' back): it is caught by the time-bound re-check (RECHECK), never later."""
    from uniops_base.identity.impersonation import RECHECK
    at = FixedClock(datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc))
    use_clock(at)
    try:
        sid = (await start(http, app, "ike", "nia")).json()["session_id"]
        assert (await http.get(f"{P}/me", headers=who("ike", sid))).status_code == 200
        async with app.engine.begin() as c:
            await c.execute(sa.text(
                "UPDATE identity_role_permissions SET permission_key = 'shop.read' WHERE permission_key = :k "
                "AND role_ref = (SELECT id FROM identity_roles WHERE key = 'impersonator')"), {"k": KEY})
        at.advance(RECHECK - timedelta(seconds=1))
        assert (await http.get(f"{P}/me", headers=who("ike", sid))).status_code == 200  # the bound, not past it
        at.advance(timedelta(seconds=1))
        r = await http.get(f"{P}/me", headers=who("ike", sid))
        assert r.status_code == 403 and r.json()["error"]["details"]["cause"] == "rights_changed"  # deny
    finally:
        use_clock(None)


async def test_a_session_costs_one_small_read_per_request(http, app):
    """Steady state: the session row, the target, the rights stamp. Today's re-check of the keys (two reads) is
    replaced by the stamp, so a Login-as request reads three times more than the same request as the target."""
    counted: list[str] = []

    def count(conn, cursor, statement, *args):  # noqa: ANN001
        counted.append(statement)
    sid = (await start(http, app, "ike", "nia")).json()["session_id"]
    assert (await http.get(f"{P}/me", headers=who("ike", sid))).status_code == 200  # the first: the full check
    sa.event.listen(app.engine.sync_engine, "before_cursor_execute", count)
    try:
        assert (await http.get(f"{P}/me", headers=who("nia"))).status_code == 200
        alone, counted[:] = len(counted), []
        assert (await http.get(f"{P}/me", headers=who("ike", sid))).json()["name"] == "Nia Nobody"
        assert len(counted) - alone == 3, counted
    finally:
        sa.event.remove(app.engine.sync_engine, "before_cursor_execute", count)


async def test_a_session_that_ends_without_a_request_leaves_no_memory_after_recheck(http, app):
    """The last check's memo of a session that expired (or ended on another worker) is dropped by the next request
    of anyone, once RECHECK has passed: the memo never grows past the sessions used within RECHECK."""
    from uniops_base.identity.impersonation import RECHECK, SESSION
    at = FixedClock(datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc))
    use_clock(at)
    try:
        api = app.create()
        resolve = next(r for r in app._resolvers if hasattr(r, "checked"))
        async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url="http://t") as c:
            ike = (await start(c, app, "ike", "nia")).json()["session_id"]
            assert (await c.get(f"{P}/me", headers=who("ike", ike))).status_code == 200
            assert uuid.UUID(ike) in resolve.checked  # remembered
            at.advance(SESSION)  # Ike's session expires; he sends nothing more
            ivy = (await start(c, app, "ivy", "cal")).json()["session_id"]
            at.advance(RECHECK - timedelta(seconds=1))
            assert (await c.get(f"{P}/me", headers=who("ivy", ivy))).status_code == 200
            assert set(resolve.checked) == {uuid.UUID(ivy)}  # admit Ivy's; deny: Ike's is gone
            assert (await session_row(app, ike)).ended_at is None  # dropped from memory only: the row ends when used
    finally:
        use_clock(None)


async def test_6_login_as_start_and_end_are_said_only_once_committed(app):
    """Item 6: a start or an end that its unit of work undoes says nothing; committed, each is said once."""
    import pytest
    from uniops_base import security
    from uniops_base.identity.impersonation import ImpersonationService
    seen: list = []
    before = security.current_sink()

    async def sink(e, level):  # noqa: ARG001
        seen.append(e.action)
    security.use_sink(sink)
    try:
        async with app.session_factory() as s:
            ivy = await identity.principal_by_login(s, "ivy")
            cal = await s.scalar(sa.select(User.id).where(User.login == "cal"))
        with pytest.raises(RuntimeError):
            async with app.uow_factory(ivy) as uow:
                await ImpersonationService(uow, app).start(cal, "check a report")
                raise RuntimeError("a later step failed")
        assert seen == []  # deny: undone, not said
        async with app.uow_factory(ivy) as uow:
            await ImpersonationService(uow, app).start(cal, "check a report")
            await uow.commit()
        assert seen == ["impersonation_started"]  # admit
        with pytest.raises(RuntimeError):
            async with app.uow_factory(ivy) as uow:
                assert (await ImpersonationService(uow, app).end())["ended"] == 1
                raise RuntimeError("a later step failed")
        assert seen == ["impersonation_started"]  # deny: the end was undone
        async with app.uow_factory(ivy) as uow:
            await ImpersonationService(uow, app).end()
            await uow.commit()
        assert seen == ["impersonation_started", "impersonation_ended"]  # admit
    finally:
        security.use_sink(before)
