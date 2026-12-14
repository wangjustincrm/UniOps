"""What module `sales` seeds: permission definitions and roles, as today's Sales grants them (identity 0029: the
customer key goes to operators and finance, not to every Sales user)."""

from platform_core.access import permission_defs

from .contracts import CUSTOMER_READ, READ

PERMISSIONS = permission_defs(READ, CUSTOMER_READ, group="sales")
ROLES = {"sales.viewer": (READ,), "sales.operator": (READ, CUSTOMER_READ), "sales.finance": (READ, CUSTOMER_READ)}
