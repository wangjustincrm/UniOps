"""Problem Details (contract §5) and the correlation id (contract §8.1), one shape for every route.

Every non-2xx answer the application produces is ``application/problem+json`` with ``type``, ``title``,
``status``, ``detail`` (null), ``instance`` (path without query), ``code``, ``correlationId``, ``errors`` and
``findings``; ``correlationId`` always equals the ``X-Correlation-ID`` response header, which every response
carries. Sign-in, session and CSRF refusals use the same handler as the resource routes. Input values, stack
traces and driver text are never sent.

Every response the application produces also carries ``X-Api-Compat`` (contract §8.6), and every response
produced after the principal was resolved carries ``X-Actor`` (contract §8.2): the Principal stores the tag in
``request.state.actor_tag`` before the CSRF check, so a 403 ``auth.csrf`` carries it and a 401 does not.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from platform_core.kernel import InvalidInput, NeedsDecision, PlatformError
from platform_core.records import wire_name

log = logging.getLogger("platform.http")

CORRELATION_HEADER = "X-Correlation-ID"
ACTOR_HEADER = "X-Actor"
COMPAT_HEADER = "X-Api-Compat"
CORRELATION_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PROBLEM_TYPE = "application/problem+json"

# The English message catalog of error titles (contract §5.1 ``title``; published as ``x-platform-errors``).
ERRORS: Mapping[str, tuple[int | None, str]] = {
    "auth.required": (401, "Sign-in required"),
    "auth.ambiguous": (401, "More than one credential was sent"),
    "auth.csrf": (403, "The request could not be verified"),
    "permission.denied": (403, "You do not have permission for this"),
    "route.not_found": (404, "Not found"),
    "route.method_not_allowed": (405, "Method not allowed"),
    "record.not_found": (404, "The record was not found"),
    "record.stale_version": (409, "The record was changed by someone else"),
    "record.version_required": (422, "The record version is required"),
    "record.not_active": (409, "The record is not active"),
    "record.already_active": (409, "The record is already active"),
    "record.locked": (409, "The record can no longer be changed"),
    "workflow.edge_not_allowed": (409, "This step is not possible in the record's current state"),
    "sod.same_actor": (422, "Someone else must do this step"),
    "request.invalid": (422, "The request is not valid"),
    "request.malformed": (422, "The request body is not valid JSON"),
    "request.media_type": (415, "The request must be JSON"),
    "request.too_large": (413, "The request is too large"),
    "field.unknown": (422, "Unknown member"),
    "field.ref_invalid": (422, "The chosen record is not available"),
    "lines.create_add_only": (422, "A new record can only add lines"),
    "lines.too_many": (422, "Too many lines in one request"),
    "field.mask_token": (422, "A masked value cannot be sent back"),
    "field.reveal_denied": (403, "You may not see this value"),
    "field.required": (422, "A required value is missing"),
    "field.invalid": (422, "A value is not valid"),
    "field.too_long": (422, "A value is too long"),
    "field.out_of_range": (422, "A value is out of range"),
    "field.value_unknown": (422, "A value is not one of the allowed values"),
    "field.not_normalized": (422, "A value is not in normal form"),
    "query.field_not_queryable": (422, "This field cannot be used here"),
    "query.op_not_allowed": (422, "This operator is not allowed for the field"),
    "query.value_invalid": (422, "A filter value is not valid"),
    "query.limit": (422, "The page is too far; narrow the list"),
    "query.unsupported": (422, "This list option is not available yet"),
    "db.constraint_unmapped": (500, "The request could not be completed"),
    "internal.error": (500, "The request could not be completed"),
    "needs_decision": (409, "Confirmation needed"),
    "idempotency.in_progress": (409, "The same request is still being processed"),
    "idempotency.key_reused": (409, "This request key was already used for another request"),
    "idempotency.key_invalid": (422, "The request key is not valid"),
    "idempotency.unsupported": (422, "This request cannot carry a request key"),
}


def title_of(code: str) -> str:
    return ERRORS.get(code, (None, "The request could not be completed"))[1]


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def accept_correlation(value: str | None) -> str:
    """A valid inbound ``X-Correlation-ID`` is kept; anything else is replaced (contract §8.1)."""
    return value if value and CORRELATION_PATTERN.match(value) else new_correlation_id()


def correlation_id_of(request: Request) -> str:
    cid = getattr(request.state, "correlation_id", None)
    if cid is None:  # an app without the middleware (unit tests of a router)
        cid = accept_correlation(request.headers.get(CORRELATION_HEADER))
        request.state.correlation_id = cid
    return cid


class CorrelationMiddleware:
    """Pure ASGI: accepts or makes the correlation id before anything runs, and writes it on every response,
    with ``X-Api-Compat`` and, once the principal is resolved, ``X-Actor``; ``Cache-Control: no-store`` on every
    answer under the API prefix that sets none (contract §8.1)."""

    def __init__(self, app: ASGIApp, *, api_prefix: str, compat: int = 1):
        self.app = app
        self.api_prefix = api_prefix.rstrip("/") + "/"
        self.compat = str(compat).encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", ())}
        cid = accept_correlation(headers.get("x-correlation-id"))
        state = scope.setdefault("state", {})
        state["correlation_id"] = cid
        under_api = scope.get("path", "").startswith(self.api_prefix)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw = list(message.get("headers", []))
                names = {k.lower() for k, _ in raw}
                if b"x-correlation-id" not in names:
                    raw.append((b"x-correlation-id", cid.encode()))
                if b"x-api-compat" not in names:
                    raw.append((b"x-api-compat", self.compat))
                tag = state.get("actor_tag")
                if tag and b"x-actor" not in names:
                    raw.append((b"x-actor", tag.encode()))
                if under_api and b"cache-control" not in names:
                    raw.append((b"cache-control", b"no-store"))
                message = {**message, "headers": raw}
            await send(message)

        await self.app(scope, receive, send_with_id)


def _errors(exc: PlatformError) -> list[dict[str, Any]]:
    if isinstance(exc, InvalidInput):
        return [{"loc": [p if isinstance(p, int) else str(p)[:64] for p in loc], "code": code, "params": dict(params)}
                for loc, code, params in exc.errors]
    if exc.field:
        return [{"loc": [wire_name(exc.field)], "code": exc.code, "params": dict(exc.params)}]
    return []


def _findings(exc: PlatformError) -> list[dict[str, Any]]:
    if not isinstance(exc, NeedsDecision):
        return []
    return [{"code": f.code, "severity": str(getattr(f.severity, "value", f.severity)), "params": dict(f.params),
             "field": wire_name(f.field) if getattr(f, "field", None) else None, "key": None, "ack": None}
            for f in exc.findings]


def problem(request: Request, status: int, code: str, *, errors: list[dict[str, Any]] | None = None,
            findings: list[dict[str, Any]] | None = None, headers: Mapping[str, str] | None = None) -> JSONResponse:
    cid = correlation_id_of(request)
    extra = {COMPAT_HEADER: str(compat)} if (compat := getattr(request.app.state, "api_compat", None)) else {}
    if tag := getattr(request.state, "actor_tag", None):
        extra[ACTOR_HEADER] = tag
    body = {"type": f"urn:problem-type:{code}", "title": title_of(code), "status": status, "detail": None,
            "instance": request.url.path, "code": code, "correlationId": cid, "errors": errors or [],
            "findings": findings or []}
    return JSONResponse(body, status_code=status, media_type=PROBLEM_TYPE,
                        headers={"Cache-Control": "no-store", CORRELATION_HEADER: cid, **extra, **(headers or {})})


def install_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(PlatformError)
    async def _platform(request: Request, exc: PlatformError) -> JSONResponse:
        if exc.status >= 500:
            log.error("platform error %s at %s", exc.code, request.url.path)
        return problem(request, exc.status, exc.code, errors=_errors(exc), findings=_findings(exc),
                       headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": [str(p) for p in e.get("loc", ()) if p != "body"], "code": "request.invalid",
                   "params": {}} for e in exc.errors()][:50]
        return problem(request, 422, "request.invalid", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return problem(request, 404, "route.not_found")
        if exc.status_code == 405:
            return problem(request, 405, "route.method_not_allowed", headers=dict(exc.headers or {}))
        return problem(request, exc.status_code, "request.invalid" if exc.status_code < 500 else "internal.error")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled %s at %s", type(exc).__name__, request.url.path, exc_info=exc)
        return problem(request, 500, "internal.error")


def json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
