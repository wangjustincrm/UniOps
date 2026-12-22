"""Finance BP approves only as an ADDITIONAL role (ISS-0391, PORTAL.md 4.2).

Role matrix for a claim waiting at the Finance BP step (before -> after):

    holder of finance_bp                  inbox + Approve   engine
    primary role only                     yes -> no         refuses
    additional role                       yes -> yes        accepts
    primary and additional                yes -> yes        accepts
    stand-in of a primary-only holder     yes -> no         refuses
    stand-in of an additional holder      yes -> yes        accepts
    no Finance BP at all                  no  -> no         refuses

Paying is the primary role's own work and is not touched.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.expenses import _can_act_on_claim, approvable_document_ids
from app.core.delegation import local_today
from app.models.expense import ExpenseClaim
from app.models.task_mirror import TaskMirror
from tests.conftest import _client, _make_token

pytestmark = pytest.mark.asyncio


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _person(db, role: str, *, grant: bool = False, stand_in_for=None) -> uuid.UUID:
    uid = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO users (id, full_name, email, role, is_active) VALUES (:i, 'P', :e, :r, true)"),
        {"i": uid, "e": f"{uid.hex[:10]}@example.com", "r": role})
    if grant:
        await db.execute(text("INSERT INTO role_defs (code, is_active) VALUES ('finance_bp', true) "
                              "ON CONFLICT (code) DO NOTHING"))
        await db.execute(text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'finance_bp')"),
                         {"u": uid})
    if stand_in_for:
        today = local_today()
        await db.execute(text(
            "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, start_date, "
            " end_date, created_by) VALUES (:id, :a, :b, :s, :e, :a)"),
            {"id": uuid.uuid4(), "a": stand_in_for, "b": uid,
             "s": today - timedelta(days=1), "e": today + timedelta(days=1)})
    return uid


async def _claim(db, *, status="in_review", task_type="approve_exp") -> uuid.UUID:
    cid, owner = uuid.uuid4(), uuid.uuid4()
    db.add(ExpenseClaim(id=cid, claim_number=f"EXP-{cid.hex[:8]}", claim_type="EXP", employee_id=owner,
                        employee_name="E", submission_date=date(2026, 12, 10), status=status,
                        approval_step_idx=1, created_by=owner))
    db.add(TaskMirror(id=uuid.uuid4(), document_id=cid, document_type="exp", type=task_type,
                      assigned_user_id=None, assigned_role="finance_bp", is_completed=False,
                      created_at=datetime.now(timezone.utc)))
    return cid


async def _world(db) -> dict[str, tuple[str, uuid.UUID]]:
    primary = await _person(db, "finance_bp")
    additional = await _person(db, "accountant", grant=True)
    return {
        "primary": ("finance_bp", primary),
        "additional": ("accountant", additional),
        "both": ("finance_bp", await _person(db, "finance_bp", grant=True)),
        "stand_in_primary": ("requester", await _person(db, "requester", stand_in_for=primary)),
        "stand_in_additional": ("requester", await _person(db, "requester", stand_in_for=additional)),
        "other": ("requester", await _person(db, "requester")),
    }


async def test_who_gets_the_task_and_the_approve_button(test_engine):
    async with _factory(test_engine)() as db:
        people = await _world(db)
        cid = await _claim(db)
        await db.commit()
        claim = await db.get(ExpenseClaim, cid)
        approvers = {"additional", "both", "stand_in_additional"}
        in_list = {w for w, (role, uid) in people.items()
                   if cid in await approvable_document_ids(db, uid, role, ("exp",))}
        assert in_list == approvers
        for pass_role in (True, False):      # the caller's role, or looked up from users
            may_act = {w for w, (role, uid) in people.items()
                       if await _can_act_on_claim(db, claim, uid, role if pass_role else None)}
            assert may_act == approvers

    for who, (role, uid) in people.items():
        async with _client(_make_token(role, str(uid))) as c:
            actions = (await c.get("/api/v1/expenses/my-actions")).json()["items"]
            perms = await c.get(f"/api/v1/expenses/{cid}/permissions")
        assert (str(cid) in {i["id"] for i in actions}) == (who in approvers), who
        assert perms.status_code == 200
        assert perms.json()["can_approve"] == (who in approvers), who


async def test_primary_finance_bp_still_pays_and_reads_claims(test_engine):
    async with _factory(test_engine)() as db:
        uid = await _person(db, "finance_bp")
        waiting = await _claim(db)
        to_pay = await _claim(db, status="approved", task_type="process_expense")
        await db.commit()
        claim = await db.get(ExpenseClaim, to_pay)
        assert await _can_act_on_claim(db, claim, uid, "finance_bp")   # not an approval task
    async with _client(_make_token("finance_bp", str(uid))) as c:
        assert (await c.get(f"/api/v1/expenses/{waiting}")).status_code == 200
        perms = (await c.get(f"/api/v1/expenses/{to_pay}/permissions")).json()
        assert perms["can_pay"] is True
        actions = (await c.get("/api/v1/expenses/my-actions")).json()["items"]
        assert str(to_pay) in {i["id"] for i in actions}
