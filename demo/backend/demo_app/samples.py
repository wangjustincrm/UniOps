"""Samples for the gallery (Base UI → Components): a document (uniops_base/documents, drawn by the renderer the
composition root binds: the base's PDF layout) from made-up data — no table is read. It shows the header, the cards,
a table long enough to run onto a second page (its head repeated), the totals, "Page n of m", Chinese text in the
embedded font, and a value that looks like markup printed as it is. Any signed-in person may open it."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import Depends, Response

from uniops_base.documents import (DEFAULT_LIMITS, Card, Cards, Closing, Col, Company, Document, Note, day, money, qty,
                                   renderer, table)
from uniops_base.routes import Router

COMPANY = Company("Northwind Supply", ["12 King St W", "Toronto ON M5H 1A1"], email="orders@example.com",
                  phone="416-555-0100")
LINES = [("Milk powder 900 g", "上海光明乳业 lot 2026-12", Decimal("240"), Decimal("18.40")),
         ("Infant formula stage 2", None, Decimal("1200"), Decimal("24.95")),
         ("Butter 454 g", "Keep below 4 °C", Decimal("80.5"), Decimal("6.10"))] * 14


def sample() -> Document:
    """The made-up purchase order as a document (no renderer here: the bound one draws it)."""
    rows, total = [], Decimal("0")
    for i, (name, small, n, price) in enumerate(LINES, start=1):
        amount = n * price
        total += amount
        rows.append([f"{i:02}", (name, small) if small else name, qty(n), money(price), money(amount)])
    tax = (total * Decimal("0.13")).quantize(Decimal("0.01"))
    return Document("Purchase order", "PO-SAMPLE-1042", company=COMPANY,
                    facts=(("Date", day(date(2026, 12, 18))), ("Terms", "Net 30"), ("Currency", "CAD")), blocks=(
        Cards((Card("Supplier", name="北方乳业 Northern Dairy", lines=["88 Queen St", "Ottawa ON K1P 1J9"],
                    small=["Vendor 3001"]),
               Card("Ship to", name="Harbour Foods", lines=["1 Dock Rd", "Halifax NS"], small=["Dock 4, weekdays 8–4"]),
               Card("Details", facts=[("Buyer", "Dana Clarke"),
                                      ("Reference", 'A <b>value</b> & <i>markup</i> printed as is')]))),
        Note("A sample: made-up data, for the gallery. Nothing was ordered."),
        table([Col("#", 0.5), Col("Item", 4), Col("Qty", 1, "RIGHT"), Col("Price", 1.1, "RIGHT"),
               Col("Amount", 1.4, "RIGHT", strong=True)], rows, cap=DEFAULT_LIMITS.rows_per_table,
              foot=["", "Total before tax", "", "", money(total)]),
        Closing("Notes", ("Deliver to the dock on weekdays.", "收货请联系仓库。"),
                (("Subtotal", money(total)), ("HST 13%", money(tax)), ("Total", money(total + tax))))))


def sample_document() -> bytes:
    r = renderer()
    if r is None:
        raise RuntimeError("no document renderer is bound (demo_app/main.py)")
    return r.render(sample(), limits=DEFAULT_LIMITS).data


def router(app: Any) -> Router:
    r = Router(prefix="/samples", tags=["samples"])

    @r.get("/document.pdf")
    async def document(_who: Any = Depends(app.actor_here)) -> Response:  # noqa: B008 — signed in, any key
        return Response(sample_document(), media_type="application/pdf",
                        headers={"Content-Disposition": 'inline; filename="sample-document.pdf"', "Cache-Control": "no-store"})

    return r
