from __future__ import annotations

from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.views import Preset

from demo_app.contacts.models import Contact
from demo_app.contacts.permissions import MANAGE, READ
from demo_app.contacts.schemas import ContactCreate, ContactRead, ContactUpdate


class ContactRepository(Repository[Contact]):
    model = Contact
    search_fields = ("name", "email", "company")
    list_fields = ("name", "email", "phone", "company", "city", "active", "updated_at")
    default_sort = ("name",)
    groupable = ("active", "company", "city")
    presets = (Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]}),
               Preset("all", "All"))


class ContactService(CrudService[Contact, ContactRead, ContactCreate, ContactUpdate]):
    repo_cls = ContactRepository
    read_schema = ContactRead
    create_schema = ContactCreate
    update_schema = ContactUpdate
    read_permission = READ
    write_permission = MANAGE
    resource = Resource(path="/contacts", tags=("contacts",), history=True)
    csv_key = ("email",)
    csv_columns = ("name", "email", "phone", "company", "city", "active")
    unique_constraints = {"contacts_email_key": ("contact.email_taken", "email")}
