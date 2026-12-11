"""Switching a department between GM and OPM moves the documents already waiting.

ISS-0364: GM / OPM tasks are broadcast to a post, not to a person. The re-sync
only checked that the open task belongs to the gm_or_opm step (GM and OPM both
do), so after the switch the task stayed with the old post, whose approval the
engine refused, and the new post got nothing (EPMS.md ROUT-001, PORTAL.md RSY-001).

The tables below are the before/after role matrix: who holds the task and whose
approval the engine accepts.
"""
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from jose import jwt as jose_jwt
from sqlalchemy import select

from app.core.config import settings
from app.crud.engine import _resync_document, execute_action, resync_inflight_approvals
from app.db.base import get_db
from app.main import app
from app.models.config import CompanyConfig
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.routing import CROSS_DEPT_GM_OR_OPM, ApprovalSetting, DeptRouting
from app.models.task import Task
from app.models.user import User

pytestmark = pytest.mark.asyncio

_GM_STEP = {"id": "g", "role": "gm_or_opm", "label": "GM/OPM"}
_FM_STEP = {"id": "f", "role": "finance_manager", "label": "Finance Manager"}


@pytest.fixture(autouse=True)
def _override_get_db(engine_db_session):
    async def _get_db_override():
        yield engine_db_session
    app.dependency_overrides[get_db] = _get_db_override
    yield
    app.dependency_overrides.pop(get_db, None)


def _client():
    token = jose_jwt.encode({"type": "access", "sub": str(uuid.uuid4()), "role": "system_admin"},
                            settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _world(db, *, posts: dict[uuid.UUID, str], workflow=None, key="pr"):
    """Departments (id -> gm/opm), one holder per post, and the workflow."""
    await db.execute(sa.text("DROP TABLE IF EXISTS departments CASCADE"))
    await db.execute(sa.text(
        "CREATE TABLE departments (id uuid PRIMARY KEY, code varchar(50),"
        " name varchar(255), is_active boolean NOT NULL DEFAULT true)"))
    for i, dept in enumerate(posts):
        await db.execute(sa.text(
            "INSERT INTO departments (id, code, name) VALUES (:i, :c, :n)"),
            {"i": str(dept), "c": f"D{i}", "n": f"Dept {i}"})
    db.add(CompanyConfig(id=uuid.uuid4(), budget_admin_config={},
                         workflow_defs={key: workflow or [_GM_STEP, _FM_STEP]}))
    db.add_all([DeptRouting(dept_id=d, gm_or_opm=p) for d, p in posts.items()])
    people = {r: User(full_name=r, id=uuid.uuid4(), role=r, is_active=True)
              for r in ("gm", "opm", "finance_manager", "requester", "system_admin")}
    db.add_all(people.values())
    await db.commit()
    return people


async def _waiting_pr(db, people, dept):
    pr = PurchaseRequest(number=f"PR-GO-{uuid.uuid4().hex[:6]}", title="Switch", status="draft",
                         approval_step_idx=0, amount=Decimal("100"), department_id=dept,
                         created_by=people["requester"].id)
    db.add(pr)
    await db.flush()
    await execute_action(db, "pr", pr.id, "submit", people["requester"].id, "requester")
    await db.commit()
    return pr


async def _open(db, doc_id):
    return (await db.execute(select(Task).where(
        Task.document_id == doc_id, Task.type.like("approve%"),
        Task.is_completed.is_(False)))).scalars().all()


async def _accepted(db, doc_type, doc_id, people) -> set[str]:
    """Whose approval the engine takes right now; every try is rolled back."""
    ok = set()
    # The users may be expired (rollbacks below): read their ids from the table.
    rows = (await db.execute(sa.text("SELECT role, id FROM users"))).all()
    ids = {r: uuid.UUID(str(i)) for r, i in rows if r in people}
    for role, uid in ids.items():
        sp = await db.begin_nested()
        try:
            await execute_action(db, doc_type, doc_id, "approve", uid, role)
            ok.add(role)
        except ValueError:
            pass
        await sp.rollback()
        db.expire_all()
    return ok


async def _save(departments: dict[uuid.UUID, str], **extra):
    async with _client() as c:
        r = await c.put("/approval/v1/routing", json={
            "departments": [{"dept_id": str(d), "gm_or_opm": p, "director_user_id": None,
                             "supervisor_enabled": False} for d, p in departments.items()],
            "backups": {}, **extra})
    assert r.status_code == 200, r.text
    return r.json()["routing_resync"]


@pytest.mark.parametrize("old,new", [("gm", "opm"), ("opm", "gm")])
async def test_waiting_pr_moves_to_the_new_post(engine_db_session, old, new):
    """            task sent to    engine accepts
    before save    old post        old post (+ System Admin)
    after save     new post        new post (+ System Admin)
    """
    db = engine_db_session
    dept, other = uuid.uuid4(), uuid.uuid4()
    people = await _world(db, posts={dept: old, other: old})
    new_id = people[new].id
    pr = await _waiting_pr(db, people, dept)
    untouched = await _waiting_pr(db, people, other)
    pr_id, untouched_id = pr.id, untouched.id
    (before,) = await _open(db, pr_id)
    (other_before,) = await _open(db, untouched_id)
    other_task_id = other_before.id
    assert (before.assigned_role, before.assigned_user_id) == (old, None)
    accepted_before = await _accepted(db, "pr", pr_id, people)
    assert old in accepted_before and new not in accepted_before

    assert await _save({dept: new}) == {"resynced": 1, "errors": 0}

    (after,) = await _open(db, pr_id)
    assert (after.assigned_role, after.assigned_user_id) == (new, None)
    assert await _accepted(db, "pr", pr_id, people) == (accepted_before - {old}) | {new}
    # The department that was not changed keeps its very same task.
    (other_after,) = await _open(db, untouched_id)
    assert (other_after.id, other_after.assigned_role) == (other_task_id, old)

    # The new post really can approve, and the document goes on as usual.
    await execute_action(db, "pr", pr_id, "approve", new_id, new)
    (nxt,) = await _open(db, pr_id)
    assert nxt.assigned_role == "finance_manager"


@pytest.mark.parametrize("post", ["gm", "opm"])
async def test_saving_without_a_change_touches_nothing(engine_db_session, post):
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: post})
    pr = await _waiting_pr(db, people, dept)
    pr_id = pr.id
    task_id = (await _open(db, pr_id))[0].id

    assert await _save({dept: post}) == {"resynced": 0, "errors": 0}
    assert [t.id for t in await _open(db, pr_id)] == [task_id]


