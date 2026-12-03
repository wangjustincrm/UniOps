"""HR's four forms as data: validation and the weighted form's maths (PRD §13.1, PR-RES-04)."""
import json
from pathlib import Path

from app.forms import builtin


def test_four_forms_with_their_own_scales():
    assert set(builtin.BUILTIN) == {"probation", "manager", "salaried", "weighted"}
    assert [len(builtin.BUILTIN[c]["scale"]) for c in ("probation", "manager", "salaried", "weighted")] == [3, 3, 4, 5]


def test_migration_seed_is_the_frozen_v1_of_today():
    """The migration seeds a frozen copy; while builtin.py is unchanged they are equal.
    If builtin.py changes on purpose, a new form version is the way, not editing v1."""
    frozen = json.loads((Path(__file__).parents[1] / "alembic/versions/hr_forms_v1.json").read_text(encoding="utf-8"))
    assert frozen == json.loads(json.dumps(builtin.BUILTIN))


def _weighted(kpis, comps):
    d = builtin.builtin("weighted")
    items = [i["key"] for i in next(s for s in d["sections"] if s["key"] == "competencies")["items"]]
    return d, {"kpis": kpis, "ratings": dict(zip(items, comps))}


def test_weighted_score_matches_the_forms_own_example():
    # Weights 30/20/20/15/15, ratings 4/3/5/3/4 -> results 3.85 (PR-RQ-09, KPI-weighted).
    kpis = [{"name": n, "weight": w, "rating": r} for n, w, r in
            [("Recruitment", 30, 4), ("Training", 20, 3), ("Documentation", 20, 5), ("Support", 15, 3), ("Projects", 15, 4)]]
    d, a = _weighted(kpis, [4, 4, 4, 4, 4, 4])
    s = builtin.score(d, a)
    assert s["results"] == 3.85 and s["results_weighted"] == 2.31
    assert s["competencies"] == 4.0 and s["competencies_weighted"] == 1.6
    assert s["total"] == 3.91 and s["level"] == "Exceeds Expectations"     # 60 / 40, bands


def test_weighted_score_waits_for_every_rating_and_100_percent():
    d, a = _weighted([{"name": "A", "weight": 50, "rating": 3}, {"name": "B", "weight": 40, "rating": 3}], [3] * 6)
    assert builtin.score(d, a) is None
    assert "Results / Job Performance weights must total 100%" in builtin.missing(d, a)


def test_band_edges():
    d, a = _weighted([{"name": "A", "weight": 100, "rating": 5}], [4] * 6)    # 3.0 + 1.6 = 4.60
    assert builtin.score(d, a)["level"] == "Exceptional"
    d, a = _weighted([{"name": "A", "weight": 100, "rating": 3}], [3] * 6)    # 3.00
    assert builtin.score(d, a)["level"] == "Meets Expectations"


def test_probation_text_sections_optional_at_4_weeks_required_at_10_and_16():
    d = builtin.builtin("probation")
    rated = {"ratings": {i["key"]: 2 for i in d["sections"][0]["items"]}, "overall": 2}
    assert builtin.missing(d, rated, "w4") == []
    later = builtin.missing(d, rated, "w10")
    assert later == ["Fill in Strengths and Accomplishments", "Fill in Areas for Improvement", "Fill in Development Goals"]
    assert builtin.missing(d, rated, "w16") == later


def test_overall_rating_is_required_at_every_checkpoint():
    d = builtin.builtin("probation")
    rated = {"ratings": {i["key"]: 2 for i in d["sections"][0]["items"]}}
    assert "Choose the overall rating" in builtin.missing(d, rated, "w4")


