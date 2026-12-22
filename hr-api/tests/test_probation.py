"""Probation reviews end to end, access, tasks and paper (PRD §5, §9, §10, §12)."""
from datetime import date

import pytest
import sqlalchemy as sa

from app.models.external import Task

pytestmark = pytest.mark.asyncio

P = "/api/v1/performance"


@pytest.fixture
async def people(world):
    """GM (no sign-in) > Supervisor > Lead Hand > Operator. Sana is HR."""
    gm = await world.employee("000001", "Gina Manager", "General Manager", user=False)
    sup = await world.employee("000010", "Sam Supervisor", "Production Supervisor", parent=gm)
    lead = await world.employee("000020", "Lee Lead", "Production Lead Hand", parent=sup)
    op = await world.employee("000030", "Ola Operator", "Machine Operator", parent=lead, hire_date=date(2026, 11, 2))
    paper = await world.employee("000031", "Pat Paper", "Machine Operator", parent=lead, user=False)
    hr = await world.employee("000099", "Sana Shah", "HR Generalist")
    await world.grant(hr, "hr_performance")
    admin = await world.employee("000098", "Ada Admin", "IT", role="system_admin")
    await world.head(sup)
    return {"gm": gm, "sup": sup, "lead": lead, "op": op, "paper": paper, "hr": hr, "admin": admin}


def probation_answers(text=True, overall=2):
    a = {"ratings": {k: 2 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
         "overall": overall}
    if text:
        a["comments"] = {"strengths": "Careful", "improvement": "Speed", "goals": "Forklift training"}
    return a


async def start(client, people, who="op", start_date="2026-11-02", **kw):
    r = await client.post(f"{P}/reviews/probation", json={
        "employee_id": str(people[who]["employee_id"]), "start_date": start_date, "reason": "new_hire", **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def open_tasks(db, review_id):
    await db.flush()
    return list((await db.execute(sa.select(Task).where(Task.document_id == review_id, Task.is_completed.is_(False))
                                  .execution_options(populate_existing=True))).scalars())


# ── Access ───────────────────────────────────────────────────────────────────

async def test_system_admin_alone_is_refused_and_hr_role_is_let_in(as_user, people):
    """PR-ROL-04: holding system_admin grants nothing here; the HR role does."""
    admin, hr = await as_user(people["admin"]), await as_user(people["hr"])
    assert (await admin.get(f"{P}/probation")).status_code == 403
    assert (await admin.get(f"{P}/me")).json()["is_hr"] is False
    assert (await hr.get(f"{P}/probation")).status_code == 200
    assert (await hr.get(f"{P}/me")).json()["is_hr"] is True


async def test_outsiders_get_not_found_and_admin_cannot_read_a_review(as_user, people):
    hr = await as_user(people["hr"])
    rid = await start(hr, people)
    for who in ("admin", "paper", "gm"):
        if people[who]["id"]:
            assert (await (await as_user(people[who])).get(f"{P}/reviews/{rid}")).status_code == 404


# ── Start ────────────────────────────────────────────────────────────────────

async def test_reviewer_skips_the_lead_hand_and_department_manager_comes_from_the_chart(as_user, people, db):
    hr = await as_user(people["hr"])
    preview = (await hr.get(f"{P}/employees/{people['op']['employee_id']}/reviewer")).json()
    assert preview["reviewer"]["name"] == "Sam Supervisor" and preview["reviewer"]["has_sign_in"]
    rid = await start(hr, people)
    r = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert r["reviewer_name"] == "Sam Supervisor" and r["entered_by_hr"] is False
    assert [(x["label"], x["due_date"], x["stage"]) for x in r["rounds"]] == [
        ("4 weeks", "2026-11-30", "assessment"), ("10 weeks", "2027-01-11", "waiting"), ("16 weeks", "2027-02-22", "waiting")]
    assert r["number"].startswith("PRV-2026-")


async def test_reviewer_without_sign_in_means_hr_enters_it(as_user, people, world):
    hr = await as_user(people["hr"])
    rid = await start(hr, people, who="sup")         # the GM above has no sign-in
    r = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert r["entered_by_hr"] and r["reviewer_name"] == "Gina Manager" and r["can_assess"]
    [task] = await open_tasks(world.db, r["id"])
    assert task.assigned_role == "hr_performance" and task.assigned_user_id is None


async def test_one_open_probation_per_employee_and_leavers_refused(as_user, people, world):
    hr = await as_user(people["hr"])
    await start(hr, people)
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": "2026-11-09", "reason": "new_hire"})
    assert r.status_code == 409
    await world.run("update employees set status='left' where id=:i", i=people["paper"]["employee_id"])
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["paper"]["employee_id"]),
                                                       "start_date": "2026-11-09", "reason": "new_hire"})
    assert r.status_code == 409


