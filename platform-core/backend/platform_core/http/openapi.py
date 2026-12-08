"""The OpenAPI document with ``x-platform-*`` extensions (contract §12), stage-1 subset, built from the routes'
``RouteMeta`` and the services' models only: no database, deterministic (``export-openapi``).

Written now: document ``x-platform-service``, ``x-platform-permissions``, ``x-platform-errors``; operation
``x-platform-resource``, ``x-platform-op``, ``x-platform-source`` (list); schema ``x-platform-record`` (on the
``get`` answer) and ``x-platform-fields`` (on output schemas). Placeholders, features, actions and FieldSets
arrive with their stages.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic.json_schema import models_json_schema
from sqlalchemy import Boolean, DateTime, Integer, String, Uuid, inspect

from platform_core.query import (COUNT_CAP, DEFAULT_PAGE_SIZE, MAX_FILTERS, MAX_IN, MAX_OFFSET, MAX_PAGE_SIZE, MAX_Q,
                                 MAX_SORT)
from platform_core.records import FieldKind, wire_name
from platform_core.services import SYSTEM_FIELDS, PagedResultDto

from .problems import ERRORS
from .routes import RouteMeta

REF = "#/components/schemas/{model}"
PROBLEM_STATUSES = {"list": (401, 403, 422), "get": (401, 403, 404), "create": (401, 403, 409, 413, 415, 422),
                    "update": (401, 403, 404, 409, 413, 415, 422), "deactivate": (401, 403, 404, 409, 422),
                    "reactivate": (401, 403, 404, 409, 422)}
AUDIT = {"created_at", "created_by", "created_by_name", "updated_at", "updated_by", "updated_by_name"}

PROBLEM_SCHEMA = {
    "type": "object", "required": ["type", "title", "status", "detail", "instance", "code", "correlationId",
                                   "errors", "findings"],
    "properties": {"type": {"type": "string"}, "title": {"type": "string"}, "status": {"type": "integer"},
                   "detail": {"type": ["string", "null"]}, "instance": {"type": ["string", "null"]},
                   "code": {"type": "string"}, "correlationId": {"type": "string"},
                   "errors": {"type": "array", "maxItems": 50, "items": {"$ref": "#/components/schemas/FieldError"}},
                   "findings": {"type": "array", "items": {"type": "object"}}}}
FIELD_ERROR_SCHEMA = {"type": "object", "required": ["loc", "code", "params"],
                      "properties": {"loc": {"type": "array", "items": {"type": ["string", "integer"]}},
                                     "code": {"type": "string"}, "params": {"type": "object"}}}
LIFECYCLE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["version", "_reason"],
                    "properties": {"version": {"type": "integer", "minimum": 1},
                                   "_reason": {"type": "string", "minLength": 1, "maxLength": 2000},
                                   "_acks": {"type": "array", "items": {"type": "string"}}}}


def _kind(column: Any) -> str:
    if column.foreign_keys or column.info.get("kind") == "ref":
        return FieldKind.REF.value
    t = column.type
    for typ, kind in ((Boolean, FieldKind.BOOL), (DateTime, FieldKind.INSTANT), (Integer, FieldKind.INT),
                      (String, FieldKind.TEXT), (Uuid, FieldKind.TEXT)):
        if isinstance(t, typ):
            return kind.value
    return FieldKind.JSON.value


def _fields(service: Any, dto: type) -> dict[str, Any]:
    """``x-platform-fields`` of an output DTO (contract §12.4), from the entity's columns and the service."""
    columns = inspect(service.entity).columns
    create = getattr(service, "create_input", None)
    update = getattr(service, "update_input", None)
    out: dict[str, Any] = {}
    for name in dto.model_fields:
        if name in ("allowed", "refusals", "masked", "refs", "warnings"):
            continue
        col = columns.get(name)
        role = "key" if name == "id" or (col is not None and col.foreign_keys) else \
            "version" if name == "version" else "audit" if name in AUDIT else None
        filter_ops = service.filterable.get(name)
        out[wire_name(name)] = {
            "name": wire_name(name),
            "kind": _kind(col) if col is not None else FieldKind.TEXT.value,
            "role": role,
            "labelKey": f"{service.resource}.{name}",
            "helpKey": None,
            "required": bool(create and name in create.model_fields and create.model_fields[name].is_required()),
            "nullable": bool(col.nullable) if col is not None else True,
            "maskable": False,
            "maxLength": getattr(col.type, "length", None) if col is not None else None,
            "ref": col.info.get("ref") if col is not None else None,
            "sensitivity": "normal",
            "reveal": None,
            "list": {"sort": name in service.sortable, "filter": filter_ops is not None,
                     "search": name in service.searchable, "group": False, "total": False, "visible": True},
            "ops": sorted(filter_ops or ()),
            "writable": {"create": bool(create and name in create.model_fields),
                         "update": bool(update and name in update.model_fields)},
            "system": name in SYSTEM_FIELDS or name in AUDIT,
        }
    return out


