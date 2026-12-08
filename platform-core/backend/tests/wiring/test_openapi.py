"""PR 3b: ``manage.py export-openapi`` runs without a database, is deterministic, and publishes the
``x-platform-*`` extensions of `catalog.category` (contract §12, stage-1 subset)."""

from __future__ import annotations

import json

from ..conftest import run_manage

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
                        ("list", "get", "create", "update", "deactivate", "reactivate")}
    path, method, update = ops["catalog__category__update"]
    assert (path, method) == ("/api/v1/catalog.category/{id}", "patch")
    assert update["x-platform-resource"] == "catalog.category"
    assert update["x-platform-op"] == {"op": "update", "name": "update", "ackTarget": None,
                                       "permission": "catalog.category.manage", "feature": None,
                                       "routeClass": "authenticated", "uow": "write", "idempotent": False,
                                       "background": False, "allowedKey": "update",
                                       "body": {"version": "required", "acks": "list", "reason": "optional"}}
    assert set(update["responses"]) >= {"200", "401", "403", "404", "409", "422"}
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
    assert create["additionalProperties"] is False and set(create["properties"]) == {"code", "name"}
