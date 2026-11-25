"""The `/assistant-data` endpoints a module serves to the assistant.

Every module answers the assistant the same way (assistant split, step 2,
2026-11-23):

  GET  /assistant-data/schema        — the entities this caller may query here
  GET  /assistant-data/definitions   — how those entities are declared, no data
  POST /assistant-data/query         — run one controlled query (engine.execute)
  POST /assistant-data/export        — the same query in full, for a workbook
  POST /assistant-data/near-numbers  — real document numbers close to a typed one

so the endpoints are built here once. A module passes only what it alone
knows: which entities it serves (`own`) and, if it has one, its own scope
builder. Visibility is never decided here — the entity's permission keys and
its row scope (the module's own functions) are applied by the engine, under the
caller's own token.
"""
import uuid
from pathlib import Path
from typing import Awaitable, Callable

import yaml
from fastapi import APIRouter, Body, HTTPException

from uniops_assistant_query import engine, ontology
from uniops_assistant_query.schema import definitions, describe


def own_entities(ontology_dir: Path, files: tuple[str, ...]) -> frozenset[str]:
    """The entity names declared in a module's own ontology files."""
    names: set[str] = set()
    for name in files:
        raw = yaml.safe_load((ontology_dir / name).read_text(encoding="utf-8")) or {}
        names |= set(raw.get("entities") or {})
    return frozenset(names)


async def permission_scope(db, user: dict) -> dict:
    """The scope a module without document-level rules needs: who is asking and
    what the Access Control Matrix grants them (primary + additional roles) —
    the same map epms-api's build_scope puts in scope["perms"]."""
    from uniops_authz import effective_permissions

    user_id = uuid.UUID(user["sub"])
    role = user.get("role") or ""
    return {"user_id": user_id, "role": role,
            "perms": await effective_permissions(db, user_id, role)}


def rejected(exc: Exception) -> HTTPException:
    """422 with the reason intact: the planner reads it and retries."""
    return HTTPException(status_code=422, detail=str(exc))


async def timed_out(db) -> HTTPException:
    """504 for a query past its time limit (ISS-0052). The cancel aborted the
    request's transaction, so it is rolled back before the session is let go."""
    await db.rollback()
    return HTTPException(status_code=504, detail="query timed out")


def assistant_data_router(*, own: frozenset[str], module: str, session_dep, user_dep,
                          build_scope: Callable[..., Awaitable[dict]] = permission_scope,
                          ) -> APIRouter:
    """`session_dep` / `user_dep` are the module's own Annotated dependencies
    (DB session; decoded access token)."""
    router = APIRouter(prefix="/assistant-data", tags=["assistant-data"])

    @router.get("/schema")
    async def assistant_data_schema(db: session_dep, user: user_dep, app: str | None = None):
        return await describe(db, await build_scope(db, user), app, only=own)

    @router.get("/definitions")
    async def assistant_data_definitions(user: user_dep):  # noqa: ARG001 — signed in, that is all
        return definitions(own)

    async def run(db, user: dict, body: dict, for_export: bool):
        # The body is the engine's own request shape; the engine validates
        # every part of it and rejects what it does not know.
        if body.get("entity") not in own:
            raise HTTPException(
                status_code=422,
                detail=f"'{body.get('entity')}' is not {module} data; ask the service that owns it.")
        try:
            return await engine.execute(db, body, await build_scope(db, user), for_export=for_export)
        except engine.QueryRejected as exc:
            raise rejected(exc)
        except engine.QueryTimedOut:
            raise await timed_out(db)

    @router.post("/query")
    async def assistant_data_query(db: session_dep, user: user_dep, body: dict = Body(...)):
        return await run(db, user, body, False)

    @router.post("/export")
    async def assistant_data_export(db: session_dep, user: user_dep, body: dict = Body(...)):
        """The same query under the same two gates, up to the engine's export cap."""
        return await run(db, user, body, True)

    @router.post("/near-numbers")
    async def assistant_data_near_numbers(
            db: session_dep, user: user_dep, entity: str = Body(...), field: str = Body(...),
            typed: str = Body(...)) -> list[str]:
        if entity not in own:
            raise HTTPException(
                status_code=422,
                detail=f"'{entity}' is not {module} data; ask the service that owns it.")
        spec = ontology.REGISTRY[entity].fields.get(field)
        if spec is None or not spec.doc_number:
            raise HTTPException(status_code=422, detail=f"'{field}' is not a document number")
        scope = await build_scope(db, user)
        # The engine applies the row scope only; the permission key is checked here,
        # as execute() does, so no number is offered of a kind the caller may not see.
        if not ontology.may_view(ontology.REGISTRY[entity], scope.get("perms") or {}):
            return []
        return await engine.near_document_numbers(
            db, ontology.REGISTRY[entity], scope, field, typed)

    return router
