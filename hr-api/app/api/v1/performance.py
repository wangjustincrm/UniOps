"""Performance Review endpoints (HR module). Access is decided per review in
services/access.py; holding system_admin grants nothing here (PR-ROL-04)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.core import clock
from app.core.config import settings
from app.core.deps import Db, Payload
from app.forms import builtin
from app.models.external import Department, Employee
from app.models.performance import HrCycle, HrForm, HrReview, HrReviewEvent, HrReviewFile, HrReviewNote, HrReviewRound, HrSetting
from app.services import access, org, pdf, reminders, reviews, views
from app.services.access import Viewer

router = APIRouter(prefix="/performance", tags=["performance"])


# ── Helpers ──────────────────────────────────────────────────────────────────

async def _review(db, review_id: uuid.UUID) -> HrReview:
    review = await db.get(HrReview, review_id)
    if review is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Review not found")
    return review


async def _with_access(db, payload, review_id, *, lock: bool | str = False) -> tuple[Viewer, HrReview, access.Access]:
    """`lock` takes the review row FOR UPDATE: two clicks on one action run one
    after the other, and the second finds the stage already moved on."""
    v = await access.viewer(db, payload)
    if lock:
        # Lock order everywhere: the cycle, then the review. Cycle-wide actions
        # lock the cycle and then change its reviews, and a review's change ends
        # by recomputing the cycle's tasks under the cycle lock: taking the
        # cycle first here keeps the two from waiting on each other.
        # lock="review": a draft save, which never recomputes the cycle's tasks,
        # so it does not queue on the cycle row behind a cycle-wide change.
        cycle_id = (await db.execute(select(HrReview.cycle_id).where(HrReview.id == review_id))).scalar_one_or_none()
        if cycle_id is not None and lock != "review":
            await db.execute(select(HrCycle.id).where(HrCycle.id == cycle_id).with_for_update())
        review = (await db.execute(select(HrReview).where(HrReview.id == review_id).with_for_update())).scalar_one_or_none()
        if review is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Review not found")
    else:
        review = await _review(db, review_id)
    a = access.access_for(v, review)
    if not a.any:
        # Same answer as a missing review: no hint that it exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Review not found")
    return v, review, a


async def _round(db, review: HrReview, seq: int) -> HrReviewRound:
    rnd = (await db.execute(select(HrReviewRound).where(
        HrReviewRound.review_id == review.id, HrReviewRound.seq == seq))).scalar_one_or_none()
    if rnd is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Round not found")
    return rnd


def _disposition(kind: str, name: str) -> str:
    """Content-Disposition for any file name (RFC 6266 / 5987): an ASCII
    fallback, then the real name UTF-8 encoded. A raw name with a quote or a
    non-Latin-1 character (an uploaded scan's name) broke the header (500)."""
    fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in name) or "file"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def _forbidden(message="You cannot do this on this review"):
    return HTTPException(status.HTTP_403_FORBIDDEN, message)


async def _rows(db, reviews_: list[HrReview], a: access.Access | None = None) -> list[dict]:
    out = []
    for r in reviews_:
        out.append(views.summary(r, await reviews.rounds_of(db, r), a))
    return out


# ── Me ───────────────────────────────────────────────────────────────────────

@router.get("/me")
async def me(db: Db, payload: Payload):
    v = await access.viewer(db, payload)
    return {"user_id": str(v.user_id), "name": v.name, "is_hr": v.is_hr, "employee_number": v.employee_number,
            "has_grants": bool(v.grants)}


@router.get("/todo")
async def todo(db: Db, payload: Payload):
    """PR-TRK-04: what I owe: the steps waiting on me as reviewer, and (HR) the
    steps waiting on HR. A step waiting on the employee, or an outcome waiting
    for HR's decision, is not on a reviewer's to-do (it stays on My team)."""
    v = await access.viewer(db, payload)
    cond = [HrReview.reviewer_user_id == v.user_id]
    if v.is_hr:
        cond += [HrReview.entered_by_hr.is_(True), HrReview.reviewer_user_id.is_(None),
                 HrReview.status == "awaiting_hr"]
    rows = (await db.execute(select(HrReview).where(
        HrReview.status.in_(("open", "awaiting_hr")), or_(*cond)).order_by(HrReview.start_date))).scalars().all()
    items = []
    for row, r in zip(await _rows(db, list(rows)), rows):
        mine = (r.reviewer_user_id == v.user_id and not r.entered_by_hr and r.status == "open"
                and row["waiting_on"] == r.reviewer_name and row["waiting_on"] != r.employee_name)
        if mine or (v.is_hr and row["waiting_on"] == "HR"):
            items.append(row)
    return {"items": items}


