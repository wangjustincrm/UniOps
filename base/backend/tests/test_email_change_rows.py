"""Changing another person's e-mail address checks their rows as Login-as does (security read 2026-12-23): the address
is where "Forgot password?" goes, so it signs you in as them. Same keys are not enough: who sees rows of an opted-in
type you do not see all of is refused (`impersonation.data_escalation`). The field side is in test_field_access."""
from __future__ import annotations

from sqlalchemy import select

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import DataRule, Role, User, UserRole
from uniops_base.identity.seed import ensure_role, ensure_user
from tests import test_data_rules as dr
from tests.test_data_rules import app, http  # noqa: F401 — the fixtures
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

KEYS = ["identity.users.read", "identity.users.manage", "led.read"]


async def people(app) -> None:  # noqa: F811
    """Max manages users and sees the Ottawa ledger only; Pam has the same keys and sees every ledger; Nel has the
    users keys alone (no ledger rows at all)."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        narrow = await ensure_role(s, d, "mail_narrow", KEYS)
        wide = await ensure_role(s, d, "mail_wide", KEYS)
        await ensure_role(s, d, "mail_users", KEYS[:2])
        await ensure_user(s, "max", "Max Manager", email="max@demo.test", roles=["mail_narrow"])
        await ensure_user(s, "pam", "Pam Peer", email="pam@demo.test", roles=["mail_wide"])
        await ensure_user(s, "nel", "Nel Users", email="nel@demo.test", roles=["mail_users"])
        await s.flush()
        s.add(DataRule(role_ref=narrow.id, record_type=dr.T, action="read", mode="conditions", condition=dr.OTTAWA))
        s.add(DataRule(role_ref=wide.id, record_type=dr.T, action="read", mode="all"))
        await uow.commit()


async def put_email(app, http, login: str, by: str, new: str):  # noqa: F811
    async with app.session_factory() as s:
        uid, version = (await s.execute(select(User.id, User.version).where(User.login == login))).one()
    return await http.put(f"{dr.P}/identity/users/{uid}?version={version}", json={"email": new}, headers=dr.who(by))


async def email(app, login: str) -> str | None:  # noqa: F811
    async with app.session_factory() as s:
        return await s.scalar(select(User.email).where(User.login == login))


async def test_same_keys_but_wider_rows_refuse_the_e_mail_change(app, http):  # noqa: F811
    await people(app)
    r = await put_email(app, http, "pam", "max", "max-owns@evil.test")
    assert r.status_code == 403 and dr.code(r) == "impersonation.data_escalation", r.text  # deny
    assert r.json()["error"]["details"]["record_types"] == [dr.T]
    assert await email(app, "pam") == "pam@demo.test"
    r = await put_email(app, http, "nel", "max", "nel-new@demo.test")  # admit: Nel sees no ledger row
    assert r.status_code == 200, r.text
    assert await email(app, "nel") == "nel-new@demo.test"


async def test_who_sees_every_row_changes_a_wider_peer_s_e_mail(app, http):  # noqa: F811
    await people(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # Max also holds Pam's role: his own View is All too
        s = uow.session
        mx = await s.scalar(select(User.id).where(User.login == "max"))
        s.add(UserRole(user_ref=mx, role_ref=await s.scalar(select(Role.id).where(Role.key == "mail_wide"))))
        await uow.commit()
    r = await put_email(app, http, "pam", "max", "pam-new@demo.test")
    assert r.status_code == 200, r.text  # admit
    assert await email(app, "pam") == "pam-new@demo.test"


async def test_your_own_e_mail_needs_no_row_check(app, http):  # noqa: F811
    await people(app)
    r = await put_email(app, http, "max", "max", "max-new@demo.test")
    assert r.status_code == 200, r.text  # admit: your own address
    assert await email(app, "max") == "max-new@demo.test"
