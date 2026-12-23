"""ISS-0453 / PRD PO-007: the delivery address defaults to the company address.

A manual PO saved with the Delivery Address left blank stored nothing, and its
detail page and the PDF sent to the vendor said "—". Now a blank address is
saved as the company address (Company Settings), and the PDF falls back to the
company address for any PO without one of its own (also those saved before).
"""
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.config import CompanyConfig
from app.services.pdf_po import generate_po_pdf
from tests.test_invoice_allocations import _ensure_company_config
from tests.test_po_pdf_buyer_details import _po as _pdf_po, _text_of
from tests.test_po_payment_terms import _po, _vendor

COMPANY = "1680 Venture Dr Kingston ON"


async def _set_company_address(test_engine, address: str) -> None:
    await _ensure_company_config()
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one()
        cfg.delivery_address = address
        await db.commit()


@pytest.mark.asyncio
async def test_a_blank_delivery_address_is_saved_as_the_company_address(admin_client, test_engine):
    await _set_company_address(test_engine, COMPANY)
    v = await _vendor(admin_client, "net30")

    r = await _po(admin_client, v["id"])                                   # field not sent
    assert r.status_code == 201, r.text
    assert r.json()["delivery_address"] == COMPANY

    r = await _po(admin_client, v["id"], delivery_address="   ")          # cleared
    assert r.status_code == 201, r.text
    assert r.json()["delivery_address"] == COMPANY

    r = await _po(admin_client, v["id"], delivery_address="Loading dock B")  # overridden
    assert r.status_code == 201, r.text
    assert r.json()["delivery_address"] == "Loading dock B"


@pytest.mark.asyncio
async def test_without_a_company_address_a_blank_stays_blank(admin_client, test_engine):
    await _set_company_address(test_engine, "")
    v = await _vendor(admin_client, "net30")
    r = await _po(admin_client, v["id"], delivery_address="")
    assert r.status_code == 201, r.text
    assert r.json()["delivery_address"] is None


def test_the_pdf_prints_the_company_address_for_a_manual_po_without_one():
    po = _pdf_po(source="manual", number=f"PO-400-{uuid.uuid4().hex[:4]}", delivery_address=None)
    text = _text_of(generate_po_pdf(po, default_delivery_address=COMPANY))
    assert "1680 Venture Dr" in text
    # Its own address still wins.
    po = _pdf_po(source="manual", delivery_address="Loading dock B")
    text = _text_of(generate_po_pdf(po, default_delivery_address=COMPANY))
    assert "Loading dock B" in text and "1680 Venture Dr" not in text
