"""An application's starting roles, declared once in code (docs/design/permission-keys.md §4): what each role is
meant to hold on a fresh install. The seed makes a missing role from it (identity/seed.py: create only, never a role
that exists), and the Roles screen shows what an existing role lacks of it, with "Apply the starting set". One
declaration for both: a seed that lists its own roles could drift from what the screen offers.

    ModuleDef(name="shop", starting_roles=(StartingRole("clerk", "Clerk", ("shop.read", "shop.operate")),))

`BaseApp` refuses at start a key no module declares and a role two modules declare.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StartingRole:
    key: str
    label: str
    keys: tuple[str, ...]
    system: bool = False      # a system role is never retired
    default: bool = False     # given to every new user
