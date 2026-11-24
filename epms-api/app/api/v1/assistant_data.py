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
from pydantic import ValidationError

from uniops_assistant_query.router import rejected, timed_out
from uniops_assistant_query.schema import describe

from app.api.v1.assistant_query import QueryRequest
from app.core.access_scope import build_scope
from app.core.config import settings
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.ontology import _ONTOLOGY_DIR, REGISTRY, may_view
from app.services import assistant_answers, assistant_port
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


@router.post("/query")
async def assistant_data_query(body: QueryRequest, db: SessionDep, user: CurrentUserPayload):
    if body.entity not in OWN_ENTITIES:
        # 422 like any other rejected query, with the reason intact: the caller
        # asked the wrong service, which is a mistake in the request.
        raise HTTPException(
            status_code=422,
            detail=f"'{body.entity}' is not EPMS data; ask the service that owns it.")
    scope = await build_scope(db, user)
    request = body.model_dump(by_alias=True, exclude_none=True)
    try:
        return await cq.execute(db, request, scope)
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


@router.post("/answer/{name}")
async def assistant_data_answer(name: str, db: SessionDep, user: CurrentUserPayload,
                                token: BearerToken, body: dict = Body(default={})):
    """One of EPMS's own answers (services/assistant_answers), for the caller.

    Off unless ASSISTANT_ANSWERS_ENABLED. Only answers marked `remote` exist here;
    their arguments are type-checked, and who is asking is the token's, never the
    request's.
    """
    serve = assistant_answers.SERVED.get(name) if settings.ASSISTANT_ANSWERS_ENABLED else None
    if serve is None or not serve.remote:
        raise HTTPException(status_code=404, detail="Not Found")
    try:
        args = serve.arguments(**body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"{name}: {exc.errors(include_url=False, include_input=False)}")
    caller = assistant_answers.Caller(db, await build_scope(db, user) if serve.scoped else None,
                                      user, token)
    try:
        result = await serve(caller, **{k: getattr(args, k) for k in serve.arguments.model_fields})
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc) or name)
    return assistant_port.plain(result)