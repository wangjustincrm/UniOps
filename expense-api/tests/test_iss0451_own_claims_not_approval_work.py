"""A claimant's own claim is never approval work for them (ISS-0451, OA.md §10.2).

A claimant who also holds Finance BP got their own claims in the Portal inbox
under "Pending Finance Review" (from /expenses/my-actions), while the claim page
offered no Approve button and the action endpoint refuses the claimant.
"""
import uuid

import pytest

from tests.test_my_actions_task_scope import (
    _add_task, _grant_additional_role, _inbox_ids, _seed_claim,
)


@pytest.mark.asyncio
async def test_own_claim_on_a_pool_the_claimant_holds_is_not_in_their_inbox(test_engine):
    me = str(uuid.uuid4())
    await _grant_additional_role(me, "finance_bp")
    own = await _seed_claim(test_engine, employee_id=uuid.UUID(me))
    other = await _seed_claim(test_engine)
    await _add_task(own, role="finance_bp")
    await _add_task(other, role="finance_bp")

    ids = await _inbox_ids("requester", me)

    assert str(own) not in ids
    assert str(other) in ids


@pytest.mark.asyncio
async def test_another_finance_bp_still_gets_the_claim(test_engine):
    claimant, colleague = str(uuid.uuid4()), str(uuid.uuid4())
    await _grant_additional_role(claimant, "finance_bp")
    await _grant_additional_role(colleague, "finance_bp")
    cid = await _seed_claim(test_engine, employee_id=uuid.UUID(claimant))
    await _add_task(cid, role="finance_bp")

    assert str(cid) in await _inbox_ids("requester", colleague)
    assert str(cid) not in await _inbox_ids("requester", claimant)


@pytest.mark.asyncio
async def test_approvable_ids_leave_out_own_claims(test_engine):
    from app.api.v1.expenses import approvable_document_ids
    from app.db import base as db_module
    me = uuid.uuid4()
    await _grant_additional_role(str(me), "finance_bp")
    own = await _seed_claim(test_engine, employee_id=me)
    await _add_task(own, role="finance_bp")
    async with db_module.AsyncSessionLocal() as db:
        ids = await approvable_document_ids(db, me, "requester", doc_types=("exp",))
    assert own not in ids
