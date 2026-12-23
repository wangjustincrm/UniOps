"""No route's permission changed with the data filter (F0.3): every route with a path parameter, called for a missing
record by a person holding nothing, each permission alone, and sales.read with each other one, answers the status it
answered at 21a8c28c (before the filter) — recorded in tests/fixtures/route_permissions.json.
Re-recorded 2026-12-23 (the menu roles: sales.operations.read added as a column); the only answers that changed are the
gates moved on purpose — runs, log, audit logs, entity changes and partner locations to sales.operations.read, payments
and settlements to sales.settle.

A write whose body is refused first (422) says nothing about its permission: such routes are listed in the file as
they answered; their permission is the service's own, unchanged by this work (the diff shows it)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from app.main import app
from tests.conftest import make_token
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

KEYS = ["sales.read", "sales.order.operate", "sales.invoice.manage", "sales.transfer.manage", "sales.inventory.adjust",
        "sales.file.retry", "sales.config", "sales.customer.read", "sales.settle", "sales.operations.read"]
WHO = {"nothing": set(), **{k: {k} for k in KEYS}, **{f"sales.read+{k}": {"sales.read", k} for k in KEYS[1:]}}
GONE = 99_999
FIXTURE = Path(__file__).parent / "fixtures" / "route_permissions.json"


def _calls() -> list[tuple[str, str]]:
    out = set()
    for r in app.routes:
        for m in (getattr(r, "methods", None) or set()) - {"HEAD"}:
            if "{" in r.path and r.path.startswith("/api/v1/"):
                out.add((m, r.path))
    return sorted(out)


def _url(path: str) -> str:
    for p in ("{entity_type}",):
        path = path.replace(p, "order")
    for p in ("{key}", "{action_id}"):
        path = path.replace(p, "nope")
    import re
    return re.sub(r"\{[a-z_]+\}", str(GONE), path)


async def test_no_route_s_permission_changed(api, monkeypatch):  # noqa: F811
    for name, keys in WHO.items():
        monkeypatch.setitem(GRANTS, name, keys)
    got: dict[str, dict[str, int | str]] = {}
    for method, path in _calls():
        row = {}
        for name in WHO:
            try:
                r = await api.request(method, _url(path), headers={"Authorization": f"Bearer {make_token(name)}"},
                                      **({"json": {}} if method in ("POST", "PUT", "PATCH") else {}))
                row[name] = r.status_code
            except Exception as e:  # noqa: BLE001 — what it raised is its answer too (e.g. a uuid route given a number)
                row[name] = type(e).__name__
        got[f"{method} {path}"] = row
    if out := os.environ.get("ROUTE_PERMISSIONS_WRITE"):  # how the fixture was made: this test, run at 21a8c28c
        Path(out).write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    want = json.loads(FIXTURE.read_text())
    changed = {k: (want.get(k), got.get(k)) for k in set(want) | set(got) if want.get(k) != got.get(k)}
    assert changed == {}