async def test_switch_moves_once_and_a_second_resync_finds_nothing(engine_db_session):
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: "gm"})
    pr = await _waiting_pr(db, people, dept)
    pr_id = pr.id
    await _save({dept: "opm"})
    assert await _resync_document(db, "pr", pr_id) is None
    assert len(await _open(db, pr_id)) == 1


async def test_other_post_steps_are_not_reissued_by_the_switch(engine_db_session):
    """A document waiting on the Finance Manager has nothing to do with GM/OPM."""
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: "gm"}, workflow=[_FM_STEP, _GM_STEP])
    pr = await _waiting_pr(db, people, dept)
    pr_id = pr.id
    task_id = (await _open(db, pr_id))[0].id

    assert await _save({dept: "opm"}) == {"resynced": 0, "errors": 0}
    (task,) = await _open(db, pr_id)
    assert (task.id, task.assigned_role) == (task_id, "finance_manager")
    # ...and its later GM/OPM step follows the new setting, as it always did.
    await execute_action(db, "pr", pr_id, "approve", people["finance_manager"].id, "finance_manager")
    assert [t.assigned_role for t in await _open(db, pr_id)] == ["opm"]


async def test_fixed_gm_and_opm_steps_do_not_follow_the_department(engine_db_session):
    """Freight PAs have a fixed OPM step and a fixed GM step (no department)."""
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: "opm"}, key="unused")
    pa = PaymentApplication(
        id=uuid.uuid4(), pa_number=f"PA-FRT-{uuid.uuid4().hex[:6]}", title="Freight",
        status="draft", approval_step_idx=0, payment_amount=Decimal("86"), vendor_name="UPS",
        currency="CAD", invoice_ids=[str(uuid.uuid4())], po_id=None, source="freight",
        created_by=people["requester"].id)
    db.add(pa)
    people["requester"].department_id = dept
    await db.flush()
    pa_id = pa.id
    await execute_action(db, "pa", pa_id, "submit", people["requester"].id, "requester")
    await db.commit()
    (before,) = await _open(db, pa_id)
    task_id = before.id
    assert before.assigned_role == "opm"

    assert await _save({dept: "gm"}) == {"resynced": 0, "errors": 0}
    (after,) = await _open(db, pa_id)
    assert (after.id, after.assigned_role) == (task_id, "opm")


