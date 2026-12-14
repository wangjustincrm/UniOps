"""PHASE 0 ONLY, replaced by the base's identity in phase 1 (OIDC login, server session, roles and grants in the
database). Three synthetic people picked by the X-Demo-User header so the demo can show what each one may do; no
password, no session: never run this outside a developer's machine. The application refuses to start with it unless
DEMO_DEV_IDENTITY=1."""
from __future__ import annotations

import uuid

from fastapi import Header

from uniops_base.actors import Actor
from uniops_base.errors import BusinessError

_NS = uuid.UUID("6d3c0d2e-0b7a-4c3e-9b1e-5f0a2d8c9e01")
PEOPLE: dict[str, tuple[str, frozenset[str]]] = {
    "ava": ("Ava Admin", frozenset({"contacts.read", "contacts.manage"})),
    "ray": ("Ray Reader", frozenset({"contacts.read"})),
    "nia": ("Nia Nobody", frozenset()),
}
_BY_ID = {uuid.uuid5(_NS, login): login for login in PEOPLE}


async def current_actor(x_demo_user: str = Header(default="")) -> Actor:
    if x_demo_user not in PEOPLE:
        raise BusinessError("auth.unauthenticated", "pick a demo person (X-Demo-User)", status_code=401)
    return Actor(uuid.uuid5(_NS, x_demo_user), PEOPLE[x_demo_user][0], role=x_demo_user)


async def grants(_session, actor: Actor, key: str) -> bool:
    login = _BY_ID.get(actor.user_id)
    return login is not None and key in PEOPLE[login][1]
