"""Who a rule tells (design §3.2), read when the event happens: the users it names, the active holders of its roles
(given to them or through a unit, as the permission gate counts them), people from the record (a `person` rule field)
and those people's managers (a Manager of a unit the person is in, `OrgUnitManager`). An inactive person is left out.
These are the platform's own lookups: they do not depend on what the person who made the change may see."""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text

from uniops_base.email import plain_address
from uniops_base.errors import InvalidInput
from uniops_base.sensitive import BULLET, mask
from uniops_base.identity.models import OrgUnit, OrgUnitManager, OrgUnitMember, User

MAX_EXTERNAL = 20

# as access.KEY_SOURCES counts a role (a live grant, or a live membership at or below a unit that gives it, every unit
# above active), without asking for a key
_HOLDERS = text("""
SELECT u.user_id FROM identity_users u
JOIN identity_user_roles ur ON ur.user_ref = u.id AND ur.revoked_at IS NULL
JOIN identity_roles r ON r.id = ur.role_ref AND r.active
WHERE u.active AND r.id = ANY(:roles)
UNION
SELECT u.user_id FROM identity_users u
JOIN identity_org_unit_members m ON m.user_ref = u.id AND m.revoked_at IS NULL
JOIN identity_org_units mine ON mine.id = m.org_unit_ref AND mine.active
JOIN identity_org_units ou ON mine.path LIKE ou.path || '%' AND ou.active
JOIN identity_org_unit_roles our ON our.org_unit_ref = ou.id AND our.revoked_at IS NULL
JOIN identity_roles r ON r.id = our.role_ref AND r.active
WHERE u.active AND r.id = ANY(:roles)
  AND NOT EXISTS (SELECT 1 FROM identity_org_units up_ WHERE mine.path LIKE up_.path || '%' AND NOT up_.active)
""")


@dataclass(frozen=True)
class Person:
    user_id: uuid.UUID
    name: str
    email: str | None
    active: bool


async def people(session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Person]:
    ids = sorted(set(ids))
    if not ids:
        return {}
    rows = await session.execute(select(User.user_id, User.display_name, User.email, User.active)
                                 .where(User.user_id.in_(ids)))
    return {r.user_id: Person(r.user_id, r.display_name, r.email, r.active) for r in rows}


async def holders(session: Any, roles: Iterable[int]) -> set[uuid.UUID]:
    roles = sorted(set(roles))
    return set((await session.execute(_HOLDERS, {"roles": roles})).scalars()) if roles else set()


async def managers_of(session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Each person's managers: the active managers of the active units they are in; never the person."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    manager, person = User.__table__.alias("manager"), User.__table__.alias("person")
    rows = await session.execute(
        select(person.c.user_id, manager.c.user_id).select_from(OrgUnitMember.__table__)
        .join(person, person.c.id == OrgUnitMember.user_ref)
        .join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
        .join(OrgUnitManager, OrgUnitManager.org_unit_ref == OrgUnit.id)
        .join(manager, manager.c.id == OrgUnitManager.user_ref)
        .where(person.c.user_id.in_(ids), OrgUnitMember.revoked_at.is_(None), OrgUnitManager.revoked_at.is_(None),
               OrgUnit.active, manager.c.active, manager.c.user_id != person.c.user_id))
    out: dict[uuid.UUID, set[uuid.UUID]] = {}
    for who, boss in rows:
        out.setdefault(who, set()).add(boss)
    return out


def addresses(value: str | None) -> list[str]:
    """A rule's external addresses as stored or typed (commas, semicolons, spaces or new lines between), each once."""
    out: dict[str, str] = {}
    for a in (value or "").replace(";", " ").replace(",", " ").split():
        out.setdefault(a.lower(), a)
    return list(out.values())


def unmasked(value: str | None, own: str | None, others: Iterable[str] = ()) -> str | None:
    """The addresses typed, with each masked one given back its stored value: of this action, else (a step was copied)
    of the rule's other actions. Two addresses can look the same masked: unless all of them were left as they were,
    which one is meant is not guessed, so a mail never goes to the wrong one."""
    typed = (value or "").replace(";", " ").replace(",", " ").split()
    out = []
    for n, a in enumerate(typed):
        if BULLET not in a:
            out.append(a)
            continue
        like = [x for x in addresses(own) if mask("free_text", x) == a] \
            or sorted({y for x in others for y in addresses(x) if mask("free_text", y) == a})
        if not like or (len(like) > 1 and typed.count(a) != len(like)):
            raise InvalidInput("sensitive.masked_value",
                               f"number {n + 1} of the external addresses is hidden: type it again", {"field": "external"})
        out.append(like[typed[:n].count(a)] if len(like) > 1 else like[0])
    return ", ".join(out) or None


def check_addresses(value: str | None) -> str | None:
    """The addresses as they are stored; refused: one that is not a plain mailbox, or too many."""
    found = addresses(value)
    if bad := [n for n, a in enumerate(found, 1) if plain_address(a) != a]:
        # which one, never the text itself: a refusal's words go to the server's log
        raise InvalidInput("notification.bad_address", "not an e-mail address: number "
                           f"{', '.join(map(str, bad))} of the external addresses", {"field": "external"})
    if len(found) > MAX_EXTERNAL:
        raise InvalidInput("notification.too_many_addresses", f"at most {MAX_EXTERNAL} external addresses",
                           {"field": "external"})
    return ", ".join(found) or None


__all__ = ["MAX_EXTERNAL", "Person", "addresses", "check_addresses", "holders", "managers_of", "people", "unmasked"]
