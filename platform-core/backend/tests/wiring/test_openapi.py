"""PR 3b: ``manage.py export-openapi`` runs without a database, is deterministic, and publishes the
``x-platform-*`` extensions of `catalog.category` (contract §12, stage-1 subset).

PR 4 (review of 2026-12-08): field kinds come from the column helpers (``code`` → CODE, ``name`` → TEXT, never
JSON) in the §13 vocabulary; every value a generator reads from an extension is a member of a published enum; the
write body schemas are the whole wire body, ``version`` included and required on PATCH; ``/app-config`` is an
operation of the document."""

from __future__ import annotations

import json

from ..conftest import db_url, run_manage

BAD_URL = "postgresql+asyncpg://nobody:x@127.0.0.1:1/none"


def export() -> dict:
    proc = run_manage("export-openapi", url=BAD_URL)  # no database is reachable at this URL
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_export_is_deterministic_and_needs_no_database():
    first, second = export(), export()
    assert first == second and first.endswith("\n")


def test_catalog_category_carries_the_platform_extensions():
    doc = json.loads(export())
    assert doc["x-platform-service"] == {"name": "platform", "prefix": "/api/v1", "compat": 1}
    assert {"key": "catalog.category.manage", "parent": None, "feature": None,
            "labelKey": "catalog.category.manage.label"} in doc["x-platform-permissions"]
    assert doc["x-platform-errors"]["record.stale_version"]["status"] == 409
    ops = {op["operationId"]: (path, method, op) for path, item in doc["paths"].items() for method, op in item.items()}
    assert set(ops) == {f"catalog__category__{n}" for n in
                        ("list", "get", "history", "create", "update", "deactivate", "reactivate")} \
        | {f"notes__category_note__{n}" for n in ("list", "get", "create", "update")} \
        | {f"requests__request__{n}" for n in ("list", "get", "history", "create", "update", "action__submit", "action__approve",
                                               "action__reject", "action__return_for_edit")} \
        | {f"sales__customer__{n}" for n in ("list", "get", "history", "reveal")} | {"platform__app_config__get"}
    path, method, update = ops["catalog__category__update"]
    assert (path, method) == ("/api/v1/catalog.category/{id}", "patch")
    assert update["x-platform-resource"] == "catalog.category"
    assert update["x-platform-op"] == {"op": "update", "name": "update", "ackTarget": None,
                                       "permission": "catalog.category.manage", "feature": None,
                                       "routeClass": "authenticated", "uow": "write", "idempotent": True,
                                       "background": False, "allowedKey": "update",
                                       "body": {"version": "required", "acks": "list", "reason": "optional"}}
    assert set(update["responses"]) >= {"200", "401", "403", "404", "409", "422"}
    # every write takes an optional Idempotency-Key; a read publishes none and is not idempotent
    key = {"name": "Idempotency-Key", "in": "header", "required": False,
           "schema": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,128}$"}}
    for op_id, (_, _, op) in ops.items():
        write = op["x-platform-op"]["uow"] == "write" and "x-platform-source" not in op and op_id != "platform__app_config__get" \
            and op["x-platform-op"]["op"] != "reveal"  # a reveal is never keyed (contract §8.1)
        assert (key in op["parameters"]) is write and op["x-platform-op"]["idempotent"] is write, op_id
    source = ops["catalog__category__list"][2]["x-platform-source"]
    assert source["defaultSort"] == [{"field": "code", "desc": False}] and "createdAt" in source["sort"]
    dto = doc["components"]["schemas"]["CategoryDto"]
    assert dto["x-platform-record"]["resource"] == "catalog.category"
    assert dto["x-platform-record"]["key"] == {"type": "uuid", "wire": "string"}
    assert dto["x-platform-record"]["permissions"] == {"read": "catalog.category.read",
                                                     "write": "catalog.category.manage", "delete": None}
    fields = dto["x-platform-fields"]
    assert fields["successorId"]["ref"] == "catalog.category" and fields["successorId"]["role"] == "key"
    assert fields["code"]["writable"] == {"create": True, "update": True} and fields["code"]["required"] is True
    assert "_allowed" in dto["properties"] and "createdByName" in dto["properties"]
    create = doc["components"]["schemas"]["CreateCategoryIn"]
    assert create["additionalProperties"] is False and set(create["properties"]) == {"code", "name", "_acks",
                                                                                     "_reason"}


