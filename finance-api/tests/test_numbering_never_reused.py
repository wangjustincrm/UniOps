"""ISS-0334: a Finance document number, once issued, is never issued again.

Cassie 2026-12-07: not even after the document is hard-deleted; cancelled
documents keep their numbers. AP / AR / RCP / BP / VC / JV all go through
uniops_numbering.next_number with finance_number_counters.

To the allocator, "issued, then the document was hard-deleted" is the same as
"issued with no document row": most tests use that; VC and JV run the real
create / delete.
"""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete

from app.core import plant_time
from app.core.plant_time import set_plant_tz


@pytest.fixture(autouse=True)
def _toronto():
    set_plant_tz("America/Toronto")
    yield
    set_plant_tz("America/Toronto")


@pytest.fixture
def dec8(monkeypatch):
    for mod in ("app.crud.ar", "app.crud.ap_invoice", "app.crud.payment_batch", "app.crud.vendor_credit"):
        monkeypatch.setattr(f"{mod}.plant_today", lambda: plant_time.plant_today(
            datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)))


def _seq(number: str) -> int:
    return int(number.rsplit("-", 1)[1])


def _allocators():
    from app.crud import ap_invoice, ar, payment_batch
    from app.models.ar import ArInvoice, ArReceipt
    from app.services.journal_voucher import next_jv_number
    return {
        "AP": lambda db: ap_invoice._next_number(db),
        "AR": lambda db: ar._next_number(db, ArInvoice.invoice_number, "AR"),
        "RCP": lambda db: ar._next_number(db, ArReceipt.receipt_number, "RCP"),
        "BP": lambda db: payment_batch._next_batch_number(db),
        "JV": lambda db: next_jv_number(db, "2026-12"),
    }


@pytest.mark.parametrize("kind", ["AP", "AR", "RCP", "BP", "JV"])
async def test_a_deleted_documents_number_is_not_issued_again(kind, db_session, dec8):
    allocate = _allocators()[kind]
    first = await allocate(db_session)
    await db_session.commit()      # issued; its document is gone (never written / deleted)
    second = await allocate(db_session)
    await db_session.commit()
    assert second.startswith(f"{kind}-")
    assert _seq(second) == _seq(first) + 1


async def test_a_rolled_back_create_does_not_use_up_a_number(db_session, dec8):
    from app.crud import ap_invoice
    first = await ap_invoice._next_number(db_session)
    await db_session.rollback()
    assert await ap_invoice._next_number(db_session) == first


async def test_hard_deleting_the_newest_vendor_credit_keeps_its_number_retired(db_session, dec8):
    from app.crud import vendor_credit as vc_crud
    from app.models.vendor_credit import VendorCredit
    from app.schemas.vendor_credit import VendorCreditCreate

    async def _create(doc: str):
        return await vc_crud.create(
            db_session,
            payload=VendorCreditCreate(vendor_id=uuid.uuid4(), vendor_name="V",
                                       vendor_credit_number=doc, credit_date=date(2026, 12, 8),
                                       currency="CAD", amount=Decimal("10.00")),
            uploaded_by=uuid.uuid4(), uploaded_by_name="AP")

    a = (await _create("CN-A")).credit_number
    b = (await _create("CN-B")).credit_number
    await db_session.commit()
    await db_session.execute(delete(VendorCredit).where(VendorCredit.credit_number == b))
    await db_session.commit()
    c = (await _create("CN-C")).credit_number
    assert c not in (a, b)
    assert _seq(c) == _seq(b) + 1


async def test_jv_number_after_a_delete_and_next_to_nc_imported_numbers(db_session):
    """NC-imported vouchers share the JV- namespace (often with gaps). The next
    number is one above both the highest existing JV and the highest ever
    issued, so it neither collides with NC history nor reuses a deleted JV."""
    from app.models.journal_voucher import JournalVoucher
    from app.services.journal_voucher import next_jv_number

    db_session.add(JournalVoucher(
        jv_number="JV-202612-0007", voucher_word="JV", voucher_date=date(2026, 12, 1),
        fiscal_period="2026-12", status="posted", nc_source_pk="NCNUM1"))
    await db_session.flush()
    mine = await next_jv_number(db_session, "2026-12")
    assert mine == "JV-202612-0008"
    db_session.add(JournalVoucher(
        jv_number=mine, voucher_word="JV", voucher_date=date(2026, 12, 2),
        fiscal_period="2026-12", status="draft"))
    await db_session.commit()

    await db_session.execute(delete(JournalVoucher).where(JournalVoucher.jv_number == mine))
    await db_session.commit()
    assert await next_jv_number(db_session, "2026-12") == "JV-202612-0009"


def test_no_local_copy_of_the_allocator_is_left():
    import importlib.util
    assert importlib.util.find_spec("app.crud._numbering") is None