def _record(service: Any) -> dict[str, Any]:
    spec = service.entity.__record_spec__
    key_type = service.key_type.__name__.lower()
    key_type = "uuid" if key_type == "uuid" else key_type
    title = spec.get("title_field")
    return {"resource": spec["key"], "kind": str(spec["kind"].value).upper(),
            "key": {"type": key_type, "wire": "string" if key_type in ("uuid", "str") else "number"},
            "labelKey": spec["label"], "labelPluralKey": f"{spec['key']}.label_plural",
            "titleField": wire_name(title) if title else None, "numberField": None, "statusFields": [],
            "permissions": {"read": spec["read"], "write": spec.get("write"), "delete": spec.get("delete")},
            "feature": None, "capabilities": [], "parent": None, "parts": [], "machines": [], "gates": [],
            "attachable": None}


def _source(service: Any, dto_name: str) -> dict[str, Any]:
    return {"fields": {"$ref": REF.format(model=dto_name)}, "sort": sorted(wire_name(a) for a in service.sortable),
            "filter": sorted(wire_name(a) for a in service.filterable), "search": bool(service.searchable),
            "group": [], "total": [], "keyset": False, "offset": True,
            "limits": {"maxFilters": MAX_FILTERS, "maxIn": MAX_IN, "maxSort": MAX_SORT, "maxQ": MAX_Q,
                       "maxOffset": MAX_OFFSET, "countCap": COUNT_CAP, "pageSizes": [25, 50, 100, 200],
                       "defaultPageSize": DEFAULT_PAGE_SIZE, "maxPageSize": MAX_PAGE_SIZE},
            "defaultSort": [{"field": wire_name(a), "desc": d} for a, d in service.default_sort], "presets": []}


def _key_schema(service: Any) -> dict[str, Any]:
    name = service.key_type.__name__.lower()
    if name == "uuid":
        return {"type": "string", "format": "uuid"}
    if name == "int":
        return {"type": "integer", "minimum": 1, "maximum": 9007199254740991}
    return {"type": "string"}


LIST_PARAMS = [
    {"name": "q", "in": "query", "required": False, "schema": {"type": "string", "maxLength": MAX_Q}},
    {"name": "filter", "in": "query", "required": False, "style": "form", "explode": True,
     "schema": {"type": "array", "items": {"type": "string"}}},
    {"name": "sort", "in": "query", "required": False, "schema": {"type": "string"}},
    {"name": "page", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1}},
    {"name": "size", "in": "query", "required": False,
     "schema": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE}},
]


