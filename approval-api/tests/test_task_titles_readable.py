"""ISS-0353: approval task titles (and so email subjects) use the document
names of the PRD, not internal codes.

Was "Approve TRA: TRA-… — TRA Claim", "Approve CFM_TCQ05: … — CFM_TCQ05 Claim",
"Approve BUDGET_PLAN: …". OA claim types take their OA.md §1 names, a custom
form its own name, a budget plan "Budget Plan" (BUDGET.md). After the dash an
OA claim shows its purpose, else the claimant (Cassie 09/12/2026). PR / PO /
PA / AGR keep their short names (Cassie 09/12/2026).
"""
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.crud.engine import _DOC_META, execute_action
from app.models.config import CompanyConfig
from app.models.expense import ExpenseClaim
from app.models.task import Task
from app.models.user import User

_CHAIN = [{"id": "dept_manager", "role": "dept_manager", "label": "Department Manager"}]


async def _seed(db):
    dept = uuid.uuid4()
    emp = User(full_name="Employee One", id=uuid.uuid4(), role="requester",
               department_id=dept, is_active=True)
    dm = User(full_name="Dept Manager", id=uuid.uuid4(), role="dept_manager",
              department_id=dept, is_active=True)
    db.add_all([emp, dm])
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={
        k: _CHAIN for k in ("exp", "mil", "trv", "tra", "cfm")}))
    await db.flush()
    return emp, dm


async def _submit(db, emp, claim_type, purpose=None):
    c = ExpenseClaim(id=uuid.uuid4(), claim_number=f"{claim_type}-T-{uuid.uuid4().hex[:6]}",
                     claim_type=claim_type, status="draft", approval_step_idx=0,
                     total_amount=Decimal("0"), employee_name=emp.full_name,
                     purpose=purpose, created_by=emp.id)
    db.add(c)
    await db.flush()
    await execute_action(db, claim_type.lower(), c.id, "submit", emp.id, "requester")
    task = (await db.execute(sa.select(Task).where(
        Task.document_id == c.id, Task.is_completed.is_(False)))).scalars().one()
    return c, task.title


@pytest.mark.asyncio
async def test_oa_claim_titles_use_prd_names_and_purpose(engine_db_session):
    db = engine_db_session
    emp, _ = await _seed(db)
    for ct, name in (("EXP", "General Expense"), ("MIL", "Mileage Claim"),
                     ("TRV", "Travel Expense"), ("TRA", "Travel Application")):
        c, title = await _submit(db, emp, ct, purpose="Plant visit Toronto")
        assert title == f"Approve {name}: {c.claim_number} — Plant visit Toronto", title


@pytest.mark.asyncio
async def test_claim_without_purpose_shows_the_claimant(engine_db_session):
    db = engine_db_session
    emp, _ = await _seed(db)
    c, title = await _submit(db, emp, "TRA", purpose="  ")
    assert title == f"Approve Travel Application: {c.claim_number} — Employee One"


@pytest.mark.asyncio
async def test_custom_form_is_named_after_its_form(engine_db_session):
    db = engine_db_session
    emp, _ = await _seed(db)
    code = "T" + uuid.uuid4().hex[:5].upper()
    await db.execute(sa.text(
        "CREATE TABLE IF NOT EXISTS custom_form_definitions "
        "(code varchar(20) PRIMARY KEY, name varchar(255))"))
    await db.execute(sa.text("INSERT INTO custom_form_definitions VALUES (:c, :n)"),
                     {"c": code, "n": "Training Request"})
    c, title = await _submit(db, emp, f"CFM_{code}")
    assert title == f"Approve Training Request: {c.claim_number} — Employee One"


_LONG = "Visit the Beijing, Gannan and Harbin plants. " * 10   # 450; column allows 500


@pytest.mark.asyncio
async def test_long_purpose_is_cut_and_the_claim_moves_on(engine_db_session):
    """TRV-20261216-0001: a 318-character purpose made a 361-character title,
    tasks.title holds 255, so Submit / Approve / Return answered 500."""
    db = engine_db_session
    dept = uuid.uuid4()
    emp, dm, fm = (User(full_name=n, id=uuid.uuid4(), role=r, department_id=d, is_active=True)
                   for n, r, d in (("Employee One", "requester", dept),
                                   ("Dept Manager", "dept_manager", dept),
                                   ("Finance Manager", "finance_manager", None)))
    db.add_all([emp, dm, fm])
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={"trv": _CHAIN + [
        {"id": "finance_manager", "role": "finance_manager", "label": "Finance Manager"}]}))
    await db.flush()

    async def open_title(doc_id):
        return (await db.execute(sa.select(Task.title).where(
            Task.document_id == doc_id, Task.is_completed.is_(False)))).scalars().one()

    c, title = await _submit(db, emp, "TRV", purpose=_LONG)
    start = f"Approve Travel Expense: {c.claim_number} — Visit the Beijing"
    assert title.startswith(start) and title.endswith("…") and len(title) == 255

    await execute_action(db, "trv", c.id, "approve", dm.id, "dept_manager")
    title = await open_title(c.id)
    assert title.startswith(start) and len(title) == 255
    assert c.approval_step_idx == 1

    await execute_action(db, "trv", c.id, "return", fm.id, "finance_manager")
    title = await open_title(c.id)
    assert title.startswith(f"Revise Travel Expense: {c.claim_number}") and len(title) == 255
    assert c.purpose == _LONG   # the claim itself keeps the full text


def test_title_at_the_limit_is_left_alone():
    assert Task(title="x" * 255).title == "x" * 255
    assert Task(title="x" * 256).title == "x" * 254 + "…"


def test_labels_for_budget_plan_and_short_names_kept():
    assert _DOC_META["budget_plan"]["labels"] == {"doc": "Budget Plan", "revise": "Budget Plan"}
    for dt in ("pr", "po", "pa", "agr"):
        assert "labels" not in _DOC_META[dt], dt   # "Approve PR: …" stays
