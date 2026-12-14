"""PlatformRouter, crud_routes, owned_uow and the body helper (CORE §4.8; contract §7, §11), stage-1 subset.

Request sequence of a resource route: correlation id (middleware) → principal (401, then CSRF 403 on unsafe
methods; the session is extended only after the CSRF check) → body read and parsed (415, 413, 422) → ``owned_uow``
opens the module's unit of work → the service authorizes first (403 + one ``denied`` row) and works → the answer
is rendered to bytes → one shielded commit → the prepared response is sent. A failing commit never answers 2xx.

The runtime objects (principal, per-module UoW factories, the prefix) come from ``request.app.state.runtime``,
an ``HttpRuntime`` that the composition root (``wiring``) builds; http never imports wiring.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from platform_core.data import UnitOfWorkFactory, commit_shielded
from platform_core.kernel import BusinessError, ExecutionContext, InvalidInput, NotFound, PlatformError
from platform_core.query import QuerySpecIn, from_query_string, pydantic_errors
from platform_core.records import key_text, parse_key_text
from platform_core.services import (IDEMPOTENCY_HEADER, page_args, ActionResultDto, CrudAppService, Keyed, ReadOnlyAppService,
                                    RevealIn, ServiceDeps, Stored, check_key, check_reason, line_errors, request_hash)

from .auth import Principal
from .problems import json_bytes

OPS = ("list", "get", "history", "reveal", "create", "update", "deactivate", "reactivate")
READ_ONLY_OPS = frozenset({"list", "get", "history", "reveal"})  # what a read-only service may publish
JSON = "application/json"


@dataclass(frozen=True)
class ModuleRuntime:
    name: str
    uows: UnitOfWorkFactory
    deps: ServiceDeps


@dataclass(frozen=True)
class HttpRuntime:
    principal: Principal
    modules: Mapping[str, ModuleRuntime]
    api_prefix: str = "/api/v1"
    max_json_bytes: int = 1 << 20


@dataclass(frozen=True)
class RouteMeta:
    """What a route publishes (``x-platform-op``, ``x-platform-resource``), read by the OpenAPI builder.

    A ``crud_routes`` route names its ``service``; the builder derives path, method and schemas from it. A
    platform route (``service=None``) states ``path``, ``method``, ``answer``, ``operation_id`` and its
    Problem statuses itself."""

    resource: str
    op: str
    name: str
    permission: str | None
    allowed_key: str | None
    uow: str
    body: Mapping[str, str] | None
    service: type | None
    extra: Mapping[str, Any] = field(default_factory=dict)
    path: str | None = None
    method: str | None = None
    answer: type | None = None
    operation_id: str | None = None
    problems: tuple[int, ...] = ()


def runtime_of(request: Request) -> HttpRuntime:
    return request.app.state.runtime


class PlatformRouter(APIRouter):
    """Explicit routes only; every route registered by ``crud_routes`` carries a ``RouteMeta``. The prefix is
    applied once, by ``include_api`` (contract §11.1)."""

    def __init__(self, **kw: Any):
        super().__init__(**kw)
        self.metas: list[RouteMeta] = []


def include_api(app: Any, router: PlatformRouter, api_prefix: str) -> None:
    app.include_router(router, prefix=api_prefix)
    metas = getattr(app.state, "route_metas", [])
    app.state.route_metas = [*metas, *router.metas]


# ── body ─────────────────────────────────────────────────────────────────────────────────────────
def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise BusinessError("request.malformed")
        out[key] = value
    return out


async def read_json_object(request: Request, max_bytes: int) -> dict[str, Any]:
    """The body as a JSON object, read once under the cap (contract §7): 415 ``request.media_type``, 413
    ``request.too_large``, 422 ``request.malformed`` (not JSON, duplicate member, not an object)."""
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != JSON:
        raise PlatformError("request.media_type", status=415)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise PlatformError("request.too_large", status=413)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > max_bytes:
            raise PlatformError("request.too_large", status=413)
    try:
        data = json.loads(raw, object_pairs_hook=_no_duplicates)
    except (ValueError, UnicodeDecodeError):
        raise BusinessError("request.malformed") from None
    if not isinstance(data, dict):
        raise BusinessError("request.malformed")
    return data


def take_reserved(data: dict[str, Any], *, version: bool, reason: bool) -> tuple[int | None, str | None]:
    """Takes ``version``, ``_reason`` and ``_acks`` out before the DTO parse (contract §1.2, §7); ``_masked`` →
    ``field.mask_token``; any other ``_`` member → ``field.unknown``."""
    errors: list[Any] = []
    got_version = None
    if version:
        if "version" not in data:
            errors.append((("version",), "record.version_required", {}))
        else:
            v = data.pop("version")
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                errors.append((("version",), "field.invalid", {}))
            else:
                got_version = v
    got_reason = data.pop("_reason", None) if reason else None
    if reason and got_reason is not None and not isinstance(got_reason, str):
        errors.append((("_reason",), "field.invalid", {}))
    data.pop("_acks", None)  # no finding is raised in stage 1, so no ack can match; accepted and unused
    for key in list(data):
        if key == "_masked":
            errors.append(((key,), "field.mask_token", {}))
        elif key.startswith("_"):
            errors.append(((key,), "field.unknown", {}))
    if errors:
        raise InvalidInput(errors)
    return got_version, got_reason


def parse_dto(model: type, data: dict[str, Any]) -> Any:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise line_errors(pydantic_errors(exc), data) from None


def parse_key(service: type, segment: str) -> Any:
    """A path segment as the resource key; a malformed key names no record → 404 ``record.not_found``."""
    try:
        return parse_key_text(segment, [service.key_type])[0]
    except (BusinessError, ValueError):
        raise NotFound("record.not_found") from None


# ── idempotency (contract §7.9, §8.1) ──────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Replay:
    """A keyed write: the key, how to answer a repeat, and what of the answer to remember."""

    keyed: Keyed
    again: Callable[[Any, Stored], Awaitable[Any]]
    remember: Callable[[Any], tuple[str | None, Any]]


def no_key(request: Request) -> None:
    """A read never carries a key (contract §8.1): 422 ``idempotency.unsupported``."""
    if request.headers.get(IDEMPOTENCY_HEADER) is not None:
        raise BusinessError("idempotency.unsupported")


def keyed_request(request: Request, operation_id: str, target: str | None, version: int | None,
                  data: Mapping[str, Any]) -> Keyed | None:
    key = check_key(request.headers.get(IDEMPOTENCY_HEADER))
    if key is None:
        return None
    return Keyed(key, operation_id, request_hash(operation_id, request.url.path, target, version, data))


# ── unit of work owner ───────────────────────────────────────────────────────────────────────────
async def owned_uow(module: ModuleRuntime, ctx: ExecutionContext, service: type,
                    work: Callable[[Any], Awaitable[Any]], *, commit: bool, status: int = 200,
                    headers: Callable[[Any], Mapping[str, str]] | None = None, replay: Replay | None = None) -> Response:
    """Opens the module's UoW, runs ``work(service)``, renders the answer to bytes, then commits once,
    shielded from cancellation; any failure (also at COMMIT) rolls back and becomes a Problem. With a key, the
    key is held first; a repeat of a success is answered again from the record as it is now."""
    async with module.uows(ctx) as uow:
        svc = service(uow, module.deps)
        stored = await replay.keyed.begin(uow) if replay else None
        if stored is not None:
            result = await replay.again(svc, stored)  # type: ignore[union-attr]
            status = stored.status
        else:
            result = await work(svc)
            if replay:
                await replay.keyed.complete(uow, status, *replay.remember(result))
        body = json_bytes(result.model_dump(mode="json", by_alias=True))
        extra = dict(headers(result)) if headers else {}
        if commit:
            try:
                await commit_shielded(uow)
            except IntegrityError as exc:
                raise module.deps.constraint_codes.translate(exc) from None
    return Response(body, status_code=status, media_type=JSON, headers=extra)


# ── crud_routes ──────────────────────────────────────────────────────────────────────────────────
def crud_routes(router: PlatformRouter, service: type[ReadOnlyAppService], *, ops: tuple[str, ...]) -> list[RouteMeta]:
    """One line maps a service to the operations it lists (contract §11.2). Paths: ``/{rt}``, ``/{rt}/{id}``,
    ``/{rt}/{id}/deactivate``, ``/{rt}/{id}/reactivate``, and ``/{rt}/{id}/actions/{action}`` for every
    ``@record_action`` of the service; the API prefix is added by ``include_api``."""
    unknown = set(ops) - set(OPS)
    if unknown:
        raise TypeError(f"crud_routes: unknown op(s) {sorted(unknown)}")
    crud = issubclass(service, CrudAppService)
    if not crud and set(ops) - READ_ONLY_OPS:
        raise TypeError(f"crud_routes: {service.__name__} is read-only")
    rt = service.resource
    module = service.entity.__table__.schema
    area_name = rt.replace(".", "__")
    added: list[RouteMeta] = []

    async def context(request: Request) -> tuple[HttpRuntime, ExecutionContext]:
        runtime = runtime_of(request)
        return runtime, await runtime.principal.dependency()(request)

    def add(op: str, method: str, path: str, endpoint: Any, *, status: int, permission: str | None,
            allowed_key: str | None, body: Mapping[str, str] | None, name: str | None = None) -> None:
        name = name or op
        meta = RouteMeta(resource=rt, op=op, name=name, permission=permission, allowed_key=allowed_key,
                         uow="read" if method == "GET" else "write", body=body, service=service)
        router.add_api_route(path, endpoint, methods=[method], status_code=status, operation_id=f"{area_name}__{name}",
                             include_in_schema=True, response_model=None)
        router.metas.append(meta)
        added.append(meta)

    read_perm = service.get_policy_name
    if "list" in ops:
        async def list_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            no_key(request)
            spec = from_query_string(request.query_params.multi_items())
            return await owned_uow(runtime.modules[module], ctx, service, lambda s: s.get_list(spec), commit=False)
        add("list", "GET", f"/{rt}", list_endpoint, status=200,
            permission=service.get_list_policy_name or read_perm, allowed_key=None, body=None)

    if "get" in ops:
        async def get_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            no_key(request)
            key = parse_key(service, request.path_params["id"])
            return await owned_uow(runtime.modules[module], ctx, service, lambda s: s.get(key), commit=False)
        add("get", "GET", f"/{rt}/{{id}}", get_endpoint, status=200, permission=read_perm, allowed_key=None,
            body=None)

    if "history" in ops:
        async def history_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            no_key(request)
            key = parse_key(service, request.path_params["id"])
            unknown = set(request.query_params) - {"after", "size"}
            if unknown:
                raise InvalidInput([((k,), "field.unknown", {}) for k in sorted(unknown)])
            after, size = page_args(request.query_params.get("after"), request.query_params.get("size"))
            return await owned_uow(runtime.modules[module], ctx, service,
                                   lambda s: s.history(key, after=after, size=size), commit=False)
        add("history", "GET", f"/{rt}/{{id}}/history", history_endpoint, status=200, permission=read_perm,
            allowed_key=None, body=None)

    if "reveal" in ops:
        async def reveal_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            no_key(request)  # a reveal is never keyed (contract §8.1)
            key = parse_key(service, request.path_params["id"])
            dto = parse_dto(RevealIn, await read_json_object(request, runtime.max_json_bytes))
            answer = await owned_uow(runtime.modules[module], ctx, service, lambda s: s.reveal(key, dto.field),
                                     commit=True)  # the reveal's audit row
            answer.headers["Cache-Control"] = "no-store"
            return answer
        add("reveal", "POST", f"/{rt}/{{id}}/reveal", reveal_endpoint, status=200, permission=read_perm,
            allowed_key=None, body=None)

    if "create" in ops:
        async def create_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            data = await read_json_object(request, runtime.max_json_bytes)
            _, reason = take_reserved(data, version=False, reason=True)
            if reason is not None:
                check_reason(reason)  # optional on create; when sent, 1–2000 characters
            dto = parse_dto(service.create_input, data)  # type: ignore[attr-defined]

            keyed = keyed_request(request, f"{area_name}__create", None, None, data)

            def location(result: Any) -> Mapping[str, str]:
                return {"Location": f"{runtime.api_prefix}/{rt}/{quote(key_text(result.id), safe='')}"}

            async def again(s: Any, stored: Stored) -> Any:
                await s.check_create_policy()
                return await s.get(parse_key(service, stored.result_ref or ""))
            return await owned_uow(runtime.modules[module], ctx, service, lambda s: s.create(dto), commit=True,
                                   status=201, headers=location,
                                   replay=Replay(keyed, again, _record_ref) if keyed else None)
        add("create", "POST", f"/{rt}", create_endpoint, status=201,
            permission=service.create_policy_name, allowed_key=None,  # type: ignore[attr-defined]
            body={"version": "none", "acks": "list", "reason": "optional"})

    if "update" in ops:
        async def update_endpoint(request: Request) -> Response:
            runtime, ctx = await context(request)
            key = parse_key(service, request.path_params["id"])
            data = await read_json_object(request, runtime.max_json_bytes)
            version, reason = take_reserved(data, version=True, reason=True)
            if reason is not None:
                check_reason(reason)
            dto = parse_dto(service.update_input, data)  # type: ignore[attr-defined]
            keyed = keyed_request(request, f"{area_name}__update", key_text(key), version, data)
            return await owned_uow(runtime.modules[module], ctx, service,
                                   lambda s: s.update(key, dto, version=version), commit=True,
                                   replay=Replay(keyed, _again_update(key), _record_ref) if keyed else None)
        add("update", "PATCH", f"/{rt}/{{id}}", update_endpoint, status=200,
            permission=service.update_policy_name, allowed_key="update",  # type: ignore[attr-defined]
            body={"version": "required", "acks": "list", "reason": "optional"})

    for op in ("deactivate", "reactivate"):
        if op not in ops:
            continue

        def lifecycle(op: str = op) -> Any:
            async def endpoint(request: Request) -> Response:
                runtime, ctx = await context(request)
                key = parse_key(service, request.path_params["id"])
                data = await read_json_object(request, runtime.max_json_bytes)
                version, reason = take_reserved(data, version=True, reason=True)
                if data:
                    raise InvalidInput([((k,), "field.unknown", {}) for k in data])
                keyed = keyed_request(request, f"{area_name}__{op}", key_text(key), version, data)
                return await owned_uow(runtime.modules[module], ctx, service,
                                       lambda s: getattr(s, op)(key, version=version, reason=reason), commit=True,
                                       replay=Replay(keyed, _again_update(key), _record_ref) if keyed else None)
            return endpoint
        add(op, "POST", f"/{rt}/{{id}}/{op}", lifecycle(), status=200,
            permission=service.update_policy_name, allowed_key=op,  # type: ignore[attr-defined]
            body={"version": "required", "acks": "list", "reason": "required"})

    for action in getattr(service, "actions", {}).values():
        def run(action: Any = action) -> Any:
            async def endpoint(request: Request) -> Response:
                runtime, ctx = await context(request)
                key = parse_key(service, request.path_params["id"])
                data = await read_json_object(request, runtime.max_json_bytes)
                version, reason = take_reserved(data, version=True, reason=True)
                if data:
                    raise InvalidInput([((k,), "field.unknown", {}) for k in data])
                name = "action__" + action.id.replace(".", "__")
                keyed = keyed_request(request, f"{area_name}__{name}", key_text(key), version, data)

                async def again(s: Any, stored: Stored) -> Any:
                    await s.authorize(action.permission, ref_type=rt, ref_id=str(key))
                    record = await s.get(key)
                    return ActionResultDto[service.get_output_dto](  # type: ignore[name-defined]
                        outcomes=stored.outcomes or [], record=record)
                return await owned_uow(runtime.modules[module], ctx, service,
                                       lambda s: s.run_action(action.id, key, version=version, reason=reason),
                                       commit=True, replay=Replay(keyed, again, _action_ref) if keyed else None)
            return endpoint
        add("action", "POST", f"/{rt}/{{id}}/actions/{action.id}", run(), status=200, permission=action.permission,
            allowed_key=action.id, body={"version": "required", "acks": "list", "reason": action.reason},
            name="action__" + action.id.replace(".", "__"))
    return added


def _record_ref(result: Any) -> tuple[str | None, Any]:
    return key_text(result.id), None


def _action_ref(result: Any) -> tuple[str | None, Any]:
    return key_text(result.record.id), [o.model_dump(mode="json", by_alias=True) for o in result.outcomes]


def _again_update(key: Any) -> Callable[[Any, Stored], Awaitable[Any]]:
    async def again(s: Any, stored: Stored) -> Any:
        await s.check_update_policy()
        return await s.get(key)
    return again


__all__ = ["HttpRuntime", "ModuleRuntime", "OPS", "PlatformRouter", "QuerySpecIn", "RouteMeta", "crud_routes",
           "include_api", "owned_uow", "parse_dto", "read_json_object", "take_reserved"]
