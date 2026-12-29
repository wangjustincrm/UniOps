"""An application's starting roles, declared once in code (docs/design/permission-keys.md §4): what each role is
meant to hold on a fresh install. The seed makes a missing role from it (identity/seed.py: create only, never a role
that exists), and the Roles screen shows what an existing role lacks of it, with "Apply the starting set". One
declaration for both: a seed that lists its own roles could drift from what the screen offers.

    ModuleDef(name="shop", starting_roles=(StartingRole("clerk", "Clerk", ("shop.read", "shop.operate")),))

`BaseApp` refuses at start a key no module declares and a role two modules declare.

The Administrator's starting role also says which keys a move from today's identity never gives it
(`move_leaves_out`, identity/move_from_uniops.py): its starting set must leave them out too, or "Apply the starting
set" would undo the move. Unset is `MOVE_LEAVES_OUT`; an application that wants another list declares its own here,
next to the keys, so the move's check and the moved grant read one declaration.
"""
from __future__ import annotations

from dataclasses import dataclass

# G5 (docs/design/identity-migration-plan.md §9): nobody holds Login-as today, and rotating the signing key waits until
# the user names who may
MOVE_LEAVES_OUT = ("identity.users.impersonate", "identity.provider.rotate")


@dataclass(frozen=True)
class StartingRole:
    key: str
    label: str
    keys: tuple[str, ...]
    system: bool = False      # a system role is never retired
    default: bool = False     # given to every new user
    # the administrator role only: the keys a move from today's identity never gives (None: MOVE_LEAVES_OUT)
    move_leaves_out: tuple[str, ...] | None = None

    def leaves_out(self) -> frozenset[str]:
        return frozenset(MOVE_LEAVES_OUT if self.move_leaves_out is None else self.move_leaves_out)
