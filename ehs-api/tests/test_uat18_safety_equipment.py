"""UAT 18 (27 Nov 2026), batch 1: safety equipment.

- "the related supervisor capa is still in an open state and visible on the my
  actions registry. It should be removed from the supervisor's my actions list
  once it is back in service."
- "for all safety equipment a corrective action should be raised for HSE . the
  area supervisor should also be notified that equipment in their area is out
  of service. make this a 'who is told' editable rule."
- "when clicking on a HSE my action items for SA-2026-0003, I am taken to the
  list of safety equipment and not the specific piece of equipment".
- TC-09: Report usage is not offered on an item with no kind; the scan says so.
"""
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.action import Action
from app.models.communication import Communication
from app.models.mirrors import Task
from app.services import tasks as task_service
from app.services.day_range import plant_today
from tests.conftest import authed_client, make_token, make_user
from tests.test_action_flow import _an_area


@pytest.fixture(autouse=True)
async def _config(db_session):
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.commit()


async def _asset(hse, name, kind, **kw):
    made = await hse.post("/api/v1/safety-assets",
                          json={"name": name, "asset_type_label": kind, **kw})
    assert made.status_code == 201, made.text
    return made.json()


def _due():
    return (plant_today() + timedelta(days=7)).isoformat()


async def test_put_back_by_hand_cancels_the_supervisor_s_open_action(
        hse_manager, test_engine, db_session):
    who, hse = hse_manager
    sup = await make_user(test_engine, role="area_supervisor", full_name="Sam Supervisor")
    a = await _asset(hse, "Eye wash station 3", "Eye Wash")
    failed = await hse.post(f"/api/v1/safety-assets/{a['id']}/inspections", json={
        "result": "failed", "notes": "Bowl cracked",
        "action": {"title": "Replace the bowl", "owner_id": str(sup.id), "due_date": _due()}})
    assert failed.status_code == 201, failed.text

    async with authed_client(make_token(sup.id, sup.role), db_session) as s:
        mine = (await s.get("/api/v1/actions/mine")).json()
        [action] = [m for m in mine if m["title"] == "Replace the bowl"]

        back = await hse.post(f"/api/v1/safety-assets/{a['id']}/return-to-service",
                              json={"reason": "Replaced the bowl the same day"})
        assert back.status_code == 200, back.text
        assert back.json()["status"] == "in_service"

        # Off the supervisor's list, and their task closed.
        assert all(m["id"] != action["id"] for m in (await s.get("/api/v1/actions/mine")).json())
        db_session.expire_all()
        still = (await db_session.execute(select(Task.id).where(
            Task.document_id == uuid.UUID(action["id"]),
            Task.is_completed.is_(False)))).all()
        assert still == [], "no task left on the action"

    detail = (await hse.get(f"/api/v1/actions/{action['id']}")).json()
    assert detail["status"] == "cancelled", "cancelled, not closed: nobody verified a repair"
    assert any(u["body"] == f"Closed: item put back in service by {who.full_name} — "
                            "Replaced the bowl the same day" for u in detail["updates"]), \
        detail["updates"]
    # Not a verification: HSE's own "every action is closed" review is not asked for.
    reviews = (await db_session.execute(select(Task.id).where(
        Task.type == task_service.TASK_REVIEW_CAPAS,
        Task.document_id == uuid.UUID(a["id"])))).all()
    assert reviews == []


async def test_report_usage_raises_one_action_for_hse_and_tells_the_area(
        hse_manager, worker, test_engine, db_session):
    who, w = worker
    _, hse = hse_manager
    area = await _an_area(db_session, "Production/118 – CIP")
    sup = await make_user(test_engine, role="area_supervisor", full_name="Ari Areaowner")
    ok = await hse.post("/api/v1/settings/area-owners",
                        json={"user_id": str(sup.id), "location_id": str(area)})
    assert ok.status_code in (200, 201), ok.text
    a = await _asset(hse, "Eye wash at CIP", "Eye Wash", location_id=str(area))

    used = await w.post(f"/api/v1/safety-assets/{a['id']}/report-usage",
                        json={"note": "<b>Splash</b> at the CIP station"})
    assert used.status_code == 200, used.text

    db_session.expire_all()
    [action] = (await db_session.execute(select(Action).where(
        Action.asset_id == uuid.UUID(a["id"])))).scalars().all()
    from app.crud.asset import hse_action_owner
    owner = await hse_action_owner(db_session)
    assert action.owner_id == owner.id and owner.role in ("ehs_manager", "ehs_coordinator")
    assert action.status == "open" and action.raised_by == who.id
    assert "reported used" in action.title

    [told] = (await db_session.execute(select(Communication).where(
        Communication.doc_id == uuid.UUID(a["id"]),
        Communication.template_key == "safety_equipment_used"))).scalars().all()
    assert sup.email in told.to_addrs and who.email not in told.to_addrs
    assert action.action_no in told.body_text and "Ari Areaowner" in told.body_text
    # ★ What the reporter typed is escaped in the HTML.
    assert "&lt;b&gt;Splash&lt;/b&gt;" in told.body_html and "<b>Splash" not in told.body_html

    # The email's wording is on Settings → Email wording.
    listed = await hse.get("/api/v1/settings/email-templates")
    assert listed.status_code == 200, listed.text
    assert "safety_equipment_used" in {t["key"] for t in listed.json()}