async def test_no_one_above_needs_a_reviewer_chosen_by_hand(as_user, people):
    hr = await as_user(people["hr"])
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["gm"]["employee_id"]),
                                                       "start_date": "2026-11-09", "reason": "promotion"})
    assert r.status_code == 409 and "by hand" in r.json()["detail"]
    rid = await start(hr, people, who="gm", reviewer_employee_id=str(people["hr"]["employee_id"]))
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["reviewer_name"] == "Sana Shah"


# ── The flow ─────────────────────────────────────────────────────────────────

async def test_full_probation_in_the_system(as_user, people, world):
    hr, sup, op = await as_user(people["hr"]), await as_user(people["sup"]), await as_user(people["op"])
    rid = await start(hr, people)
    [t] = await open_tasks(world.db, rid)
    assert t.type == "complete_hr_review" and t.assigned_user_id == people["sup"]["id"]
    assert "Ola" not in t.title and "PRV-" in t.title                     # no names in titles

    # The employee sees the review exists, but no content before it is shared (PR-WF-02).
    mine = (await op.get(f"{P}/reviews/{rid}")).json()
    assert mine["rounds"][0]["answers"] is None and mine["my_roles"] == ["employee"]
    assert (await op.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers()})).status_code == 403

    # Draft, submit, share.
    r = await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers(text=False)})
    assert r.json()["missing"] == []
    assert (await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")).status_code == 200
    assert (await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "system"})).status_code == 200
    types = sorted((t.type, t.assigned_user_id == people["op"]["id"]) for t in await open_tasks(world.db, rid))
    assert types == [("acknowledge_hr_review", True), ("complete_hr_review", False)]   # 10-week round opened too

    mine = (await op.get(f"{P}/reviews/{rid}")).json()
    assert mine["rounds"][0]["answers"]["overall"] == 2 and mine["rounds"][0]["overall_label"] == "Meets Expectations"
    assert mine["rounds"][1]["answers"] is None
    r = await op.post(f"{P}/reviews/{rid}/rounds/1/acknowledge", json={"disagree": True})
    assert r.status_code == 422                                                   # disagreement needs a comment
    assert (await op.post(f"{P}/reviews/{rid}/rounds/1/acknowledge", json={"comments": "Thanks"})).status_code == 200

    # 10 weeks: text sections required now.
    await sup.put(f"{P}/reviews/{rid}/rounds/2/answers", json={"answers": probation_answers(text=False)})
    r = await sup.post(f"{P}/reviews/{rid}/rounds/2/submit")
    assert r.status_code == 422 and "Strengths" in r.json()["detail"]
    for seq in (2, 3):
        await sup.put(f"{P}/reviews/{rid}/rounds/{seq}/answers", json={"answers": probation_answers()})
        assert (await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/submit")).status_code == 200
        await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/share", json={"meeting_date": "2027-01-11", "mode": "system"})
        await op.post(f"{P}/reviews/{rid}/rounds/{seq}/acknowledge", json={})

    [t] = await open_tasks(world.db, rid)
    assert t.type == "record_probation_outcome"
    assert (await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "extend", "note": "More time"})).status_code == 422
    for too_early in ("2027-02-01", "2027-02-22"):                                # on or before the 16-week date
        r = await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "extend", "note": "More time", "extended_to": too_early})
        assert r.status_code == 422 and "16 weeks" in r.json()["detail"]
    assert (await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "extend", "note": "More time",
                                                               "extended_to": "2027-04-01"})).status_code == 200
    [t] = await open_tasks(world.db, rid)
    assert t.type == "decide_probation_outcome" and t.assigned_role == "hr_performance"
    # The employee does not see an outcome HR has not decided (PR-PRB-06),
    # nor that it waits on HR: it still looks like the reviewer's step.
    mine = (await op.get(f"{P}/reviews/{rid}")).json()
    assert mine["outcome"] is None and mine["extended_to"] is None and mine["status"] == "open"
    assert mine["waiting_on"] == "Sam Supervisor"
    [row] = (await op.get(f"{P}/mine")).json()["items"]
    assert row["outcome"] is None and row["status"] == "open" and row["waiting_on"] == "Sam Supervisor"
    assert (await sup.get(f"{P}/reviews/{rid}")).json()["waiting_on"] == "HR"     # the others see where it is
    # The reviewer owes nothing now (PR-TRK-04); HR does.
    assert (await sup.get(f"{P}/todo")).json()["items"] == []
    assert [i["id"] for i in (await hr.get(f"{P}/todo")).json()["items"]] == [rid]
    assert (await sup.get(f"{P}/reviews/{rid}")).json()["outcome"] == "extend"
    assert (await sup.post(f"{P}/reviews/{rid}/outcome/decision", json={"approve": True})).status_code == 403
    assert (await hr.post(f"{P}/reviews/{rid}/outcome/decision", json={"approve": True})).status_code == 200
    r = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert r["status"] == "closed" and r["extended_to"] == "2027-04-01" and not await open_tasks(world.db, rid)
    assert (await op.get(f"{P}/reviews/{rid}")).json()["outcome"] == "extend"   # decided: now shown
    assert [e["action"] for e in r["events"]].count("acknowledged") == 3