FIELD_MEMBERS = {"name", "kind", "role", "labelKey", "helpKey", "required", "nullable", "maskable", "maxLength",
                 "precision", "enum", "ref", "currencyField", "unitField", "zoneField", "sensitivity", "reveal",
                 "list", "ops", "form", "writable", "system", "export", "history", "wire", "link", "blankToNull",
                 "percentScale", "extension"}  # contract §12.4 (deprecated, editableAfterLock: optional, A-4/A-6)


def test_field_kinds_come_from_the_column_definitions():
    doc = json.loads(export())
    fields = doc["components"]["schemas"]["CategoryDto"]["x-platform-fields"]
    kinds = {name: f["kind"] for name, f in fields.items()}
    assert kinds["code"] == "CODE" and kinds["name"] == "TEXT" and "JSON" not in kinds.values()
    assert (fields["code"]["maxLength"], fields["name"]["maxLength"]) == (64, 200)
    assert kinds["active"] == "BOOL" and kinds["createdAt"] == "INSTANT" and kinds["version"] == "INT"
    assert kinds["successorId"] == "REF" and fields["successorId"]["wire"] == "string"
    assert fields["code"]["form"] == {"on": ["create", "update"], "section": None, "widget": None,
                                      "editableWhen": None}
    assert fields["createdAt"]["form"] is None and fields["id"]["role"] == "key"
    for name, f in fields.items():
        assert set(f) == FIELD_MEMBERS, name


def test_every_extension_value_is_a_member_of_a_published_enum():
    doc = json.loads(export())
    schemas = doc["components"]["schemas"]
    enum = {name: set(schemas[name]["enum"]) for name in ("FieldKind", "Sensitivity", "FilterOp", "RecordKind",
                                                           "KeyType", "KeyWire", "OpName", "RouteClass",
                                                           "Severity", "ActorKind", "RefusalCode")}
    assert "CODE" in enum["FieldKind"] and enum["Severity"] == {"block", "reason_required", "confirm", "warn"}
    for name, schema in schemas.items():
        for f in schema.get("x-platform-fields", {}).values():
            assert f["kind"] in enum["FieldKind"] and f["sensitivity"] in enum["Sensitivity"], (name, f["name"])
            assert set(f["ops"]) <= enum["FilterOp"], (name, f["name"])
        if record := schema.get("x-platform-record"):
            assert record["kind"] in enum["RecordKind"]
            assert record["key"]["type"] in enum["KeyType"] and record["key"]["wire"] in enum["KeyWire"]
    for item in doc["paths"].values():
        for op in item.values():
            assert op["x-platform-op"]["op"] in enum["OpName"]
            assert op["x-platform-op"]["routeClass"] in enum["RouteClass"]
    assert schemas["AppConfigActorOut"]["properties"]["kind"] == {"$ref": "#/components/schemas/ActorKind"}


def test_write_bodies_are_the_whole_wire_body():
    doc = json.loads(export())
    schemas = doc["components"]["schemas"]
    ops = {op["operationId"]: op for item in doc["paths"].values() for op in item.values()}

    def body_of(op_id: str) -> dict:
        ref = ops[op_id]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        return schemas[ref.rsplit("/", 1)[1]]

    patch = body_of("catalog__category__update")
    assert patch["required"] == ["version"] and patch["additionalProperties"] is False
    assert patch["properties"]["version"] == {"type": "integer", "minimum": 1, "maximum": 9007199254740991}
    # NOT NULL columns: optional on PATCH but never null (null there is 422 field.required)
    assert patch["properties"]["code"]["type"] == "string" and "anyOf" not in patch["properties"]["code"]
    assert patch["properties"]["code"]["pattern"] == "^[A-Za-z0-9_.:-]+$"
    assert patch["properties"]["code"]["maxLength"] == 64 and patch["properties"]["name"]["maxLength"] == 200
    assert patch["properties"]["_reason"] == {"type": "string", "minLength": 1, "maxLength": 2000}
    create = body_of("catalog__category__create")
    assert create["required"] == ["code", "name"] and "version" not in create["properties"]
    life = body_of("catalog__category__deactivate")
    assert life["required"] == ["version", "_reason"] and set(life["properties"]) == {"version", "_reason", "_acks"}
    for op_id in ("catalog__category__create", "catalog__category__update", "catalog__category__deactivate"):
        body = ops[op_id]["x-platform-op"]["body"]
        props, required = body_of(op_id)["properties"], body_of(op_id)["required"]
        assert ("version" in props) == (body["version"] != "none") and ("version" in required) == \
            (body["version"] == "required"), op_id
        assert ("_reason" in props) == (body["reason"] != "none") and ("_reason" in required) == \
            (body["reason"] == "required"), op_id


