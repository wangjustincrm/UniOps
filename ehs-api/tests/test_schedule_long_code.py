"""27 Nov 2026: a form whose code is 40 characters ("milk_receiving_gantry_and_
canbus_inspect") made the hourly sweep fail on the task's 40-character number,
and with it every scheduled form."""
import uuid

from sqlalchemy import select

from app.services.day_range import plant_today


async def test_a_form_with_a_forty_character_code_still_raises_its_rounds(hse_manager, db_session):
    from app.models.mirrors import Task
    from app.services import schedule_sweep, tasks as task_service
    _, client = hse_manager
    code = ("milk_receiving_gantry_" + uuid.uuid4().hex)[:40]
    made = await client.post("/api/v1/forms/templates", json={
        "code": code, "name": "Milk Receiving Gantry and Canbus Inspection form",
        "category": "inspection"})
    assert made.status_code in (200, 201), made.text
    template = made.json()
    assert len(template["code"]) == 40
    await client.put(f"/api/v1/forms/templates/{template['id']}/schema", json={
        "schema": [{"key": "ok", "type": "yes_no_na", "label": "Sound?"}]})
    await client.post(f"/api/v1/forms/templates/{template['id']}/publish", json={"change_note": "v1"})
    sched = await client.post("/api/v1/forms/schedules", json={
        "template_id": template["id"], "name": "Milk Receiving Gantry and Canbus Inspection form — recurring",
        "frequency": "weekly", "next_due_on": plant_today().isoformat()})
    assert sched.status_code in (200, 201), sched.text

    runs = await schedule_sweep.generate_due(db_session, today=plant_today())
    await db_session.commit()
    mine = [r for r in runs if str(r.template_id) == template["id"]]
    assert mine, "the round must be raised"
    [task] = (await db_session.execute(select(Task).where(
        Task.document_type == task_service.DOC_RUN, Task.document_id == mine[0].id))).scalars().all()
    assert len(task.document_number) <= 40
    assert task.document_number.endswith(plant_today().isoformat())
