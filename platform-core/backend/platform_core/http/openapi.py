"""The OpenAPI document with ``x-platform-*`` extensions (contract §12), stage-1 subset, built from the routes'
``RouteMeta``, the services' models and the entities' column definitions only: no database, deterministic
(``export-openapi``).

Written now: document ``x-platform-service``, ``x-platform-permissions``, ``x-platform-errors``; operation
``x-platform-resource``, ``x-platform-op``, ``x-platform-source`` (list); schema ``x-platform-record`` (on the
``get`` answer) and ``x-platform-fields`` (on output schemas, every member of contract §12.4 with its stage-1
value); operation ``x-platform-action`` (record actions); the §13 enum components. Placeholders, features and
FieldSets arrive with their stages.

One source per fact. A field's ``kind`` is the kind its column helper declared (``column.info["kind"]``, the
same ``FieldKind`` the backend uses); a request body's limits are ``column_constraints`` of the column, which the
service also enforces; a write body schema is the whole wire body: the DTO's members **and** the reserved members
of ``x-platform-op.body`` (``version``, ``_acks``, ``_reason``), so a generated request type without a required
``version`` does not type-check.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from pydantic.json_schema import models_json_schema
from sqlalchemy import Integer, TypeDecorator, inspect

from platform_core.data import column_constraints, field_kind, is_masked
from platform_core.kernel import Severity
from platform_core.query import (COUNT_CAP, DEFAULT_PAGE_SIZE, MAX_FILTERS, MAX_IN, MAX_OFFSET, MAX_PAGE_SIZE, MAX_Q,
                                 MAX_SORT)
from platform_core.records import OPS, FieldKind, RecordKind, Sensitivity, wire_name
from platform_core.services import (LINES, REFUSAL_CODES, SYSTEM_FIELDS, ActionResultDto, ChangeSetOut, PagedResultDto,
                                    RevealIn, RevealOut)

from .problems import ERRORS
from .routes import RouteMeta

REF = "#/components/schemas/{model}"
JS_MAX = 9007199254740991
MAX_REASON = 2000
PROBLEM_STATUSES = {"list": (401, 403, 422), "get": (401, 403, 404), "create": (401, 403, 409, 413, 415, 422),
                    "update": (401, 403, 404, 409, 413, 415, 422), "deactivate": (401, 403, 404, 409, 413, 415, 422),
                    "reactivate": (401, 403, 404, 409, 413, 415, 422),
                    "action": (401, 403, 404, 409, 413, 415, 422), "history": (401, 403, 404, 422),
                    "reveal": (401, 403, 404, 413, 415, 422)}
AUDIT = {"created_at", "created_by", "created_by_name", "updated_at", "updated_by", "updated_by_name"}
ENVELOPE_ATTRS = ("allowed", "refusals", "masked", "refs", "warnings")

FILTER_OPS = ("=", "!=", "<", "<=", ">", ">=", "between", "in", "not_in", "empty", "child_of")
# Contract §13. A value added to an enum that appears in a response is breaking (§8.6), RefusalCode excepted.
ENUMS: dict[str, list[str]] = {
    "Severity": [s.value for s in Severity],
    "RecordKind": [k.value for k in RecordKind],
    "FieldKind": [k.value for k in FieldKind],
    "Sensitivity": [s.value for s in Sensitivity],
    "FilterOp": list(FILTER_OPS),
    "RefusalCode": list(REFUSAL_CODES),
    "ActionTarget": ["record", "bulk", "list"],
    "ActionKind": ["edge", "decide", "custom", "lifecycle"],
    "ActorKind": ["user", "service"],
    "OpName": ["list", "query", "get", "create", "update", "delete", "deactivate", "reactivate", "reveal", "export",
               "action", "custom", "history", "activity", "transitions", "related", "attachments",
               "attachment_add", "attachment_get", "attachment_remove", "print", "approval", "app_config",
               "job_get", "jobs", "job_outcomes", "job_cancel", "file_get", "work", "work_claim", "import_upload",
               "imports", "import_get", "import_rows", "import_commit", "report_run", "metric_get", "badges"],
    "RouteClass": ["authenticated", "public", "signature"],
    "KeyType": ["int", "uuid", "str", "composite"],
    "KeyWire": ["number", "string", "object"],
}
assert set(FILTER_OPS) == set(OPS), "FilterOp must list exactly the criteria operators"

PROBLEM_SCHEMA = {
    "type": "object", "required": ["type", "title", "status", "detail", "instance", "code", "correlationId",
                                   "errors", "findings"],
    "properties": {"type": {"type": "string"}, "title": {"type": "string"}, "status": {"type": "integer"},
                   "detail": {"type": ["string", "null"]}, "instance": {"type": ["string", "null"]},
                   "code": {"type": "string"}, "correlationId": {"type": "string"},
                   "errors": {"type": "array", "maxItems": 50, "items": {"$ref": "#/components/schemas/FieldError"}},
                   "findings": {"type": "array", "items": {"$ref": "#/components/schemas/FindingOut"}}}}
FIELD_ERROR_SCHEMA = {"type": "object", "required": ["loc", "code", "params"],
                      "properties": {"loc": {"type": "array", "items": {"type": ["string", "integer"]}},
                                     "code": {"type": "string"}, "params": {"type": "object"}}}
FINDING_SCHEMA = {"type": "object", "required": ["code", "severity", "params", "field", "key", "ack"],
                  "properties": {"code": {"type": "string"}, "severity": {"$ref": REF.format(model="Severity")},
                                 "params": {"type": "object"}, "field": {"type": ["string", "null"]},
                                 "key": {"type": ["string", "null"]}, "ack": {"type": ["string", "null"]}}}

def _wire(column: Any) -> str:
    t = column.type.impl_instance if isinstance(column.type, TypeDecorator) else column.type
    return "number" if isinstance(t, Integer) else "string"


def _line_source(service: Any) -> Any:
    """A root's lines in the shape the helpers below read. A PART has no list, so nothing sorts or filters."""
    m = service.line_model
    return SimpleNamespace(entity=m.entity, resource=m.resource, create_input=m.create_input, update_input=m.update_input,
                           key_type=UUID, line_model=None, sortable=(), filterable={}, searchable=())


