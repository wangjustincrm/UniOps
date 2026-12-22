"""What OA serves to the assistant: POST /assistant-data/answer/{name} (its rule cards,
app/services/assistant_answers.py). Off unless assistant_answers_enabled. OA declares no
data the assistant can query. (2026-11-25)
"""
from uniops_assistant_query.answers import answers_router

from app.core.config import settings
from app.core.deps import BearerTokenDep, CurrentUserDep, SessionDep
from app.services import assistant_answers


async def _no_scope(db, user: dict) -> dict:  # noqa: ARG001 — no answer here needs one
    raise LookupError("no answer here depends on who is asking")


router = answers_router(
    assistant_answers.ANSWERS, session_dep=SessionDep, user_dep=CurrentUserDep, token_dep=BearerTokenDep,
    build_scope=_no_scope, enabled=lambda: settings.assistant_answers_enabled)
