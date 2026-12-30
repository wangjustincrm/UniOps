"""The finance data finance-api serves to the assistant (assistant split, step 2).

`GET /finance/v1/assistant-data/schema` and `POST /finance/v1/assistant-data/query`,
built by the shared package (uniops_assistant_query.router). Access: the
entity's permission key (`view_finance`), checked here server-side — see
app/core/assistant_ontology.py.

The caller must present an access token (type "access"), as budget-api and
mrp-api require; app.core.deps.get_token_payload does not check the type.
Nothing calls these yet: until the assistant moves to assistant-api, the panels
keep calling epms-api's /assistant/*. (2026-11-23)
"""
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from uniops_assistant_query.answers import answers_router
from uniops_assistant_query.router import assistant_data_router, own_entities, permission_scope

from app.core import assistant_ontology
from app.core.config import settings
from app.core.deps import bearer
from app.db.base import get_db
from app.services import assistant_answers


def assistant_caller(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> dict:
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key,
                             algorithms=[settings.jwt_algorithm])
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if payload.get("type") != "access" or not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return payload


OWN_ENTITIES = own_entities(assistant_ontology._ONTOLOGY_DIR, assistant_ontology.OWN_FILES)

router = assistant_data_router(
    own=OWN_ENTITIES, module="finance",
    session_dep=Annotated[AsyncSession, Depends(get_db)],
    user_dep=Annotated[dict, Depends(assistant_caller)])


def raw_token(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> str:
    return credentials.credentials


# Off unless the setting says so (404 otherwise); see app/services/assistant_answers.py.
router.include_router(answers_router(
    assistant_answers.ANSWERS,
    session_dep=Annotated[AsyncSession, Depends(get_db)],
    user_dep=Annotated[dict, Depends(assistant_caller)],
    token_dep=Annotated[str, Depends(raw_token)],
    build_scope=permission_scope, enabled=lambda: settings.assistant_answers_enabled, prefix=""))