"""HR performance review tasks are not shown to system_admin unless they are the
admin's own (PERFORMANCE-REVIEW.md PR-ROL-04): the admin's inbox has no filter
otherwise, and would list every review task in the company."""
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.models.task import Task
from app.schemas.auth import RegisterRequest

pytestmark = pytest.mark.asyncio


async def test_admin_inbox_leaves_out_other_peoples_hr_review_tasks(admin_client, test_engine):
    from jose import jwt
    bearer = admin_client.headers["Authorization"].split(" ", 1)[1]
    me = jwt.get_unverified_claims(bearer)["sub"]
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        # Another department manager: the department task is personal, as real ones are.
        manager = await user_crud.create(db, RegisterRequest(
            email=f"manager-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
            full_name="Test manager", role="department_manager"))

        def task(**kw):
            return Task(priority="normal", document_id=uuid.uuid4(), document_number="PRV-2026-0001", **kw)
        others = task(type="complete_hr_review", document_type="hr_review", assigned_role="hr_review_person",
                      assigned_user_id=None, title="Complete a probation review (PRV-2026-0001, 4 weeks)")
        hr_pool = task(type="decide_probation_outcome", document_type="hr_review", assigned_role="hr_performance",
                       title="Decide a probation outcome (PRV-2026-0001)")
        mine = task(type="complete_hr_review", document_type="hr_review", assigned_role="hr_review_person",
                    assigned_user_id=uuid.UUID(me), title="Complete a probation review (PRV-2026-0002, 4 weeks)")
        cycle_task = task(type="complete_hr_review", document_type="hr_cycle", assigned_role="hr_review_person",
                          assigned_user_id=None, title="Complete performance reviews: 2027 Semi-annual (12)")
        dept_count = task(type="chase_dept_overdue_hr_reviews", document_type="hr_deptdue",
                          assigned_role="hr_review_person", assigned_user_id=manager.id,
                          title="Overdue performance reviews in your department: 2")
        my_dept = task(type="chase_dept_overdue_hr_reviews", document_type="hr_deptdue",
                       assigned_role="hr_review_person", assigned_user_id=uuid.UUID(me),
                       title="Overdue performance reviews in your department: 1")
        purchase = Task(type="approve_pr", priority="normal", document_type="pr", document_id=uuid.uuid4(),
                        document_number="PR-T-9", assigned_role="department_manager", title="Approve PR-T-9")
        db.add_all([others, hr_pool, mine, cycle_task, dept_count, my_dept, purchase])
        await db.commit()
        ids = {"others": str(others.id), "hr_pool": str(hr_pool.id), "mine": str(mine.id), "purchase": str(purchase.id),
               "cycle": str(cycle_task.id), "dept": str(dept_count.id), "my_dept": str(my_dept.id)}

    res = await admin_client.get("/api/v1/tasks")
    assert res.status_code == 200, res.text
    body = res.json()
    seen = {t["id"] for t in (body["items"] if isinstance(body, dict) else body)}
    assert ids["purchase"] in seen and ids["mine"] in seen          # the rest of the inbox is unchanged
    assert ids["others"] not in seen and ids["hr_pool"] not in seen and ids["cycle"] not in seen
    assert ids["dept"] not in seen                                  # another manager's department count
    assert ids["my_dept"] in seen                                   # an admin who heads a department sees their own
