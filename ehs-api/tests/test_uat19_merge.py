"""UAT 19: the two places batch A and batch B meet.

- The Estimated Incident Cost rates (what people are paid) are HSE's; the
  config endpoint everybody with incident read uses must not hand them out.
- A closed hazard refuses an assessment through the risk endpoint too, not
  only through the hazard register's Assess.
"""
import uuid

import pytest
from sqlalchemy import select

from app.models.mirrors import Task
from app.services import tasks as task_service
from tests.test_uat19_fixes import _config, _hazard_with_a_closed_action  # noqa: F401


async def test_wage_rates_are_only_shown_to_hse(hse_manager, auditor):
    _, hse = hse_manager
    _, aud = auditor
    rules = (await hse.get("/api/v1/settings/config")).json()["lost_time_rules"] or {}
    ok = await hse.put("/api/v1/settings/config", json={"lost_time_rules": {
        **rules, "guidance": "Count the shift", "cost": {"employee_wage": 30}}})
    assert ok.status_code == 200, ok.text
    assert (await hse.get("/api/v1/settings/config")).json()["lost_time_rules"]["cost"]
    seen = await aud.get("/api/v1/settings/config")
    assert seen.status_code == 200, seen.text
    assert "cost" not in (seen.json()["lost_time_rules"] or {})
    assert seen.json()["lost_time_rules"]["guidance"] == "Count the shift"


async def test_a_closed_hazard_refuses_an_assessment_through_the_risk_endpoint(
        hse_manager, db_session):
    who, hse = hse_manager
    h = await _hazard_with_a_closed_action(hse, who, db_session)
    db_session.expire_all()
    review = (await db_session.execute(select(Task).where(
        Task.type == task_service.TASK_REVIEW_CAPAS,
        Task.document_id == uuid.UUID(h["id"]), Task.is_completed.is_(False)))).scalar_one()
    assert (await hse.post(f"/api/v1/actions/tasks/{review.id}/reviewed")).status_code == 204
    r = await hse.post("/api/v1/risk/assessments", json={
        "source_type": "hazard", "source_id": h["id"], "consequence_type": "people",
        "likelihood_code": "C", "severity_level": 3})
    assert r.status_code == 409, r.text