async def test_withdrawn_while_waiting_for_hr_shows_withdrawn_and_no_outcome(as_user, people):
    """The employee sees withdrawn as withdrawn (only awaiting_hr is masked),
    and never an outcome HR did not approve."""
    hr, sup, op = await as_user(people["hr"]), await as_user(people["sup"]), await as_user(people["op"])
    rid = await start(hr, people)
    for seq in (1, 2, 3):
        await sup.put(f"{P}/reviews/{rid}/rounds/{seq}/answers", json={"answers": probation_answers()})
        await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/submit")
        await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/share", json={"meeting_date": "2027-02-22", "mode": "system"})
        await op.post(f"{P}/reviews/{rid}/rounds/{seq}/acknowledge", json={})
    r = await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "not_confirmed", "note": "Not a fit"})
    assert r.status_code == 200, r.text
    assert (await hr.post(f"{P}/reviews/{rid}/withdraw", json={"reason": "Left"})).status_code == 200
    mine = (await op.get(f"{P}/reviews/{rid}")).json()
    assert mine["status"] == "withdrawn" and mine["outcome"] is None and mine["waiting_on"] is None
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["outcome"] == "not_confirmed"   # HR still sees it


async def test_paper_review_upload_and_file_access(as_user, people, world):
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    rid = await start(hr, people, who="paper")
    await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers()})
    await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "system"})
    assert r.status_code == 409                                                   # no sign-in: print instead
    assert (await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "paper"})).status_code == 200
    assert any(t.type == "upload_signed_hr_review" for t in await open_tasks(world.db, rid))

    pdf = await sup.get(f"{P}/reviews/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01"})
    assert r.status_code == 422                                                   # the scan is required
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01", "disagree": "true",
                       "comments": "Not fair"}, files=[("files", ("scan.exe", b"MZ", "application/x-msdownload"))])
    assert r.status_code == 415
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01", "comments": "ok"},
                       files=[("files", ("p1.pdf", b"%PDF-1.4 page1", "application/pdf")),
                              ("files", ("p2.jpg", b"\xff\xd8\xffjpeg", "image/jpeg"))])
    assert r.status_code == 200, r.text
    detail = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert detail["rounds"][0]["closed_how"] == "paper" and len(detail["files"]) == 2
    f = detail["files"][0]
    assert (await hr.get(f"{P}/reviews/{rid}/files/{f['id']}")).status_code == 200
    admin = await as_user(people["admin"])
    assert (await admin.get(f"{P}/reviews/{rid}/files/{f['id']}")).status_code == 404