@router.get("/mine")
async def mine(db: Db, payload: Payload):
    """PR-TRK-06: my own reviews (employee view)."""
    v = await access.viewer(db, payload)
    if not v.employee_number or not v.is_linked:
        return {"items": []}
    rows = (await db.execute(select(HrReview).where(
        HrReview.employee_number == v.employee_number).order_by(HrReview.start_date.desc()))).scalars().all()
    return {"items": await _rows(db, list(rows), access.Access(roles={"employee"}))}


@router.get("/team")
async def team(db: Db, payload: Payload):
    """Reviews I write or wrote, and (department manager) my department's."""
    v = await access.viewer(db, payload)
    rows = (await db.execute(select(HrReview).where(
        or_(HrReview.reviewer_user_id == v.user_id, HrReview.dept_manager_user_id == v.user_id),
        HrReview.employee_number != (v.employee_number or "")).order_by(HrReview.start_date.desc()))).scalars().all()
    items = await _rows(db, list(rows))
    late = await reminders.overdue_reviews(db, clock.today(), {r.id for r in rows})
    # PR-TRK-05: which list each belongs to on the page (I review / my department),
    # and which are overdue (the department manager's weekly task counts these).
    for row, r in zip(items, rows):
        row["as_reviewer"] = r.reviewer_user_id == v.user_id
        row["as_dept_manager"] = r.dept_manager_user_id == v.user_id
        row["overdue"] = r.id in late
    return {"items": items}


# ── HR lists ─────────────────────────────────────────────────────────────────

@router.get("/probation")
async def probation_tracker(db: Db, payload: Payload, status_: str | None = Query(default="active", alias="status"),
                            search: str | None = None):
    """PR-TRK-07: every probation review with its three checkpoints."""
    access.require_hr(await access.viewer(db, payload))
    q = select(HrReview).where(HrReview.type == "probation")
    if status_ == "active":
        q = q.where(HrReview.status.in_(("open", "awaiting_hr")))
    elif status_:
        q = q.where(HrReview.status == status_)
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(HrReview.employee_name.ilike(like), HrReview.employee_number.ilike(like),
                        HrReview.number.ilike(like)))
    rows = (await db.execute(q.order_by(HrReview.start_date.desc()))).scalars().all()
    return {"items": await _rows(db, list(rows))}


@router.get("/employees")
async def employees(db: Db, payload: Payload, search: str = Query(min_length=1)):
    """Pick an employee to start a review for (HR)."""
    access.require_hr(await access.viewer(db, payload))
    like = f"%{search.strip()}%"
    rows = (await db.execute(
        select(Employee, Department.name).outerjoin(Department, Department.id == Employee.department_id)
        .where(Employee.status != "left",
               or_(Employee.display_name.ilike(like), Employee.employee_number.ilike(like)))
        .order_by(Employee.display_name).limit(20))).all()
    return {"items": [{"id": str(e.id), "employee_number": e.employee_number, "name": e.display_name,
                       "job_title": e.job_title, "department": dept, "hire_date": e.hire_date and e.hire_date.isoformat()}
                      for e, dept in rows]}


@router.get("/employees/{employee_id}/reviewer")
async def preview_reviewer(employee_id: uuid.UUID, db: Db, payload: Payload):
    """Who the Org Chart says reviews this employee, before starting (PR-ORG-02)."""
    access.require_hr(await access.viewer(db, payload))
    employee = await db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    res = await org.resolve(db, employee)
    def p(x):
        return x and {"employee_id": x.employee_id and str(x.employee_id), "name": x.name, "title": x.title,
                      "has_sign_in": x.user_id is not None}
    return {"reviewer": p(res.reviewer), "dept_manager": p(res.dept_manager), "problem": res.problem,
            "hire_date": employee.hire_date and employee.hire_date.isoformat()}


# ── Start and read ───────────────────────────────────────────────────────────

class StartProbation(BaseModel):
    employee_id: uuid.UUID
    start_date: date
    reason: Literal["new_hire", "transfer", "promotion"]
    reviewer_employee_id: uuid.UUID | None = None


@router.post("/reviews/probation", status_code=status.HTTP_201_CREATED)
async def start_probation(body: StartProbation, db: Db, payload: Payload):
    v = await access.viewer(db, payload)
    access.require_hr(v)
    review = await reviews.start_probation(db, v, employee_id=body.employee_id, start_date=body.start_date,
                                           reason=body.reason, reviewer_employee_id=body.reviewer_employee_id)
    return {"id": str(review.id), "number": review.number}


