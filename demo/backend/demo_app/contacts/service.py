from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from uniops_base.authorization import requires
from uniops_base.clock import business_zone
from uniops_base.documents import Card, Cards, Col, Document, Note, Section, table
from uniops_base.documents.printing import PrintView, RecordPrint
from uniops_base.bulk_actions import Action, ActionRegistry
from uniops_base.errors import BusinessError
from uniops_base.identity import OrgUnit, User
from uniops_base.repository import Repository, SearchVia
from uniops_base.record_files import RecordFiles
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.views import Preset

from demo_app.contacts.models import Contact, ContactFile
from demo_app.contacts.permissions import MANAGE, READ
from demo_app.contacts.schemas import ContactCreate, ContactRead, ContactUpdate, Short
from demo_app.contacts.workflow import CONTACT_FLOW


class ContactRepository(Repository[Contact]):
    model = Contact
    # phone: P1.4 probe 4 (a hidden field is not searched); city: UX round 4 H1
    search_fields = ("name", "email", "phone", "company", "city")
    # the owner's name too, through the person the contact points at (UX round 4 H1)
    search_related = {"owner_name": SearchVia("owner_id", User.user_id, User.display_name)}
    # the list's own words for the names the rows carry: the search hint, the filter panel, the export (UX round 4 L7)
    labels = {"owner_name": "Owner", "org_unit_name": "Unit", "active": "Enabled"}
    enums = {"status": CONTACT_FLOW.labels}  # the filter and the groups say Lead, Active, Archived
    list_fields = ("name", "email", "phone", "company", "city", "status", "active", "updated_at")
    default_sort = ("name",)
    groupable = ("status", "active", "company", "city")
    presets = (Preset("active", "Enabled", {"filters": [{"field": "active", "op": "eq", "value": "true"}]}),
               Preset("all", "All"))


class SetCityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: Short | None = None


async def _set_city(uow, record: Contact, data: SetCityIn) -> None:  # noqa: ARG001
    record.city = data.city


class SetOwnerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_id: uuid.UUID | None = None  # None: nobody's again (a task asks the Contacts manager to give it one)


async def _set_owner(uow, record: Contact, data: SetOwnerIn) -> None:
    """Who looks after the contact: an active person (contacts/tasks.py closes its "no owner" task)."""
    if data.owner_id is not None and not await uow.session.scalar(
            select(User.active).where(User.user_id == data.owner_id)):
        raise BusinessError("contact.owner_inactive", "the owner must be an active person")
    record.owner_id = data.owner_id


# UX round 4 M6: one harmless action on many contacts. Each record in its own savepoint: one the person may not edit
# (a data rule) or whose City they may not change (field access) is refused on its own, the rest are done.
CONTACT_ACTIONS = ActionRegistry(ContactRepository, [
    Action("set_city", permission=MANAGE, run=_set_city, input=SetCityIn, label="Set city"),
    # tasks (docs/design/tasks.md §7): what a contact without an owner asks for
    Action("set_owner", permission=MANAGE, run=_set_owner, input=SetOwnerIn, label="Set owner"),
])


class ContactService(CrudService[Contact, ContactRead, ContactCreate, ContactUpdate]):
    repo_cls = ContactRepository
    read_schema = ContactRead
    create_schema = ContactCreate
    update_schema = ContactUpdate
    read_permission = READ
    write_permission = MANAGE
    # "All fields" is for people: labels, the row version last ("do not edit"); the import reads labels back
    # (UX round 3 M2)
    resource = Resource(path="/contacts", tags=("contacts",), history=True, export_headers="labels",
                        actions=CONTACT_ACTIONS, workflow=CONTACT_FLOW,
                        # a person's files on a contact: the contact's own keys and data rules (record-files.md §8)
                        attachments=RecordFiles(model=ContactFile, prefix="DEMO"),
                        # "Print / PDF" (record-pdf.md §8): the contact as the person may see it; its name in the file
                        # name only when they see it whole
                        print=RecordPrint(name=("name",)))
    csv_key = ("email",)
    csv_columns = ("name", "email", "phone", "company", "city", "active")
    unique_constraints = {"contacts_email_key": ("contact.email_taken", "email")}

    async def print_document(self, view: PrintView) -> Document:
        """The contact's page (record-pdf.md §8): only what `view` holds — a field hidden from the person has no line,
        the phone is masked; its files by name; its recent changes by who and which fields, never their values."""
        return contact_document(view, await view.files(), await view.history())

    async def enrich(self, rows: list[ContactRead], entities: list[Contact]) -> None:
        """Who owns each contact and the unit it is filed to, by name (P1.2: what data access goes by): two reads for
        the page (the names are bookkeeping: whether you may see the user list is not whether a name shows)."""
        owners = {e.owner_id for e in entities if e.owner_id is not None}
        units = {e.org_unit_id for e in entities if e.org_unit_id is not None}
        names = dict((await self.s.execute(select(User.user_id, User.display_name)
                                           .where(User.user_id.in_(owners)))).all()) if owners else {}
        unit_names = dict((await self.s.execute(select(OrgUnit.id, OrgUnit.name)
                                                .where(OrgUnit.id.in_(units)))).all()) if units else {}
        for row, e in zip(rows, entities, strict=True):
            row.owner_name = names.get(e.owner_id)
            row.org_unit_name = unit_names.get(e.org_unit_id)


