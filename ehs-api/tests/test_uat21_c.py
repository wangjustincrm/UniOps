"""UAT round 21 → round 22, agent C: the Zebra label, the confined space gas
and closing rules, the LOTO verifier, and LOTO sign on/off from a phone.

What HSE said, and what each test holds the system to:
* TC-11: "change the label to be 6 in wide × 4 in tall";
* c21-beforevent: "only the after ventilation is mandatory as some confined
  spaces stay open for weeks" — a reading that is recorded still counts;
* c21-co25: "25 is a fail. 24.9 is a pass";
* c21-other: "on closing questions 2, 3, a no response is acceptable";
* c21-verifier: "a person who completes the isolation can not be the same
  person that verifies it for safety purposes";
* c21-gmpcourse: the GMP "Lockout Tagout" records "do not count as LOTO
  training";
* c21-other: "have the workers scan the loto permit QR code from their mobile
  device and a log on or off form will be presented".

Every refusal has its matching allowance, so a rule that refused everybody
could not pass.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models.training import Course, TrainingRecord
from app.services import permit as rules
from app.services import permit_forms as forms
from tests.conftest import authed_client, make_token, make_user
from tests.test_label_revision import _pdf_text_sizes
from tests.test_permit_paper_forms import (  # noqa: F401 — fixtures
    CS, GOOD_AIR, LOTO, SIG, _person, _raise, _ready_cs, _ready_loto, _sign,
    crew, cs_type, loto_crew, loto_type,
)
from tests.test_uat20_c import _close, _issue, _ready_without_gas


def _now():
    return datetime.now(timezone.utc)


# ── 1. TC-11: the 6 × 4 in Zebra label ──────────────────────────────────────

def _label(**kw):
    base = dict(product_identifier="Sodium Hypochlorite 12% Solution", signal_word="Danger",
                pictograms=["GHS05", "GHS07", "GHS09"],
                hazard_statements=[{"code": "H314", "text": "Causes severe skin burns and eye damage."}],
                precautionary_statements=[{"code": "P280", "text": "Wear protective gloves and eye protection."}],
                ppe_note="Gloves and goggles", first_aid="Rinse with water for 15 minutes.",
                supplier="Acme Chemicals Ltd", supplier_contact="1-800-555-0100",
                emergency_contact="CANUTEC 1-888-226-8832",
                approved_at=datetime(2026, 12, 1), approved_by_name="Marie Tremblay")
    base.update(kw)
    return SimpleNamespace(**base)


def test_the_small_label_is_6_wide_by_4_tall():
    from reportlab.lib.units import inch

    from app.services import label_pdf
    small = label_pdf.BY_SIZE["bottle"]
    assert small.page == (6 * inch, 4 * inch)
    assert small.width > small.height, "landscape"
    assert "6 in wide × 4 in tall" in small.label
    pdf, used, omitted = label_pdf.render_with_omitted(
        _label(), chemical_id="abc", copies=1, size="bottle", sds_available=True)
    assert used.code == "bottle" and omitted == 0
    assert b"/MediaBox [ 0 0 432 288 ]" in pdf
    assert b"/MediaBox [ 0 0 288 432 ]" not in pdf, "not the round 21 portrait page"


def test_nothing_on_it_is_under_8_points_and_everything_is_on_it():
    from app.services import label_pdf
    pdf, _, _ = label_pdf.render_with_omitted(
        _label(), chemical_id="abc", copies=1, size="bottle", sds_available=True)
    drawn = _pdf_text_sizes(pdf)
    assert min(pt for pt, _ in drawn) >= 8, sorted(drawn)[:3]
    words = " ".join(t for _, t in drawn)
    for must in ("Sodium Hypochlorite", "DANGER", "Causes severe skin burns",
                 "Wear protective gloves", "Gloves and goggles", "CANUTEC", "Acme Chemicals",
                 "Rinse with water", "Scan for the SDS", "Approved 2026-12-01"):
        assert must in words, must
    # The body stays at the round 7 size, 10 pt.
    body = [pt for pt, t in drawn if t.startswith(("Wear", "Gloves", "Rinse"))]
    assert body and min(body) == pytest.approx(10.0)


def test_the_pictograms_sit_left_of_the_code_and_inside_the_label():
    import io

    from reportlab.pdfgen import canvas as pdfcanvas

    from app.services import label_pdf
    size = label_pdf.BY_SIZE["bottle"]
    drawn = []
    original = label_pdf._pictogram

    def spy(c, x, y, side, artwork, name, **kw):
        drawn.append((x, y, side))
        return original(c, x, y, side, artwork, name, **kw)

    for n in (1, 3, 5, 8):
        drawn.clear()
        label_pdf._pictogram = spy
        try:
            c = pdfcanvas.Canvas(io.BytesIO(), pagesize=size.page)
            top = size.page[1] - label_pdf.STOCK_MARGIN
            left = label_pdf.STOCK_MARGIN
            label_pdf._one_label(c, _label(pictograms=[f"GHS0{i}" for i in range(1, n + 1)]),
                                 "abc", top, None, size=size, scale=size.scale, left=left)
        finally:
            label_pdf._pictogram = original
        assert len(drawn) == n, "every pictogram is drawn"
        qr_left = left + size.width - label_pdf.ZEBRA_PAD - label_pdf.ZEBRA_QR
        for x, y, side in drawn:
            assert x + side <= qr_left + 0.5, "over the code"
            assert x >= left and y >= top - size.height, "off the label"


def test_a_long_label_still_prints_and_says_what_it_left_for_the_sheet():
    """The dev3 label for Potassium Hydroxide (3 hazard, 7 precautionary
    statements, a long first aid note) did not fit the round 21 portrait label
    at all; on the landscape label it prints and says how many statements are on
    the data sheet."""
    from app.services import label_pdf
    first_aid = ("Eye Contact Rinse immediately with plenty of water, also under the eyelids, "
                 "for at least 15 minutes. Get medical attention. Skin Contact Wash off "
                 "immediately with plenty of water for at least 15 minutes. Inhalation Remove "
                 "to fresh air. If breathing is difficult, give oxygen.")
    lbl = _label(first_aid=first_aid,
                 hazard_statements=[{"code": f"H3{i}", "text": f"Hazard statement {i} as written"}
                                    for i in range(3)],
                 precautionary_statements=[{"code": f"P2{i}", "text": f"Precaution {i}, spelled out "
                                            "at the length these actually run to"}
                                           for i in range(7)])
    pdf, used, omitted = label_pdf.render_with_omitted(
        lbl, chemical_id="abc", copies=1, size="bottle", sds_available=True)
    assert used.code == "bottle"
    words = " ".join(t for _, t in _pdf_text_sizes(pdf))
    for i in range(3):
        assert f"Hazard statement {i}" in words, "every hazard statement stays"
    if omitted:
        assert f"+{omitted} more statement" in words


# ── 2. c21-beforevent: only "after ventilation" is required ─────────────────

def test_only_after_ventilation_is_required():
    now = _now()
    row = forms.GasRow
    assert forms.INITIAL_GAS_REQUIRED == ("after_vent",)
    # After ventilation alone: nothing missing.
    assert forms.initial_gas_problems([row("after_vent", now, True)]) == []
    # Without it, refused — whatever else was read.
    assert forms.initial_gas_problems([row("near", now, True), row("before_vent", now, True)]) == [
        "No initial gas reading: After ventilation."]
    # A reading that is recorded near the space still must pass…
    assert forms.initial_gas_problems([row("near", now, False, ("CO 40",)),
                                       row("after_vent", now, True)]) == [
        "The initial gas reading 'Near the enclosed space' failed: CO 40."]
    # …and before ventilation never blocks: that is why the space is ventilated.
    assert forms.initial_gas_problems([row("before_vent", now, False, ("CO 40",)),
                                       row("after_vent", now, True)]) == []


async def test_a_permit_goes_live_on_the_after_ventilation_reading_alone(
        hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    # Only "near": refused for want of after ventilation.
    assert (await hse.post(f"/api/v1/permits/{pid}/gas",
                           json={**GOOD_AIR, "place": "near"})).status_code == 201
    refused = await _issue(hse, pid)
    assert refused.status_code == 422 and "No initial gas reading: After ventilation" in refused.text
    assert "Before ventilation" not in refused.text and "Near the enclosed" not in refused.text
    assert (await hse.post(f"/api/v1/permits/{pid}/gas",
                           json={**GOOD_AIR, "place": "after_vent"})).status_code == 201
    live = await _issue(hse, pid)
    assert live.status_code == 200, live.text


async def test_after_ventilation_alone_with_nothing_else(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    assert (await hse.post(f"/api/v1/permits/{pid}/gas",
                           json={**GOOD_AIR, "place": "after_vent"})).status_code == 201
    live = await _issue(hse, pid)
    assert live.status_code == 200, live.text


async def test_a_failing_near_reading_still_blocks(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    old = (_now() - timedelta(minutes=20)).isoformat()
    await hse.post(f"/api/v1/permits/{pid}/gas",
                   json={**GOOD_AIR, "place": "near", "co_ppm": 30, "taken_at": old})
    await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "after_vent"})
    refused = await _issue(hse, pid)
    assert refused.status_code == 422 and "'Near the enclosed space' failed" in refused.text


# ── 3. c21-co25: the limits at their edges ──────────────────────────────────

@pytest.mark.parametrize("gas,value,ok", [
    ("co_ppm", "24.9", True), ("co_ppm", "25", False), ("co_ppm", "25.1", False),
    ("co_ppm", "0", True),
    ("lel_pct", "9.9", True), ("lel_pct", "10", False), ("lel_pct", "10.1", False),
    ("oxygen_pct", "19.5", True), ("oxygen_pct", "19.4", False),
    ("oxygen_pct", "23.0", True), ("oxygen_pct", "23.1", False),
    # Unchanged and not asked about: H2S fails only above 10 ppm.
    ("h2s_ppm", "10", True), ("h2s_ppm", "10.1", False),
])
def test_the_gas_limits_at_their_edges(gas, value, ok):
    air = {"oxygen_pct": Decimal("20.9"), "lel_pct": Decimal("0"),
           "h2s_ppm": Decimal("0"), "co_ppm": Decimal("0")}
    air[gas] = Decimal(value)
    verdict = rules.assess_gas(**air, require_all=True)
    assert verdict.acceptable is ok, verdict.failed
    if gas == "co_ppm" and not ok:
        assert "at or above 25.0 ppm" in verdict.failed[0]


async def test_25_ppm_co_is_refused_on_a_permit_and_24_9_is_not(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    bad = await hse.post(f"/api/v1/permits/{pid}/gas",
                         json={**GOOD_AIR, "place": "after_vent", "co_ppm": 25})
    assert bad.status_code == 201 and bad.json()["is_acceptable"] is False
    good = await hse.post(f"/api/v1/permits/{pid}/gas",
                          json={**GOOD_AIR, "place": "after_vent", "co_ppm": 24.9})
    assert good.status_code == 201 and good.json()["is_acceptable"] is True


# ── 4. Closing questions 2 and 3 may be No ──────────────────────────────────

def test_closing_questions_2_and_3_accept_no():
    keys = [k for k, _ in forms.CLOSING_CHECKS]
    assert keys[1] == "barriers_reinstalled" and keys[2] == "feeds_reconnected"
    assert forms.CLOSING_NO_ACCEPTED == {"barriers_reinstalled", "feeds_reconnected"}
    base = {k: "yes" for k in keys} | {"gas_alarm": "no", "work_completed_at": "x"}
    assert forms.closing_problems(base) == []
    assert forms.closing_problems({**base, "barriers_reinstalled": "no",
                                   "feeds_reconnected": "no"}) == []
    for key in ("loto_removed", "crew_accounted", "equipment_removed"):
        assert any("Answered No" in p for p in forms.closing_problems({**base, key: "no"})), key


async def test_a_permit_closes_with_no_on_questions_2_and_3(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    # Question 4 still stops it…
    refused = await hse.post(f"/api/v1/permits/{pid}/close",
                             json=_close(crew, loto_removed="no"))
    assert refused.status_code == 422
    # …questions 2 and 3 do not.
    done = await hse.post(f"/api/v1/permits/{pid}/close",
                          json=_close(crew, barriers_reinstalled="no", feeds_reconnected="no"))
    assert done.status_code == 200, done.text
    assert done.json()["details"]["closing"]["barriers_reinstalled"] == "no"


async def test_the_closing_list_says_which_accept_no(hse_manager):
    _, hse = hse_manager
    got = (await hse.get("/api/v1/permit-forms")).json()["cs"]["closing_checks"]
    assert [c["key"] for c in got if c["no_ok"]] == ["barriers_reinstalled", "feeds_reconnected"]


# ── 5. c21-verifier: who completes does not verify ──────────────────────────

async def _point(hse, pid, n=1):
    got = await hse.post(f"/api/v1/permits/{pid}/loto-points", json={
        "device": f"Breaker {n}", "isolation_position": "Off", "lock_no": f"L{n}"})
    assert got.status_code == 201, got.text
    return got.json()["id"]


async def test_the_one_who_completed_a_point_cannot_verify_it(hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    pid = (await _raise(hse, loto_type))["id"]
    pt = await _point(hse, pid)
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt}/completed",
                           json={"initials": "PB"})).status_code == 200
    # The same account, even with other initials: refused, and said why.
    same = await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt}/verified",
                          json={"initials": "XY"})
    assert same.status_code == 409
    assert "cannot verify it" in same.text and "somebody else" in same.text
    # Another account with the completer's initials: refused too.
    checker = loto_crew["_checker"]
    copied = await checker.post(f"/api/v1/permits/{pid}/loto-points/{pt}/verified",
                                json={"initials": "pb"})
    assert copied.status_code == 409
    # Another account, its own initials: verified.
    ok = await checker.post(f"/api/v1/permits/{pid}/loto-points/{pt}/verified",
                            json={"initials": "VB"})
    assert ok.status_code == 200, ok.text
    view = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["points"][0]
    assert view["verified_initials"] == "VB" and view["completed_by_id"]


async def test_one_person_is_not_named_both_to_complete_and_to_verify(
        hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    pid = (await _raise(hse, loto_type))["id"]
    doer = loto_crew["completed_by"]
    assert (await _sign(hse, pid, "completed_by", doer)).status_code == 201
    refused = await _sign(hse, pid, "verified_by", doer)
    assert refused.status_code == 409 and "cannot verify it" in refused.text
    allowed = await _sign(hse, pid, "verified_by", loto_crew["verified_by"])
    assert allowed.status_code == 201, allowed.text


async def test_the_other_way_round_too(hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    pid = (await _raise(hse, loto_type))["id"]
    checker = loto_crew["verified_by"]
    assert (await _sign(hse, pid, "verified_by", checker)).status_code == 201
    assert (await _sign(hse, pid, "completed_by", checker)).status_code == 409
    assert (await _sign(hse, pid, "completed_by", loto_crew["completed_by"])).status_code == 201


# ── 6. c21-gmpcourse: GMP "Lockout Tagout" records are not LOTO training ───

async def test_gmp_lockout_records_do_not_count_but_the_loto_course_does(
        test_engine, db_session):
    from app.crud import permit_forms as paper
    gmp = Course(id=uuid.uuid4(), code=f"GMP{uuid.uuid4().hex[:4]}",
                 name="Good Manufacturing Processes (GMP)")
    loto = Course(id=uuid.uuid4(), code=f"LOTO{uuid.uuid4().hex[:4]}",
                  name="Lock Out Tag Out (LOTO)")
    db_session.add_all([gmp, loto])
    a = await make_user(test_engine)
    b = await make_user(test_engine)
    for user, course, label in ((a, gmp, "Lockout Tagout"), (b, loto, "Lock Out Tag Out (LOTO)")):
        db_session.add(TrainingRecord(
            id=uuid.uuid4(), user_id=user.id, user_name=user.full_name, course_id=course.id,
            course_label=label, completed_on=date.today() - timedelta(days=10),
            expires_on=date.today() + timedelta(days=300)))
    await db_session.commit()
    held = await paper.certificates(db_session, [a.id, b.id])
    assert held[a.id].certs[forms.CERT_LOTO.key].valid is False
    assert held[b.id].certs[forms.CERT_LOTO.key].valid is True


# ── 7. LOTO sign on/off from a phone ────────────────────────────────────────

async def _live_loto(hse, loto_type, loto_crew):
    permit, _ = await _ready_loto(hse, loto_type, loto_crew)
    issued = await hse.post(f"/api/v1/permits/{permit['id']}/issue", json={})
    assert issued.status_code == 200, issued.text
    return issued.json()


async def test_the_loto_code_opens_the_sign_on_form(hse_manager, loto_type, cs_type, loto_crew):
    _, hse = hse_manager
    permit = await _live_loto(hse, loto_type, loto_crew)
    got = (await hse.get(f"/api/v1/qr/{permit['qr_token']}")).json()
    assert got["path"] == f"/permits/{permit['id']}/loto-sign"
    assert "loto_sign" in got["actions"]
    # A confined space permit's code is unchanged.
    cs = await _raise(hse, cs_type, space_name="Silo 3")
    other = (await hse.get(f"/api/v1/qr/{cs['qr_token']}")).json()
    assert other["path"] == f"/permits/{cs['id']}" and "loto_sign" not in other["actions"]


async def test_a_worker_logs_on_and_off_from_the_phone(
        hse_manager, loto_type, loto_crew, db_session):
    _, hse = hse_manager
    permit = await _live_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    worker = loto_crew["w1"]
    async with authed_client(make_token(worker.id, "requester"), db_session) as phone:
        me = (await phone.get(f"/api/v1/permits/{pid}/loto-me")).json()
        assert me["person_name"] == worker.full_name and me["live"] is True
        assert me["has_loto_cert"] is True and me["cannot_log_on"] is None
        assert me["signed_on"] is None
        # Off before on: refused.
        assert (await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "off", "signature": SIG})).status_code == 409
        # On without a lock number or the verification: refused.
        no_lock = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "verified_initials": "W1"})
        assert no_lock.status_code == 422 and "lock" in no_lock.text
        no_check = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "lock_no": "P1"})
        assert no_check.status_code == 422
        on = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "lock_no": "P1", "verified_initials": "W1"})
        assert on.status_code == 200, on.text
        assert on.json()["signed_on"]["lock_no"] == "P1" and on.json()["workers_on"] == 1
        # Twice: refused.
        assert (await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "lock_no": "P1",
            "verified_initials": "W1"})).status_code == 409
    # On the main form, as a line of the sign on/off sheet.
    sheet = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["workers"]
    assert [(w["person_name"], w["lock_no"], w["signed_off_at"]) for w in sheet] == [
        (worker.full_name, "P1", None)]
    assert (await hse.get(f"/api/v1/permits/{pid}")).json()["loto_valid"] is True
    async with authed_client(make_token(worker.id, "requester"), db_session) as phone:
        off = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "off", "signature": SIG})
        assert off.status_code == 200, off.text
        assert off.json()["signed_on"] is None
    sheet = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["workers"]
    assert sheet[0]["signed_off_at"] and sheet[0]["sign_off_signature"] == SIG


async def test_a_worker_without_loto_training_cannot_log_on(
        hse_manager, loto_type, loto_crew, test_engine, db_session):
    _, hse = hse_manager
    permit = await _live_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    untrained = await _person(test_engine, db_session, CS)
    async with authed_client(make_token(untrained.id, "requester"), db_session) as phone:
        me = (await phone.get(f"/api/v1/permits/{pid}/loto-me")).json()
        assert me["has_loto_cert"] is False and "LOTO" in me["cannot_log_on"]
        refused = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "lock_no": "P5", "verified_initials": "U"})
        assert refused.status_code == 422 and "LOTO" in refused.text


async def test_nobody_logs_on_to_a_loto_that_is_not_live(
        hse_manager, loto_type, loto_crew, db_session):
    _, hse = hse_manager
    permit, _ = await _ready_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    # The worker is named on it (as preparer), so they may open the draft.
    named = loto_crew["prepared_by"]
    async with authed_client(make_token(named.id, "requester"), db_session) as phone:
        me = (await phone.get(f"/api/v1/permits/{pid}/loto-me")).json()
        assert me["live"] is False and "nobody signs on" in me["cannot_log_on"]
        refused = await phone.post(f"/api/v1/permits/{pid}/loto-me", json={
            "action": "on", "signature": SIG, "lock_no": "P1", "verified_initials": "PB"})
        assert refused.status_code == 409


async def test_only_a_loto_has_the_phone_form(hse_manager, cs_type):
    _, hse = hse_manager
    cs = await _raise(hse, cs_type, space_name="Silo 3")
    assert (await hse.get(f"/api/v1/permits/{cs['id']}/loto-me")).status_code == 409
