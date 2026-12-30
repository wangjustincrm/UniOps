"""ISS-0332 / ISS-0333: a document number, once issued, is never issued again.

Cassie 2026-12-07: not even after the document is hard-deleted (Data
Maintenance); cancelled documents keep their numbers. Every EPMS allocator
(PR, PO, PO regenerate, GR, PA, freight PA, AGR, INV) goes through
uniops_numbering.next_number with the document_counters table.

To the allocator, "issued, then the document was hard-deleted" is the same as
"issued and committed with no document row": the tests use that for every
allocator, and one test runs the real thing with a PR row.
"""
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete

from app.core import plant_time as pt
from app.db import session as sm

TORONTO = ZoneInfo("America/Toronto")


@pytest.fixture(autouse=True)
def _toronto():
    pt.set_plant_tz("America/Toronto")
    yield
    pt.set_plant_tz("America/Toronto")


def _seq(number: str) -> int:
    return int(number.rsplit("-", 1)[1])


def _allocators():
    from app.admin import po_number as admin_po_number
    from app.crud import agreement as agreement_crud
    from app.crud import freight as freight_crud
    from app.crud import gr as gr_crud
    from app.crud import invoice as invoice_crud
    from app.crud import pa as pa_crud
    from app.crud import po as po_crud
    from app.crud import pr as pr_crud
    return {
        "PR": (pr_crud, lambda db: pr_crud._next_number(db)),
        "PO": (po_crud, lambda db: po_crud._next_number(db, "917")),
        "PO regenerate": (admin_po_number, lambda db: admin_po_number._next_number(db, "918")),
        "GR": (gr_crud, lambda db: gr_crud._next_number(db)),
        "PA": (pa_crud, lambda db: pa_crud._next_number(db)),
        "freight PA": (freight_crud, lambda db: freight_crud._next_pa_number(db)),
        "AGR": (agreement_crud, lambda db: agreement_crud._next_number(db)),
        "INV": (invoice_crud, lambda db: invoice_crud._next_ref(db)),
    }


# One plant date per allocator, so the prefixes never meet another test's rows.
_DAYS = {
    "PR": datetime(2033, 1, 3, 10, 0, tzinfo=TORONTO),
    "PO": datetime(2033, 2, 3, 10, 0, tzinfo=TORONTO),
    "PO regenerate": datetime(2033, 3, 3, 10, 0, tzinfo=TORONTO),
    "GR": datetime(2033, 4, 3, 10, 0, tzinfo=TORONTO),
    "PA": datetime(2033, 5, 3, 10, 0, tzinfo=TORONTO),
    "freight PA": datetime(2033, 6, 3, 10, 0, tzinfo=TORONTO),
    "AGR": datetime(2033, 7, 3, 10, 0, tzinfo=TORONTO),
    "INV": datetime(2034, 8, 3, 10, 0, tzinfo=TORONTO),
}


@pytest.mark.parametrize("kind", list(_DAYS))
async def test_a_deleted_documents_number_is_not_issued_again(kind, monkeypatch):
    mod, allocate = _allocators()[kind]
    monkeypatch.setattr(mod, "plant_now", lambda: _DAYS[kind])
    async with sm.AsyncSessionLocal() as db:
        first = await allocate(db)
        await db.commit()          # issued; its document is gone (never written / deleted)
    async with sm.AsyncSessionLocal() as db:
        second = await allocate(db)
        await db.commit()
    assert second != first
    assert second[: -len(second.rsplit("-", 1)[1])] == first[: -len(first.rsplit("-", 1)[1])]
    assert _seq(second) == _seq(first) + 1


async def test_a_rolled_back_create_does_not_use_up_a_number(monkeypatch):
    """The counter is written in the create's own transaction: a create that
    fails and rolls back gives its number back, so no gap is left."""
    from app.crud import gr as gr_crud
    monkeypatch.setattr(gr_crud, "plant_now", lambda: datetime(2033, 9, 3, 10, 0, tzinfo=TORONTO))
    async with sm.AsyncSessionLocal() as db:
        first = await gr_crud._next_number(db)
        await db.rollback()
    async with sm.AsyncSessionLocal() as db:
        again = await gr_crud._next_number(db)
        await db.commit()
    assert again == first


async def test_hard_deleting_the_newest_pr_keeps_its_number_retired(monkeypatch):
    from app.crud import pr as pr_crud
    from app.crud import user as user_crud
    from app.models.pr import PurchaseRequest
    from app.schemas.auth import RegisterRequest

    monkeypatch.setattr(pr_crud, "plant_now", lambda: datetime(2033, 10, 3, 10, 0, tzinfo=TORONTO))
    async with sm.AsyncSessionLocal() as db:
        user = await user_crud.create(db, RegisterRequest(
            email=f"num-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
            full_name="Numbering", role="requester"))
        user_id = user.id
        numbers = []
        for _ in range(2):
            n = await pr_crud._next_number(db)
            db.add(PurchaseRequest(number=n, title="num", type=1, created_by=user_id))
            await db.flush()
            numbers.append(n)
        await db.commit()

    async with sm.AsyncSessionLocal() as db:   # Data Maintenance hard delete of the newest
        await db.execute(delete(PurchaseRequest).where(PurchaseRequest.number == numbers[-1]))
        await db.commit()

    async with sm.AsyncSessionLocal() as db:
        n3 = await pr_crud._next_number(db)
        await db.rollback()
    assert n3 not in numbers
    assert _seq(n3) == _seq(numbers[-1]) + 1


async def test_existing_numbers_above_the_counter_still_win(monkeypatch):
    """Numbers already in the table (issued before the counter existed, or
    written by another path) are never handed out again either."""
    from app.crud import pr as pr_crud
    from app.crud import user as user_crud
    from app.models.pr import PurchaseRequest
    from app.schemas.auth import RegisterRequest

    monkeypatch.setattr(pr_crud, "plant_now", lambda: datetime(2033, 11, 3, 10, 0, tzinfo=TORONTO))
    async with sm.AsyncSessionLocal() as db:
        user = await user_crud.create(db, RegisterRequest(
            email=f"num-{uuid.uuid4().hex[:8]}@t.com", password="TestPass1!",
            full_name="Numbering", role="requester"))
        db.add(PurchaseRequest(number="PR-20331103-0041", title="old", type=1, created_by=user.id))
        await db.flush()
        assert await pr_crud._next_number(db) == "PR-20331103-0042"
        await db.rollback()


def test_no_local_copy_of_the_allocator_is_left():
    """One shared allocator (packages/numbering); the per-service copy is gone."""
    import importlib.util
    assert importlib.util.find_spec("app.crud._numbering") is None
