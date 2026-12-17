"""The security log (phase 2 gap 10, uniops_base/security_log.py): refusals, a data filter turned off, and what the
server starts with — each written in a session of its own; secrets by name only. Every refusal has its admission."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base import data_filter as df
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.security_log import SecurityLog, secrets_set
from tests.conftest import SecurityRow
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture
from tests.test_network_zones import INSIDE, P, build, who


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
        await c.execute(sa.delete(SecurityRow))
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, a.permissions, "admin", admin_keys(a.permissions), system=True)
        await ensure_user(uow.session, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(uow.session, "nia", "Nia Nobody")
        await uow.commit()
    log = SecurityLog(SecurityRow, switches=lambda: {"OUTBOUND_EMAIL": False, "SIGN_IN": "oidc"}).install(a)
    a.security_log = log
    yield a
    log.uninstall()
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def rows(app) -> list[SecurityRow]:
    async with app.session_factory() as s:
        return list((await s.execute(sa.select(SecurityRow).order_by(SecurityRow.id))).scalars())


async def test_a_refusal_is_written_with_who_what_where_and_an_admission_is_not(http, app):
    assert (await http.get(f"{P}/identity/users", headers=who("ava"))).status_code == 200  # admit: nothing written
    assert await rows(app) == []
    r = await http.get(f"{P}/identity/users", headers=who("nia"))
    assert r.status_code == 403
    [row] = await rows(app)  # the refused request's unit of work rolled back; this row did not
    assert (row.level, row.action, row.user_name, row.permission, row.client_ip) == (
        "WARNING", "permission_denied", "Nia Nobody", "identity.users.read", INSIDE)
    assert row.route and row.route.endswith("/identity/users") and row.correlation_id
    assert row.text.startswith("refused: Nia Nobody") and "needs identity.users.read" in row.text


async def test_a_data_filter_turned_off_is_written_with_its_reason_and_without_a_log_it_is_refused(app):
    async with app.session_factory() as s:
        async with df.disabled(s, "soft_deleted", reason="restore a deleted note"):
            pass
    [row] = await rows(app)
    assert row.action == "data_filter_disabled" and row.detail == {"filter": "soft_deleted",
                                                                   "reason": "restore a deleted note"}
    app.security_log.uninstall()  # deny: with no log, no bypass (fail closed, as before)
    async with app.session_factory() as s:
        with pytest.raises(RuntimeError):
            async with df.disabled(s, "soft_deleted", reason="unlogged"):
                pass
    app.security_log.install(app)


async def test_a_log_that_cannot_write_stops_the_bypass(app, monkeypatch):
    async def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(app.security_log.store, "save", broken)
    entered = False
    async with app.session_factory() as s:
        with pytest.raises(OSError):
            async with df.disabled(s, "soft_deleted", reason="x"):
                entered = True
    assert entered is False


async def test_the_start_records_features_switches_and_only_the_names_of_secrets(app):
    env = {"DEMO_OIDC_CLIENT_SECRET": "s3cr3t-value", "DB_PASSWORD": "", "SOME_API_KEY": "k-123", "PLAIN": "x"}
    await app.security_log.log_startup(env)
    [row] = await rows(app)
    assert row.level == "INFO" and row.action == "server_started"
    assert row.detail["secrets_set"] == ["DEMO_OIDC_CLIENT_SECRET", "SOME_API_KEY"]  # an empty one is not "set"
    assert row.detail["switches"] == {"OUTBOUND_EMAIL": False, "SIGN_IN": "oidc"}
    assert row.detail["features"] == {"IDENTITY_IMPERSONATION": False}
    assert "OUTBOUND_EMAIL=off" in row.text and "SIGN_IN=oidc" in row.text and "IDENTITY_IMPERSONATION=off" in row.text
    everything = row.text + json.dumps(row.detail)
    assert "s3cr3t-value" not in everything and "k-123" not in everything  # never a value


async def test_the_app_writes_the_start_row_when_it_starts(app):
    api = app.create()
    async with api.router.lifespan_context(api):
        pass
    assert [r.action for r in await rows(app)] == ["server_started"]


async def test_installing_another_apps_log_replaces_the_listeners(http, app):
    other = SecurityLog(SecurityRow).install(app)  # e.g. the next test's app in the same process
    try:
        assert (await http.get(f"{P}/identity/users", headers=who("nia"))).status_code == 403
        assert len(await rows(app)) == 1  # once, not once per log installed
    finally:
        other.uninstall()
        app.security_log.install(app)


def test_secret_names_match_by_pattern():
    assert secrets_set({"X_TOKEN": "a", "TOKENS": "b", "my_secret_thing": "c", "PASSWORD_FILE": "d", "PG_PASS": "e",
                        "DB_PASSWD": "f", "GCP_CREDENTIALS": "g", "STRIPE_KEY": "h", "KEYBOARD": "i"}) == [
        "DB_PASSWD", "GCP_CREDENTIALS", "PASSWORD_FILE", "PG_PASS", "STRIPE_KEY", "X_TOKEN", "my_secret_thing"]


# ── identity's own events through the same store (the controller's limit 2) ─────────────────────────────────────────
async def test_identity_events_are_saved_in_words_with_their_level_and_not_once_uninstalled(app):
    from uniops_base import security
    from uniops_base.security import SecurityEvent
    await security.record(SecurityEvent(action="login_succeeded", user_id=None, user_name="Ava Admin"))
    await security.record(SecurityEvent(action="login_failed", detail={"reason": "state_mismatch"}))
    [ok, bad] = await rows(app)
    assert (ok.level, ok.text) == ("INFO", "Ava Admin signed in")
    assert (bad.level, bad.text) == ("WARNING", "a sign-in failed: state_mismatch")
    app.security_log.uninstall()
    await security.record(SecurityEvent(action="logout", user_name="Ava Admin"))  # no log: the logger line only
    assert len(await rows(app)) == 2
    app.security_log.install(app)


async def test_a_failing_store_never_fails_the_sign_in_event(app, monkeypatch):
    from uniops_base import security
    from uniops_base.security import SecurityEvent

    async def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(app.security_log.store, "save", broken)
    await security.record(SecurityEvent(action="logout", user_name="Ava Admin"))  # does not raise


async def test_an_account_linked_by_an_administrator_is_in_the_security_log(http, app):
    nia = (await http.get(f"{P}/identity/users?search=nia", headers=who("ava"))).json()["items"][0]["id"]
    r = await http.post(f"{P}/identity/users/{nia}/sign-in-accounts",
                        json={"issuer": "https://idp.example", "subject": "nia-1", "reason": "first laptop"},
                        headers=who("ava"))
    assert r.status_code == 200, r.text
    [row] = [x for x in await rows(app) if x.action == "sign_in_account_linked"]
    assert row.text == "an account at https://idp.example was linked to Nia Nobody"
    assert row.detail["by"] == "Ava Admin"  # who did it, by name: never a bare id an auditor cannot read


def test_the_security_tabs_key_exists_only_with_a_security_log():
    from uniops_base.audit_log import AUDIT_SECURITY_READ, AuditPermissions
    from uniops_base.permissions import PermissionDefinitions
    assert AUDIT_SECURITY_READ not in PermissionDefinitions([AuditPermissions()]).keys()  # deny: no log, no key
    keys = PermissionDefinitions([AuditPermissions(security=True)])
    assert AUDIT_SECURITY_READ in keys.keys()  # admit
    assert keys.get(AUDIT_SECURITY_READ).parent == "audit.read"