@router.get("/reviews/{review_id}")
async def get_review(review_id: uuid.UUID, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id)
    rounds = await reviews.rounds_of(db, review)
    notes = (await db.execute(select(HrReviewNote).where(HrReviewNote.review_id == review.id)
                              .order_by(HrReviewNote.created_at.desc()))).scalars().all()
    events = (await db.execute(select(HrReviewEvent).where(HrReviewEvent.review_id == review.id)
                               .order_by(HrReviewEvent.at.desc()))).scalars().all()
    files = (await db.execute(select(HrReviewFile.id, HrReviewFile.round_seq, HrReviewFile.file_name,
                                     HrReviewFile.size, HrReviewFile.uploaded_at)
                              .where(HrReviewFile.review_id == review.id))).all()
    if access.logged_view(a):
        await reviews.log_view(db, review, v)
    out = views.detail(review, rounds, await reviews.form_of(db, review), a, list(notes), list(events), list(files),
                       ack_grace_days=await reviews.ack_grace_days(db))
    out["semi_annual"] = await _semi_annual(db, v, review, a)
    if "hr" in a.roles:
        out["reviewer_inactive"] = await reviews.reviewer_inactive(db, review, rounds)
    # The History button only where /employees/{id}/history lets this person in.
    out["can_view_history"] = not a.as_employee and (
        "viewer" in a.roles or access.history_allowed(v, reviews.latest_of(await reviews.history_of(db, review.employee_id))))
    return out


async def _semi_annual(db, v: Viewer, review: HrReview, a: access.Access) -> dict | None:
    """PR-CYC-07: the annual review shows the same year's semi-annual one, read-only.
    The semi-annual has its own access: a viewer sees it only if their grant opens
    it (closed results only), the employee only what was shared with them. The
    annual's reviewer, department manager or HR also see it once it is closed,
    even if they were not on it (PR-CYC-07). Seeing it is logged on it (PR-PRV-03)."""
    if review.type != "annual" or review.period_end is None:
        return None
    prev = (await db.execute(select(HrReview).where(
        HrReview.employee_id == review.employee_id, HrReview.type == "semi_annual",
        HrReview.period_end.is_not(None), HrReview.status != "withdrawn",
        HrReview.period_end <= review.period_end, HrReview.period_end > review.start_date)
        .order_by(HrReview.period_end.desc()).limit(1))).scalar_one_or_none()
    if prev is None:
        return None
    own = access.access_for(v, prev)
    if own.any:
        seen_as = own
        logged = access.logged_view(own)
    elif a.full and prev.status in access.CLOSED:
        # Seen only through the annual: not the semi-annual's own employee,
        # supervisor or department manager, so the view is logged (PR-PRV-03).
        seen_as, logged = a, True
    else:
        return None
    if logged:
        await reviews.log_view(db, prev, v, within=review.number)
    rounds = await reviews.rounds_of(db, prev)
    d = views.detail(prev, rounds, await reviews.form_of(db, prev), seen_as, [], [], [])
    return {"id": d["id"], "number": d["number"], "status": d["status"], "form": d["form"], "rounds": d["rounds"]}


# ── Round actions ────────────────────────────────────────────────────────────

class Draft(BaseModel):
    answers: dict


@router.put("/reviews/{review_id}/rounds/{seq}/answers")
async def save_answers(review_id: uuid.UUID, seq: int, body: Draft, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock="review")
    if not a.can_assess(review):
        raise _forbidden()
    rnd = await _round(db, review, seq)
    await reviews.save_draft(db, v, review, rnd, body.answers)
    definition = await reviews.form_of(db, review)
    return {"missing": builtin.missing(definition, rnd.answers, rnd.key),
            "score": builtin.score(definition, rnd.answers)}