def _line_models(service: Any) -> Iterable[Any]:
    if getattr(service, "line_model", None) is not None:
        yield service.line_model


def _fields(service: Any, dto: type) -> dict[str, Any]:
    """``x-platform-fields`` of an output DTO (contract §12.4), from the entity's columns and the service."""
    columns = inspect(service.entity).columns
    create = getattr(service, "create_input", None)
    update = getattr(service, "update_input", None)
    out: dict[str, Any] = {}
    for name in dto.model_fields:
        if name in ENVELOPE_ATTRS or (name == LINES and service.line_model is not None):
            continue  # `parts` describes the lines (contract §12.4)
        col = columns.get(name)
        kind = field_kind(col) if col is not None else FieldKind.TEXT
        masked = col is not None and is_masked(col)
        is_key = name == "id"
        role = "key" if is_key or kind is FieldKind.REF else \
            "version" if name == "version" else "audit" if name in AUDIT else None
        filter_ops = service.filterable.get(name)
        # a line's `id` in an update names the line; it is never a value the user writes
        writable = {"create": bool(create and name in create.model_fields and not is_key),
                    "update": bool(update and name in update.model_fields and not is_key)}
        on = [w for w in ("create", "update") if writable[w]]
        out[wire_name(name)] = {
            "name": wire_name(name),
            "kind": kind.value,
            "role": role,
            "labelKey": f"{service.resource}.{name}",
            "helpKey": None,
            "required": bool(create and name in create.model_fields and create.model_fields[name].is_required()),
            # a masked value arrives as null (contract X-14)
            "nullable": masked or (bool(getattr(col, "nullable", True)) if col is not None else True),
            "maskable": masked,
            "maxLength": column_constraints(col).get("maxLength") if col is not None else None,
            "precision": list(col.info["decimal"]) if col is not None and "decimal" in col.info else None,
            "enum": [{"value": v, "labelKey": f"{service.resource}.{name}.{v}"} for v in col.info["enum"]]
            if col is not None and "enum" in col.info else None,
            "ref": col.info.get("ref") if col is not None else None,
            "currencyField": None, "unitField": None, "zoneField": None,
            "sensitivity": col.info["sensitivity"] if masked else Sensitivity.NORMAL.value,
            "reveal": col.info.get("reveal") if masked else None,
            "list": {"sort": name in service.sortable, "filter": filter_ops is not None,
                     "search": name in service.searchable, "group": False, "total": False, "visible": True},
            "ops": [op for op in FILTER_OPS if op in (filter_ops or ())],
            "form": {"on": on, "section": None, "widget": None, "editableWhen": None} if on else None,
            "writable": writable,
            "system": name in SYSTEM_FIELDS or name in AUDIT,
            "export": True,
            "history": not (is_key or name in AUDIT or name == "version"),
            "wire": _wire(col) if col is not None and (is_key or kind in (FieldKind.INT, FieldKind.REF)) else None,
            "link": None,
            "blankToNull": False,
            "percentScale": None,
            "extension": False,
        }
    return out


