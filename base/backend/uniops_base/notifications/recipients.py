"""Who a rule tells (design §3.2), read when the event happens: the users it names, the active holders of its roles
(given to them or through a unit, as the permission gate counts them), people from the record (a `person` rule field)
and those people's managers (a Manager of a unit the person is in, `OrgUnitManager`). An inactive person is left out.
These are the platform's own lookups (the directory's, uniops_base.directory): they do not depend on what the
person who made the change may see."""
from __future__ import annotations

from collections.abc import Iterable

from uniops_base.email import plain_address
from uniops_base.errors import InvalidInput
from uniops_base.sensitive import BULLET, mask
from uniops_base.directory import Person  # noqa: F401 — re-exported (it was defined here)

MAX_EXTERNAL = 20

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


__all__ = ["MAX_EXTERNAL", "Person", "addresses", "check_addresses", "unmasked"]
