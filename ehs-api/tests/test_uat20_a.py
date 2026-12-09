"""UAT round 20 → round 21, agent A: JHSC states, incident emails, hazards,
the plant-area message, the 4 × 6 in WHMIS label."""
import importlib.util
import pathlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app.models.action import Action
from app.models.communication import Communication
from app.models.hazard import Hazard
from app.models.schedule import FormScheduleRun
from app.services import tasks as task_service
from app.services.day_range import plant_today
from tests.conftest import authed_client, make_token, make_user, post_hazard, user_id_of
from tests.test_jhsc_answer import _answer, _codes, _sent, asked, states  # noqa: F401
from tests.test_uat19_fixes import _checklist, _due

SIGNATURE = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlE"
             "QVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


@pytest.fixture(autouse=True)
async def _config(db_session):
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.commit()


async def _loc(db, name, level, parent=None):
    lid = uuid.uuid4()
    path = f"{parent[1]}/{name}" if parent else name
    await db.execute(text(
        "insert into locations (id, code, name, parent_id, level, path, depth, is_active)"
        " values (:id, :code, :name, :parent, :level, :path, :depth, true)"),
        {"id": lid, "code": f"L-{str(lid)[:8]}", "name": name, "parent": parent[0] if parent else None,
         "level": level, "path": path, "depth": path.count("/")})
    await db.flush()
    return lid, path


async def _dosing(db):
    """Production (area) / 102 – Pretreatment (department) / Dosing (room)."""
    tag = uuid.uuid4().hex[:4]
    top = await _loc(db, f"Production {tag}", "area")
    dept = await _loc(db, "102 – Pretreatment", "department", top)
    return await _loc(db, "Dosing", "room", dept)


# ── 1. JHSC: no Under Review; opened by the supervisor is "being reviewed" ───

async def _state_of(db, rec_id):
    from app.models.jhsc import JhscRecommendation
    db.expire_all()
    return (await db.execute(select(JhscRecommendation.status_label).where(
        JhscRecommendation.id == uuid.UUID(rec_id)))).scalar()


async def test_opened_by_the_person_asked_it_stays_being_reviewed_whatever_hse_calls_it(
        hse_manager, asked, states, db_session):  # noqa: F811
    """★ TC-08, with HSE's own wording: the workflow goes by the code."""
    _codes(states)
    states[0].label = "Being Reviewed"
    states[1].label = "Under Review"
    await db_session.flush()
    _, hse = hse_manager
    person, client = asked
    _, rec = await _sent(hse, [person])
    assert rec["status_label"] == "Being Reviewed"
    seen = (await client.get(f"/api/v1/jhsc/recommendations/{rec['id']}")).json()
    assert seen["status_label"] == "Being Reviewed"
    assert seen["reviewed_by_name"] == "Asked Person"
    history = [h["what"] for h in (await hse.get(
        f"/api/v1/jhsc/recommendations/{rec['id']}/history")).json()]
    assert "Opened — being reviewed" in history


async def test_one_left_in_the_retired_state_moves_on_like_the_others(
        hse_manager, asked, states, db_session):  # noqa: F811
    from app.models.jhsc import JhscRecommendation
    _codes(states)
    await db_session.flush()
    legacy = (states[1].id, states[1].label)
    _, hse = hse_manager
    person, client = asked
    _, rec = await _sent(hse, [person])
    row = await db_session.get(JhscRecommendation, uuid.UUID(rec["id"]))
    row.status_item_id, row.status_label = legacy
    await db_session.flush()
    # Opening it brings it back to Being reviewed …
    await client.get(f"/api/v1/jhsc/recommendations/{rec['id']}")
    assert await _state_of(db_session, rec["id"]) == "New request"
    # … and the reply moves it on.
    row = await db_session.get(JhscRecommendation, uuid.UUID(rec["id"]))
    row.status_item_id, row.status_label = legacy
    await db_session.flush()
    answered = await client.post(f"/api/v1/jhsc/recommendations/{rec['id']}/answer",
                                 json=_answer(person))
    assert answered.status_code == 200, answered.text
    assert await _state_of(db_session, rec["id"]) == "Work in progress"


