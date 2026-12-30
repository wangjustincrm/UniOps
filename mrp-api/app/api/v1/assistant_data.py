"""The MRP data mrp-api serves to the assistant (assistant split, steps 2 and 3.7).

`GET /assistant-data/schema` and `POST /assistant-data/query`, built by the
shared package (uniops_assistant_query.router), and `POST
/assistant-data/answer/{name}` (uniops_assistant_query.answers): the answers in
app/services/assistant_answers.py, off unless ASSISTANT_ANSWERS_ENABLED. Access:
`mrp.report.view`, as on the MRP pages; run selection: see
app/core/assistant_ontology.py. (2026-11-24)
"""
from uniops_assistant_query.answers import answers_router
from uniops_assistant_query.router import assistant_data_router, own_entities, permission_scope

from app.core import assistant_ontology
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.services import assistant_answers

OWN_ENTITIES = own_entities(assistant_ontology._ONTOLOGY_DIR, assistant_ontology.OWN_FILES)

router = assistant_data_router(own=OWN_ENTITIES, module="MRP",
                               session_dep=SessionDep, user_dep=CurrentUserPayload)
# No prefix of its own: the router above already has /assistant-data.
router.include_router(answers_router(
    assistant_answers.ANSWERS, session_dep=SessionDep, user_dep=CurrentUserPayload, token_dep=BearerToken,
    build_scope=permission_scope, enabled=lambda: settings.ASSISTANT_ANSWERS_ENABLED, prefix=""))