@router.post("/reviews/{review_id}/rounds/{seq}/submit")
async def submit(review_id: uuid.UUID, seq: int, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.can_assess(review):
        raise _forbidden()
    await reviews.submit(db, v, review, await _round(db, review, seq))
    return {"ok": True}


class Share(BaseModel):
    meeting_date: date
    mode: Literal["system", "paper"]


@router.post("/reviews/{review_id}/rounds/{seq}/share")
async def share(review_id: uuid.UUID, seq: int, body: Share, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.can_assess(review):
        raise _forbidden()
    await reviews.share(db, v, review, await _round(db, review, seq), meeting_date=body.meeting_date, mode=body.mode)
    return {"ok": True}


class Acknowledge(BaseModel):
    comments: str | None = Field(default=None, max_length=10000)
    disagree: bool = False


@router.post("/reviews/{review_id}/rounds/{seq}/acknowledge")
async def acknowledge(review_id: uuid.UUID, seq: int, body: Acknowledge, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.as_employee:
        raise _forbidden("Only the employee acknowledges their review")
    await reviews.acknowledge(db, v, review, await _round(db, review, seq),
                              comments=body.comments, disagree=body.disagree)
    return {"ok": True}


_HEIF_BRANDS = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"MiHE", b"MiHB", b"MiAF")


def _is_really(ctype: str, data: bytes) -> bool:
    """The file's first bytes match the type the browser declared (it only
    goes by the file name). A type with no check here (one added to
    UPLOAD_TYPES later) is not refused for that reason."""
    if ctype == "application/pdf":
        return b"%PDF-" in data[:1024]
    if ctype == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ctype == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if ctype == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ctype == "image/heic":
        return data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS
    return True


@router.post("/reviews/{review_id}/rounds/{seq}/paper")
async def record_paper(review_id: uuid.UUID, seq: int, db: Db, payload: Payload,
                       files: list[UploadFile] = File(default=[]), signed_on: date | None = Form(default=None),
                       comments: str | None = Form(default=None), disagree: bool = Form(default=False),
                       refused: bool = Form(default=False), witness: str | None = Form(default=None)):
    """PR-PAP-03 / 04: upload the signed copy (several pages allowed), or record a refusal."""
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.can_assess(review):
        raise _forbidden()
    rnd = await _round(db, review, seq)
    stored = []
    for f in files:
        data = await f.read()
        ctype = (f.content_type or "").split(";")[0].strip().lower()
        if ctype not in settings.UPLOAD_TYPES:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Upload a PDF or a photo (PNG, JPEG, HEIC, WEBP)")
        if len(data) > settings.MAX_UPLOAD_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "A file is larger than 15 MB")
        if data and not _is_really(ctype, data):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"{f.filename or 'A file'} is not a real {ctype.split('/')[1].upper()} file")
        if data:
            stored.append(HrReviewFile(review_id=review.id, round_seq=seq, file_name=(f.filename or "signed")[:255],
                                       content_type=ctype, size=len(data), data=data, uploaded_by=v.user_id))
    await reviews.record_paper(db, v, review, rnd, signed_on=signed_on, comments=comments, disagree=disagree,
                               refused=refused, witness=witness, has_file=bool(stored))
    for s in stored:
        db.add(s)
    return {"ok": True}


@router.get("/reviews/{review_id}/files/{file_id}")
async def download_file(review_id: uuid.UUID, file_id: uuid.UUID, db: Db, payload: Payload):
    """PR-PRV-09: a signed copy has the review's own access."""
    v, review, a = await _with_access(db, payload, review_id)
    if not a.full:
        raise _forbidden()
    f = await db.get(HrReviewFile, file_id)
    if f is None or f.review_id != review.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    reviews.log(db, review, v, "file_downloaded", file=f.file_name)
    return Response(f.data, media_type=f.content_type,
                    headers={"Content-Disposition": _disposition("attachment", f.file_name),
                             "Access-Control-Expose-Headers": "Content-Disposition"})


@router.get("/reviews/{review_id}/pdf")
async def review_pdf(review_id: uuid.UUID, db: Db, payload: Payload, blank: bool = False):
    """PR-RES-12: the review in its form's layout. `blank` prints the empty form
    for a supervisor without a sign-in (PR-PAP-08)."""
    v, review, a = await _with_access(db, payload, review_id)
    rounds = await reviews.rounds_of(db, review)
    if a.as_employee:
        rounds = [r for r in rounds if r.stage in ("acknowledgement", "closed")]
    data = pdf.render(review, rounds, await reviews.form_of(db, review), blank=blank and a.full)
    reviews.log(db, review, v, "printed", blank=blank)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": _disposition("inline", f"{review.number}.pdf"),
                             "Access-Control-Expose-Headers": "Content-Disposition"})


# ── Review actions ───────────────────────────────────────────────────────────

