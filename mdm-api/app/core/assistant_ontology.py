"""The master-data entities mdm-api serves to the assistant (assistant split, step 2).

Built with the shared engine's loader (packages/assistant-query) from
app/ontology/mdm.yaml. Access is `mrp.report.view` alone — the key mdm-api's own
BOM endpoints require — with no row filter. Which BOM version is "the" recipe is
a default_filter in the YAML (is_default, from NC's hbdefault), not a scope, so
questions about versions can still see them all.

`employee` (Staff) is gated on `employee.view` instead — the key the Staff
pages require (EMPLOYEES.md: employee data only for users who hold it) — also
with no row filter, and declares only the columns chosen for the assistant.
"""
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from uniops_assistant_query.ontology import Entity, build, install

_ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
OWN_FILES = ("mdm.yaml",)
ONTOLOGY_FILES = (_ONTOLOGY_DIR / "mdm.yaml",)


async def scope_permission_only(q: Select, scope: dict, db: AsyncSession) -> Select:
    """No row filter: the entity's permission key is the whole decision.
    Used by material, bom, bom_line (mrp.report.view) and employee (employee.view)."""
    return q


SCOPES = {"permission_only": scope_permission_only}


def load() -> dict[str, Entity]:
    return build(ONTOLOGY_FILES, {}, SCOPES)


REGISTRY = install(load())