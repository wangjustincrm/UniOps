"""What module `requests` seeds: permission definitions and roles. A requester also needs to see categories, which is
`catalog`'s to grant (role ``catalog.viewer``)."""

from platform_core.access import permission_defs

from .contracts import APPROVE, READ, WRITE

PERMISSIONS = permission_defs(READ, WRITE, APPROVE, group="requests")
ROLES = {"requests.requester": (READ, WRITE), "requests.approver": (READ, APPROVE)}
