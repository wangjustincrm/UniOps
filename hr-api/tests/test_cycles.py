"""Semi-annual / annual cycles (PRD §4, §6; design §9 slice 2)."""
import uuid
from datetime import timedelta

import sqlalchemy as sa
import pytest

from app.core import clock
from app.models.external import Task

pytestmark = pytest.mark.asyncio
P = "/api/v1/performance"


@pytest.fixture
async def people(world):
    gm = await world.employee("000001", "Gina Manager", "General Manager")
    sup = await world.employee("000010", "Sam Supervisor", "Production Supervisor", parent=gm)
    lead = await world.employee("000020", "Lee Lead", "Production Lead Hand", parent=sup)
    op = await world.employee("000030", "Ola Operator", "Machine Operator", parent=lead)
    paper = await world.employee("000031", "Pat Paper", "Machine Operator", parent=lead, user=False)
    orphan = await world.employee("000040", "Oscar Orphan", "Clerk")            # nobody above
    hr = await world.employee("000099", "Sana Shah", "HR Generalist", parent=gm)
    await world.grant(hr, "hr_performance")
    await world.run("update employees set is_manager=true where id=:i", i=sup["employee_id"])
    await world.run("update employees set pay_type='hourly' where id in (:a, :b)", a=op["employee_id"], b=paper["employee_id"])
    await world.head(gm)
    return {"gm": gm, "sup": sup, "op": op, "paper": paper, "orphan": orphan, "hr": hr}


def cycle_body(**kw):
    body = {"name": "2027 Semi-annual", "type": "semi_annual", "period_start": "2027-01-01", "period_end": "2027-06-30",
            "assessment_due": "2027-07-15", "share_due": "2027-07-31", "ack_due": "2027-08-15", "population": {}}
    return body | kw


async def assert_buckets_match_the_list(hr, cid):
    """Each "By stage" button on the cycle page lists as many reviews as it counts."""
    stages = (await hr.get(f"{P}/cycles/{cid}")).json()["dashboard"]["stages"]
    assert stages
    for key, n in stages.items():
        items = (await hr.get(f"{P}/reviews?cycle_id={cid}&stage={key}&status=")).json()["items"]
        assert len(items) == n, (key, n, len(items))
    return stages


async def make(hr, **kw):
    r = await hr.post(f"{P}/cycles", json=cycle_body(**kw))
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_cycles_are_hr_only(as_user, people):
    op = await as_user(people["op"])
    assert (await op.get(f"{P}/cycles")).status_code == 403
    assert (await op.post(f"{P}/cycles", json=cycle_body())).status_code == 403


async def test_dates_must_be_in_order(as_user, people):
    hr = await as_user(people["hr"])
    r = await hr.post(f"{P}/cycles", json=cycle_body(share_due="2027-07-01"))
    assert r.status_code == 422


async def test_preview_assigns_forms_and_flags_blocks_and_warnings(as_user, people):
    hr = await as_user(people["hr"])
    cid = await make(hr)
    p = (await hr.get(f"{P}/cycles/{cid}")).json()["preview"]
    rows = {r["employee_number"]: r for r in p["items"]}
    assert rows["000010"]["form"] == "manager" and rows["000030"]["form"] == "salaried"      # Manager tick
    assert rows["000030"]["reviewer"] == "Sam Supervisor"                                   # lead hand skipped
    assert rows["000031"]["paper"] is True
    assert rows["000040"]["blocks"] and rows["000001"]["blocks"]                            # nobody above either
    assert p["counts"]["blocked"] == 2 and p["counts"]["paper"] == 1