async def test_cross_department_payment_follows_its_own_setting(engine_db_session):
    """A payment over several departments is approved by the post named in the
    engine-wide setting; changing that setting moves it the same way."""
    db = engine_db_session
    d1, d2 = uuid.uuid4(), uuid.uuid4()
    people = await _world(db, posts={d1: "gm", d2: "opm"}, key="pa")
    db.add(ApprovalSetting(key=CROSS_DEPT_GM_OR_OPM, value="gm"))
    creator = people["requester"].id
    pos = []
    for d in (d1, d2):
        pr = PurchaseRequest(number=f"PR-{uuid.uuid4().hex[:6]}", title="T", status="approved",
                             approval_step_idx=0, amount=Decimal("10"), created_by=creator,
                             department_id=d)
        db.add(pr)
        await db.flush()
        po = PurchaseOrder(number=f"PO-{uuid.uuid4().hex[:6]}", title="T", status="issued",
                           approval_step_idx=0, total=Decimal("10"), created_by=creator,
                           pr_id=pr.id, vendor_name="V")
        db.add(po)
        await db.flush()
        pos.append(po)
    pa = PaymentApplication(
        id=uuid.uuid4(), pa_number=f"PA-{uuid.uuid4().hex[:6]}", title="T", status="draft",
        approval_step_idx=0, payment_amount=Decimal("10"), vendor_name="V", currency="CAD",
        po_id=pos[0].id, po_number=pos[0].number, invoice_ids=[], created_by=creator)
    db.add(pa)
    await db.flush()
    pa_id = pa.id
    for i, po in enumerate(pos):
        await db.execute(sa.text(
            "INSERT INTO pa_po_links (id, pa_id, po_id, po_number, sort_order)"
            " VALUES (:id, :pa, :po, :n, :s)"),
            {"id": str(uuid.uuid4()), "pa": str(pa_id), "po": str(po.id), "n": po.number, "s": i})
    await execute_action(db, "pa", pa_id, "submit", creator, "requester")
    await db.commit()
    assert [t.assigned_role for t in await _open(db, pa_id)] == ["gm"]

    # Switching one of its departments does not decide for a shared payment.
    assert await _save({d1: "opm"}) == {"resynced": 0, "errors": 0}
    assert [t.assigned_role for t in await _open(db, pa_id)] == ["gm"]

    assert await _save({}, cross_department_gm_or_opm="opm") == {"resynced": 1, "errors": 0}
    assert [t.assigned_role for t in await _open(db, pa_id)] == ["opm"]
    assert "opm" in await _accepted(db, "pa", pa_id, people)


async def test_one_run_moves_every_waiting_document(engine_db_session):
    """The issue saw 8 PRs stuck after one save."""
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: "gm"})
    prs = [(await _waiting_pr(db, people, dept)).id for _ in range(8)]
    assert await _save({dept: "opm"}) == {"resynced": 8, "errors": 0}
    for pr_id in prs:
        assert [t.assigned_role for t in await _open(db, pr_id)] == ["opm"]
    assert (await resync_inflight_approvals(db))["resynced"] == []


async def test_a_document_without_an_approver_is_not_counted_as_rerouted(engine_db_session):
    """The page tells the administrator how many documents were re-routed; one
    the re-sync could only warn about has not moved anywhere."""
    db = engine_db_session
    dept = uuid.uuid4()
    people = await _world(db, posts={dept: "gm"}, workflow=[
        {"id": "d", "role": "dept_manager", "label": "Department Manager"}, _GM_STEP])
    mgr = User(full_name="Mgr", id=uuid.uuid4(), role="dept_manager", department_id=dept, is_active=True)
    db.add(mgr)
    await db.flush()
    await _waiting_pr(db, people, dept)
    mgr.is_active = False
    await db.commit()

    result = await _save({dept: "opm"})
    assert result["resynced"] == 0 and result["errors"] == 0
    assert result["unassigned"] == 1
