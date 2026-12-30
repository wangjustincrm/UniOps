"""mdm-api's /mdm/v1/assistant-data: the `employee` entity (Staff).

EMPLOYEES.md: "Employee data is only available to the Assistant for users who
hold `employee.view`" — System Admin and HR in the matrix. Only the columns
chosen on 2026-12-02 are declared; pay_type, notes, payroll_name, the ADP and
NC columns are not, so they cannot be selected, filtered or grouped on.
"""
import uuid
from datetime import date

import pytest
from jose import jwt

import uniops_authz
from app.core.config import settings
from app.models.department import Department
from app.models.employee import Employee

pytestmark = pytest.mark.asyncio
QUERY = "/mdm/v1/assistant-data/query"
SCHEMA = "/mdm/v1/assistant-data/schema"

ALLOWED = {"employee_number", "display_name", "work_email", "job_title", "department",
           "status", "is_manager", "hire_date", "left_on"}
VIEWERS = ("system_admin", "hr")
OTHERS = ("requester", "dept_manager", "finance_manager", "supervisor")


def _token(role: str) -> str:
    return jwt.encode({"sub": str(uuid.uuid4()), "role": role, "type": "access"},
                      settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


@pytest.fixture(autouse=True)
def matrix(monkeypatch):
    """mdm-api's test DB has no identity matrix tables; stand in for
    effective_permissions: System Admin and HR hold employee.view (EMPLOYEES.md
    permissions table), the others do not."""
    async def fake(db, user_id, base_role):
        return {"employee.view": base_role in VIEWERS,
                "mrp.report.view": base_role == "supervisor"}
    monkeypatch.setattr(uniops_authz, "effective_permissions", fake)


@pytest.fixture
async def staff(db_session):
    db = db_session
    ops = Department(code="AE-OPS", name="AE Operations")
    db.add(ops)
    await db.flush()
    db.add_all([
        Employee(employee_number="AE0001", source="adp", payroll_name="LEE, ANNA",
                 display_name="Anna Lee", work_email="anna@example.com", job_title="Supervisor",
                 department_id=ops.id, status="active", is_manager=True,
                 hire_date=date(2026, 3, 1), pay_type="salaried", notes="SECRET-NOTE",
                 adp_department="ADP OPS"),
        Employee(employee_number="AE0002", source="adp", payroll_name="KIM, BO",
                 display_name="Bo Kim", work_email="bo@example.com", job_title="Operator",
                 department_id=ops.id, status="on_leave", hire_date=date(2025, 6, 1),
                 pay_type="hourly"),
        Employee(employee_number="AE0003", source="non_adp", payroll_name="Cy Wu",
                 display_name="Cy Wu", status="left", left_on=date(2026, 10, 31)),
    ])
    await db.commit()


async def _post(client, role, body):
    return await client.post(QUERY, headers={"Authorization": f"Bearer {_token(role)}"}, json=body)


MINE = {"field": "employee_number", "op": "in", "value": ["AE0001", "AE0002", "AE0003"]}


@pytest.mark.parametrize("role", VIEWERS)
async def test_employee_view_gets_the_rows_and_only_the_chosen_fields(client, staff, role):
    r = await _post(client, role, {"entity": "employee", "where": [MINE],
                                   "order_by": {"field": "employee_number"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["denied"] is False
    rows = body["rows"]
    assert [row["employee_number"] for row in rows] == ["AE0001", "AE0002", "AE0003"]
    # No select = every declared field: exactly the chosen ones, nothing else.
    assert set(rows[0]) == ALLOWED
    anna = rows[0]
    assert anna["display_name"] == "Anna Lee"
    assert anna["department"] == "AE Operations"      # the name, not the id
    assert anna["status"] == "active" and anna["is_manager"] is True
    assert anna["work_email"] == "anna@example.com" and anna["job_title"] == "Supervisor"
    assert rows[2]["department"] is None and rows[2]["status"] == "left"
    assert "SECRET-NOTE" not in r.text and "salaried" not in r.text and "LEE, ANNA" not in r.text


@pytest.mark.parametrize("hidden", ["pay_type", "notes", "payroll_name", "source",
                                    "adp_department", "adp_pending", "adp_kept",
                                    "needs_department", "nc_state", "nc_department_name",
                                    "department_id"])
async def test_columns_left_out_are_refused(client, staff, hidden):
    for body in ({"entity": "employee", "select": ["employee_number", hidden]},
                 {"entity": "employee", "where": [{"field": hidden, "op": "eq", "value": "x"}]},
                 {"entity": "employee", "group_by": [hidden], "metrics": ["count"]}):
        r = await _post(client, "hr", body)
        assert r.status_code == 422, (body, r.text)
        assert f"Unknown field '{hidden}'" in r.json()["detail"]


@pytest.mark.parametrize("role", OTHERS)
async def test_without_employee_view_nothing(client, staff, role):
    r = await _post(client, role, {"entity": "employee", "select": ["display_name"]})
    assert r.status_code == 200, r.text
    assert r.json()["denied"] is True and r.json()["rows"] == []
    r = await _post(client, role, {"entity": "employee", "metrics": ["count"]})
    assert r.json()["denied"] is True and r.json()["rows"] == []


async def test_schema_names_employee_only_for_employee_view(client, staff):
    async def names(role):
        r = await client.get(SCHEMA, headers={"Authorization": f"Bearer {_token(role)}"})
        assert r.status_code == 200, r.text
        return {e["name"]: e for e in r.json()["entities"]}

    hr = await names("hr")
    assert "employee" in hr
    emp = hr["employee"]
    assert set(emp["fields"]) == ALLOWED
    assert emp["fields"]["status"]["value_labels"] == {
        "active": "Active", "on_leave": "On Leave", "left": "Left"}
    assert set(emp["metrics"]) == {"count"}
    assert "employee" in await names("system_admin")
    for role in OTHERS:
        assert "employee" not in await names(role)


async def test_count_and_grouping(client, staff):
    r = await _post(client, "hr", {"entity": "employee", "metrics": ["count"], "where": [MINE]})
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["count"] == 3

    r = await _post(client, "hr", {"entity": "employee", "metrics": ["count"],
                                   "where": [MINE, {"field": "department", "op": "eq",
                                                    "value": "AE Operations"}],
                                   "group_by": ["status"], "order_by": {"field": "status"}})
    assert r.status_code == 200, r.text
    assert {row["status"]: row["count"] for row in r.json()["rows"]} == {"active": 1, "on_leave": 1}


async def test_new_hires_by_hire_date(client, staff):
    r = await _post(client, "system_admin", {
        "entity": "employee", "select": ["display_name"], "where": [
            MINE, {"field": "hire_date", "op": "gte", "value": "2026-01-01"}]})
    assert r.status_code == 200, r.text
    assert [row["display_name"] for row in r.json()["rows"]] == ["Anna Lee"]
