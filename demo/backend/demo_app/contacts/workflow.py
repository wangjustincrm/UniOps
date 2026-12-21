"""A contact's status (docs/design/components.md §5): Lead → Active → Archived, and back to Active (Reopen).

Two facts, never one: `status` is how far we are with the contact, `active` (shown as "Enabled") whether the record is
in use at all. Neither sets the other; a disabled contact takes no step until it is enabled again. The status is
written by these transitions only: no form, import or request carries it."""
from __future__ import annotations

from typing import Any

from uniops_base.workflow import State, Transition, Workflow

from demo_app.contacts.models import Contact
from demo_app.contacts.permissions import ARCHIVE, STATUS


async def _enabled(uow: Any, contact: Contact) -> str | None:  # noqa: ARG001
    return None if contact.active else "It is disabled: enable it first."


CONTACT_FLOW = Workflow(Contact, name="contact", field="status", states=[
    State("lead", "Lead", tone="info", help="Someone we may work with: not a customer yet."),
    State("active", "Active", tone="success", help="A customer or partner we work with now."),
    State("archived", "Archived", tone="neutral", help="No longer worked with; kept for the record. It can be reopened."),
], transitions=[
    Transition("activate", "lead", "active", key=STATUS, label="Activate", guard=_enabled),
    Transition("archive", ["lead", "active"], "archived", key=ARCHIVE, label="Archive", reason="required",
               confirm="It stays in the list, as Archived, with its history.", condition=True, guard=_enabled),
    Transition("reopen", "archived", "active", key=STATUS, label="Reopen", reason="optional", guard=_enabled),
])