FIELD_WORDS = {"name": "Name", "email": "Email", "phone": "Phone", "company": "Company", "city": "City",
               "status": "Status", "active": "Enabled", "owner_id": "Owner", "org_unit_id": "Unit",
               "company_id": "Company record"}
ACTION_WORDS = {"create": "Created", "update": "Changed", "delete": "Deleted", "print": "Printed"}


def _when(at: datetime) -> str:
    return at.astimezone(business_zone()).strftime("%d-%b-%Y %H:%M")   # the platform clock's zone


def _what(entry: Any) -> str:
    """An entry's words: the action and the fields it changed (names only), or the document printed."""
    if entry.action == "print":
        return f"Printed ({(entry.after or {}).get('document', 'document')})"
    names = sorted(set(entry.before or {}) | set(entry.after or {}))
    words = ", ".join(FIELD_WORDS.get(n, n) for n in names if n in FIELD_WORDS)
    hidden = f" (+{entry.withheld} hidden)" if entry.withheld else ""
    return f"{ACTION_WORDS.get(entry.action, entry.action)}{': ' + words if words else ''}{hidden}"


def contact_document(view: PrintView, files: list[dict[str, Any]], history: list[Any]) -> Document:
    v = view.get
    lines = [x for x in (v("email"), v("phone")) if x]          # hidden fields are absent from view: no line
    company = [x for x in (v("city"),) if x]
    blocks: list[Any] = [Cards((Card("Contact", name=v("name"), lines=lines),
                                Card("Company", name=v("company"), lines=company)))]
    if files:
        blocks += [Section("Files", f"{len(files)} on this contact"),
                   table([Col("Name", 4), Col("Type", 2), Col("Size", 1, "RIGHT"), Col("Added by", 2), Col("Added", 2)],
                         [[f["name"], f["media_type"], f"{max(1, round(f['size'] / 1024))} KB", f["created_by_name"],
                           _when(datetime.fromisoformat(f["created_at"])) if f["created_at"] else ""] for f in files],
                         cap=200)]
    if history:
        blocks += [Section("Recent changes", f"the last {len(history)}"),
                   table([Col("When", 2), Col("Who", 2), Col("What", 5)],
                         [[_when(h.at), h.user_name, _what(h)] for h in history], cap=50)]
    blocks.append(Note(f"Printed from UniOps Demo. This copy shows what {view.printed_by} may see on "
                       f"{_when(view.printed_at)}."))
    facts = (("Status", CONTACT_FLOW.labels.get(v("status"), v("status"))), ("Owner", v("owner_name")),
             ("Unit", v("org_unit_name")), ("Printed", f"{_when(view.printed_at)} by {view.printed_by}"))
    return Document("Contact", str(view.id), facts=facts, blocks=tuple(blocks))


MAX_OWNERS = 50


class OwnerOption(BaseModel):
    user_id: uuid.UUID
    name: str


class ContactOwners:
    """Whom a contact may be given to: the active people whose name contains `q` (names only), for who may change
    contacts. Not under /contacts (its /{id} comes first)."""

    def __init__(self, uow: Any) -> None:
        self.uow = uow

    @requires(MANAGE)
    async def find(self, q: str) -> list[OwnerOption]:
        rows = await self.uow.session.execute(
            select(User.user_id, User.display_name).where(User.active, User.display_name.icontains(q, autoescape=True))
            .order_by(User.display_name).limit(MAX_OWNERS))
        return [OwnerOption(user_id=r.user_id, name=r.display_name) for r in rows]


def owners_router(app: Any) -> APIRouter:
    r = APIRouter(prefix="/contact-owners", tags=["contacts"])

    @r.get("", response_model=list[OwnerOption])
    async def find(q: Annotated[str, Query(max_length=100)] = "",
                   u: Any = Depends(app.get_uow)) -> list[OwnerOption]:  # noqa: B008
        return await ContactOwners(u).find(q)
    return r