async def test_who_is_told_about_used_equipment_is_editable(
        hse_manager, worker, test_engine, db_session):
    who, w = worker
    _, hse = hse_manager
    area = await _an_area(db_session, "Production/119 – Silo deck")
    sup = await make_user(test_engine, role="area_supervisor")
    await hse.post("/api/v1/settings/area-owners",
                   json={"user_id": str(sup.id), "location_id": str(area)})
    named = await make_user(test_engine, role="ehs_coordinator", full_name="Nell Named")
    before = (await hse.get("/api/v1/settings/config")).json()
    try:
        refused = await hse.put("/api/v1/settings/config", json={
            "incident_notify_include": {"safety_equipment_used": {"supervisor": True}}})
        assert refused.status_code == 422, refused.text

        saved = await hse.put("/api/v1/settings/config", json={
            "incident_notify_groups": {**before["incident_notify_groups"],
                                       "safety_equipment_used": [str(named.id)]},
            "incident_notify_include": {
                **before["incident_notify_include"],
                "safety_equipment_used": {"area_owners": False, "reporter": True}}})
        assert saved.status_code == 200, saved.text

        a = await _asset(hse, "FE-40 by the silo", "Fire Extinguisher", location_id=str(area))
        assert (await w.post(f"/api/v1/safety-assets/{a['id']}/report-usage",
                             json={})).status_code == 200
        db_session.expire_all()
        [told] = (await db_session.execute(select(Communication).where(
            Communication.doc_id == uuid.UUID(a["id"]),
            Communication.template_key == "safety_equipment_used"))).scalars().all()
        assert set(told.to_addrs) == {named.email, who.email}, "the list, not the area"
    finally:
        await hse.put("/api/v1/settings/config", json={
            "incident_notify_groups": before["incident_notify_groups"],
            "incident_notify_include": before["incident_notify_include"]})


async def test_a_second_open_action_is_not_raised(hse_manager, worker, db_session):
    """One per item, as a failed check's: none while one is open."""
    _, w = worker
    _, hse = hse_manager
    a = await _asset(hse, "FE-41", "Fire Extinguisher")
    assert (await hse.post(f"/api/v1/safety-assets/{a['id']}/inspections", json={
        "result": "failed", "notes": "Gauge in the red"})).status_code == 201
    # Back by a verification would close it; here HSE puts it back in service
    # without one, which cancels it — then it is used.
    assert (await hse.post(f"/api/v1/safety-assets/{a['id']}/return-to-service",
                           json={"reason": "Recharged"})).status_code == 200
    assert (await w.post(f"/api/v1/safety-assets/{a['id']}/report-usage",
                         json={})).status_code == 200
    db_session.expire_all()
    rows = (await db_session.execute(select(Action.status).where(
        Action.asset_id == uuid.UUID(a["id"])).order_by(Action.created_at))).scalars().all()
    assert rows == ["cancelled", "open"]


def test_an_equipment_task_opens_the_item():
    review = SimpleNamespace(type=task_service.TASK_REVIEW_CAPAS, document_type="ehs_asset",
                             document_id="A1", document_number="SA-2026-0003")
    check = SimpleNamespace(type=task_service.TASK_ASSET_INSPECT, document_type="ehs_asset",
                            document_id="I1", document_number="SA-2026-0003")
    assert task_service.path_for(review) == "/equipment?asset=A1"
    assert task_service.path_for(check) == "/equipment?inspection=I1"


async def test_a_scan_says_when_the_item_has_no_kind(hse_manager, worker):
    _, w = worker
    _, hse = hse_manager
    none = await _asset(hse, "Fire Extinguisher", None)
    kinded = await _asset(hse, "FE-42", "Fire Extinguisher")
    a = (await w.get(f"/api/v1/qr/{none['qr_token']}")).json()
    b = (await w.get(f"/api/v1/qr/{kinded['qr_token']}")).json()
    assert a["asset_kind"] is None and "report_usage" not in a["actions"]
    assert b["asset_kind"] == "Fire Extinguisher" and "report_usage" in b["actions"]
