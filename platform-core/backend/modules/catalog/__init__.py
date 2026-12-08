"""Business module `catalog`: the stage-1 reference module (CLASS_STRUCTURE §4.2). Schema `catalog`.

Public surface for other modules: ``modules.catalog.contracts`` only (D0-1).
"""

from pathlib import Path

SCHEMA = "catalog"
MIGRATIONS = Path(__file__).resolve().parent / "migrations" / "versions"