def test_app_config_is_an_operation_of_the_document():
    doc = json.loads(export())
    op = doc["paths"]["/api/v1/app-config"]["get"]
    assert op["operationId"] == "platform__app_config__get" and op["x-platform-op"]["op"] == "app_config"
    assert op["x-platform-op"]["permission"] is None and op["x-platform-op"]["routeClass"] == "authenticated"
    out = doc["components"]["schemas"]["AppConfigOut"]
    assert set(out["required"]) == {"actor", "permissions", "features", "locale", "displayZone", "businessZone",
                                    "currencies", "preferences", "preferencesVersion", "settings"}


def test_the_api_prefix_comes_from_the_settings():
    # owner review of f92591c4: the generated client takes every path, the bootstrap read's included, from the
    # backend's api_prefix; a custom prefix moves all of them and nothing stays under /api/v1
    proc = run_manage("export-openapi", "--api-prefix", "/svc/platform/v7", url=BAD_URL)
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["x-platform-service"]["prefix"] == "/svc/platform/v7"
    assert doc["paths"] and all(p.startswith("/svc/platform/v7/") for p in doc["paths"])
    boot = [(p, o) for p, item in doc["paths"].items() for o in item.values() if o["x-platform-op"]["op"] == "app_config"]
    assert [p for p, _ in boot] == ["/svc/platform/v7/app-config"]
    bad = run_manage("export-openapi", "--api-prefix", "api/v1/", url=BAD_URL)
    assert bad.returncode != 0 and "--api-prefix" in bad.stderr


def test_a_column_without_a_known_kind_is_a_definition_error():
    import pytest
    from sqlalchemy import Column, LargeBinary, MetaData, Table

    from platform_core.http import field_kind
    col = Table("t", MetaData(), Column("blob", LargeBinary)).c.blob
    with pytest.raises(TypeError, match="field.kind_unknown"):
        field_kind(col)