async def test_launch_is_refused_while_anyone_is_blocked_then_creates_reviews(as_user, people, world):
    hr = await as_user(people["hr"])
    cid = await make(hr)
    r = await hr.post(f"{P}/cycles/{cid}/launch")
    assert r.status_code == 409 and "Oscar Orphan" in r.json()["detail"]
    # Exclude the orphan; only hourly operators.
    body = cycle_body(population={"exclude_ids": [str(people["orphan"]["employee_id"])], "pay_types": ["hourly"]})
    assert (await hr.put(f"{P}/cycles/{cid}", json=body)).status_code == 200
    assert (await hr.post(f"{P}/cycles/{cid}/launch")).json() == {"reviews": 2}
    c = (await hr.get(f"{P}/cycles/{cid}")).json()
    assert c["status"] == "launched" and c["dashboard"]["total"] == 2
    assert (await hr.put(f"{P}/cycles/{cid}", json=body)).status_code == 409                 # no longer a draft
    tasks = (await world.db.execute(sa.select(Task).where(Task.is_completed.is_(False)))).scalars().all()
    assert {t.assigned_user_id for t in tasks} == {people["sup"]["id"]}


async def test_cycle_review_flow_closes_on_acknowledgement(as_user, people, world):
    hr, sup, op = await as_user(people["hr"]), await as_user(people["sup"]), await as_user(people["op"])
    cid = await make(hr, population={"include_ids": [str(people["op"]["employee_id"])], "pay_types": ["salaried"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    [row] = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    rid = row["id"]
    assert row["form"] == "salaried" and row["due_date"] == "2027-07-15"
    answers = {"ratings": {k: 3 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "Reliable", "growth": "Training"}}
    assert (await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": answers})).json()["missing"] == []
    assert (await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")).status_code == 200
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["due_date"] == "2027-07-31"            # share due
    await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "system"})
    assert (await op.post(f"{P}/reviews/{rid}/rounds/1/acknowledge", json={"comments": "ok"})).status_code == 200
    r = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert r["status"] == "closed" and r["outcome"] is None
    assert not (await world.db.execute(sa.select(Task).where(Task.document_id == r["id"], Task.is_completed.is_(False)))).first()
    assert (await hr.post(f"{P}/cycles/{cid}/close", json={})).json() == {"closed_incomplete": 0}


async def test_force_close_and_not_acknowledged(as_user, people, world):
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    rows = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    paper = next(r for r in rows if r["employee_number"] == "000031")
    answers = {"ratings": {k: 3 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "a", "growth": "b"}}
    await sup.put(f"{P}/reviews/{paper['id']}/rounds/1/answers", json={"answers": answers})
    await sup.post(f"{P}/reviews/{paper['id']}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{paper['id']}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "paper"})
    assert (await sup.post(f"{P}/reviews/{paper['id']}/rounds/1/not-acknowledged", json={"note": "x"})).status_code == 403
    # PR-RES-09: only after the due date plus the grace period (10 days).
    r = await hr.post(f"{P}/reviews/{paper['id']}/rounds/1/not-acknowledged", json={"note": "Refused to sign"})
    assert r.status_code == 409 and "has until 2027-AUG-25" in r.json()["detail"]
    assert (await hr.get(f"{P}/reviews/{paper['id']}")).json()["rounds"][0]["not_acknowledged_after"] == "2027-08-25"
    await world.run("update hr_review_rounds set due_date = :d where review_id = :r",
                    d=clock.today() - timedelta(days=10), r=uuid.UUID(paper["id"]))
    r = await hr.post(f"{P}/reviews/{paper['id']}/rounds/1/not-acknowledged", json={"note": "Refused to sign"})
    assert r.status_code == 409                                                   # the last day of grace
    await world.run("update hr_review_rounds set due_date = :d where review_id = :r",
                    d=clock.today() - timedelta(days=11), r=uuid.UUID(paper["id"]))
    r = await hr.post(f"{P}/reviews/{paper['id']}/rounds/1/not-acknowledged", json={"note": "Refused to sign"})
    assert r.status_code == 200, r.text
    assert (await hr.get(f"{P}/reviews/{paper['id']}")).json()["rounds"][0]["closed_how"] == "not_acknowledged"
    assert await assert_buckets_match_the_list(hr, cid) == {"closed": 1, "assessment": 1}
    r = await hr.post(f"{P}/cycles/{cid}/close", json={})
    assert r.status_code == 409
    assert (await hr.post(f"{P}/cycles/{cid}/close", json={"force": True})).status_code == 422
    assert (await hr.post(f"{P}/cycles/{cid}/close", json={"force": True, "reason": "Year end"})).json() == {"closed_incomplete": 1}
    assert await assert_buckets_match_the_list(hr, cid) == {"closed": 1, "closed_incomplete": 1}
    other = next(r for r in rows if r["employee_number"] == "000030")
    assert (await hr.get(f"{P}/reviews/{other['id']}")).json()["status"] == "closed_incomplete"


async def test_add_employee_extend_and_cancel(as_user, people, world):
    hr = await as_user(people["hr"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    r = await hr.post(f"{P}/cycles/{cid}/employees", json={"employee_id": str(people["sup"]["employee_id"]), "form": "salaried"})
    assert r.status_code == 201
    assert (await hr.post(f"{P}/cycles/{cid}/employees", json={"employee_id": str(people["sup"]["employee_id"])})).status_code == 409
    assert (await hr.post(f"{P}/cycles/{cid}/extend", json={"assessment_due": "2027-07-25"})).status_code == 200
    items = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    assert {i["due_date"] for i in items} == {"2027-07-25"} and len(items) == 3
    assert (await hr.post(f"{P}/cycles/{cid}/cancel", json={"reason": "Wrong period"})).status_code == 200
    items = (await hr.get(f"{P}/reviews?cycle_id={cid}&status=")).json()["items"]
    assert {i["status"] for i in items} == {"withdrawn"}
    assert not (await world.db.execute(sa.select(Task).where(Task.is_completed.is_(False)))).first()


async def test_copy_shifts_dates_by_one_period(as_user, people):
    hr = await as_user(people["hr"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    new = (await hr.post(f"{P}/cycles/{cid}/copy")).json()["id"]
    c = (await hr.get(f"{P}/cycles/{new}")).json()
    assert (c["period_start"], c["period_end"], c["ack_due"]) == ("2027-07-01", "2027-12-31", "2028-02-15")
    assert c["population"] == {"pay_types": ["hourly"]} and c["status"] == "draft"


async def test_a_long_cycle_name_launches_adds_and_copies(as_user, people):
    """A name up to 120 characters is accepted; the round label (40) and the
    copy's name (120) are cut to fit instead of failing with a 500."""
    hr = await as_user(people["hr"])
    name = "2027 Semi-annual performance review for the plant and office, all departments, salaried and hourly "
    name += "x" * (120 - len(name))
    cid = await make(hr, name=name, population={"pay_types": ["hourly"]})
    r = await hr.post(f"{P}/cycles/{cid}/launch")
    assert r.status_code == 200, r.text
    r = await hr.post(f"{P}/cycles/{cid}/employees", json={"employee_id": str(people["sup"]["employee_id"]), "form": "salaried"})
    assert r.status_code == 201, r.text
    [row, *_] = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    assert row["current_round"] == name[:40].rstrip()
    new = (await hr.post(f"{P}/cycles/{cid}/copy")).json()["id"]
    copied = (await hr.get(f"{P}/cycles/{new}")).json()["name"]
    assert len(copied) <= 120 and copied.endswith(" (copy)")
    again = (await hr.post(f"{P}/cycles/{new}/copy")).json()["id"]
    assert len((await hr.get(f"{P}/cycles/{again}")).json()["name"]) <= 120


async def test_annual_shows_the_semi_annual_of_the_same_year(as_user, people, world):
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    pop = {"include_ids": [str(people["op"]["employee_id"])], "department_ids": [str(uuid.uuid4())]}
    semi = await make(hr, population=pop)
    await hr.post(f"{P}/cycles/{semi}/launch")
    [s] = (await hr.get(f"{P}/reviews?cycle_id={semi}")).json()["items"]
    answers = {"ratings": {k: 4 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "Great", "growth": "More"}}
    await sup.put(f"{P}/reviews/{s['id']}/rounds/1/answers", json={"answers": answers})
    annual = await make(hr, name="2027 Annual", type="annual", period_start="2027-01-01", period_end="2027-12-31",
                        assessment_due="2028-01-15", share_due="2028-01-31", ack_due="2028-02-15", population=pop)
    await hr.post(f"{P}/cycles/{annual}/launch")
    [a] = (await hr.get(f"{P}/reviews?cycle_id={annual}")).json()["items"]
    d = (await hr.get(f"{P}/reviews/{a['id']}")).json()
    assert d["semi_annual"]["number"] == s["number"]
    assert d["semi_annual"]["rounds"][0]["answers"]["ratings"]["safety"] == 4

    # The semi-annual has its own access and its own view log.
    from app.models.performance import HrReviewEvent

    async def views_of(review_id):
        await world.db.flush()
        return list((await world.db.execute(sa.select(HrReviewEvent.actor_name).where(
            HrReviewEvent.review_id == uuid.UUID(review_id), HrReviewEvent.action == "viewed"))).scalars())
    assert views_of and "Sana Shah" in await views_of(s["id"])
    vic = await world.employee("000070", "Vic Viewer", "Plant Director")
    g = await hr.post(f"{P}/grants", json={"grantee_user_id": str(vic["id"]), "employee_ids": [str(people["op"]["employee_id"])]})
    assert g.status_code == 201
    op, viewer = await as_user(people["op"]), await as_user(vic)
    await sup.put(f"{P}/reviews/{a['id']}/rounds/1/answers", json={"answers": answers})
    for rid in (a["id"],):
        assert (await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")).status_code == 200
        await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2028-01-20", "mode": "system"})
        assert (await op.post(f"{P}/reviews/{rid}/rounds/1/acknowledge", json={})).status_code == 200
    d = (await viewer.get(f"{P}/reviews/{a['id']}")).json()
    assert d["my_roles"] == ["viewer"] and d["semi_annual"] is None          # refused: the semi-annual is not closed
    assert "Vic Viewer" not in await views_of(s["id"])
    assert (await op.get(f"{P}/reviews/{a['id']}")).json()["semi_annual"]["rounds"][0]["answers"] is None  # not shared
    assert (await sup.post(f"{P}/reviews/{s['id']}/rounds/1/submit")).status_code == 200
    await sup.post(f"{P}/reviews/{s['id']}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "system"})
    assert (await op.post(f"{P}/reviews/{s['id']}/rounds/1/acknowledge", json={})).status_code == 200
    d = (await viewer.get(f"{P}/reviews/{a['id']}")).json()
    assert d["semi_annual"]["rounds"][0]["answers"]["ratings"]["safety"] == 4   # allowed: now closed
    assert "Vic Viewer" in await views_of(s["id"])


async def test_a_new_supervisor_reading_the_semi_annual_through_the_annual_is_logged(as_user, people, world):
    """PR-PRV-03 exempts only the semi-annual's own employee, supervisor and
    department manager. A new supervisor who sees it through the annual is logged."""
    from app.models.performance import HrReviewEvent
    hr, sup, op, gm = [await as_user(people[w]) for w in ("hr", "sup", "op", "gm")]
    nina = await world.employee("000011", "Nina New", "Production Supervisor", parent=people["gm"])
    pop = {"include_ids": [str(people["op"]["employee_id"])], "department_ids": [str(uuid.uuid4())]}
    semi = await make(hr, population=pop)
    await hr.post(f"{P}/cycles/{semi}/launch")
    [s] = (await hr.get(f"{P}/reviews?cycle_id={semi}")).json()["items"]
    answers = {"ratings": {k: 4 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "Great", "growth": "More"}}
    await sup.put(f"{P}/reviews/{s['id']}/rounds/1/answers", json={"answers": answers})
    assert (await sup.post(f"{P}/reviews/{s['id']}/rounds/1/submit")).status_code == 200
    await sup.post(f"{P}/reviews/{s['id']}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "system"})
    assert (await op.post(f"{P}/reviews/{s['id']}/rounds/1/acknowledge", json={})).status_code == 200
    annual = await make(hr, name="2027 Annual", type="annual", period_start="2027-01-01", period_end="2027-12-31",
                        assessment_due="2028-01-15", share_due="2028-01-31", ack_due="2028-02-15", population=pop)
    await hr.post(f"{P}/cycles/{annual}/launch")
    [a] = (await hr.get(f"{P}/reviews?cycle_id={annual}")).json()["items"]
    r = await hr.post(f"{P}/reviews/{a['id']}/reviewer", json={"reviewer_employee_id": str(nina["employee_id"]),
                                                                "reason": "Sam moved"})
    assert r.status_code == 200

    async def viewers():
        await world.db.flush()
        return list((await world.db.execute(sa.select(HrReviewEvent.actor_name).where(
            HrReviewEvent.review_id == uuid.UUID(s["id"]), HrReviewEvent.action == "viewed"))).scalars())
    d = (await gm.get(f"{P}/reviews/{a['id']}")).json()                          # the semi-annual's own dept manager
    assert d["semi_annual"]["number"] == s["number"] and "Gina Manager" not in await viewers()
    nn = await as_user(nina)
    d = (await nn.get(f"{P}/reviews/{a['id']}")).json()
    assert d["my_roles"] == ["reviewer"] and d["semi_annual"]["rounds"][0]["answers"]["ratings"]["safety"] == 4
    assert "Nina New" in await viewers()


async def test_review_list_filters_and_export(as_user, people):
    hr = await as_user(people["hr"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    assert [r["employee_number"] for r in (await hr.get(f"{P}/reviews?cycle_id={cid}&paper=true")).json()["items"]] == ["000031"]
    assert len((await hr.get(f"{P}/reviews?cycle_id={cid}&stage=assessment")).json()["items"]) == 2
    assert len((await hr.get(f"{P}/reviews?cycle_id={cid}&form=manager")).json()["items"]) == 0
    x = await hr.get(f"{P}/reviews-export?cycle_id={cid}")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    d = (await hr.get(f"{P}/cycles/{cid}")).json()["dashboard"]
    assert d["stages"] == {"assessment": 2} and d["completion"] == 0


async def test_export_keeps_formula_like_text_as_text(as_user, people, world):
    """A job title from ADP like =HYPERLINK(...) must not become a formula."""
    import io
    from openpyxl import load_workbook
    hr = await as_user(people["hr"])
    await world.run("update employees set job_title='=HYPERLINK(\"http://x\",\"y\")', display_name='+Ola' where id=:i",
                    i=people["op"]["employee_id"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    x = await hr.get(f"{P}/reviews-export?cycle_id={cid}")
    ws = load_workbook(io.BytesIO(x.content)).active
    cells = [c for row in ws.iter_rows(min_row=2) for c in row if isinstance(c.value, str) and c.value[:1] in "=+"]
    assert cells and all(c.data_type == "s" for c in cells)
    events = (await hr.get(f"{P}/reviews/{(await hr.get(f'{P}/reviews?cycle_id={cid}')).json()['items'][0]['id']}")).json()["events"]
    assert any(e["action"] == "exported" for e in events)


async def test_one_task_per_reviewer_and_step_for_a_cycle(as_user, people, world):
    """PR-CYC-12: a reviewer gets one task for the cycle, counting the employees,
    not one per review; it is updated in place and closes with the last review."""
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    cid = await make(hr, population={"pay_types": ["hourly"]})          # Ola and Pat, both Sam's
    await hr.post(f"{P}/cycles/{cid}/launch")

    async def open_tasks():
        await world.db.flush()
        return list((await world.db.execute(sa.select(Task).where(Task.is_completed.is_(False))
                                            .execution_options(populate_existing=True))).scalars())

    [t] = await open_tasks()
    assert (t.document_type, t.type, t.assigned_user_id) == ("hr_cycle", "complete_hr_review", people["sup"]["id"])
    assert t.title == "Complete performance reviews: 2027 Semi-annual (2)" and t.due_date.isoformat() == "2027-07-15"
    first_id = t.id

    answers = {"ratings": {k: 3 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "a", "growth": "b"}}
    rows = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    ola = next(r for r in rows if r["employee_number"] == "000030")
    await sup.put(f"{P}/reviews/{ola['id']}/rounds/1/answers", json={"answers": answers})
    await sup.post(f"{P}/reviews/{ola['id']}/rounds/1/submit")
    tasks_now = {t.type: t for t in await open_tasks()}
    assert tasks_now["complete_hr_review"].id == first_id                          # updated, not re-created
    assert tasks_now["complete_hr_review"].title.endswith("(1)")
    assert tasks_now["share_hr_review"].title == "Share performance reviews with employees: 2027 Semi-annual (1)"

    await sup.post(f"{P}/reviews/{ola['id']}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "system"})
    by_type = sorted((t.type, t.document_type) for t in await open_tasks())
    assert by_type == [("acknowledge_hr_review", "hr_review"), ("complete_hr_review", "hr_cycle")]

    await hr.post(f"{P}/cycles/{cid}/close", json={"force": True, "reason": "done"})
    assert [t.type for t in await open_tasks()] == []


async def test_two_recomputes_of_one_cycle_do_not_duplicate_a_task(as_user, people, world):
    """Review round 8: a reviewer's request and the sweep recompute the same cycle
    at once. The cycle lock makes the second wait and then see the first's
    committed task, so there is one share task, not two."""
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.services import tasks
    from tests.conftest import ASYNC_URL
    hr = await as_user(people["hr"])
    cid = await make(hr, population={"pay_types": ["hourly"]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    rows = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    await world.db.commit()                                   # other connections must see the cycle

    engine = create_async_engine(ASYNC_URL, connect_args={"ssl": False})
    Session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with Session() as s1, Session() as s2:
            # s1 = the reviewer's submit: moves Ola's round on and recomputes, not committed yet.
            await s1.execute(sa.text("update hr_review_rounds set stage='ready_to_share' where review_id=:r"),
                             {"r": rows[0]["id"]})
            await tasks.sync_cycle(s1, uuid.UUID(cid))
            # s2 = the sweep, starting before s1 commits.
            sweep = asyncio.create_task(tasks.sync_cycle(s2, uuid.UUID(cid)))
            await asyncio.sleep(0.5)
            assert not sweep.done()                           # waits on the cycle lock
            await s1.commit()
            await sweep
            await s2.commit()
        async with Session() as s3:
            share = (await s3.execute(sa.text(
                "select count(*) from tasks where type='share_hr_review' and not is_completed"))).scalar()
            assert share == 1
    finally:
        await engine.dispose()


async def test_employee_who_lost_their_sign_in_after_sharing_gets_an_upload_task(as_user, people, world):
    """Review round 8: shared in the system, then the employee's account is
    deactivated. Nobody can acknowledge it in UniOps, so the reviewer must get
    the upload task instead of nobody getting anything."""
    from app.services import sweep
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    cid = await make(hr, population={"include_ids": [str(people["op"]["employee_id"])], "department_ids": [str(uuid.uuid4())]})
    await hr.post(f"{P}/cycles/{cid}/launch")
    [r] = (await hr.get(f"{P}/reviews?cycle_id={cid}")).json()["items"]
    answers = {"ratings": {k: 3 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
               "comments": {"strengths": "a", "growth": "b"}}
    await sup.put(f"{P}/reviews/{r['id']}/rounds/1/answers", json={"answers": answers})
    await sup.post(f"{P}/reviews/{r['id']}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{r['id']}/rounds/1/share", json={"meeting_date": "2027-07-20", "mode": "system"})
    await world.run("update users set is_active=false where id=:u", u=people["op"]["id"])
    await sweep.run_once(world.db)
    await world.db.flush()
    open_ = (await world.db.execute(sa.select(Task.type, Task.document_type, Task.assigned_user_id)
                                    .where(Task.is_completed.is_(False)))).all()
    assert open_ == [("upload_signed_hr_review", "hr_cycle", people["sup"]["id"])]
