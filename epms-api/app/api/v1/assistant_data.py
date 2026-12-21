"""The data EPMS serves to the assistant (step 2 of the assistant-api split).

`/assistant-data/schema` and `/assistant-data/query` are the same two operations
as `/assistant/schema` and `/assistant/query`, limited to the entities EPMS owns:
the ones declared in app/ontology/epms.yaml and settings.yaml. Budget, finance,
MRP and master data are served by their own services' `/assistant-data`.

Nothing here decides visibility. The same two gates run, through the same code:
`may_view` (the Access Control Matrix), then the entity's own row scope — the
very functions EPMS's list pages use — under the caller's own token. A link from
an EPMS entity to another module's entity keeps working as it does today; how
links cross services is settled when the assistant moves (step 3).

Until the assistant moves to assistant-api, the panels keep calling
`/assistant/*`; nothing calls these yet. (2026-11-23)
"""
import yaml
from fastapi import APIRouter, Body, HTTPException

from uniops_assistant_query.answers import answers_router
from uniops_assistant_query.router import rejected, timed_out
from uniops_assistant_query.schema import definitions, describe

from app.api.v1.assistant_query import QueryRequest
from app.core.access_scope import build_scope
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.ontology import _ONTOLOGY_DIR, REGISTRY, may_view
from app.services import assistant_answers
from app.services import controlled_query as cq

router = APIRouter(prefix="/assistant-data", tags=["assistant-data"])

# The ontology files whose entities EPMS serves. The other fragments in
# app/ontology/ are still loaded (the old /assistant/* needs them until the
# move) but belong to the services named in their headers.
OWN_FILES = ("epms.yaml", "settings.yaml")


def _own_entities() -> frozenset[str]:
    names: set[str] = set()
    for name in OWN_FILES:
        raw = yaml.safe_load((_ONTOLOGY_DIR / name).read_text(encoding="utf-8")) or {}
        names |= set(raw.get("entities") or {})
    return frozenset(names)


OWN_ENTITIES = _own_entities()


@router.get("/schema")
async def assistant_data_schema(db: SessionDep, user: CurrentUserPayload,
                                app: str | None = None):
    """What this caller may query here — /assistant/schema, EPMS's part only."""
    return await describe(db, await build_scope(db, user), app, only=OWN_ENTITIES)


@router.get("/definitions")
async def assistant_data_definitions(user: CurrentUserPayload):  # noqa: ARG001 — signed in, that is all
    return definitions(OWN_ENTITIES)


@router.post("/query")
async def assistant_data_query(body: QueryRequest, db: SessionDep, user: CurrentUserPayload):
    return await _run(body, db, user, False)


@router.post("/export")
async def assistant_data_export(body: QueryRequest, db: SessionDep, user: CurrentUserPayload):
    """The same query under the same two gates, up to the engine's export cap."""
    return await _run(body, db, user, True)


async def _run(body: QueryRequest, db, user: dict, for_export: bool):
    if body.entity not in OWN_ENTITIES:
        # 422 like any other rejected query, with the reason intact: the caller
        # asked the wrong service, which is a mistake in the request.
        raise HTTPException(
            status_code=422,
            detail=f"'{body.entity}' is not EPMS data; ask the service that owns it.")
    scope = await build_scope(db, user)
    request = body.model_dump(by_alias=True, exclude_none=True)
    try:
        return await cq.execute(db, request, scope, for_export=for_export)
    except cq.QueryRejected as exc:
        raise rejected(exc)
    except cq.QueryTimedOut:
        raise await timed_out(db)


@router.post("/near-numbers")
async def assistant_data_near_numbers(db: SessionDep, user: CurrentUserPayload,
                                      entity: str = Body(...), field: str = Body(...),
                                      typed: str = Body(...)) -> list[str]:
    if entity not in OWN_ENTITIES:
        raise HTTPException(
            status_code=422,
            detail=f"'{entity}' is not EPMS data; ask the service that owns it.")
    spec = REGISTRY[entity].fields.get(field)
    if spec is None or not spec.doc_number:
        raise HTTPException(status_code=422, detail=f"'{field}' is not a document number")
    scope = await build_scope(db, user)
    # The engine applies the row scope only; the permission key is checked here,
    # as execute() does.
    if not may_view(REGISTRY[entity], scope.get("perms") or {}):
        return []
    return await cq.near_document_numbers(db, REGISTRY[entity], scope, field, typed)


router.include_router(answers_router(
    assistant_answers.ANSWERS, session_dep=SessionDep, user_dep=CurrentUserPayload, token_dep=BearerToken,
    build_scope=lambda db, user: build_scope(db, user), enabled=lambda: settings.ASSISTANT_ANSWERS_ENABLED, prefix=""))
