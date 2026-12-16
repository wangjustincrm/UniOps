"""Finance BP approves only as an ADDITIONAL role (ISS-0391, PORTAL.md 4.2).

The engine takes a Finance BP approval only from users granted the role as an
additional one (approval-api workflow._post_holders). EPMS counted the primary
role too, so a primary-only Finance BP got the task and an Approve button, and
the approval was then refused.

Role matrix for an open Finance BP approval task (before -> after):

    holder of finance_bp                  task / button     engine
    primary role only                     yes -> no         refuses
    additional role                       yes -> yes        accepts
    primary and additional                yes -> yes        accepts
    stand-in of a primary-only holder     yes -> no         refuses
    stand-in of an additional holder      yes -> yes        accepts
    System Admin                          yes -> yes        accepts
    no Finance BP at all                  no  -> no         refuses

Finance BP's other pool tasks (reimbursement, settlement confirmation) are not
approvals and stay with every holder.
"""
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.delegation import local_today
from app.core.security import hash_password
from app.crud import dashboard, task as task_crud
from app.crud.current_step import enrich_current_step, task_waiting_on
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.user import User
from app.services.notification import resolve_task_recipients

pytestmark = pytest.mark.asyncio


def _user(name: str, role: str) -> User:
    uid = uuid.uuid4()
    return User(id=uid, email=f"fbp-{uid.hex[:10]}@example.com", hashed_password=hash_password("x"),
                full_name=name, role=role, is_active=True)


def _task(ttype: str, doc_type: str, doc_id, role="finance_bp") -> Task:
    return Task(id=uuid.uuid4(), type=ttype, priority="normal", document_type=doc_type,
                document_id=doc_id, document_number=f"T-{uuid.uuid4().hex[:8]}", assigned_role=role,
                assigned_user_id=None, title=ttype, is_completed=False)


async def _grant(db, user: User, role: str) -> None:
    await db.execute(text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, :r)"),
                     {"u": str(user.id), "r": role})


async def _stand_in(db, delegator: User, delegate: User) -> None:
    today = local_today()
    await db.execute(text(
        "INSERT INTO approval_delegations (id, delegator_user_id, delegate_user_id, "
        " start_date, end_date, revoked_at, created_by) VALUES (:id, :a, :b, :s, :e, NULL, :a)"),
        {"id": uuid.uuid4(), "a": delegator.id, "b": delegate.id,
         "s": today - timedelta(days=1), "e": today + timedelta(days=1)})


@pytest.fixture
async def world(test_engine):
    """Everyone in the matrix, one waiting PR at Finance BP, and the tasks.
    Rolled back, so nothing is left for the tests that count holders."""
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with sf() as db:
        people = {
            "primary": _user("AAAA Primary", "finance_bp"),
            "additional": _user("AAAA Additional", "accountant"),
            "both": _user("AAAA Both", "finance_bp"),
            "stand_in_primary": _user("Stand-in P", "requester"),
            "stand_in_additional": _user("Stand-in A", "requester"),
            "admin": _user("Admin", "system_admin"),
            "other": _user("Other", "requester"),
        }
        db.add_all(people.values())
        await db.flush()
        await _grant(db, people["additional"], "finance_bp")
        await _grant(db, people["both"], "finance_bp")
        await _stand_in(db, people["primary"], people["stand_in_primary"])
        await _stand_in(db, people["additional"], people["stand_in_additional"])
        pr = PurchaseRequest(id=uuid.uuid4(), number=f"PR-{uuid.uuid4().hex[:8]}", title="t", type=2,
                             status="in_review", created_by=people["other"].id)
        db.add(pr)
        approve = _task("approve_pr", "pr", pr.id)
        approve_oa = _task("approve_exp", "exp", uuid.uuid4())
        pay = _task("process_expense", "exp", uuid.uuid4())
        settle = _task("confirm_settlement", "pa", uuid.uuid4())
        db.add_all([approve, approve_oa, pay, settle])
        await db.flush()
        yield SimpleNamespace(db=db, people=people, pr=pr, approve=approve, approve_oa=approve_oa,
                              pay=pay, settle=settle)
        await db.rollback()


_APPROVERS = {"additional", "both", "stand_in_additional", "admin"}


async def _inbox(w, who: str) -> set[uuid.UUID]:
    u = w.people[who]
    return {t.id for t in await task_crud.get_for_role(w.db, u.role, u.id)}


async def test_who_gets_the_finance_bp_approval_task(world):
    w = world
    for task in (w.approve, w.approve_oa):
        got = {who for who in w.people if task.id in await _inbox(w, who)}
        assert got == _APPROVERS


async def test_finance_bp_work_that_is_not_an_approval_is_unchanged(world):
    w = world
    for task in (w.pay, w.settle):
        got = {who for who in w.people if task.id in await _inbox(w, who)}
        assert got == {"primary", "additional", "both", "admin"}


async def test_dashboard_pending_approvals_agree_with_the_inbox(world):
    w = world
    got = set()
    for who, u in w.people.items():
        if who == "admin":
            continue                       # has its own dashboard
        items = await dashboard._pending_approvals(w.db, u.id, u.role, limit=1000)
        if any(i.id == w.pr.id for i in items):
            got.add(who)
    assert got == _APPROVERS - {"admin"}


async def test_the_step_names_only_people_who_can_approve(world):
    w = world
    item = SimpleNamespace(id=w.pr.id, status="in_review")
    await enrich_current_step(w.db, "pr", [item])
    name = item.current_step["approver_name"]
    assert "AAAA Additional" in name and "AAAA Both" in name
    assert "AAAA Primary" not in name
    assert "AAAA Primary" not in (await task_waiting_on(w.db, w.approve))
    # Confirming a settlement is open to every Finance BP, as before.
    assert "AAAA Primary" in (await task_waiting_on(w.db, w.settle))


async def test_mail_goes_to_the_same_people_as_the_task(world):
    w = world
    holders = {w.people[k].id for k in ("primary", "additional", "both")}

    async def mailed(task):
        got = {u.id for u in (await resolve_task_recipients(w.db, task, {})).users}
        return got & holders
    assert await mailed(w.approve) == {w.people["additional"].id, w.people["both"].id}
    assert await mailed(w.pay) == holders


@pytest.mark.parametrize("role", ["finance_manager", "gm", "opm", "procurement_manager",
                                  "vendor_manager", "finance_director", "ap_clerk"])
async def test_other_posts_still_approve_as_primary_role(world, role):
    """Only Finance BP is an assignment; every other post counts as a primary
    role as well (and as an additional one)."""
    w = world
    primary, additional = _user("P", role), _user("A", "requester")
    w.db.add_all([primary, additional])
    await w.db.flush()
    await _grant(w.db, additional, role)
    task = _task("approve_pr", "pr", w.pr.id, role=role)
    w.db.add(task)
    await w.db.flush()
    for u in (primary, additional):
        assert task.id in {t.id for t in await task_crud.get_for_role(w.db, u.role, u.id)}
    mailed = {u.id for u in (await resolve_task_recipients(w.db, task, {})).users}
    assert {primary.id, additional.id} <= mailed
