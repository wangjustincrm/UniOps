"""Named answers a module serves to the assistant, beside its controlled queries
(assistant split, step 3.7, 2026-11-24).

Each module registers what it alone can answer in an `Answers` and mounts
`answers_router`:

  POST /assistant-data/answer/{name}  — one of them, for the signed-in caller

A `remote=True` answer can be asked by any signed-in user, so it trusts nothing in
its arguments about who is asking, checks what the caller may see itself, and its
arguments are type-checked by the endpoint. The endpoint is off unless the module
says so (`enabled`), and everything not marked remote is a 404 like a typo.
"""
import inspect
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Awaitable, Callable

import uuid
from fastapi import APIRouter, Body, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

# What an argument may be. The lengths are generous and only there so nobody can
# send a megabyte where a document number belongs.
Number = Annotated[str, Field(max_length=64)]
Text = Annotated[str, Field(max_length=4000)]
Ids = Annotated[list[Annotated[str, Field(max_length=80)]], Field(max_length=100)]
DocType = Annotated[str, Field(max_length=40)]


def plain(value: Any) -> Any:
    """`value` as it reads after a trip over HTTP — money as text, as everywhere in UniOps."""
    return json.loads(json.dumps(jsonable_encoder(value, custom_encoder={Decimal: str})))


class Refused(LookupError):
    """What was asked cannot be answered as asked: a kind, an id or a date there is none
    of. The endpoint answers 422. Any other error is a fault of this module's and stays
    one (500, with its traceback in this module's log)."""


@dataclass(frozen=True)
class Caller:
    """Who is asking, and the session to read with."""
    db: Any
    scope: dict | None = None
    user: dict | None = None
    token: str | None = None

    @property
    def user_id(self) -> uuid.UUID | None:
        sub = (self.user or {}).get("sub")
        return uuid.UUID(str(sub)) if sub else None

    def may(self, key: str) -> bool:
        return bool(((self.scope or {}).get("perms") or {}).get(key, False))


def arguments(fn) -> type[BaseModel]:
    """The arguments of a served function (all but the caller), as a model that
    refuses anything extra or of another type."""
    fields: dict[str, Any] = {}
    for p in list(inspect.signature(fn).parameters.values())[1:]:
        if p.annotation is inspect.Parameter.empty:
            raise TypeError(f"{fn.__name__}: {p.name} needs a type to be asked remotely")
        fields[p.name] = (p.annotation, ... if p.default is inspect.Parameter.empty else p.default)
    return create_model(f"{fn.__name__}_arguments", __config__=ConfigDict(extra="forbid", strict=False), **fields)


class Answers:
    """A module's answers by name."""

    def __init__(self) -> None:
        self.served: dict[str, Callable[..., Awaitable[Any]]] = {}

    def serves(self, name: str, scoped: bool = True, remote: bool = False):
        """`scoped=False`: needs nothing of what the caller may see, so it is not worked out.
        `remote=True`: also an endpoint for any signed-in user."""
        def register(fn):
            if name in self.served:
                raise ValueError(f"{name!r} is served twice")
            fn.scoped, fn.remote = scoped, remote
            fn.arguments = arguments(fn) if remote else None
            self.served[name] = fn
            return fn
        return register


def answers_router(answers: Answers, *, session_dep, user_dep, token_dep,
                   build_scope: Callable[..., Awaitable[dict]], enabled: Callable[[], bool],
                   prefix: str = "/assistant-data") -> APIRouter:
    """`*_dep` are the module's own Annotated dependencies (DB session, decoded
    access token, the raw token); `enabled` is asked on every request."""
    router = APIRouter(prefix=prefix, tags=["assistant-data"])

    @router.post("/answer/{name}")
    async def assistant_data_answer(name: str, db: session_dep, user: user_dep, token: token_dep,
                                    body: dict = Body(default={})):
        """One of this module's own answers, for the caller. Who is asking is the
        token's, never the request's."""
        serve = answers.served.get(name) if enabled() else None
        if serve is None or not serve.remote:
            raise HTTPException(status_code=404, detail="Not Found")
        try:
            args = serve.arguments(**body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail=f"{name}: {exc.errors(include_url=False, include_input=False)}")
        caller = Caller(db, await build_scope(db, user) if serve.scoped else None, user, token)
        try:
            result = await serve(caller, **{k: getattr(args, k) for k in serve.arguments.model_fields})
        except Refused as exc:
            raise HTTPException(status_code=422, detail=str(exc) or name)
        return plain(result)

    return router