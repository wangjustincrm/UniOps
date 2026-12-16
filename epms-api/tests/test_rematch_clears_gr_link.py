"""ISS-0190 pt 4 (Cassie, 07/12/2026): when an edit leaves a matched invoice's
allocations out of balance, the invoice returns to unmatched and its GR link
goes with the PO link — the same as Unmatch PO. Before, the GR stayed, so
Linked Documents read "Not yet matched to a PO" next to a goods receipt."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import invoice as invoice_crud
from app.models.gr import GoodsReceipt
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.po import PoLineItem
from tests.test_orphan_create_pa_cleanup import _requester_vendor_po


async def _matched_invoice_with_gr(db, alloc_amount: Decimal):
    requester, vendor, po = await _requester_vendor_po(db)
    line = PoLineItem(po_id=po.id, description="A", qty=Decimal("10"), unit="ea",
                      unit_price=Decimal("10"), line_total=Decimal("100"))
    db.add(line)
    gr = GoodsReceipt(number=f"GR-{uuid.uuid4().hex[:8]}", title="GR", po_id=po.id,
                      po_number=po.number, vendor_id=vendor.id, vendor_name=vendor.name,
                      gr_type="physical", procurement_type=2, status="collected",
                      created_by=requester.id)
    db.add(gr)
    await db.flush()
    inv = Invoice(internal_ref=f"IVN-{uuid.uuid4().hex[:6]}", vendor_invoice_number="V-GR-1",
                  vendor_id=vendor.id, vendor_name=vendor.name, amount=Decimal("100.00"),
                  total_amount=Decimal("100.00"), invoice_date=date(2026, 11, 1),
                  due_date=date(2026, 11, 30), status="matched", po_id=po.id,
                  po_number=po.number, uploaded_by=requester.id,
                  gr_id=gr.id, gr_number=gr.number, gr_value=Decimal("100.00"),
                  gr_ids=[str(gr.id)])
    db.add(inv)
    await db.flush()
    db.add(InvoicePoAllocation(invoice_id=inv.id, invoice_line_id=uuid.uuid4(), po_id=po.id,
                               po_line_id=line.id, allocated_amount=alloc_amount,
                               allocated_total=alloc_amount))
    await db.commit()
    return requester, inv


@pytest.mark.asyncio
async def test_rematch_reset_to_unmatched_clears_the_gr_link(test_engine):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        # allocations sum to 40, the invoice says 100 → reset to unmatched
        requester, inv = await _matched_invoice_with_gr(db, Decimal("40"))

        result = await invoice_crud.rematch_from_existing(db, inv, matched_by=requester.id)
        await db.commit()

        assert result.status == "unmatched"
        assert result.po_id is None
        assert result.gr_id is None
        assert result.gr_ids is None
        assert result.gr_number is None
        assert result.gr_value is None
