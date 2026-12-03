"""UAT 18 (27 Nov 2026), batch 1: "on each safety equipment and hazard
assessment form, create a checkbox indicating the HSE review has been completed
which will remove it from the HSE my actions register."
"""
import uuid
from datetime import timedelta

from sqlalchemy import select

from app.models.mirrors import Task
from app.services import tasks as task_service
from app.services.day_range import plant_today
from tests.conftest import authed_client, make_token, make_user
from tests.conftest import hazard_on_file


def _due():
    return (plant_today() + timedelta(days=7)).isoformat()


async def _finish(owner_client, hse, aid):
    assert (await owner_client.post(f"/api/v1/actions/{aid}/updates", json={
        "body": "Done", "new_status": "pending_verification"})).status_code == 200
    got = await hse.post(f"/api/v1/actions/{aid}/verify",
                         json={"is_effective": True, "evidence": "Looked at it"})
    assert got.status_code == 200, got.text


async def _open_reviews(db, doc_id):
    db.expire_all()
    return list((await db.execute(select(Task).where(
        Task.type == task_service.TASK_REVIEW_CAPAS, Task.document_id == uuid.UUID(doc_id),
        Task.is_completed.is_(False)))).scalars())


async def test_hse_ticks_the_review_on_the_safety_equipment_item(
        hse_manager, worker, test_engine, db_session):
    who, hse = hse_manager
    _, w = worker
    sup = await make_user(test_engine, role="area_supervisor")
    made = await hse.post("/api/v1/safety-assets",
                          json={"name": "Eye wash station 9", "asset_type_label": "Eye Wash"})
    a = made.json()
    assert (await hse.post(f"/api/v1/safety-assets/{a['id']}/inspections", json={
        "result": "failed", "notes": "No flow",
        "action": {"title": "Unblock the line", "owner_id": str(sup.id),
                   "due_date": _due()}})).status_code == 201
    async with authed_client(make_token(sup.id, sup.role), db_session) as s:
        [action] = [m for m in (await s.get("/api/v1/actions/mine")).json()
                    if m["title"] == "Unblock the line"]
        await _finish(s, hse, action["id"])

    [review] = await _open_reviews(db_session, a["id"])
    assert review.document_type == "ehs_asset"
    review_id = review.id
    # ★ The My Actions item opens this item, not the register.
    opened = (await hse.get(f"/api/v1/actions/tasks/{review_id}/open")).json()
    assert opened["path"] == f"/equipment?asset={a['id']}"

    url = f"/api/v1/actions/reviews/ehs_asset/{a['id']}"
    state = (await hse.get(url)).json()
    assert state["asked"] is True and state["may_mark"] is True and state["reviewed_at"] is None
    assert (await w.get(url)).json()["may_mark"] is False
    assert (await w.post(url)).status_code == 403, "the review is HSE's"
    assert await _open_reviews(db_session, a["id"]), "a refused tick leaves it open"

    done = await hse.post(url)
    assert done.status_code == 200, done.text
    assert done.json()["asked"] is False and done.json()["reviewed_by_name"] == who.full_name
    assert await _open_reviews(db_session, a["id"]) == [], "off My Actions"
    db_session.expire_all()
    closed = await db_session.get(Task, review_id)
    assert closed.completed_by == who.id and closed.completed_at is not None

    trail = (await hse.get("/api/v1/change-log",
                           params={"table": "ehs_safety_assets", "row_id": a["id"]})).json()
    assert any(c["field"] == "HSE review" and c["new_value"] == "Completed"
               and c["changed_by_name"] == who.full_name for c in trail), trail

    # ★ UAT 19, TC-09: the box is there for HSE with nothing asked for too, and
    # ticking it records another review (it was refused, 409, until UAT 19).
    again = await hse.post(url)
    assert again.status_code == 200, again.text
    assert again.json()["asked"] is False


async def test_hse_ticks_the_review_on_the_hazard(hse_manager, worker, db_session):
    who, hse = hse_manager
    owner, w = worker
    hazard = await hazard_on_file(db_session, hse, {"title": "Wet floor at the CIP"})
    made = await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": hazard["id"], "title": "Fit a drain",
        "owner_id": str(owner.id), "due_date": _due()})
    assert made.status_code == 201, made.text
    await _finish(w, hse, made.json()["id"])
    [review] = await _open_reviews(db_session, hazard["id"])

    done = await hse.post(f"/api/v1/actions/reviews/ehs_haz/{hazard['id']}")
    assert done.status_code == 200, done.text
    assert await _open_reviews(db_session, hazard["id"]) == []
    # The Reviewed button on My Actions records it the same way.
    trail = (await hse.get("/api/v1/change-log",
                           params={"table": "ehs_hazards", "row_id": hazard["id"]})).json()
    assert [c["field"] for c in trail].count("HSE review") == 1

    # ★ Round 19: the review with every action done closed the hazard; HSE
    # reopens it, with a reason, before more actions are added.
    assert (await hse.get(f"/api/v1/hazards/{hazard['id']}")).json()["status"] == "closed"
    assert (await hse.post(f"/api/v1/hazards/{hazard['id']}/reopen",
                           json={"reason": "The drain backs up"})).status_code == 200

    # A further action raised and closed asks for it again (round 12, Q5).
    more = await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": hazard["id"], "title": "Sign the area",
        "owner_id": str(owner.id), "due_date": _due()})
    await _finish(w, hse, more.json()["id"])
    [second] = await _open_reviews(db_session, hazard["id"])
    second_id = second.id
    assert (await hse.post(f"/api/v1/actions/tasks/{second_id}/reviewed")).status_code == 204
    trail = (await hse.get("/api/v1/change-log",
                           params={"table": "ehs_hazards", "row_id": hazard["id"]})).json()
    assert [c["field"] for c in trail].count("HSE review") == 2


async def test_only_hazards_and_safety_equipment_keep_a_review_here(hse_manager):
    _, hse = hse_manager
    got = await hse.get(f"/api/v1/actions/reviews/ehs_inc/{uuid.uuid4()}")
    assert got.status_code == 404, got.text