def test_kpi_and_goal_rows_are_cleaned_so_scoring_and_the_pdf_never_fail():
    """Rows from the client are shaped and bounded: unknown keys, text where a
    number belongs, too many rows or a huge text never reach score() or the PDF."""
    import uuid
    from datetime import date
    from app.models.performance import HrReview, HrReviewRound
    from app.services import pdf, reviews
    d = builtin.builtin("weighted")
    items = [i["key"] for i in next(s for s in d["sections"] if s["key"] == "competencies")["items"]]
    good = [{"name": "Recruitment", "target": "4 hires", "weight": "60", "actual": "5", "rating": 4},
            {"name": "Training", "weight": 40.0, "rating": 3}]
    junk = ["not a row", {"name": "x" * 100000, "weight": "abc", "rating": 99, "evil": {"a": 1}},
            {"name": ["list"], "weight": True}, {"name": "Neg", "weight": "Infinity"}]
    import pytest
    from fastapi import HTTPException
    raw = {"ratings": dict(zip(items, [3] * 6)), "kpis": good + junk,
           "goals": [{"goal": "g" * 100000, "measure": 5, "target_date": "2027-06-30" * 10, "x": 1}] * 3}
    for too_many in ({"kpis": good + junk + [{"name": "sixth"}]}, {"goals": raw["goals"] * 2}):
        with pytest.raises(HTTPException) as e:                                     # refused, not cut
            reviews.clean_answers(d, raw | too_many)
        assert e.value.status_code == 422 and "at most" in e.value.detail
    out = reviews.clean_answers(d, raw)
    assert out["kpis"][:2] == [
        {"name": "Recruitment", "target": "4 hires", "weight": 60, "actual": "5", "rating": 4},
        {"name": "Training", "target": "", "weight": 40, "actual": "", "rating": 3}]
    assert len(out["kpis"]) == 5 and len(out["goals"]) == 3                       # the form's rows
    assert out["kpis"][2] == {"name": "x" * 200, "target": "", "weight": None, "actual": "", "rating": None}
    assert out["kpis"][3]["name"] == "" and out["kpis"][3]["weight"] is None
    assert out["kpis"][4]["weight"] is None
    assert reviews.clean_answers(d, {"kpis": [{"name": "Neg", "weight": -5}]})["kpis"][0]["weight"] is None
    assert out["goals"][0] == {"goal": "g" * 500, "measure": "5", "target_date": "2027-06-30" * 2}
    builtin.missing(d, out)                                                         # no exception
    assert builtin.score(d, reviews.clean_answers(d, {"ratings": raw["ratings"], "kpis": good}))["results"] == 3.6
    review = HrReview(id=uuid.uuid4(), number="PRV-2027-0001", type="annual", employee_name="Ola", reviewer_name="Sam",
                      job_title="Op", reviewer_title="Sup", hire_date=date(2020, 1, 1), start_date=date(2027, 1, 1),
                      entered_by_hr=False)
    rnd = HrReviewRound(seq=1, key=None, label="2027 Annual", due_date=date(2028, 1, 15), stage="closed", answers=out)
    assert pdf.render(review, [rnd], d).startswith(b"%PDF")
    # The probation form has no KPI rows: whatever is sent is dropped.
    assert reviews.clean_answers(builtin.builtin("probation"), {"kpis": good, "goals": []}) | {} == {
        "ratings": {}, "item_comments": {}, "comments": {}, "overall": None, "kpis": [], "goals": []}


def test_signature_dates_are_the_plant_day():
    """Submitted / acknowledged at 21:00 Toronto (02:00 UTC next day) print the Toronto date."""
    from datetime import date, datetime, timezone
    from app.models.performance import HrReview, HrReviewRound
    from app.services import pdf
    d = builtin.builtin("salaried")
    evening = datetime(2027, 7, 21, 1, 0, tzinfo=timezone.utc)                  # 2027-07-20 21:00 EDT
    review = HrReview(reviewer_name="Sam", employee_name="Ola")
    rnd = HrReviewRound(seq=1, submitted_at=evening, acknowledged_at=evening, ack_mode="system")
    table = pdf._signatures(d, review, rnd)[1]
    text = " ".join(c.getPlainText() for row in table._cellvalues for c in row)
    assert "submitted 2027-JUL-20" in text and "Acknowledged in UniOps 2027-JUL-20" in text
    assert "JUL-21" not in text
    assert pdf._date(date(2027, 7, 20)) == "2027-JUL-20"


