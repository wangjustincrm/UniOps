"""Contacts: the demo's first module, the simplest shape a module has (one record type, list + record + CSV).
Everything it needs from the application is in MODULE."""
from uniops_base.app import ModuleDef

from demo_app.contacts.permissions import ContactPermissions
from demo_app.contacts.service import ContactService

MODULE = ModuleDef(name="contacts", services=(ContactService,), permissions=ContactPermissions())