def _record(service: Any) -> dict[str, Any]:
    spec = service.entity.__record_spec__
    key_type = {"uuid": "uuid", "int": "int", "str": "str"}[service.key_type.__name__.lower()]
    title = spec.get("title_field")
    parent = {"resource": spec["parent"], "field": wire_name(spec["parent_key"])} if spec.get("parent") else None
    return {"resource": spec["key"], "kind": RecordKind(spec["kind"]).value,
            "key": {"type": key_type, "wire": "string" if key_type in ("uuid", "str") else "number"},
            "labelKey": spec["label"], "labelPluralKey": f"{spec['key']}.label_plural",
            "titleField": wire_name(title) if title else None, "numberField": None, "statusFields": [],
            "permissions": {"read": spec["read"], "write": spec.get("write"), "delete": spec.get("delete")},
            "feature": None, "capabilities": [], "parent": parent,
            "parts": [{"field": LINES, "resource": m.resource} for m in _line_models(service)], "machines": [], "gates": [],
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
        return {"type": "integer", "minimum": 1, "maximum": JS_MAX}
    return {"type": "string"}


def _string_branch(prop: dict[str, Any]) -> dict[str, Any] | None:
    if prop.get("type") == "string":
        return prop
    for branch in prop.get("anyOf", ()):
        if branch.get("type") == "string":
            return branch
    return None


def limited_schema(entity: Any, model: type | None, base: Mapping[str, Any]) -> dict[str, Any]:
    """An input DTO's schema with its columns' limits; a member that does not take null is published without it."""
    schema = copy.deepcopy(dict(base))
    props: dict[str, Any] = schema.setdefault("properties", {})
    columns = inspect(entity).columns
    for name, info in (model.model_fields.items() if model else ()):  # type: ignore[attr-defined]
        wire = info.alias or wire_name(name)
        col, prop = columns.get(name), props.get(wire)
        if prop is None or (col is None and name != LINES):
            continue
        if "anyOf" in prop and (col is None or not col.nullable):
            branch = _string_branch(prop) or prop["anyOf"][0]
            prop = {k: v for k, v in prop.items() if k not in ("anyOf", "default")} | branch
            props[wire] = prop
        target = _string_branch(prop)
        if target is not None and col is not None:
            target.update(column_constraints(col))
    return schema


def body_schema(service: Any, model: type | None, base: Mapping[str, Any] | None,
                body: Mapping[str, str]) -> dict[str, Any]:
    """The whole wire body of a write (contract §7): the DTO's members with their columns' limits, a member of a
    NOT NULL column published without ``null`` (``null`` there is 422 ``field.required``), and the reserved
    members ``x-platform-op.body`` names. ``additionalProperties: false`` as the server refuses unknown members."""
    schema = limited_schema(service.entity, model, base) if base else {"type": "object", "properties": {}}
    props: dict[str, Any] = schema["properties"]
    required = list(schema.get("required", []))
    if body.get("version", "none") != "none":
        props["version"] = {"type": "integer", "minimum": 1, "maximum": JS_MAX}
        if body["version"] == "required":
            required.append("version")
    if body.get("acks", "none") == "list":
        props["_acks"] = {"type": "array", "items": {"type": "string"}}
    if body.get("reason", "none") != "none":
        props["_reason"] = {"type": "string", "minLength": 1, "maxLength": MAX_REASON}
        if body["reason"] == "required":
            required.append("_reason")
    schema["required"] = required
    schema["additionalProperties"] = False
    return schema


# contract §8.1: optional on every write of a service with idempotency; one key per user intent, 24 h
IDEMPOTENCY_PARAM = {"name": "Idempotency-Key", "in": "header", "required": False,
                     "schema": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,128}$"}}

HISTORY_PARAMS = [
    {"name": "after", "in": "query", "required": False, "schema": {"type": "string", "pattern": "^[1-9][0-9]*$"}},
    {"name": "size", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maximum": 100}},
]

LIST_PARAMS = [
    {"name": "q", "in": "query", "required": False, "schema": {"type": "string", "maxLength": MAX_Q}},
    {"name": "filter", "in": "query", "required": False, "style": "form", "explode": True,
     "schema": {"type": "array", "items": {"type": "string"}}},
    {"name": "sort", "in": "query", "required": False, "schema": {"type": "string"}},
    {"name": "page", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1}},
    {"name": "size", "in": "query", "required": False,
     "schema": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE}},
]


