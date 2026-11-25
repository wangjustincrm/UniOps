"""budget-api's /assistant-data (assistant split, step 2; ISS-0279).

The assistant's budget rows follow the Budget Dashboard's rule
(app/core/budget_scope.py): view_all sees every cost centre; view_dept sees the
own department, every department the user directs and — for the OPM — every
OPM-routed department, active cost centres only; neither sees nothing. Plans,
plan lines and ledger entries all follow it.
"""
import dataclasses
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from uniops_assistant_query.ontology import REGISTRY

from app.models.catalog import BudgetAccount, BudgetL1
from app.models.ledger import BudgetLedger
from app.models.plan import BudgetPlan, BudgetPlanLine
from tests.conftest import _token

pytestmark = pytest.mark.asyncio

YEAR = 2099
QUERY = "/api/v1/assistant-data/query"


@pytest.fixture
async def world(db_session):
    db = db_session
    # epms-api's scope builder reads permission_defs (uniops_authz
    # effective_permissions); conftest's stub schema has no such table.
    await db.execute(sa.text(
        "CREATE TABLE IF NOT EXISTS permission_defs (key varchar(64) PRIMARY KEY,"
        " module varchar(20) NOT NULL DEFAULT 'finance', label varchar(120) NOT NULL DEFAULT '',"
        " sort integer NOT NULL DEFAULT 0)"))
    for key in ("finance.budget.view_all", "finance.budget.view_dept", "view_system_settings"):
        await db.execute(sa.text("INSERT INTO permission_defs (key) VALUES (:k) ON CONFLICT DO NOTHING"),
                         {"k": key})

    dept = {k: uuid.uuid4() for k in "ABCD"}
    cc = {"A1": ("A", True), "A0": ("A", False), "B1": ("B", True), "C1": ("C", True), "D1": ("D", True)}
    cc_ids = {code: uuid.uuid4() for code in cc}
    for code, (d, active) in cc.items():
        await db.execute(sa.text(
            "INSERT INTO cost_centers (id, code, name, department_id, is_active) "
            "VALUES (:id, :code, :code, :d, :a)"),
            {"id": cc_ids[code], "code": f"AD-{code}", "d": dept[d], "a": active})

    users = {}
    for name, role, d in (("manager", "dept_manager", "A"), ("director", "dept_manager", "A"),
                          ("opm", "dept_manager", "A"), ("finance", "finance_manager", "A"),
                          ("admin", "system_admin", None), ("no_budget", "hr", "A"),
                          ("no_department", "requester", None)):
        users[name] = uuid.uuid4()
        await db.execute(sa.text(
            "INSERT INTO users (id, department_id, role, is_active) VALUES (:id, :d, :r, true)"),
            {"id": users[name], "d": dept[d] if d else None, "r": role})
    await db.execute(sa.text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'opm')"),
                     {"u": users["opm"]})
    await db.execute(sa.text(
        "INSERT INTO approval_dept_routing (dept_id, director_user_id, gm_or_opm) VALUES "
        "(:b, NULL, 'opm'), (:c, NULL, 'gm'), (:d, :dir, 'gm')"),
        {"b": dept["B"], "c": dept["C"], "d": dept["D"], "dir": users["director"]})

    l1 = BudgetL1(code="AD-L1", name="Assistant data L1", sort_order=0)
    db.add(l1)
    await db.flush()
    acct = BudgetAccount(code="AD-ACC", name="Assistant data account", l1_id=l1.id, sort_order=0)
    db.add(acct)
    await db.flush()
    for code, cid in cc_ids.items():
        plan = BudgetPlan(cost_center_id=cid, fiscal_year=YEAR, status="approved",
                          is_current=True, version=1, created_by=uuid.uuid4())
        db.add(plan)
        await db.flush()
        db.add(BudgetPlanLine(plan_id=plan.id, account_id=acct.id, month=1, amount=Decimal("10")))
        db.add(BudgetLedger(source_service="budget", source_doc_type="plan", source_doc_id=uuid.uuid4(),
                            operation="opening", cost_center_id=cid, account_id=acct.id,
                            fiscal_year=YEAR, month=1, amount=Decimal("10")))
    await db.commit()
    return {name: _token(uid, role) for (name, uid), role in zip(
        users.items(), ("dept_manager", "dept_manager", "dept_manager", "finance_manager",
                        "system_admin", "hr", "requester"))}


