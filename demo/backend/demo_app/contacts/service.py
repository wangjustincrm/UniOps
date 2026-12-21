from __future__ import annotations

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from uniops_base.bulk_actions import Action, ActionRegistry
from uniops_base.identity import OrgUnit, User
from uniops_base.repository import Repository, SearchVia
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.views import Preset

from demo_app.contacts.models import Contact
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


# UX round 4 M6: one harmless action on many contacts. Each record in its own savepoint: one the person may not edit
# (a data rule) or whose City they may not change (field access) is refused on its own, the rest are done.
CONTACT_ACTIONS = ActionRegistry(ContactRepository, [
    Action("set_city", permission=MANAGE, run=_set_city, input=SetCityIn, label="Set city"),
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
                        actions=CONTACT_ACTIONS, workflow=CONTACT_FLOW)
    csv_key = ("email",)
    csv_columns = ("name", "email", "phone", "company", "city", "active")
    unique_constraints = {"contacts_email_key": ("contact.email_taken", "email")}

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
