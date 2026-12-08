"""PR 3a: seed, create-admin, effective permissions and authorize, on the migrated database (CLASS_STRUCTURE §4.1)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from sqlalchemy import func, select, text

from modules.catalog.contracts import MANAGE, READ
from modules.catalog.domain.entities import Category
from platform_core.access import EffectivePermissions, PermissionChecker, Role, RolePermission, UserRole
from platform_core.auditing import AuditLog, AuditSink
from platform_core.data import UnitOfWorkFactory, default_data_hooks, make_sessionmaker
from platform_core.identity import ExternalIdentity, User
from platform_core.kernel import PermissionDenied

from ..conftest import db_url, make_ctx, run_manage

pytestmark = pytest.mark.db
ISSUER = "https://idp.example.test/dex"


@pytest.fixture(scope="module", autouse=True)
def seeded():
    proc = run_manage("seed")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def admin(subject: str, *roles: str, email: str | None = None):
    args = ["create-admin", "--issuer", ISSUER, "--subject", subject, "--display-name", f"Name {subject}"]
    if email:
        args += ["--email", email]
    for r in roles:
        args += ["--role", r]
    proc = run_manage(*args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


async def user_id_of(engine, subject: str) -> str:
    async with engine.connect() as conn:
        return str((await conn.execute(select(ExternalIdentity.user_id).where(
            ExternalIdentity.issuer == ISSUER, ExternalIdentity.subject == subject))).scalar_one())


def ctx_for(user_id: str):
    return replace(make_ctx(actor_id=user_id), correlation_id=f"c-{uuid.uuid4().hex[:12]}")


async def denied_rows(engine, correlation_id: str) -> list:
    async with engine.connect() as conn:
        return (await conn.execute(select(AuditLog.action, AuditLog.result, AuditLog.actor_id).where(
            AuditLog.correlation_id == correlation_id))).all()


def checker(engine) -> PermissionChecker:
    return PermissionChecker(EffectivePermissions(engine), AuditSink(engine))


async def test_seed_twice_changes_nothing(engine):
    async def snapshot():
        async with engine.connect() as conn:
            return [(await conn.execute(text(sql))).all() for sql in (
                "SELECT key, label_key, group_key, parent_key, privileged, created_at FROM platform.permission ORDER BY key",
                "SELECT key, version, active FROM platform.role ORDER BY key",
                "SELECT r.key, rp.permission_key, rp.created_at FROM platform.role_permission rp "
                "JOIN platform.role r ON r.id = rp.role_id ORDER BY 1, 2")]
    before = await snapshot()
    assert ("catalog.admin", 1, True) in before[1] and ("catalog.category.manage",) in [(p[0],) for p in before[0]]
    proc = run_manage("seed")
    assert proc.returncode == 0 and "seed: 0 added, 0 updated, 0 roles added, 0 grants added" in proc.stdout
    assert await snapshot() == before


async def test_create_admin_is_idempotent_and_never_matches_by_email(engine):
    sub = f"s-{uuid.uuid4().hex[:8]}"
    assert "created; roles added: 1" in admin(sub, "catalog.viewer", email="same@example.test")
    assert "exists; roles added: 0" in admin(sub, "catalog.viewer", email="same@example.test")
    other = f"s-{uuid.uuid4().hex[:8]}"
    assert "created" in admin(other, "catalog.viewer", email="same@example.test")  # same e-mail, new subject
    assert await user_id_of(engine, sub) != await user_id_of(engine, other)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT safe_meta::text, ref_id FROM platform.audit_log WHERE action = 'platform.user.create_admin' "
            "AND ref_id = :u"), {"u": await user_id_of(engine, sub)})).all()
    assert len(rows) == 1  # the second run changed nothing, so it wrote nothing
    assert sub not in rows[0][0] and "same@example.test" not in rows[0][0] and "Name" not in rows[0][0]


async def test_grant_allows_and_writes_no_denial(engine):
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.admin")
    ctx = ctx_for(await user_id_of(engine, sub))
    await checker(engine).authorize(ctx, MANAGE)
    assert await denied_rows(engine, ctx.correlation_id) == []


async def test_no_grant_is_403_and_one_denied_row(engine):
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.viewer")
    uid = await user_id_of(engine, sub)
    ctx = ctx_for(uid)
    with pytest.raises(PermissionDenied) as e:
        await checker(engine).authorize(ctx, MANAGE, ref_type="catalog.category")
    assert (e.value.code, e.value.status) == ("permission.denied", 403)
    assert await denied_rows(engine, ctx.correlation_id) == [(MANAGE, "denied", uid)]


async def test_denial_survives_the_rollback_of_the_refused_operation(engine):
    """Owner's PR 3a test at library level: the operation is not stored, exactly one denied row is."""
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.viewer")
    ctx = ctx_for(await user_id_of(engine, sub))
    code = f"X{uuid.uuid4().hex[:6]}"
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    with pytest.raises(PermissionDenied):
        async with factory(ctx) as uow:
            uow.session.add(Category(code=code, name="refused"))
            await uow.session.flush()                         # the row exists inside the transaction
            await checker(engine).authorize(ctx, MANAGE)      # refused: the UoW rolls back on the way out
            await uow.commit()
    async with engine.connect() as conn:
        n = (await conn.execute(select(func.count()).select_from(Category).where(Category.code == code))).scalar()
    assert n == 0
    assert len(await denied_rows(engine, ctx.correlation_id)) == 1


async def test_only_live_grants_of_active_roles_of_active_users_count(engine):
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.admin")
    uid = await user_id_of(engine, sub)
    perms = EffectivePermissions(engine)
    actor = make_ctx(actor_id=uid).actor
    assert {READ, MANAGE} <= await perms.of(actor)
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with factory(make_ctx()) as uow:  # revoke the user's role: retire, never delete
        ur = (await uow.session.scalars(select(UserRole).where(UserRole.user_id == uuid.UUID(uid)))).one()
        ur.revoked_at = uow.now
        ur.revoked_by, ur.revoked_by_kind = "u1", "user"
        await uow.commit()
    assert await perms.of(actor) == frozenset()
    admin(sub, "catalog.admin")  # a new live grant; the revoked row stays as history
    assert MANAGE in await perms.of(actor)
    async with engine.connect() as conn:
        assert (await conn.execute(select(func.count()).select_from(UserRole).where(
            UserRole.user_id == uuid.UUID(uid)))).scalar() == 2
    async with factory(make_ctx()) as uow:  # deactivate the user: nothing counts
        (await uow.session.get(User, uuid.UUID(uid))).deactivate(uow)
        await uow.commit()
    assert await perms.of(actor) == frozenset()


async def test_a_child_key_counts_only_with_its_parent(engine):
    factory = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.viewer")
    uid = await user_id_of(engine, sub)
    async with engine.begin() as conn:  # a child of a key the user does not hold
        await conn.execute(text("INSERT INTO platform.permission (key, created_at, label_key, group_key, parent_key) "
                                "VALUES ('catalog.category.export', now(), 'x', 'catalog', :p) ON CONFLICT DO NOTHING"),
                           {"p": MANAGE})
    async with factory(make_ctx()) as uow:
        role = (await uow.session.scalars(select(Role).where(Role.key == "catalog.viewer"))).one()
        uow.session.add(RolePermission(role_id=role.id, permission_key="catalog.category.export"))
        await uow.commit()
    try:
        assert await EffectivePermissions(engine).of(make_ctx(actor_id=uid).actor) == {READ}
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM platform.role_permission WHERE permission_key = 'catalog.category.export'"))