def test_a_record_action_publishes_its_route_body_and_answer():
    doc = json.loads(export())
    op = doc["paths"]["/api/v1/requests.request/{id}/actions/reject"]["post"]
    assert op["operationId"] == "requests__request__action__reject"
    assert (op["x-platform-op"]["op"], op["x-platform-op"]["name"], op["x-platform-op"]["allowedKey"]) == \
        ("action", "action__reject", "reject")
    action = op["x-platform-action"]
    assert (action["id"], action["permission"], action["target"], action["requiresReason"], action["labelKey"]) == \
        ("reject", "requests.request.approve", "record", True, "requests.request.action.reject")
    schemas = doc["components"]["schemas"]

    def body(name: str) -> dict:
        ref = doc["paths"][f"/api/v1/requests.request/{{id}}/actions/{name}"]["post"]["requestBody"]
        return schemas[ref["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]]
    assert body("reject")["required"] == ["version", "_reason"] and body("approve")["required"] == ["version"]
    answer = schemas[op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]]
    assert set(answer["properties"]) == {"outcomes", "record", "job"}
    status = schemas["RequestDto"]["x-platform-fields"]["status"]
    assert status["kind"] == "ENUM" and status["writable"] == {"create": False, "update": False}
    assert status["enum"][0] == {"value": "draft", "labelKey": "requests.request.status.draft"}


def test_lines_are_described_with_their_root():
    schemas = json.loads(export())["components"]["schemas"]
    root, part = schemas["RequestDto"], schemas["RequestLineDto"]
    assert root["x-platform-record"]["parts"] == [{"field": "lines", "resource": "requests.request_line"}]
    assert "lines" not in root["x-platform-fields"]
    assert part["x-platform-record"]["kind"] == "PART"
    assert part["x-platform-record"]["parent"] == {"resource": "requests.request", "field": "requestId"}
    quantity = part["x-platform-fields"]["quantity"]
    assert (quantity["kind"], quantity["precision"], quantity["writable"]) == (
        "DECIMAL", [13, 3], {"create": True, "update": True})
    new, changed = schemas["CreateRequestLineIn"], schemas["UpdateRequestLineIn"]
    assert sorted(new["required"]) == ["_key", "description", "quantity", "unit"] and changed["required"] == ["id"]
    assert new["properties"]["quantity"]["pattern"] == r"^[0-9]{1,10}(\.[0-9]{1,3})?$"
    assert changed["properties"]["description"] == {"type": "string", "maxLength": 200, "title": "Description"}
    assert set(schemas["RequestLinesCreate"]["properties"]) == {"add"}
    assert set(schemas["RequestLinesPatch"]["properties"]) == {"add", "update", "remove"}
    for body in ("CreateRequestIn", "UpdateRequestIn"):  # absent or an object, never null
        assert "$ref" in schemas[body]["properties"]["lines"] and "lines" not in schemas[body]["required"]


def test_every_documented_operation_is_a_served_route():
    """The document and the router agree on each path and method: a client generated from it never sends the wrong one."""
    from starlette.routing import Match

    from apps import modules
    from platform_core.wiring import AppSettings, create_app
    app = create_app(AppSettings(database_url=BAD_URL, base_url="https://export.invalid"), modules())

    def served(path: str, method: str) -> bool:
        scope = {"type": "http", "path": path.replace("{id}", "x"), "method": method.upper(), "root_path": ""}
        return any(route.matches(scope)[0] is Match.FULL for route in app.routes)

    documented = [(path, method) for path, item in json.loads(export())["paths"].items() for method in item]
    assert [d for d in documented if not served(*d)] == []
    assert not served("/api/v1/requests.request/{id}/history", "post")  # the admission: a wrong method is seen


def test_a_personal_field_is_published_masked_with_its_reveal_key_and_reveal_is_a_keyless_post():
    doc = json.loads(export())
    fields = doc["components"]["schemas"]["CustomerDto"]["x-platform-fields"]
    assert {k: fields["email"][k] for k in ("sensitivity", "maskable", "reveal", "nullable")} == \
        {"sensitivity": "PERSONAL", "maskable": True, "reveal": "sales.customer.read", "nullable": True}
    assert fields["email"]["list"]["search"] is False and fields["email"]["list"]["sort"] is False
    assert {k: fields["name"][k] for k in ("sensitivity", "maskable", "reveal")} == \
        {"sensitivity": "NORMAL", "maskable": False, "reveal": None}  # the admission: a normal field stays normal
    # a computed fact is published like a column: its kind, sortable, filterable with ranges, never writable
    assert fields["orderCount"]["kind"] == "INT" and fields["orderCount"]["list"]["sort"] is True
    assert fields["orderCount"]["ops"] == ["=", "!=", "<", "<=", ">", ">=", "between", "empty"]
    assert fields["netSpent"]["kind"] == "DECIMAL" and fields["lastOrderAt"]["kind"] == "INSTANT"
    assert fields["orderCount"]["writable"] == {"create": False, "update": False}
    reveal = doc["paths"]["/api/v1/sales.customer/{id}/reveal"]["post"]
    assert reveal["x-platform-op"]["idempotent"] is False
    assert [p["name"] for p in reveal["parameters"]] == ["id"]
    assert reveal["requestBody"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/RevealIn"}
    assert reveal["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/RevealOut"}
    assert set(reveal["responses"]) >= {"401", "403", "404", "422"}


def test_the_wiring_report_names_each_modules_records_policy_filters_and_hooks():
    """check_app: what each module's unit of work runs. No module is Scoped yet (row scope rules wait for the owner),
    so none names a policy; every one runs the data filters, the scope filter and the write guard."""
    from apps import modules
    from platform_core.wiring import AppSettings, check_app, create_app
    report = {r["module"]: r for r in check_app(create_app(AppSettings(database_url=db_url(), base_url="https://x.test"),
                                                           modules()))}
    assert sorted(report) == ["catalog", "notes", "requests", "sales"]
    for r in report.values():
        assert (r["scoped"], r["scope_policy"]) == ([], None)
        assert r["filters"][:2] == ["platform.data_filters", "platform.scope"] and "platform.soft_delete" in r["filters"]
        assert {"platform.scope_write", "platform.scope_backstop", "platform.soft_delete_guard",
                "platform.audit_writer"} <= set(r["hooks"])
