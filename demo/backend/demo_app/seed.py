"""Synthetic data for the demo: the tables (create_all, a disposable database only), the starting roles and people,
and made-up contacts. Deterministic (a fixed random seed), so a screenshot or a test sees the same rows every time.
Run again, it adds only what is missing: it never changes, retires or revokes what was changed on the screens.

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
from uniops_base.identity import IdentityBase
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user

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
        await conn.run_sync(IdentityBase.metadata.create_all)
        await conn.run_sync(DemoBase.metadata.create_all)
    await engine.dispose()


ADMIN_KEYS = ("identity.users.read", "identity.users.manage", "identity.users.roles", "identity.users.permissions",
              "identity.roles.read", "identity.roles.manage", "identity.org_units.read", "identity.org_units.manage",
              "identity.org_units.members", "contacts.read", "contacts.manage")
# Q9: the administrator does NOT hold Login-as; the Impersonator role carries it alone. Nobody can grant that role in
# the screens (R2: granting a role needs every key of it, and no one else holds identity.users.impersonate), so the
# seed gives it to Ivy, an administrator who may also log in as others.
ROLES = {  # key: (label, keys, system, default: given to every new user)
    "admin": ("Administrator", ADMIN_KEYS, True, False),
    "impersonator": ("Impersonator", ("identity.users.read", "identity.users.impersonate"), False, False),
    "contacts_reader": ("Contacts reader", ("contacts.read",), False, True),
}
PEOPLE = {  # login: (name, roles)
    "ava": ("Ava Admin", ("admin",)),
    "ivy": ("Ivy Impersonator", ("admin", "impersonator")),
    "ray": ("Ray Reader", ("contacts_reader",)),
    "nia": ("Nia Nobody", ()),
    "tom": ("Tom Toronto", ()),  # no role of his own: the contacts reader comes through North (his unit's parent)
}
UNITS = [  # (code, name, parent, roles, members): North carries the contacts reader; Tom is in Toronto, below it
    ("NORTH", "North", None, ("contacts_reader",), ()),
    ("TOR", "Toronto", "NORTH", (), ("tom",)),
]


async def seed_identity(app) -> None:
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        for key, (label, keys, system, default) in ROLES.items():
            await ensure_role(uow.session, app.permissions, key, keys, label=label, system=system, default=default)
        for login, (name, roles) in PEOPLE.items():
            await ensure_user(uow.session, login, name, email=f"{login}@example.com", roles=roles)
        for code, name, parent, roles, members in UNITS:
            await ensure_org_unit(uow.session, code, name, parent=parent, roles=roles, members=members)
        await uow.commit()


async def seed(url: str) -> int:
    """Tables, the roles and people, then the contacts through the base's unit of work (audited, as SYSTEM): the
    contacts only into an empty table."""
    from demo_app.main import build
    await create_tables(url)
    app = build(url)
    try:
        await seed_identity(app)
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
