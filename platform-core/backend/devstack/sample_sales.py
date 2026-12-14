"""Synthetic Sales customers and orders for the dev stack only (DELIVERY_PLAN §2 (4): read path first, on test data).

Run by scripts/dev_api.sh inside the dev-stack API container, against the stack's own database. It refuses to run
unless ``PCORE_DEV_STACK=1`` (set only by dev.sh), so it never touches another database. Fixed ids: running it again
adds nothing. Every name, email and phone is invented (example.test, 555 numbers).
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from platform_core.records import canonical_decimal

NS = uuid.UUID("6f3b1f5e-0000-4000-8000-00000000c0de")
CITIES = ("Toronto", "Ottawa", "Montreal", "Vancouver", "Calgary", "Halifax", "Boston")
FIRST = ("Ana", "Ben", "Chloe", "Dev", "Elif", "Farid", "Grace", "Hugo", "Ines", "Jon", "Kai", "Lena", "Mo", "Nia")
LAST = ("Lee", "Martin", "Singh", "Tremblay", "Roy", "Chen", "Nguyen", "Brown")


def _id(kind: str, n: int) -> str:
    return str(uuid.uuid5(NS, f"{kind}-{n}"))


async def main() -> None:
    if os.environ.get("PCORE_DEV_STACK") != "1":
        sys.exit("sample_sales: refused (only the dev stack runs this; PCORE_DEV_STACK is not 1)")
    engine = create_async_engine(os.environ["PLATFORM_DATABASE_URL"])
    start = datetime(2026, 9, 1, 14, tzinfo=UTC)
    async with engine.begin() as conn:
        for n in range(1, 41):
            first, last = FIRST[n % len(FIRST)], LAST[n % len(LAST)]
            await conn.execute(text(
                "INSERT INTO sales.sales_customer (id, email, name, phone, shopify_customer_id, created_at,"
                " created_by_kind, version) VALUES (:i, :e, :n, :p, :s, now(), 'system', 1) ON CONFLICT (id) DO NOTHING"),
                {"i": _id("customer", n), "e": f"{first.lower()}.{last.lower()}{n}@example.test",
                 "n": f"{first} {last}", "p": f"+1 416 555 {n:04d}" if n % 3 else None,
                 "s": str(7_000_000 + n) if n % 4 else None})
            for k in range(n % 6):  # 0 to 5 orders; every seventh customer also buys in USD
                currency = "USD" if n % 7 == 0 and k == 1 else "CAD"
                await conn.execute(text(
                    "INSERT INTO sales.sales_order (id, number, customer_id, received_at, net, currency, ship_city,"
                    " created_at, created_by_kind, version) VALUES (:i, :no, :c, :at, CAST(:net AS numeric), :cur,"
                    " :city, now(), 'system', 1) ON CONFLICT (id) DO NOTHING"),
                    {"i": _id("order", n * 10 + k), "no": f"S{n:03d}{k}", "c": _id("customer", n),
                     "at": start + timedelta(days=n * 2 + k * 5, hours=k * 3), "net": canonical_decimal(Decimal((n * 37 + k * 11) % 400 + 20) + Decimal(k * 25) / 100),
                     "cur": currency, "city": CITIES[(n + k) % len(CITIES)]})
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
