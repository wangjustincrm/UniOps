"""The demo's starting roles (uniops_base.starting_roles): declared once, read by the seed (a missing role is made
from it) and by the Roles screen ("The starting set also has: …", Apply the starting set)."""
from uniops_base.starting_roles import StartingRole

ADMIN_KEYS = ("identity.users.read", "identity.users.manage", "identity.users.roles", "identity.users.permissions",
              "identity.users.sign_in", "identity.users.sessions", "identity.roles.read", "identity.roles.manage",
              "identity.org_units.read", "identity.org_units.manage", "identity.org_units.members", "identity.data_rules.read", "identity.data_rules.manage",
              "contacts.read", "contacts.manage", "contacts.status", "contacts.archive", "contacts.delete", "audit.read", "identity.users.unlock", "identity.users.password_link",
              "identity.provider.read", "identity.provider.rotate", "identity.provider.sign_in_code", "system.health.read",
              "tasks.read", "tasks.manage", "connections.read", "connections.run", "connections.manage",
              "files.read", "files.content.read", "files.retry", "runs.read")
# contacts.delete (security review #7, deleting for good): in the administrator's starting set, so a database made
# before it gets it through "Apply the starting set" (identity/starting_set.py), and the administrator can give it on.
# Q9: the administrator does NOT hold Login-as; the Impersonator role carries it alone. Nobody can grant that role in
# the screens (R2: granting a role needs every key of it, and no one else holds identity.users.impersonate), so the
# seed gives it to Ivy, an administrator who may also log in as others.
STARTING_ROLES = (
    # a move from today's identity (uniops_base.identity.move_from_uniops) never gives Login-as (Q9 above); the
    # demo's Administrator rotates the signing key, so rotate is not left out here as it is by default
    StartingRole("admin", "Administrator", ADMIN_KEYS, system=True, move_leaves_out=("identity.users.impersonate",)),
    StartingRole("impersonator", "Impersonator", ("identity.users.read", "identity.users.impersonate")),
    StartingRole("contacts_reader", "Contacts reader", ("contacts.read",), default=True),
    StartingRole("contacts_editor", "Contacts editor",
                 ("contacts.read", "contacts.manage", "contacts.status", "contacts.archive")),
    StartingRole("ontario_desk", "Ontario desk", ("contacts.read", "contacts.manage")),
    StartingRole("team_lead", "Team lead", ("contacts.read",)),
    StartingRole("regional_viewer", "Regional viewer", ("contacts.read",)),
    # Tasks (docs/design/tasks.md §7): who gives a contact without an owner its owner (contacts/tasks.py)
    StartingRole("contacts_manager", "Contacts manager", ("contacts.read", "contacts.manage")),
    # Connections (docs/design/connections.md §8): sees, tests, runs and changes them; a refused login's task is theirs
    StartingRole("connections_manager", "Connections manager",
                 ("connections.read", "connections.run", "connections.manage")),
    # The file register (docs/design/file-register.md §8): the files, their contents, Read again / Ignore, the runs
    # and the run log; a received file nobody could read is theirs
    StartingRole("files_clerk", "Files clerk", ("files.read", "files.content.read", "files.retry", "runs.read")),
    # P1.4: a lesser administrator who sees Phone hidden (probes 13–15): sets field levels, grants roles, logs in as
    # others — never past what she sees herself
    # The audit log (Q2): the administrator sees the changes of what they can read; every change and the request log
    # are the Auditor's, a person of their own (Ada): not the administrator role's silently, and not mixed into Ivy's
    # Login-as story (logging in as Ava must never reach keys Ivy lacks)
    StartingRole("auditor", "Auditor",
                 ("audit.read", "audit.read_all", "audit.export", "audit.requests.read", "audit.security.read")),
    StartingRole("field_delegate", "Field delegate",
                 ("contacts.read", "contacts.manage", "contacts.status", "contacts.archive",  # the editor's keys: she
                  # grants that role
                  "identity.users.read", "identity.users.roles", "identity.users.impersonate", "identity.roles.read",
                  "identity.data_rules.read", "identity.data_rules.manage")),
)