class NotAcknowledged(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


@router.post("/reviews/{review_id}/rounds/{seq}/not-acknowledged")
async def close_not_acknowledged(review_id: uuid.UUID, seq: int, body: NotAcknowledged, db: Db, payload: Payload):
    """PR-RES-09 (HR)."""
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if "hr" not in a.roles:
        raise _forbidden()
    await reviews.close_not_acknowledged(db, v, review, await _round(db, review, seq), body.note)
    return {"ok": True}


class Outcome(BaseModel):
    outcome: Literal["confirm", "extend", "not_confirmed"]
    note: str | None = Field(default=None, max_length=5000)
    extended_to: date | None = None


@router.post("/reviews/{review_id}/outcome")
async def record_outcome(review_id: uuid.UUID, body: Outcome, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.can_assess(review):
        raise _forbidden()
    await reviews.record_outcome(db, v, review, outcome=body.outcome, note=body.note, extended_to=body.extended_to)
    return {"ok": True}


class Decision(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=5000)


@router.post("/reviews/{review_id}/outcome/decision")
async def decide_outcome(review_id: uuid.UUID, body: Decision, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if "hr" not in a.roles:
        raise _forbidden()
    await reviews.decide_outcome(db, v, review, approve=body.approve, note=body.note)
    return {"ok": True}


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/reviews/{review_id}/withdraw")
async def withdraw(review_id: uuid.UUID, body: Reason, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if "hr" not in a.roles:
        raise _forbidden()
    await reviews.withdraw(db, v, review, body.reason)
    return {"ok": True}


class Reassign(BaseModel):
    reviewer_employee_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/reviews/{review_id}/reviewer")
async def reassign(review_id: uuid.UUID, body: Reassign, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if "hr" not in a.roles:
        raise _forbidden()
    await reviews.reassign(db, v, review, body.reviewer_employee_id, body.reason)
    return {"ok": True}


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    shared: bool = False


@router.post("/reviews/{review_id}/notes", status_code=status.HTTP_201_CREATED)
async def add_note(review_id: uuid.UUID, body: NoteIn, db: Db, payload: Payload):
    v, review, a = await _with_access(db, payload, review_id, lock=True)
    if not a.full or not (a.roles & {"reviewer", "hr"}):
        raise _forbidden()
    note = await reviews.add_note(db, v, review, body.body, body.shared)
    await db.flush()                                    # the id is given on insert
    return {"id": str(note.id)}


# ── Forms and settings (HR) ──────────────────────────────────────────────────

@router.get("/forms")
async def list_forms(db: Db, payload: Payload):
    access.require_hr(await access.viewer(db, payload))
    rows = (await db.execute(select(HrForm).where(HrForm.is_current.is_(True)).order_by(HrForm.code))).scalars().all()
    return {"items": [{"id": str(f.id), "code": f.code, "version": f.version, "definition": f.definition,
                       "created_at": f.created_at} for f in rows]}


@router.put("/forms/{code}")
async def edit_form(code: str, edits: dict, db: Db, payload: Payload):
    """D3: HR edits texts; a new version is stored, used by reviews started afterwards."""
    v = await access.viewer(db, payload)
    access.require_hr(v)
    current = await reviews.current_form(db, code)
    definition = builtin.apply_text_edits(current.definition, edits)
    if definition == current.definition:
        return {"version": current.version, "changed": False}
    current.is_current = False
    await db.flush()
    new = HrForm(code=code, version=current.version + 1, definition=definition, is_current=True, created_by=v.user_id)
    db.add(new)
    await db.flush()
    return {"version": new.version, "changed": True}


@router.get("/forms/{code}/preview.pdf")
async def form_preview(code: str, db: Db, payload: Payload):
    access.require_hr(await access.viewer(db, payload))
    form = await reviews.current_form(db, code)
    return Response(pdf.render_blank_form(form.definition), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{code}-form.pdf"'})


@router.get("/settings")
async def get_settings(db: Db, payload: Payload):
    access.require_hr(await access.viewer(db, payload))
    rows = (await db.execute(select(HrSetting))).scalars().all()
    return {r.key: r.value for r in rows}


class SettingsIn(BaseModel):
    no_review_titles: list[str] | None = Field(default=None, max_length=50)


@router.put("/settings")
async def put_settings(body: SettingsIn, db: Db, payload: Payload):
    v = await access.viewer(db, payload)
    access.require_hr(v)
    if body.no_review_titles is not None:
        titles = [t.strip() for t in body.no_review_titles if t.strip()]
        row = await db.get(HrSetting, "no_review_titles")
        if row is None:
            db.add(HrSetting(key="no_review_titles", value=titles, updated_by=v.user_id))
        else:
            row.value, row.updated_by = titles, v.user_id
    return {"ok": True}
