from uniops_base.permissions import PermissionDefinitionProvider

READ = "contacts.read"
MANAGE = "contacts.manage"
STATUS = "contacts.status"
ARCHIVE = "contacts.archive"
# deleting a contact for good (deletion.py): a new power, so no role holds it until an administrator gives it
DELETE = "contacts.delete"


class ContactPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("contacts", "Contacts")
        read = g.add(READ, "View contacts", sort=1)
        manage = read.child(MANAGE, "Add and change contacts", sort=2)
        manage.child(STATUS, "Activate and reopen contacts", sort=3)
        manage.child(ARCHIVE, "Archive contacts", sort=4)
        manage.child(DELETE, "Delete contacts for good", sort=5)
