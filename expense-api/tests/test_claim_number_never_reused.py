"""ISS-0328: a claim number is never issued twice.

Numbers were MAX(existing) + 1 per prefix, so deleting the newest claim of the
day (Data Maintenance) handed its number to the next claim. OA.md: claim
numbers are never reused.
"""
import uuid
from datetime import date

import pytest
from sqlalchemy import delete

import app.db.base as db_module
from app.crud.expense import _next_number
from app.models.expense import ExpenseClaim


def _seq(number: str) -> int:
    return int(number.rsplit("-", 1)[1])


async def _new_claim(claim_type: str) -> tuple[str, uuid.UUID]:
    async with db_module.AsyncSessionLocal() as db:
        number = await _next_number(db, claim_type)
        owner = uuid.uuid4()
        claim = ExpenseClaim(
            claim_number=number, claim_type=claim_type,
            employee_id=owner, employee_name="Owner", department_name="Ops",
            submission_date=date(2026, 12, 7), status="draft", created_by=owner,
        )
        db.add(claim)
        await db.commit()
        return number, claim.id


async def _hard_delete(claim_id: uuid.UUID) -> None:
    async with db_module.AsyncSessionLocal() as db:
        await db.execute(delete(ExpenseClaim).where(ExpenseClaim.id == claim_id))
        await db.commit()


@pytest.mark.asyncio
async def test_deleting_the_newest_claim_does_not_free_its_number():
    first, first_id = await _new_claim("EXP")
    await _hard_delete(first_id)
    second, _ = await _new_claim("EXP")
    assert second != first
    assert _seq(second) == _seq(first) + 1


@pytest.mark.asyncio
async def test_deleting_a_middle_claim_keeps_counting_from_the_highest():
    a, _ = await _new_claim("MIL")
    b, b_id = await _new_claim("MIL")
    c, _ = await _new_claim("MIL")
    await _hard_delete(b_id)
    d, _ = await _new_claim("MIL")
    assert _seq(d) == _seq(c) + 1
    assert d not in (a, b, c)


@pytest.mark.asyncio
async def test_each_claim_type_keeps_its_own_sequence():
    exp, exp_id = await _new_claim("EXP")
    await _hard_delete(exp_id)
    trv, _ = await _new_claim("TRV")
    exp2, _ = await _new_claim("EXP")
    assert _seq(exp2) == _seq(exp) + 1
    assert trv.startswith("TRV-")


@pytest.mark.asyncio
async def test_tra_numbers_are_not_reused_either():
    first, first_id = await _new_claim("TRA")
    await _hard_delete(first_id)
    second, _ = await _new_claim("TRA")
    assert _seq(second) == _seq(first) + 1


def test_no_local_copy_of_the_allocator_is_left():
    """One shared allocator (packages/numbering); the per-service copy is gone."""
    import importlib.util
    assert importlib.util.find_spec("app.crud._numbering") is None