def test_the_longest_comments_break_across_pages_in_every_form():
    """A 10,000-character comment in every comment box (and the employee's
    comments) and a 5,000-character item comment: the PDF builds, on more than
    one page, instead of LayoutError (500)."""
    import re
    import uuid
    from datetime import date, datetime, timezone
    from app.models.performance import HrReview, HrReviewRound
    from app.services import pdf, reviews

    def words(n, sep=" "):
        text = ("Careful and reliable on the line, " * (n // 30 + 1))[:n]
        return text.replace(" ", sep) if sep != " " else text

    for code in ("probation", "manager", "salaried", "weighted"):
        d = builtin.builtin(code)
        items = [i["key"] for s in d["sections"] if s["type"] == "competencies" for i in s["items"]]
        boxes = [s["key"] for s in d["sections"] if s["type"] == "comment"]
        assert boxes, code
        for variant in (" ", "\n", ""):                      # prose, one word per line, no spaces at all
            long_ = words(10000, variant) if variant else "x" * 10000
            raw = {"ratings": {k: 2 for k in items}, "overall": 2,
                   "item_comments": {k: (words(5000, variant) if variant else "y" * 5000) for k in items},
                   "comments": {k: long_ for k in boxes}}
            answers = reviews.clean_answers(d, raw)
            assert all(len(v) == 10000 for v in answers["comments"].values())          # nothing cut on the way in
            assert not items or all(len(v) == 5000 for v in answers["item_comments"].values())
            review = HrReview(id=uuid.uuid4(), number="PRV-2027-0001", type="annual", employee_name="Ola",
                              reviewer_name="Sam", job_title="Op", reviewer_title="Sup", hire_date=date(2020, 1, 1),
                              start_date=date(2027, 1, 1), entered_by_hr=False)
            at = datetime(2027, 7, 20, 15, 0, tzinfo=timezone.utc)
            keys = [r["key"] for r in d.get("rounds") or [{"key": None, "label": "2027 Annual"}]]
            rounds = [HrReviewRound(seq=i + 1, key=k, label=str(k), due_date=date(2027, 7, 15), stage="closed",
                                    answers=answers, employee_comments=long_, submitted_at=at, acknowledged_at=at,
                                    ack_mode="system") for i, k in enumerate(keys)]
            data = pdf.render(review, rounds, d)
            pages = len(re.findall(rb"/Type /Page[^s]", data))
            assert data.startswith(b"%PDF") and pages > 1, (code, repr(variant), pages)
        assert pdf.render(review, rounds, d, blank=True).startswith(b"%PDF")            # the blank form still prints


def test_long_comment_pieces_keep_every_character_once():
    """The cut points neither drop nor repeat text, and a short text is one piece."""
    from app.services import pdf

    prose = ("Careful and reliable on the line. Keeps the area clean, " * 200)[:10000]
    for text in (prose, prose.replace(" ", "\n"), "x" * 10000, "a.b " * 2500, "Short note."):
        pieces = pdf._chunks(text)
        assert "".join("".join(pieces).split()) == "".join(text.split()), repr(text[:20])
        assert all(len(p) <= pdf._CHUNK - pdf._LINE for p in pieces)
    assert pdf._chunks("Short note.") == ["Short note."]
    assert pdf._chunks("") == [""]


def test_text_edits_keep_structure_and_keys():
    d = builtin.builtin("salaried")
    out = builtin.apply_text_edits(d, {"title": "New title", "scale": [{"value": 4, "label": "Exceeds"}],
                                       "sections": [{"key": "competencies", "items": [{"key": "safety", "name": "Safety first", "bogus": 1}]}],
                                       "rounds": "ignored"})
    assert out["title"] == "New title" and out["scale"][3]["label"] == "Exceeds"
    assert out["sections"][0]["items"][0] == {**d["sections"][0]["items"][0], "name": "Safety first"}
    assert [s["key"] for s in out["sections"]] == [s["key"] for s in d["sections"]]
