"""What the contacts module asks people to do (docs/design/tasks.md §7): a contact nobody looks after.

A Lead or Active contact, enabled, with no owner: one open task for the Contacts manager role, "Give this contact an
owner", due in 3 days. Setting an owner, archiving or disabling the contact closes it (the code: nobody marks it done).
Opened when a contact is made so, or becomes so by losing its owner or being enabled again: a change of anything else
(its status from Lead to Active included) leaves the open task as it is, so a due date someone changed stays."""
from __future__ import annotations

from typing import Any

from uniops_base.events import RecordCreated, RecordUpdated
from uniops_base.records import record_type_of
from uniops_base.tasks import TaskKind, close_task, open_task

from demo_app.contacts.models import Contact

NO_OWNER = TaskKind(key="contacts.no_owner", label="Contact without an owner", model=Contact,
                    title="Give this contact an owner",
                    detail="Open the contact and use Set owner to pick who looks after it.",
                    ends="Closes by itself when the contact has an owner, or is archived or disabled",
                    assign_role="contacts_manager", due_days=3)
KINDS = (NO_OWNER,)
OPENS_ON = frozenset({"owner_id", "active"})  # what can make a contact nobody's again
WATCHED = OPENS_ON | {"status"}
# The seed's made-up contacts are made first and given their owners after (seed_data_access, without a change event):
# written under this reason, they open nothing; seed_tasks then opens the tasks of those still nobody's
SAMPLES = "sample contacts"


def needs_owner(contact: Contact) -> bool:
    return contact.active and contact.status in ("lead", "active") and contact.owner_id is None


async def _contact(e: Any, uow: Any) -> Contact | None:
    if e.record_type != record_type_of(Contact).key or e.record_id is None or getattr(uow, "reason", None) == SAMPLES:
        return None
    return await uow.session.get(Contact, int(e.record_id))


async def on_created(e: RecordCreated, uow: Any) -> None:
    if (c := await _contact(e, uow)) is not None and needs_owner(c):
        open_task(uow, NO_OWNER, c)


async def on_updated(e: RecordUpdated, uow: Any) -> None:
    if not WATCHED & set(e.fields) or (c := await _contact(e, uow)) is None:
        return
    if not needs_owner(c):
        close_task(uow, NO_OWNER, c)
    elif OPENS_ON & set(e.fields):
        open_task(uow, NO_OWNER, c)


def setup(app: Any) -> None:
    handlers = app.uow_factory.handlers
    handlers.on(RecordCreated, on_created)
    handlers.on(RecordUpdated, on_updated)