async def test_an_upload_must_be_the_type_it_claims(as_user, people, world):
    """The browser's content type follows the file name; the first bytes decide.
    A PDF named .png is refused and nothing is recorded; real files of every
    allowed type are accepted."""
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    rid = await start(hr, people, who="paper")
    await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers()})
    await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "paper"})
    for name, data, ctype in (("scan.png", b"%PDF-1.4 x", "image/png"), ("scan.pdf", b"\x89PNG\r\n\x1a\nx", "application/pdf"),
                              ("scan.jpg", b"GIF89a", "image/jpeg")):
        r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01"},
                           files=[("files", ("ok.pdf", b"%PDF-1.4 fine", "application/pdf")), ("files", (name, data, ctype))])
        assert r.status_code == 422 and name in r.json()["detail"], (name, r.text)
    detail = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert detail["files"] == [] and detail["rounds"][0]["closed_how"] is None      # nothing recorded
    real = [("p.pdf", b"%PDF-1.7\n...", "application/pdf"), ("p.png", b"\x89PNG\r\n\x1a\n...", "image/png"),
            ("p.jpg", b"\xff\xd8\xff\xe0...", "image/jpeg"), ("p.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 ", "image/webp"),
            ("p.heic", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "image/heic")]
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01"},
                       files=[("files", f) for f in real])
    assert r.status_code == 200, r.text
    assert len((await hr.get(f"{P}/reviews/{rid}")).json()["files"]) == len(real)


async def test_a_scan_with_any_file_name_downloads(as_user, people, world):
    """A quote or a non-Latin-1 character in an uploaded file's name must not
    break the download header (RFC 5987 filename* with an ASCII fallback)."""
    from urllib.parse import unquote
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    rid = await start(hr, people, who="paper")
    await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers()})
    await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "paper"})
    names = ["Évaluation signée.pdf", "签字页.pdf", "plain.pdf"]
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"signed_on": "2026-12-01"},
                       files=[("files", (n, b"%PDF-1.4 x", "application/pdf")) for n in names])
    assert r.status_code == 200, r.text
    # A quote does not survive the multipart upload as typed, so store one directly.
    await world.db.flush()
    await world.run("""update hr_review_files set file_name = 'Ann "the scan" \\ v2.pdf' where file_name = 'plain.pdf'""")
    files = (await hr.get(f"{P}/reviews/{rid}")).json()["files"]
    assert sorted(f["file_name"] for f in files) == sorted(names[:2] + ['Ann "the scan" \\ v2.pdf'])
    for f in files:
        d = await hr.get(f"{P}/reviews/{rid}/files/{f['id']}")
        assert d.status_code == 200 and d.content == b"%PDF-1.4 x"
        header = d.headers["content-disposition"]
        assert header.startswith("attachment; filename=\"") and header.isascii()
        assert unquote(header.split("filename*=UTF-8''", 1)[1]) == f["file_name"]


