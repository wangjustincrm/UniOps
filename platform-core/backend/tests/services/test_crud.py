"""PR 3b at library level: the success audit row is written in the business transaction (AuditWriter), so a
transaction that fails after the row was flushed leaves neither the change nor the row (CORE §4.3)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from sqlalchemy import select, text

from modules.catalog.application.services import CategoryAppService
from modules.catalog.contracts import CreateCategoryIn
from modules.catalog.seeds import CONSTRAINT_CODES
from platform_core.access import EffectivePermissions, PermissionChecker
from platform_core.auditing import AuditLog, AuditSink, AuditWriter
from platform_core.data import ConstraintCodes, HookBase, UnitOfWorkFactory, default_data_hooks, make_sessionmaker
from platform_core.identity import UserNames
from platform_core.services import ServiceDeps

from ..access.test_permissions import admin, user_id_of
from ..conftest import make_ctx, run_manage

pytestmark = pytest.mark.db


class FailAfterTheAuditRow(HookBase):
    name = "test.fail_after_audit"
    rank = 66  # after AuditWriter (65)
    consumes = ("audit",)

    async def before_commit(self, uow) -> None:
        uow.unread("audit", self)
        await uow.session.flush()  # the AuditLog row is now inserted in this transaction ...
        seen = (await uow.session.scalars(select(AuditLog.id).where(
            AuditLog.correlation_id == uow.ctx.correlation_id))).all()
        assert len(seen) == 1  # ... positive control: it is visible inside the transaction
        raise RuntimeError("commit refused after the audit row was written")


@pytest.fixture(scope="module", autouse=True)
def seeded():
    assert run_manage("seed").returncode == 0


async def run_create(engine, extra_hooks, code: str, *, commit: bool = True, corr: str | None = None) -> str:
    sub = f"s-{uuid.uuid4().hex[:8]}"
    admin(sub, "catalog.admin")
    ctx = replace(make_ctx(actor_id=await user_id_of(engine, sub)), correlation_id=corr or f"c-{uuid.uuid4().hex[:12]}")
    deps = ServiceDeps(PermissionChecker(EffectivePermissions(engine), AuditSink(engine)), UserNames(engine),
                       ConstraintCodes(CONSTRAINT_CODES))
    factory = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), AuditWriter(), *extra_hooks])
    async with factory(ctx) as uow:
        await CategoryAppService(uow, deps).create(CreateCategoryIn.model_validate({"code": code, "name": "n"}))
        if commit:
            await uow.commit()
    return ctx.correlation_id


async def count(engine, sql: str, **p) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), p)).scalar_one()


async def test_change_and_audit_row_commit_together(engine):
    code = f"T{uuid.uuid4().hex[:8].upper()}"
    corr = await run_create(engine, [], code)
    assert await count(engine, "SELECT count(*) FROM catalog.catalog_category WHERE code = :c", c=code) == 1
    assert await count(engine, "SELECT count(*) FROM platform.audit_log WHERE correlation_id = :c "
                               "AND action = 'catalog.category.create' AND result = 'success'", c=corr) == 1


async def test_a_failure_after_the_audit_row_rolls_back_both(engine):
    code = f"T{uuid.uuid4().hex[:8].upper()}"
    corr = f"c-{uuid.uuid4().hex[:12]}"
    with pytest.raises(RuntimeError):
        await run_create(engine, [FailAfterTheAuditRow()], code, corr=corr)
    assert await count(engine, "SELECT count(*) FROM catalog.catalog_category WHERE code = :c", c=code) == 0
    assert await count(engine, "SELECT count(*) FROM platform.audit_log WHERE correlation_id = :c", c=corr) == 0


async def test_no_commit_means_no_audit_row(engine):
    code = f"T{uuid.uuid4().hex[:8].upper()}"
    corr = await run_create(engine, [], code, commit=False)
    assert await count(engine, "SELECT count(*) FROM platform.audit_log WHERE correlation_id = :c", c=corr) == 0