def _problems(statuses: Iterable[int]) -> dict[str, Any]:
    return {str(status): {"description": "Problem", "content": {
        "application/problem+json": {"schema": {"$ref": REF.format(model="Problem")}}}} for status in statuses}


def _op_meta(m: RouteMeta) -> dict[str, Any]:
    return {"op": m.op, "name": m.name, "ackTarget": None, "permission": m.permission, "feature": None,
            "routeClass": "authenticated", "uow": m.uow,
            "idempotent": m.service is not None and m.uow == "write" and m.op != "reveal", "background": False,
            "allowedKey": m.allowed_key, "body": dict(m.body) if m.body else None}


def _action_meta(m: RouteMeta) -> dict[str, Any]:
    action = m.service.actions[m.allowed_key]  # type: ignore[union-attr]
    return {"id": action.id, "labelKey": f"{m.resource}.action.{action.id}", "permission": action.permission,
            "target": "record", "kind": "custom", "requiresReason": action.reason == "required", "confirmCode": None,
            "longRunning": False, "inlineMax": 1, "bulk": None, "scopeAction": action.id, "input": None, "edge": None}


def build_openapi(metas: Sequence[RouteMeta], *, service_name: str, api_prefix: str, compat: int,
                  permissions: Iterable[Any], title: str = "platform", version: str = "1") -> dict[str, Any]:
    services: list[Any] = []
    for m in metas:
        if m.service is not None and m.service not in services:
            services.append(m.service)
    models: list[tuple[type, str]] = []
    for s in services:
        models.append((s.get_output_dto, "serialization"))
        models.append((PagedResultDto[s.get_list_output_dto], "serialization"))
        if getattr(s, "actions", None):
            models.append((ActionResultDto[s.get_output_dto], "serialization"))
        for attr in ("create_input", "update_input"):
            if hasattr(s, attr):
                models.append((getattr(s, attr), "validation"))
    if any(m.op == "history" for m in metas):
        models.append((PagedResultDto[ChangeSetOut], "serialization"))
    if any(m.op == "reveal" for m in metas):
        models.extend(((RevealIn, "validation"), (RevealOut, "serialization")))
    models.extend((m.answer, "serialization") for m in metas if m.service is None and m.answer is not None)
    keys_map, defs = models_json_schema(models, ref_template=REF, by_alias=True)
    schemas: dict[str, Any] = dict(defs.get("$defs", {}))
    schemas.update(Problem=PROBLEM_SCHEMA, FieldError=FIELD_ERROR_SCHEMA, FindingOut=FINDING_SCHEMA)
    schemas.update({name: {"type": "string", "enum": values} for name, values in ENUMS.items()})
    if "AppConfigActorOut" in schemas:
        schemas["AppConfigActorOut"]["properties"]["kind"] = {"$ref": REF.format(model="ActorKind")}

    def ref_of(model: type, mode: str) -> dict[str, Any]:
        return keys_map[(model, mode)]

    def name_of(model: type, mode: str) -> str:
        return ref_of(model, mode)["$ref"].rsplit("/", 1)[1]

    body_names: dict[tuple[Any, str], str] = {}
    for m in metas:
        s = m.service
        if s is None or m.body is None:
            continue
        model = {"create": getattr(s, "create_input", None), "update": getattr(s, "update_input", None)}.get(m.op)
        if model is not None:
            name = name_of(model, "validation")
            schemas[name] = body_schema(s, model, schemas[name], m.body)
        else:  # lifecycle and record actions: reserved members only
            name = "LifecycleIn" if m.body["reason"] == "required" else "ActionIn"
            schemas[name] = body_schema(s, None, None, m.body)
        body_names[(s, m.name)] = name
        if m.op == "create":
            for line in _line_models(s):
                for part_input in (line.create_input, line.update_input):
                    part = part_input.__name__
                    schemas[part] = limited_schema(line.entity, part_input, schemas[part])

    for s in services:
        for line in _line_models(s):
            schemas[line.output_dto.__name__].update(
                {"x-platform-record": _record(_line_source(s)), "x-platform-fields": _fields(_line_source(s), line.output_dto)})
        name = name_of(s.get_output_dto, "serialization")
        schemas[name]["x-platform-record"] = _record(s)
        schemas[name]["x-platform-fields"] = _fields(s, s.get_output_dto)

    paths: dict[str, Any] = {}
    for m in metas:
        s = m.service
        if s is None:
            op = {"operationId": m.operation_id, "tags": [m.resource], "x-platform-resource": m.resource,
                  "x-platform-op": _op_meta(m), "parameters": [],
                  "responses": {"200": {"description": "OK", "content": {"application/json": {
                      "schema": ref_of(m.answer, "serialization")}}}, **_problems(m.problems)}}
            paths.setdefault(f"{api_prefix}{m.path}", {})[m.method or "get"] = op
            continue
        path = f"{api_prefix}/{m.resource}" + ("" if m.op in ("list", "create") else "/{id}") + \
            (f"/{m.op}" if m.op in ("deactivate", "reactivate", "history", "reveal") else "") + \
            (f"/actions/{m.allowed_key}" if m.op == "action" else "")
        method = {"list": "get", "get": "get", "create": "post", "update": "patch", "history": "get"}.get(m.op, "post")
        dto_ref = ref_of(s.get_output_dto, "serialization")
        op = {"operationId": f"{m.resource.replace('.', '__')}__{m.name}", "tags": [m.resource],
              "x-platform-resource": m.resource, "x-platform-op": _op_meta(m), "parameters": [], "responses": {}}
        if m.op not in ("list", "create"):
            op["parameters"].append({"name": "id", "in": "path", "required": True, "schema": _key_schema(s)})
        if m.uow == "write" and m.op != "reveal":  # a reveal is never keyed (contract §8.1)
            op["parameters"].append(IDEMPOTENCY_PARAM)
        if m.op == "history":
            op["parameters"].extend(HISTORY_PARAMS)
            op["responses"]["200"] = {"description": "OK", "content": {"application/json": {
                "schema": ref_of(PagedResultDto[ChangeSetOut], "serialization")}}}
        elif m.op == "reveal":
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": ref_of(RevealIn, "validation")}}}
            op["responses"]["200"] = {"description": "OK", "content": {"application/json": {
                "schema": ref_of(RevealOut, "serialization")}}}
        elif m.op == "list":
            op["parameters"].extend(LIST_PARAMS)
            paged = ref_of(PagedResultDto[s.get_list_output_dto], "serialization")
            op["x-platform-source"] = _source(s, dto_ref["$ref"].rsplit("/", 1)[1])
            op["responses"]["200"] = {"description": "OK", "content": {"application/json": {"schema": paged}}}
        else:
            code = "201" if m.op == "create" else "200"
            answer = dto_ref
            if m.op == "action":
                op["x-platform-action"] = _action_meta(m)
                answer = ref_of(ActionResultDto[s.get_output_dto], "serialization")
            op["responses"][code] = {"description": "OK", "content": {"application/json": {"schema": answer}}}
        if (s, m.name) in body_names:
            op["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": {"$ref": REF.format(model=body_names[(s, m.name)])}}}}
        op["responses"].update(_problems(PROBLEM_STATUSES[m.op]))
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