async def test_refusal_closes_the_round(as_user, people):
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    rid = await start(hr, people, who="paper")
    await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers()})
    await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "paper"})
    r = await sup.post(f"{P}/reviews/{rid}/rounds/1/paper", data={"refused": "true", "witness": "Lee Lead"})
    assert r.status_code == 200
    rnd = (await hr.get(f"{P}/reviews/{rid}")).json()["rounds"][0]
    assert rnd["closed_how"] == "refused" and rnd["witness"] == "Lee Lead"


async def test_private_notes_never_reach_the_employee_and_hr_views_are_logged(as_user, people):
    hr, sup, op = await as_user(people["hr"]), await as_user(people["sup"]), await as_user(people["op"])
    rid = await start(hr, people)
    private = await sup.post(f"{P}/reviews/{rid}/notes", json={"body": "Late twice", "shared": False})
    shared = await sup.post(f"{P}/reviews/{rid}/notes", json={"body": "Great safety walk", "shared": True})
    assert private.status_code == shared.status_code == 201
    ids = {n["body"]: n["id"] for n in (await sup.get(f"{P}/reviews/{rid}")).json()["notes"]}
    assert ids == {"Late twice": private.json()["id"], "Great safety walk": shared.json()["id"]}   # the note's real id
    assert [n["body"] for n in (await op.get(f"{P}/reviews/{rid}")).json()["notes"]] == ["Great safety walk"]
    assert (await op.post(f"{P}/reviews/{rid}/notes", json={"body": "x"})).status_code == 403
    assert len((await sup.get(f"{P}/reviews/{rid}")).json()["notes"]) == 2
    await hr.get(f"{P}/reviews/{rid}")
    await hr.get(f"{P}/reviews/{rid}")
    events = (await hr.get(f"{P}/reviews/{rid}")).json()["events"]
    # Logged once for the three refetches (PR-PRV-03: who and when, not every refetch).
    assert [(e["action"], e["actor"]) for e in events].count(("viewed", "Sana Shah")) == 1
    assert (await op.get(f"{P}/reviews/{rid}")).json()["events"] == []


async def test_employee_view_needs_the_one_active_linked_sign_in(as_user, people, world):
    """users.erp_person_code is not unique: a second active sign-in with the
    employee's number gets nothing, and the employee loses the view until it
    is deactivated (then the one remaining sign-in is let in again)."""
    import uuid
    hr, op = await as_user(people["hr"]), await as_user(people["op"])
    rid = await start(hr, people)
    assert (await op.get(f"{P}/reviews/{rid}")).json()["my_roles"] == ["employee"]      # allowed: the one sign-in
    twin = {"id": uuid.uuid4(), "role": "requester"}
    await world.run("insert into users(id, email, full_name, erp_person_code) values (:id, 'twin@example.com', 'Twin', '000030')",
                    id=twin["id"])
    tw = await as_user(twin)
    for c in (tw, op):
        assert (await c.get(f"{P}/reviews/{rid}")).status_code == 404
        assert (await c.get(f"{P}/mine")).json()["items"] == []
    await world.run("update users set is_active=false where id=:id", id=twin["id"])
    assert (await op.get(f"{P}/reviews/{rid}")).json()["my_roles"] == ["employee"]
    assert [i["id"] for i in (await op.get(f"{P}/mine")).json()["items"]] == [rid]


async def test_lists_for_each_person(as_user, people):
    hr, sup, op, lead = [await as_user(people[w]) for w in ("hr", "sup", "op", "lead")]
    rid = await start(hr, people)
    assert [i["id"] for i in (await sup.get(f"{P}/todo")).json()["items"]] == [rid]
    assert [i["id"] for i in (await op.get(f"{P}/mine")).json()["items"]] == [rid]
    assert (await lead.get(f"{P}/todo")).json()["items"] == []
    assert (await lead.get(f"{P}/reviews/{rid}")).status_code == 404            # lead hands never review
    tracker = (await hr.get(f"{P}/probation")).json()["items"]
    assert tracker[0]["waiting_on"] == "Sam Supervisor" and len(tracker[0]["rounds"]) == 3
    assert (await op.get(f"{P}/probation")).status_code == 403


