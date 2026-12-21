from uniops_base.permissions import PermissionDefinitionProvider

READ = "contacts.read"
MANAGE = "contacts.manage"
STATUS = "contacts.status"
ARCHIVE = "contacts.archive"


class ContactPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("contacts", "Contacts")
        read = g.add(READ, "View contacts", sort=1)
        manage = read.child(MANAGE, "Add and change contacts", sort=2)
        manage.child(STATUS, "Activate and reopen contacts", sort=3)
        manage.child(ARCHIVE, "Archive contacts", sort=4)
