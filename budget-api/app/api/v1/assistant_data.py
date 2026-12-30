"""The budget data budget-api serves to the assistant (assistant split, step 2).

`GET /assistant-data/schema` and `POST /assistant-data/query`, built by the
shared package (uniops_assistant_query.router). Row scope: the Budget
Dashboard's rule, see app/core/assistant_ontology.py. Nothing calls these yet:
until the assistant moves to assistant-api, the panels keep calling epms-api's
/assistant/*. (2026-11-23)

`POST /assistant-data/answer/{name}`: what only this service can work out
(services/assistant_answers.py). Off unless ASSISTANT_ANSWERS_ENABLED. (2026-11-24)
"""
from uniops_assistant_query.answers import answers_router
from uniops_assistant_query.router import assistant_data_router, own_entities, permission_scope

from app.core import assistant_ontology
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.services import assistant_answers

OWN_ENTITIES = own_entities(assistant_ontology._ONTOLOGY_DIR, assistant_ontology.OWN_FILES)

router = assistant_data_router(own=OWN_ENTITIES, module="budget",
                               session_dep=SessionDep, user_dep=CurrentUserPayload)

router.include_router(answers_router(
    assistant_answers.ANSWERS, session_dep=SessionDep, user_dep=CurrentUserPayload, token_dep=BearerToken,
    build_scope=permission_scope, enabled=lambda: settings.ASSISTANT_ANSWERS_ENABLED, prefix=""))
