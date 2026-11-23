"""The finance entities finance-api serves to the assistant (assistant split, step 2).

Built with the shared engine's loader (packages/assistant-query) from
app/ontology/finance.yaml, plus reference.yaml so a ledger line's links reach
its cost centre, department and budget account. Access is the permission key
alone (`view_finance`; the cost-centre map also opens to the two budget keys) —
exactly the assistant's rule before the split. The ledger has no per-person
dimension, so there is no row filter. Unlike most of finance-api's own read
endpoints (signed-in only; view_finance is only a navigation gate there), the
key IS checked here, server-side, as the assistant always has.
"""
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from uniops_assistant_query.ontology import Entity, build, install

_ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
OWN_FILES = ("finance.yaml",)
ONTOLOGY_FILES = (_ONTOLOGY_DIR / "finance.yaml", _ONTOLOGY_DIR / "reference.yaml")


async def scope_permission_only(q: Select, scope: dict, db: AsyncSession) -> Select:
    """No row filter: the entity's permission key is the whole decision."""
    return q


SCOPES = {"permission_only": scope_permission_only}


def load() -> dict[str, Entity]:
    return build(ONTOLOGY_FILES, {}, SCOPES)


REGISTRY = install(load())