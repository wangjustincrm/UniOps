"""Contacts: the demo's first module, the simplest shape a module has (one record type, list + record + CSV).
Everything it needs from the application is in MODULE; since tasks (contacts/tasks.py), the task it opens for a
contact without an owner."""
from uniops_base.app import ModuleDef

from demo_app.contacts.permissions import ContactPermissions
from demo_app.contacts.service import ContactService, owners_router
from demo_app.contacts.tasks import KINDS, setup

MODULE = ModuleDef(name="contacts", services=(ContactService,), permissions=ContactPermissions(), task_kinds=KINDS,
                   app_routers=(owners_router,), setup=setup)
