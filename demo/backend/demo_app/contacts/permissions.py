from uniops_base.permissions import PermissionDefinitionProvider

READ = "contacts.read"
MANAGE = "contacts.manage"


class ContactPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("contacts", "Contacts")
        read = g.add(READ, "View contacts", sort=1)
        read.child(MANAGE, "Add and change contacts", sort=2)
