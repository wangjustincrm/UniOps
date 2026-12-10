"""Business module `notes`: one free-text note per category, kept outside `catalog` (DELIVERY_PLAN stage 2, second
step). It is the reference for a module that ADDS to another module's screens: `catalog` does not know it exists.

Public surface for other modules: ``modules.notes.contracts`` only (D0-1).
"""

from pathlib import Path

SCHEMA = "notes"
MIGRATIONS = Path(__file__).resolve().parent / "migrations" / "versions"