async def _codes(client, token, entity, field, where):
    r = await client.post(QUERY, headers={"Authorization": f"Bearer {token}"}, json={
        "entity": entity, "select": [field], "limit": 100, "where": where})
    assert r.status_code == 200, r.text
    body = r.json()
    if body.get("denied"):
        return "denied"
    return sorted(row[field].removeprefix("AD-") for row in body["rows"])


ALL = ["A0", "A1", "B1", "C1", "D1"]
EXPECTED = {
    "manager": ["A1"],                 # own department, active cost centres only
    "director": ["A1", "D1"],          # + the department they direct
    "opm": ["A1", "B1"],               # + every OPM-routed department
    "finance": ALL,                    # view_all
    "admin": ALL,
    "no_department": [],               # view_dept but no department: nothing
    "no_budget": "denied",             # neither key
}


@pytest.mark.parametrize("who", list(EXPECTED))
async def test_rows_follow_the_budget_dashboard_rule(client, world, who):
    year = [{"field": "fiscal_year", "op": "eq", "value": YEAR}]
    expected = EXPECTED[who]
    assert await _codes(client, world[who], "budget_plan", "cost_centre.code", year) == expected
    assert await _codes(client, world[who], "budget_ledger_entry", "cost_centre.code", year) == expected
    assert await _codes(client, world[who], "budget_plan_line", "plan.cost_centre.code",
                        [{"field": "plan.fiscal_year", "op": "eq", "value": YEAR}]) == expected


async def test_schema_lists_only_budget_entities(client, world):
    r = await client.get("/api/v1/assistant-data/schema",
                         headers={"Authorization": f"Bearer {world['manager']}"})
    assert r.status_code == 200, r.text
    names = {e["name"] for e in r.json()["entities"]}
    assert names == {"budget_account", "budget_plan", "budget_plan_line", "budget_ledger_entry"}
    r = await client.get("/api/v1/assistant-data/schema",
                         headers={"Authorization": f"Bearer {world['no_budget']}"})
    assert r.json()["entities"] == []


async def test_other_modules_entities_are_refused(client, world):
    for entity in ("cost_center", "purchase_order"):
        r = await client.post(QUERY, headers={"Authorization": f"Bearer {world['admin']}"},
                              json={"entity": entity, "select": ["code"]})
        assert r.status_code == 422 and "not budget data" in r.json()["detail"]


async def test_needs_a_token(client):
    r = await client.post(QUERY, json={"entity": "budget_plan", "select": ["fiscal_year"]})
    assert r.status_code in (401, 403)


NEAR = "/api/v1/assistant-data/near-numbers"


async def test_near_numbers_only_for_those_who_may_see_the_entity(client, world, monkeypatch):
    from uniops_assistant_query import engine

    async def near(db, entity, scope, field, typed):
        return [f"{entity.name}:{field}:{typed}"]
    monkeypatch.setattr(engine, "near_document_numbers", near)
    body = {"entity": "budget_plan", "field": "status", "typed": "X-1"}
    # Only for a document number: any other column's values are not to be browsed.
    for field in ("status", "no_such_field"):
        r = await client.post(NEAR, headers={"Authorization": f"Bearer {world['admin']}"}, json={**body, "field": field})
        assert r.status_code == 422 and "not a document number" in r.json()["detail"]
    # Budget has none of its own: one is made here, to see the permission.
    fields = REGISTRY["budget_plan"].fields
    monkeypatch.setitem(fields, "status", dataclasses.replace(fields["status"], doc_number="X"))
    for who, expected in (("admin", ["budget_plan:status:X-1"]), ("no_budget", [])):
        r = await client.post(NEAR, headers={"Authorization": f"Bearer {world[who]}"}, json=body)
        assert r.status_code == 200 and r.json() == expected, (who, r.text)
    r = await client.post(NEAR, headers={"Authorization": f"Bearer {world['admin']}"},
                          json={**body, "entity": "purchase_order"})
    assert r.status_code == 422 and "not budget data" in r.json()["detail"]


async def test_a_timed_out_query_is_a_504_and_the_next_one_works(client, world, monkeypatch):
    from uniops_assistant_query import engine

    async def slow(*_, **__):
        raise engine.QueryTimedOut("57014")
    headers = {"Authorization": f"Bearer {world['admin']}"}
    query = {"entity": "budget_plan", "select": ["fiscal_year"], "limit": 1}
    monkeypatch.setattr(engine, "execute", slow)
    r = await client.post(QUERY, headers=headers, json=query)
    assert r.status_code == 504
    monkeypatch.undo()
    r = await client.post(QUERY, headers=headers, json=query)
    assert r.status_code == 200