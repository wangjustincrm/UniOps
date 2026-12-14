"""Synthetic data for the demo: the tables (create_all, a disposable database only) and made-up contacts.
Deterministic (a fixed random seed), so a screenshot or a test sees the same rows every time.

    python -m demo_app.seed   (DEMO_DATABASE_URL must name a database ending in _demo or _test)
"""
from __future__ import annotations

import asyncio
import os
import random

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.db import CONNECT_ARGS

from demo_app.contacts.models import Contact
from demo_app.db import DemoBase

FIRST = ["Ava", "Ben", "Chloe", "Dev", "Elif", "Farah", "Gus", "Hana", "Ivan", "Jules", "Kai", "Lena", "Milo", "Noor",
         "Omar", "Pia", "Quinn", "Rosa", "Sami", "Tara"]
LAST = ["Abbott", "Brooks", "Chen", "Diaz", "Evans", "Fischer", "Gupta", "Hughes", "Ito", "Jensen", "Kowalski",
        "Lopez", "Moreau", "Nakamura", "Okafor", "Patel", "Rossi", "Silva", "Tanaka", "Weber"]
COMPANIES = ["Northwind Foods", "Bluebird Dairy", "Maple Logistics", "Harbor Retail", "Cedar Packaging", None]
CITIES = ["Toronto", "Montreal", "Vancouver", "Calgary", "Ottawa", "Halifax"]


def contacts(n: int = 120, seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    out, seen = [], set()
    while len(out) < n:
        first, last = rnd.choice(FIRST), rnd.choice(LAST)
        email = f"{first}.{last}{rnd.randint(1, 99)}@example.com".lower()
        if email in seen:
            continue
        seen.add(email)
        out.append({"name": f"{first} {last}", "email": email, "phone": f"555-{rnd.randint(100, 999)}-{rnd.randint(1000, 9999)}",
                    "company": rnd.choice(COMPANIES), "city": rnd.choice(CITIES), "active": rnd.random() > 0.15})
    return out


def _disposable(url: str) -> None:
    if not url.rsplit("/", 1)[-1].endswith(("_demo", "_test")):
        raise RuntimeError("seed writes only to a database whose name ends in _demo or _test")


async def create_tables(url: str) -> None:
    _disposable(url)
    engine = create_async_engine(url, connect_args=CONNECT_ARGS)
    async with engine.begin() as conn:
        await conn.run_sync(DemoBase.metadata.create_all)
    await engine.dispose()


async def seed(url: str) -> int:
    """Tables, then the contacts through the base's unit of work (audited, as SYSTEM): only into an empty table."""
    from demo_app.main import build
    await create_tables(url)
    app = build(url)
    try:
        async with app.uow_factory(SYSTEM_ACTOR) as uow:
            if (await uow.session.scalar(select(func.count()).select_from(Contact))) > 0:
                return 0
            rows = contacts()
            uow.session.add_all(Contact(**r) for r in rows)
            await uow.commit()
        return len(rows)
    finally:
        await app.engine.dispose()


if __name__ == "__main__":
    print(f"seeded {asyncio.run(seed(os.environ['DEMO_DATABASE_URL']))} contacts")
