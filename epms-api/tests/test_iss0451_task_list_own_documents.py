"""The task list leaves out work on a user's own documents that the server
would refuse them (ISS-0451).

* Process Payment on a PA they created, while self_payment is on
  (finance-api: "You created this PA — another payment officer must pay it.");
* Process Reimbursement on their own claim, same rule;
* approve_* on their own OA claim — the claimant never decides it.
Other people's tasks stay. The tables of other services (expense_claims,
sod_rules) are stood in for by TEMP tables on the test session's connection.
"""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import task as task_crud
from app.crud import user as user_crud
from app.models.pa import PaymentApplication
from app.models.task import Task
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest


async def _user(db, role="requester"):
    return await user_crud.create(db, RegisterRequest(
        email=f"u-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
        full_name="T User", role=role))


async def _pa(db, created_by):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:8]}", name="Acme", category="supplier",
               contact_name="C", contact_email="c@x.com")
    db.add(v)
    await db.flush()
    pa = PaymentApplication(
        pa_number=f"PA-x{uuid.uuid4().hex[:6]}", title="t", status="approved",
        pa_type="regular", subtotal=Decimal("10"), payment_amount=Decimal("10"),
        vendor_id=v.id, vendor_name="Acme", created_by=created_by)
    db.add(pa)
    await db.flush()
    return pa


def _task(type_, doc_type, doc_id, user_id, number="X-1"):
    # Pinned to the user so the list shows it whatever their roles.
    return Task(type=type_, priority="normal", document_type=doc_type, document_id=doc_id,
                document_number=number, assigned_role="payment_officer",
                assigned_user_id=user_id, title=f"{type_} {number}")


async def _setup_other_tables(db, *, self_payment: bool | None):
    await db.execute(text("CREATE TEMP TABLE IF NOT EXISTS expense_claims "
                          "(id uuid PRIMARY KEY, employee_id uuid)"))
    await db.execute(text("CREATE TEMP TABLE IF NOT EXISTS sod_rules "
                          "(rule_code text PRIMARY KEY, enabled boolean)"))
    if self_payment is not None:
        await db.execute(text("INSERT INTO sod_rules VALUES ('self_payment', :e)"),
                         {"e": self_payment})


@pytest.mark.asyncio
async def test_own_documents_the_server_refuses_are_left_out(test_engine):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        me, other = await _user(db), await _user(db)
        own_pa, other_pa = await _pa(db, me.id), await _pa(db, other.id)
        own_claim, other_claim = uuid.uuid4(), uuid.uuid4()
        await _setup_other_tables(db, self_payment=True)
        await db.execute(text("INSERT INTO expense_claims VALUES (:a, :me), (:b, :o)"),
                         {"a": own_claim, "me": me.id, "b": other_claim, "o": other.id})
        db.add_all([
            _task("process_pa", "pa", own_pa.id, me.id, "PA-own"),
            _task("process_pa", "pa", other_pa.id, me.id, "PA-other"),
            _task("approve_exp", "exp", own_claim, me.id, "EXP-own"),
            _task("approve_exp", "exp", other_claim, me.id, "EXP-other"),
            _task("process_expense", "mil", own_claim, me.id, "MIL-own"),
            _task("process_expense", "mil", other_claim, me.id, "MIL-other"),
        ])
        await db.flush()

        numbers = {t.document_number for t in await task_crud.get_for_role(db, "requester", me.id)}

        assert {"PA-other", "EXP-other", "MIL-other"} <= numbers
        assert not ({"PA-own", "EXP-own", "MIL-own"} & numbers)
        await db.rollback()


@pytest.mark.asyncio
async def test_with_self_payment_off_own_payment_tasks_stay(test_engine):
    """The rule is configuration: switched off, the executor pays the creator's
    own document, so the task is real work again. Approving one's own claim
    stays refused either way."""
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        me = await _user(db)
        own_pa = await _pa(db, me.id)
        own_claim = uuid.uuid4()
        await _setup_other_tables(db, self_payment=False)
        await db.execute(text("INSERT INTO expense_claims VALUES (:a, :me)"),
                         {"a": own_claim, "me": me.id})
        db.add_all([
            _task("process_pa", "pa", own_pa.id, me.id, "PA-own"),
            _task("process_expense", "exp", own_claim, me.id, "EXP-pay"),
            _task("approve_exp", "exp", own_claim, me.id, "EXP-approve"),
        ])
        await db.flush()

        numbers = {t.document_number for t in await task_crud.get_for_role(db, "requester", me.id)}

        assert {"PA-own", "EXP-pay"} <= numbers
        assert "EXP-approve" not in numbers
        await db.rollback()


@pytest.mark.asyncio
async def test_completed_list_is_not_filtered(test_engine):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        me = await _user(db)
        own_pa = await _pa(db, me.id)
        await _setup_other_tables(db, self_payment=True)
        t = _task("process_pa", "pa", own_pa.id, me.id, "PA-done")
        t.is_completed = True
        db.add(t)
        await db.flush()

        done = await task_crud.get_for_role(db, "requester", me.id, is_completed=True)

        assert "PA-done" in {x.document_number for x in done}
        await db.rollback()
