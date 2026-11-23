"""The `/assistant-data` endpoints a module serves to the assistant.

Every module answers the assistant the same way (assistant split, step 2,
2026-11-23):

  GET  /assistant-data/schema  — the entities this caller may query here
  POST /assistant-data/query   — run one controlled query (engine.execute)

so the two endpoints are built here once. A module passes only what it alone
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

from uniops_assistant_query import engine
from uniops_assistant_query.schema import describe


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


def assistant_data_router(*, own: frozenset[str], module: str, session_dep, user_dep,
                          build_scope: Callable[..., Awaitable[dict]] = permission_scope,
                          ) -> APIRouter:
    """`session_dep` / `user_dep` are the module's own Annotated dependencies
    (DB session; decoded access token)."""
    router = APIRouter(prefix="/assistant-data", tags=["assistant-data"])

    @router.get("/schema")
    async def assistant_data_schema(db: session_dep, user: user_dep, app: str | None = None):
        return await describe(db, await build_scope(db, user), app, only=own)

    @router.post("/query")
    async def assistant_data_query(db: session_dep, user: user_dep, body: dict = Body(...)):
        # The body is the engine's own request shape; the engine validates
        # every part of it and rejects what it does not know.
        if body.get("entity") not in own:
            raise HTTPException(
                status_code=422,
                detail=f"'{body.get('entity')}' is not {module} data; ask the service that owns it.")
        try:
            return await engine.execute(db, body, await build_scope(db, user))
        except engine.QueryRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    return router