def _migration():
    path = (pathlib.Path(__file__).parent.parent / "alembic" / "versions"
            / "20261202_0116_jhsc_no_under_review.py")
    spec = importlib.util.spec_from_file_location("m0116", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_migration_retires_the_state_and_moves_what_is_in_it(
        hse_manager, asked, states, db_session):  # noqa: F811
    from app.models.jhsc import JhscRecommendation
    from app.models.vocabulary import VocabularyItem
    _codes(states)
    states[0].label = "Being Reviewed"
    await db_session.flush()
    legacy_id = states[1].id
    _, hse = hse_manager
    person, _ = asked
    _, stuck = await _sent(hse, [person])
    _, moving_on = await _sent(hse, [person])
    row = await db_session.get(JhscRecommendation, uuid.UUID(stuck["id"]))
    row.status_item_id, row.status_label = states[1].id, states[1].label
    other = await db_session.get(JhscRecommendation, uuid.UUID(moving_on["id"]))
    other.status_item_id, other.status_label = states[2].id, states[2].label
    await db_session.flush()

    m = _migration()

    def run(sync_session, step):
        m.op = SimpleNamespace(get_bind=lambda: sync_session.connection())
        step()
    await db_session.run_sync(run, m.upgrade)
    db_session.expire_all()
    assert (await db_session.get(VocabularyItem, legacy_id)).is_active is False
    assert await _state_of(db_session, stuck["id"]) == "Being Reviewed"
    assert await _state_of(db_session, moving_on["id"]) == "Work in progress", "others untouched"
    await db_session.run_sync(run, m.downgrade)
    db_session.expire_all()
    assert (await db_session.get(VocabularyItem, legacy_id)).is_active is True


# ── 2. Incident emails: the kind of incident and the area ────────────────────

def _inc(code, *, form_kind="medical", injury=None, category=None):
    return SimpleNamespace(extra={"incident_type": code} if code else {}, form_kind=form_kind,
                           injury_class=injury, category_label=category)


@pytest.mark.parametrize("incident,words", [
    (_inc("near_miss", form_kind="near_miss"), "near miss"),
    (_inc("near_miss_food_safety", form_kind="near_miss", category="Food Safety"),
     "food safety near miss"),
    (_inc("property_damage", form_kind="equipment"), "property / equipment damage"),
    (_inc("environmental", form_kind="equipment", category="Environmental Incident"),
     "environmental"),
    (_inc("first_aid", injury="first_aid"), "first aid injury"),
    (_inc("medical_aid", injury="lost_time"), "lost time injury"),
    (_inc("unconscious", injury="medical_aid"), "unconscious worker (medical aid)"),
    (_inc("first_aid", injury="first_aid", category="Drug / Alcohol Impairment"),
     "first aid injury (Drug / Alcohol Impairment)"),
    (_inc("report_only", injury="none", category="Report Only / No Injury"),
     "report only / no injury"),
    (_inc(None, form_kind="equipment"), "equipment damage"),
])
def test_every_kind_of_incident_has_words(incident, words):
    from app.services import notify
    assert notify.incident_kind_words(incident) == words


def test_a_or_an():
    from app.services.notify import with_article
    assert with_article("near miss") == "A near miss"
    assert with_article("environmental") == "An environmental"
    assert with_article("") == ""


async def _report(test_engine, db, *, incident_type, form_kind, location_id):
    reporter = await make_user(test_engine, role="requester", full_name="Dana Reporter")
    async with authed_client(make_token(reporter.id, reporter.role), db) as c:
        made = await c.post("/api/v1/incidents", json={
            "form_kind": form_kind, "title": "Hose left across the walkway",
            "occurred_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
            "incident_type": incident_type, "location_id": str(location_id),
            "is_anonymous": False, "signature": SIGNATURE, "description": "Tripped, no fall."})
        assert made.status_code in (200, 201), made.text
        iid = made.json()["id"]
        assert (await c.post(f"/api/v1/incidents/{iid}/submit")).status_code == 200, iid
    return iid


async def _reported_mail(db, iid):
    db.expire_all()
    [m] = (await db.execute(select(Communication).where(
        Communication.template_key == "incident_reported",
        Communication.doc_id == uuid.UUID(iid)))).scalars().all()
    return m


async def test_a_near_miss_reads_as_hse_wrote_it(hse_manager, test_engine, db_session):
    """★ TC-09: "A near miss incident has been created in the 102 –
    Pretreatment/Dosing area" — the default subject and the body's first line."""
    dosing, _ = await _dosing(db_session)
    iid = await _report(test_engine, db_session, incident_type="near_miss",
                        form_kind="near_miss", location_id=dosing)
    m = await _reported_mail(db_session, iid)
    assert m.subject == "A near miss incident has been created in the 102 – Pretreatment/Dosing area"
    assert m.body_text.startswith(
        "A near miss incident has been created in the 102 – Pretreatment/Dosing area: INC-")
    assert "What kind of incident was this: Near Miss" in m.body_text


async def test_hse_s_saved_wording_carries_the_kind_of_a_near_miss_and_an_equipment_damage(
        hse_manager, test_engine, db_session):
    """★ TC-09: "a near miss, or an equipment damage incident do not carry over
    the {injury_class}". HSE's wording on the dev system, as saved."""
    _, hse = hse_manager
    assert (await hse.put("/api/v1/settings/email-templates/incident_reported", json={
        "subject": "A {injury_class} incident has been created in the {where}.",
        "body": "There was a {injury_class} incident in the {where} area and Incident "
                "{incident_no} was created for this.\n\n{description}"})).status_code == 200
    dosing, path = await _dosing(db_session)
    near = await _reported_mail(db_session, await _report(
        test_engine, db_session, incident_type="near_miss", form_kind="near_miss",
        location_id=dosing))
    assert near.subject.startswith(f"A near miss incident has been created in the {path}.")
    assert "There was a near miss incident in the" in near.body_text
    damage = await _reported_mail(db_session, await _report(
        test_engine, db_session, incident_type="property_damage", form_kind="equipment",
        location_id=dosing))
    assert damage.subject.startswith("A property / equipment damage incident has been created")
    assert "{injury_class}" not in damage.subject + damage.body_text


async def test_an_injury_still_reads_as_its_class(hse_manager, test_engine, db_session):
    """The admission beside the near miss: an injury's class is still the class."""
    _, hse = hse_manager
    assert (await hse.put("/api/v1/settings/email-templates/incident_reported", json={
        "subject": "A {injury_class} incident: {incident_no}",
        "body": "{description}"})).status_code == 200
    dosing, _ = await _dosing(db_session)
    m = await _reported_mail(db_session, await _report(
        test_engine, db_session, incident_type="first_aid", form_kind="medical",
        location_id=dosing))
    assert m.subject.startswith("A first aid incident: INC-")


async def test_the_area_is_from_its_department_down(db_session):
    from app.services import notify
    dosing, _ = await _dosing(db_session)
    got = await notify._area_words(db_session, SimpleNamespace(location_id=dosing,
                                                                location_path="x"))
    assert got == "102 – Pretreatment/Dosing"
    # No department above it: the whole path.
    tag = uuid.uuid4().hex[:4]
    top = await _loc(db_session, f"Outside {tag}", "area")
    lot, path = await _loc(db_session, "Parking Lot", "area", top)
    assert await notify._area_words(db_session, SimpleNamespace(
        location_id=lot, location_path=None)) == path
    assert await notify._area_words(db_session, SimpleNamespace(
        location_id=None, location_path=None)) == "unspecified"


def test_the_new_placeholders_are_offered_and_the_kind_names_the_category():
    from app.services import email_templates as et
    for key in ("incident_reported", "incident_status", "action_owner_told", "statutory_escalation"):
        assert {"incident_kind", "a_incident_kind", "area"} <= set(et.TEMPLATES[key].placeholders)
    # ★ UAT 22: nothing is added to the wording any more (with_incident is
    # gone); the default subject names the category itself, and drops it with
    # its dash when there is none.
    assert et.drop_empty_category("Action {action_no} — {category}", {"category": ""}) \
        == "Action {action_no}"
    assert et.drop_empty_category("Action {action_no} — {category}", {"category": "Near Miss"}) \
        == "Action {action_no} — {category}"


# ── 3. Hazards: a root cause with an action at creation; HSE closes ──────────

def _cause(owner_id, *titles, cause_type="root"):
    return {"cause_type": cause_type, "label": "Guard removed for cleaning",
            "actions": [{"title": t, "owner_id": owner_id, "due_date": _due()} for t in titles]}


async def test_a_hazard_is_refused_without_a_root_cause_and_an_action(hse_manager):
    _, hse = hse_manager
    me = user_id_of(hse)
    for causes in ([], [{"cause_type": "root", "label": "Guard removed"}],
                   [_cause(me, "Refit the guard", cause_type="immediate")]):
        refused = await hse.post("/api/v1/hazards", json={"title": "Nip point", "causes": causes})
        assert refused.status_code == 422, (causes, refused.text)
        assert "root cause" in refused.text
    assert (await hse.post("/api/v1/hazards", json={"title": "Nip point"})).status_code == 422


async def test_a_hazard_with_a_root_cause_and_several_actions_is_recorded(
        hse_manager, db_session):
    """★ "at initial creation of a hazard assessment, allow for additional
    capa's to be created from a single root cause." """
    _, hse = hse_manager
    me = user_id_of(hse)
    made = await hse.post("/api/v1/hazards", json={
        "title": "Nip point", "causes": [_cause(me, "Refit the guard", "Add an interlock")]})
    assert made.status_code == 201, made.text
    tree = (await hse.get(f"/api/v1/hazards/{made.json()['id']}/causes")).json()
    [root] = tree["root"]
    assert sorted(a["title"] for a in tree["actions"][root["id"]]) == [
        "Add an interlock", "Refit the guard"]
    # The single `action` still works, beside `actions`.
    one = await hse.post("/api/v1/hazards", json={"title": "Wet floor", "causes": [{
        "cause_type": "root", "label": "Leaking valve",
        "action": {"title": "Fix the valve", "owner_id": me, "due_date": _due()}}]})
    assert one.status_code == 201, one.text


async def _hazard_with_no_open_action(hse, db):
    h = (await post_hazard(hse, {"title": f"Loose grating {uuid.uuid4().hex[:4]}"})).json()
    for a in (await db.execute(select(Action).where(
            Action.source_type == "hazard", Action.source_id == uuid.UUID(h["id"])))).scalars():
        a.status = "cancelled"
    await db.flush()
    return h


async def _status(db, hazard_id):
    db.expire_all()
    return (await db.execute(select(Hazard.status).where(
        Hazard.id == uuid.UUID(hazard_id)))).scalar()


async def test_only_hse_reviews_and_closes_a_hazard_with_no_action(
        hse_manager, test_engine, db_session):
    """★ c20-hazard: "a hazard can be reviewed and closed without a corrective
    action, but only by the HSE role." On the hazard and on My Actions — even
    a review task put in somebody else's name."""
    _, hse = hse_manager
    h = await _hazard_with_no_open_action(hse, db_session)
    sup = await make_user(test_engine, role="area_supervisor")
    task = await task_service.open_task(
        db_session, task_type=task_service.TASK_REVIEW_CAPAS, doc_type=task_service.DOC_HAZARD,
        doc_id=uuid.UUID(h["id"]), doc_number=h["hazard_no"], title="Review",
        assigned_role="ehs_manager", assigned_user_id=sup.id)
    await db_session.flush()
    task_id = task.id
    async with authed_client(make_token(sup.id, sup.role), db_session) as c:
        assert (await c.post(f"/api/v1/actions/reviews/{task_service.DOC_HAZARD}/{h['id']}")).status_code == 403
        assert (await c.post(f"/api/v1/actions/tasks/{task_id}/reviewed")).status_code == 403
    assert await _status(db_session, h["id"]) == "open"
    done = await hse.post(f"/api/v1/actions/tasks/{task_id}/reviewed")
    assert done.status_code == 204, done.text
    assert await _status(db_session, h["id"]) == "closed"


async def test_hse_ticks_the_box_on_a_hazard_with_no_action_and_it_closes(
        hse_manager, db_session):
    _, hse = hse_manager
    h = await _hazard_with_no_open_action(hse, db_session)
    ticked = await hse.post(f"/api/v1/actions/reviews/{task_service.DOC_HAZARD}/{h['id']}")
    assert ticked.status_code == 200, ticked.text
    assert await _status(db_session, h["id"]) == "closed"


# ── 4. A scheduled round with no plant area ──────────────────────────────────

async def _schedule(hse, template_id, **kw):
    return await hse.post("/api/v1/forms/schedules", json={
        "template_id": template_id, "name": "Gantry check", "frequency": "monthly",
        "next_due_on": plant_today().isoformat(), "assigned_role": "area_supervisor", **kw})


async def test_an_area_supervisor_schedule_needs_a_plant_area_or_a_person(
        hse_manager, db_session):
    _, hse = hse_manager
    t = await _checklist(hse)
    refused = await _schedule(hse, t["id"])
    assert refused.status_code == 422 and "plant area" in refused.text
    area, _ = await _dosing(db_session)
    assert (await _schedule(hse, t["id"], location_ids=[str(area)])).status_code == 201
    me = user_id_of(hse)
    assert (await _schedule(hse, t["id"], assigned_user_id=me)).status_code == 201
    assert (await _schedule(hse, t["id"], assigned_role="ehs_coordinator")).status_code == 201


async def test_naming_the_schedule_s_area_moves_its_waiting_round_off_hse_s_list(
        hse_manager, test_engine, db_session):
    """★ c20-other: "why am I seeing this plant area message … the plant area
    listed in this form has a person responsible listed." The schedule named
    no area, so its round had none; it is said as such, and giving the
    schedule its area moves the round to that area's person."""
    from app.models.area_owner import AreaOwner
    from app.models.schedule import FormSchedule
    _, hse = hse_manager
    t = await _checklist(hse, name=f"Gantry {uuid.uuid4().hex[:4]}")
    sched = FormSchedule(id=uuid.uuid4(), template_id=uuid.UUID(t["id"]), name="Gantry",
                         frequency="monthly", rotation="none", department_ids=[], location_ids=[],
                         assigned_role="area_supervisor", lead_days=7,
                         next_due_on=plant_today(), is_active=True)
    db_session.add(sched)
    await db_session.flush()
    run = FormScheduleRun(id=uuid.uuid4(), schedule_id=sched.id, template_id=sched.template_id,
                          due_on=plant_today(), status="missed")
    db_session.add(run)
    await db_session.flush()
    run_id, sched_id = run.id, sched.id
    await task_service.open_task(
        db_session, task_type=task_service.TASK_DO_FORM, doc_type=task_service.DOC_RUN,
        doc_id=run_id, doc_number="RUN", title=t["name"], assigned_role="area_supervisor")
    await db_session.flush()

    counted = (await hse.get("/api/v1/actions/unattributed")).json()
    assert t["name"] in counted["no_area_examples"]
    assert t["name"] not in counted["examples"]
    assert counted["no_area"] >= 1

    area, path = await _dosing(db_session)
    owner = await make_user(test_engine, role="area_supervisor", full_name="Tomas Reyes")
    db_session.add(AreaOwner(id=uuid.uuid4(), user_id=owner.id, user_name=owner.full_name,
                             location_id=area, location_path=path))
    await db_session.flush()
    edited = await hse.patch(f"/api/v1/forms/schedules/{sched_id}", json={
        "template_id": t["id"], "name": "Gantry", "frequency": "monthly",
        "next_due_on": _due(30), "assigned_role": "area_supervisor",
        "location_ids": [str(area)], "is_active": True})
    assert edited.status_code == 200, edited.text
    db_session.expire_all()
    assert (await db_session.get(FormScheduleRun, run_id)).location_id == area
    counted = (await hse.get("/api/v1/actions/unattributed")).json()
    assert t["name"] not in counted["no_area_examples"] + counted["examples"]
    async with authed_client(make_token(owner.id, owner.role), db_session) as c:
        mine = (await c.get("/api/v1/actions/mine/tasks")).json()
    assert str(run_id) in {x["document_id"] for x in mine}, "the area's person has it"


# ── 5. The 4 × 6 in label ────────────────────────────────────────────────────

class TestTheZebraLabel:
    def _label(self, **kw):
        base = dict(product_identifier="Sodium Hypochlorite 12%", signal_word="Danger",
                    pictograms=["GHS05", "GHS07", "GHS09"],
                    hazard_statements=[{"code": "H314", "text": "Causes severe skin burns and eye damage."}],
                    precautionary_statements=[{"code": "P280", "text": "Wear protective gloves and eye protection."}],
                    ppe_note="Gloves and goggles", first_aid="Rinse with water for 15 minutes.",
                    supplier="Acme Chemicals Ltd", supplier_contact="1-800-555-0100",
                    emergency_contact="CANUTEC 1-888-226-8832",
                    approved_at=datetime(2026, 12, 1), approved_by_name="Marie Tremblay")
        base.update(kw)
        return SimpleNamespace(**base)

    def test_it_is_a_6_by_4_landscape_page_with_nothing_under_8_points(self):
        """★ UAT 21, TC-11 turned it: 6 in wide × 4 in tall."""
        from reportlab.lib.units import inch

        from app.services import label_pdf
        from tests.test_label_revision import _pdf_text_sizes
        pdf, used, omitted = label_pdf.render_with_omitted(
            self._label(), chemical_id="abc", copies=2, size="bottle", sds_available=True)
        assert used.code == "bottle" and omitted == 0
        assert used.page == (6 * inch, 4 * inch)
        assert pdf.count(b"/MediaBox [ 0 0 432 288 ]") == 2, "two pages, 6 in wide, 4 in tall"
        drawn = _pdf_text_sizes(pdf)
        assert min(pt for pt, _ in drawn) >= 8, sorted(drawn)[:3]
        words = " ".join(t for _, t in drawn)
        for must in ("Sodium Hypochlorite", "DANGER", "Causes severe skin burns",
                     "Wear protective gloves", "Gloves and goggles", "CANUTEC", "Scan for the SDS"):
            assert must in words, must

    def test_fit_picks_it_for_a_short_label_and_the_large_one_is_unchanged(self):
        from app.services import label_pdf
        _, used = label_pdf.render(self._label(), chemical_id="abc", copies=1)
        assert used.code == "bottle"
        _, sheet = label_pdf.render(self._label(), chemical_id="abc", copies=1, size="sheet")
        assert sheet.page is None and not sheet.zebra
