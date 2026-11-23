"""The MRP data mrp-api serves to the assistant (assistant split, step 2).

`GET /assistant-data/schema` and `POST /assistant-data/query`, built by the
shared package (uniops_assistant_query.router). Access: `mrp.report.view`, as on
the MRP pages; run selection: see app/core/assistant_ontology.py. Nothing calls
these yet: until the assistant moves to assistant-api, the panels keep calling
epms-api's /assistant/*. (2026-11-23)
"""
from uniops_assistant_query.router import assistant_data_router, own_entities

from app.core import assistant_ontology
from app.core.deps import CurrentUserPayload, SessionDep

OWN_ENTITIES = own_entities(assistant_ontology._ONTOLOGY_DIR, assistant_ontology.OWN_FILES)

router = assistant_data_router(own=OWN_ENTITIES, module="MRP",
                               session_dep=SessionDep, user_dep=CurrentUserPayload)