def build_openapi(metas: Sequence[RouteMeta], *, service_name: str, api_prefix: str, compat: int,
                  permissions: Iterable[Any], title: str = "platform", version: str = "1") -> dict[str, Any]:
    services = []
    for m in metas:
        if m.service not in services:
            services.append(m.service)
    models: list[tuple[type, str]] = []
    for s in services:
        models.append((s.get_output_dto, "serialization"))
        models.append((PagedResultDto[s.get_list_output_dto], "serialization"))
        for attr in ("create_input", "update_input"):
            if hasattr(s, attr):
                models.append((getattr(s, attr), "validation"))
    keys_map, defs = models_json_schema(models, ref_template=REF, by_alias=True)
    schemas: dict[str, Any] = dict(defs.get("$defs", {}))
    schemas.update(Problem=PROBLEM_SCHEMA, FieldError=FIELD_ERROR_SCHEMA, LifecycleIn=LIFECYCLE_SCHEMA)

    def ref_of(model: type, mode: str) -> dict[str, Any]:
        return keys_map[(model, mode)]

    for s in services:
        name = ref_of(s.get_output_dto, "serialization")["$ref"].rsplit("/", 1)[1]
        schemas[name]["x-platform-record"] = _record(s)
        schemas[name]["x-platform-fields"] = _fields(s, s.get_output_dto)

    paths: dict[str, Any] = {}
    for m in metas:
        s = m.service
        path = f"{api_prefix}/{m.resource}" + ("" if m.op in ("list", "create") else "/{id}") + \
            (f"/{m.op}" if m.op in ("deactivate", "reactivate") else "")
        method = {"list": "get", "get": "get", "create": "post", "update": "patch"}.get(m.op, "post")
        dto_ref = ref_of(s.get_output_dto, "serialization")
        op: dict[str, Any] = {
            "operationId": f"{m.resource.replace('.', '__')}__{m.name}",
            "tags": [m.resource],
            "x-platform-resource": m.resource,
            "x-platform-op": {"op": m.op, "name": m.name, "ackTarget": None, "permission": m.permission,
                              "feature": None, "routeClass": "authenticated", "uow": m.uow, "idempotent": False,
                              "background": False, "allowedKey": m.allowed_key,
                              "body": dict(m.body) if m.body else None},
            "parameters": [],
            "responses": {},
        }
        if m.op not in ("list", "create"):
            op["parameters"].append({"name": "id", "in": "path", "required": True, "schema": _key_schema(s)})
        if m.op == "list":
            op["parameters"].extend(LIST_PARAMS)
            paged = ref_of(PagedResultDto[s.get_list_output_dto], "serialization")
            op["x-platform-source"] = _source(s, dto_ref["$ref"].rsplit("/", 1)[1])
            op["responses"]["200"] = {"description": "OK", "content": {"application/json": {"schema": paged}}}
        else:
            code = "201" if m.op == "create" else "200"
            op["responses"][code] = {"description": "OK", "content": {"application/json": {"schema": dto_ref}}}
        body_ref = {"create": ("create_input", "validation"), "update": ("update_input", "validation")}.get(m.op)
        if body_ref:
            op["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": ref_of(getattr(s, body_ref[0]), body_ref[1])}}}
        elif m.op in ("deactivate", "reactivate"):
            op["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": {"$ref": REF.format(model="LifecycleIn")}}}}
        for status in PROBLEM_STATUSES[m.op]:
            op["responses"][str(status)] = {"description": "Problem", "content": {
                "application/problem+json": {"schema": {"$ref": REF.format(model="Problem")}}}}
        paths.setdefault(path, {})[method] = op

    return {
        "openapi": "3.1.0",
        "info": {"title": title, "version": version},
        "paths": paths,
        "components": {"schemas": schemas},
        "x-platform-service": {"name": service_name, "prefix": api_prefix, "compat": compat},
        "x-platform-permissions": [{"key": p.key, "parent": p.parent, "feature": None, "labelKey": p.label_key}
                                   for p in sorted(permissions, key=lambda p: p.key)],
        "x-platform-errors": {code: {"status": status, "title": title} for code, (status, title) in
                              sorted(ERRORS.items())},
    }


def openapi_json(doc: Mapping[str, Any]) -> str:
    """Deterministic text: sorted keys, two-space indent, a final newline."""
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