async def test_leavers_are_withdrawn_by_the_sweep(as_user, people, world):
    from app.services import sweep
    hr = await as_user(people["hr"])
    rid = await start(hr, people)
    await world.run("update employees set status='left' where id=:i", i=people["op"]["employee_id"])
    result = await sweep.run_once(world.db)
    assert result["withdrawn"] == 1
    r = (await hr.get(f"{P}/reviews/{rid}")).json()
    assert r["status"] == "withdrawn" and r["withdrawn_reason"] == "Left the company"
    assert not await open_tasks(world.db, rid)


async def test_reassign_moves_the_task(as_user, people, world):
    hr = await as_user(people["hr"])
    rid = await start(hr, people)
    r = await hr.post(f"{P}/reviews/{rid}/reviewer", json={"reviewer_employee_id": str(people["hr"]["employee_id"]),
                                                            "reason": "Sam on leave"})
    assert r.status_code == 200
    [t] = await open_tasks(world.db, rid)
    assert t.assigned_user_id == people["hr"]["id"]
    # Sam heads the department, so he still sees it, now only as department manager.
    sup = await as_user(people["sup"])
    r = (await sup.get(f"{P}/reviews/{rid}")).json()
    assert r["my_roles"] == ["dept_manager"] and r["can_assess"] is False
    assert (await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": {}})).status_code == 403


async def test_form_text_edit_makes_a_new_version_for_new_reviews_only(as_user, people):
    hr = await as_user(people["hr"])
    rid = await start(hr, people)
    r = await hr.put(f"{P}/forms/probation", json={"title": "Progress Review v2"})
    assert r.json() == {"version": 2, "changed": True}
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["form"]["title"] != "Progress Review v2"
    rid2 = await start(hr, people, who="paper")
    assert (await hr.get(f"{P}/reviews/{rid2}")).json()["form"]["title"] == "Progress Review v2"
    assert (await hr.get(f"{P}/forms/weighted/preview.pdf")).content.startswith(b"%PDF")


async def test_rewording_a_title_updates_tasks_in_place(as_user, people, world):
    """A task is matched without its title, so a new wording does not close and
    re-create it (which would e-mail the person again)."""
    from app.models.performance import HrReview
    from app.services import reviews
    hr = await as_user(people["hr"])
    rid = await start(hr, people)
    [before] = await open_tasks(world.db, rid)
    before.title = "old wording"                # as if an older release had worded it so
    await world.db.flush()
    review = await world.db.get(HrReview, before.document_id)
    await reviews.refresh_tasks(world.db, review)
    [after] = await open_tasks(world.db, rid)
    assert after.id == before.id and after.title.startswith("Complete a probation review")


async def test_task_round_lives_in_notify_vars_not_in_the_text(as_user, people, world):
    """Rewording the description must not change which task is which."""
    from app.models.performance import HrReview
    from app.services import reviews, tasks
    hr, sup = await as_user(people["hr"]), await as_user(people["sup"])
    rid = await start(hr, people)
    await sup.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": probation_answers(text=False)})
    await sup.post(f"{P}/reviews/{rid}/rounds/1/submit")
    await sup.post(f"{P}/reviews/{rid}/rounds/1/share", json={"meeting_date": "2026-11-30", "mode": "system"})
    before = {t.id: t.notify_vars for t in await open_tasks(world.db, rid)}
    assert sorted(v["hr_round"] for v in before.values()) == [1, 2]
    for t in await open_tasks(world.db, rid):
        t.description = "reworded"
    await world.db.flush()
    await reviews.refresh_tasks(world.db, await world.db.get(HrReview, next(iter(await open_tasks(world.db, rid))).document_id))
    assert {t.id for t in await open_tasks(world.db, rid)} == set(before)
    assert tasks._description(2) == "Open checkpoint 2 of the review in HR → Performance."
