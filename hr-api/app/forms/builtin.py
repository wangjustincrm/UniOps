"""HR's four review forms, as HR sent them on 2026-11-17 (PERFORMANCE-REVIEW.md §13.1).

A form is plain data. The migration seeds these as version 1 of each form; HR can
edit the texts later, which stores a new version (PR-CFG-01). Keys (`key`) never
change between versions, because a review's answers are stored against them.

Definition shape:
    code, name, title, header_fields, intro
    scale:      [{value, label, description}]
    rounds:     probation only: [{key, label, weeks, text_required}]
    sections:   [{key, type, title, ...}] in print order. Types:
                competencies  items [{key, name, description}], item_comment
                kpis          up to max_items rows (target, weight, actual, rating)
                comment       a text box; required (bool) or required_in_rounds
                goals         rows of goal / measure / target date
                overall       mode "pick" (from the scale) or "calculated"
    signatures: ["supervisor", "employee", "hr"]
    scoring:    weighted form only
    acknowledgement, footer
"""
from __future__ import annotations

from copy import deepcopy
from decimal import ROUND_HALF_UP, Decimal

FOOTER = "Feihe-Canada Royal Milk ▪ 1680 Venture Drive ▪ Kingston ON ▪ K7P 0E9"
ACK = ("Signing this performance review acknowledges that the review has been discussed with the "
       "employee. The employee's signature does not necessarily indicate agreement with the assessment.")

SCALE_3 = [
    {"value": 1, "label": "Needs Improvement", "description": ""},
    {"value": 2, "label": "Meets Expectations", "description": ""},
    {"value": 3, "label": "Exceeds Expectations", "description": ""},
]
SCALE_4 = [
    {"value": 1, "label": "Does Not Meet Expectations",
     "description": "Performance is consistently below the required standard. Immediate improvement is "
                    "needed in core responsibilities to meet role expectations."},
    {"value": 2, "label": "Needs Improvement",
     "description": "Performance shows some ability to meet expectations but lacks consistency. Development "
                    "is needed to close identified gaps and increase reliability."},
    {"value": 3, "label": "Meets Expectations",
     "description": "Consistently performs duties at the expected level. Demonstrates competence, reliability, "
                    "and a solid understanding of role responsibilities."},
    {"value": 4, "label": "Exceeds Expectations",
     "description": "Regularly goes beyond role expectations in quality, consistency, or initiative. "
                    "Demonstrates strong performance and adds noticeable value to the team or organization."},
]
SCALE_5 = [
    {"value": 5, "label": "Exceptional",
     "description": "Consistently and significantly exceeds the expectations of the position."},
    {"value": 4, "label": "Exceeds Expectations", "description": "Frequently exceeds the expectations of the position."},
    {"value": 3, "label": "Meets Expectations", "description": "Consistently meets the established expectations of the position."},
    {"value": 2, "label": "Needs Improvement",
     "description": "Partially meets expectations; improvement is required in identified areas."},
    {"value": 1, "label": "Unsatisfactory", "description": "Does not meet the established expectations of the position."},
]

# The four competencies of the probation and salaried forms, word for word.
CORE4 = [
    {"key": "safety", "name": "Safety", "description": "\n".join([
        "Consistently follows safety protocols and encourages others to do the same.",
        "Identifies and reports potential hazards promptly and responsibly.",
        "Demonstrates situational awareness and takes appropriate precautions.",
        "Contributes to a culture of safety through daily actions and communication."])},
    {"key": "continuous_improvement", "name": "Continuous Improvement", "description": "\n".join([
        "Actively looks for opportunities to streamline tasks and enhance results.",
        "Open to feedback and applies it to improve performance and outcomes.",
        "Suggests practical changes that support team or process efficiency.",
        "Demonstrates a learning mindset by seeking out new skills or knowledge."])},
    {"key": "initiative", "name": "Initiative", "description": "\n".join([
        "Takes proactive steps to address issues without waiting for direction.",
        "Regularly seeks ways to improve processes, efficiency, or outcomes.",
        "Volunteers for new tasks and contributes beyond assigned duties.",
        "Demonstrates ownership and follows through on commitments independently."])},
    {"key": "technical_skill", "name": "Technical Skill", "description": "\n".join([
        "Applies core technical skills accurately and efficiently in daily tasks.",
        "Demonstrates growing confidence with tools/systems essential to the role.",
        "Seeks support when needed and shows initiative in building expertise.",
        "Maintains accuracy and consistency in technical outputs under pressure."])},
]

PROBATION = {
    "code": "probation",
    "name": "Employee Progress Review (4/10/16 weeks)",
    "title": "HR: Employee Progress Review (4/10/16 weeks)",
    "header_fields": ["date", "supervisor", "employee", "hire_date", "length_of_service"],
    "intro": ("The Employee Progress Review is designed to provide employees with constructive feedback and "
              "direction during their first 4, 10 and 16 weeks of employment. The Progress Review should be "
              "used with both new employees and employees who have been transferred or promoted to a new role."),
    "scale": SCALE_3,
    # PR-PRB-04 / PR-RQ-16: text sections optional at 4 weeks, required at 10 and 16.
    "rounds": [
        {"key": "w4", "label": "4 weeks", "weeks": 4, "text_required": False},
        {"key": "w10", "label": "10 weeks", "weeks": 10, "text_required": True},
        {"key": "w16", "label": "16 weeks", "weeks": 16, "text_required": True},
    ],
    "sections": [
        {"key": "competencies", "type": "competencies", "title": "Competency", "items": CORE4, "item_comment": False},
        {"key": "strengths", "type": "comment", "title": "Strengths and Accomplishments",
         "prompt": "What are the employee's key strengths and achievements during this period?", "text_section": True},
        {"key": "improvement", "type": "comment", "title": "Areas for Improvement",
         "prompt": "What areas could the employee improve upon?", "text_section": True},
        {"key": "goals", "type": "comment", "title": "Development Goals",
         "prompt": "List specific goals or training for the next review period.", "text_section": True},
        {"key": "overall", "type": "overall", "title": "Overall Rating", "mode": "pick"},
    ],
    "signatures": ["supervisor", "employee"],
    "acknowledgement": ACK,
    "footer": FOOTER,
}

MANAGER = {
    "code": "manager",
    "name": "Employee Progress Review — Annual (manager form)",
    "title": "HR: Employee Progress Review – Annual",
    "header_fields": ["date", "supervisor", "employee", "hire_date", "length_of_service"],
    "intro": "",
    "scale": SCALE_3,
    "sections": [
        {"key": "competencies", "type": "competencies", "title": "Competency", "item_comment": True, "items": [
            {"key": "safety", "name": "Safety",
             "description": "Consistently promotes and works in a conscientious and safe manner."},
            {"key": "skill", "name": "Skill",
             "description": "Work knowledge, Planning, Organizing, Prioritization and Time Management, Analytical "
                            "Thinking Capability to learn, Effective Interactive Communication"},
            {"key": "result", "name": "Result", "description": "KPI, Task completion"},
            {"key": "attitude", "name": "Attitude",
             "description": "Positive, Initiative, Diligent Commitment to learn, Embrace Change (lead a team "
                            "through a change process)"},
            {"key": "teamwork", "name": "Teamwork", "description": "Cooperation, Collaboration, Communication, service."},
            {"key": "leadership", "name": "Leadership",
             "description": "Respect Employment Equity and Diversity, Engage People, Develop Team, Support others, "
                            "Adaptability, Flexibility, Upwards Management, Setting an Example"},
        ]},
        {"key": "comments", "type": "comment", "title": "Comments", "required": False},
        {"key": "employee_comments", "type": "employee_comments", "title": "Employee Comments"},
    ],
    "signatures": ["employee", "manager"],
    "acknowledgement": ACK,
    "footer": FOOTER,
}

SALARIED = {
    "code": "salaried",
    "name": "Employee Progress Review (salaried staff)",
    "title": "HR: Employee Progress Review",
    "header_fields": ["date", "supervisor", "employee"],
    "intro": "",
    "scale": SCALE_4,
    "show_scale_guideline": True,
    "sections": [
        {"key": "competencies", "type": "competencies", "title": "Competency", "items": CORE4, "item_comment": True},
        {"key": "strengths", "type": "comment", "title": "Key Areas of Strengths",
         "group": "Supervisor Summary of Evaluation", "required": True},
        {"key": "growth", "type": "comment", "title": "Areas for Growth and Development",
         "group": "Supervisor Summary of Evaluation", "required": True},
        {"key": "supervisor_comments", "type": "comment", "title": "Supervisor Comments", "required": False},
        {"key": "employee_comments", "type": "employee_comments", "title": "Employee Comments"},
    ],
    "signatures": ["supervisor", "employee"],
    "acknowledgement": ACK,
    "footer": FOOTER,
}

WEIGHTED = {
    "code": "weighted",
    "name": "Performance Review Form (weighted)",
    "title": "PERFORMANCE REVIEW FORM",
    "header_fields": ["employee", "job_title", "department", "supervisor", "review_period", "review_date"],
    "intro": "Managers should select whole-number ratings (1–5). Weighted and overall scores are calculated "
             "from the individual ratings.",
    "scale": SCALE_5,
    "show_scale_guideline": True,
    "sections": [
        {"key": "results", "type": "kpis", "title": "Results / Job Performance", "weight": 60, "max_items": 5,
         "prompt": "For KPI-based positions: enter the employee's applicable KPIs and targets. For non-KPI "
                   "positions: enter the employee's key job responsibilities, deliverables, or performance "
                   "expectations."},
        {"key": "results_comments", "type": "comment", "title": "Manager Comments / Supporting Evidence",
         "group": "Results / Job Performance", "required": False},
        {"key": "competencies", "type": "competencies", "title": "Core Competencies", "weight": 40,
         "item_comment": False, "items": [
             {"key": "communication", "name": "Communication",
              "description": "Communicates clearly and professionally; provides timely information; listens "
                             "effectively and keeps appropriate stakeholders informed."},
             {"key": "teamwork", "name": "Teamwork & Collaboration",
              "description": "Works effectively with colleagues and other departments; contributes to team "
                             "objectives and maintains professional working relationships."},
             {"key": "accountability", "name": "Accountability & Reliability and Initiative",
              "description": "Takes ownership of responsibilities, follows through on commitments and can be "
                             "relied upon to complete assigned work."},
             {"key": "problem_solving", "name": "Problem Solving & Judgment and Continuous Improvement",
              "description": "Identifies issues, considers appropriate solutions and demonstrates sound judgment "
                             "when making decisions."},
             {"key": "quality", "name": "Quality",
              "description": "Produces accurate, complete work and maintains appropriate standards of quality."},
             {"key": "safety", "name": "Safety",
              "description": "Follows applicable company policies, procedures, safety requirements and regulatory "
                             "expectations."},
         ]},
        {"key": "competencies_comments", "type": "comment", "title": "Manager Comments / Supporting Evidence",
         "group": "Core Competencies", "required": False},
        {"key": "overall", "type": "overall", "title": "Overall Performance Rating", "mode": "calculated"},
        {"key": "strengths", "type": "comment", "title": "Key Strengths", "group": "Overall Manager Comments", "required": True},
        {"key": "improvement", "type": "comment", "title": "Areas for Improvement", "group": "Overall Manager Comments", "required": True},
        {"key": "summary", "type": "comment", "title": "Overall Performance Summary", "group": "Overall Manager Comments", "required": True},
        {"key": "next_goals", "type": "goals", "title": "Goals for Next Review Period", "max_items": 3},
        {"key": "employee_comments", "type": "employee_comments", "title": "Employee Comments"},
    ],
    "signatures": ["employee", "manager", "hr"],
    # PR-RES-04 (PR-RQ-08/09): results weighted by KPI weights, competencies a plain
    # average, 60 / 40, total out of 5.00 rounded to 2 decimals, mapped by bands.
    "scoring": {
        "sections": {"results": 60, "competencies": 40},
        "bands": [
            {"min": 4.50, "label": "Exceptional"},
            {"min": 3.75, "label": "Exceeds Expectations"},
            {"min": 3.00, "label": "Meets Expectations"},
            {"min": 2.00, "label": "Needs Improvement"},
            {"min": 1.00, "label": "Unsatisfactory"},
        ],
    },
    "acknowledgement": ACK,
    "footer": "",
}

BUILTIN = {f["code"]: f for f in (PROBATION, MANAGER, SALARIED, WEIGHTED)}


def builtin(code: str) -> dict:
    return deepcopy(BUILTIN[code])


# ── Answers ──────────────────────────────────────────────────────────────────
# A round's answers: {"ratings": {item_key: value}, "item_comments": {item_key: text},
#  "comments": {section_key: text}, "overall": value | None,
#  "kpis": [{name, target, weight, actual, rating}], "goals": [{goal, measure, target_date}]}

def _blank(text) -> bool:
    return not (text or "").strip()


def round_def(definition: dict, round_key: str | None) -> dict | None:
    for r in definition.get("rounds", []):
        if r["key"] == round_key:
            return r
    return None


def missing(definition: dict, answers: dict, round_key: str | None = None) -> list[str]:
    """What Submit refuses (PR-WF-06): each rated item, the overall rating, required
    comment boxes, and KPI weights totalling 100%. Returns readable problems."""
    problems: list[str] = []
    values = {s["value"] for s in definition["scale"]}
    ratings = answers.get("ratings") or {}
    comments = answers.get("comments") or {}
    rnd = round_def(definition, round_key)
    for section in definition["sections"]:
        kind = section["type"]
        if kind == "competencies":
            for item in section["items"]:
                if ratings.get(item["key"]) not in values:
                    problems.append(f"Rate {item['name']}")
        elif kind == "comment":
            required = section.get("required", False)
            if section.get("text_section"):
                required = bool(rnd and rnd.get("text_required"))
            if required and _blank(comments.get(section["key"])):
                problems.append(f"Fill in {section['title']}")
        elif kind == "overall" and section.get("mode") == "pick":
            if answers.get("overall") not in values:
                problems.append("Choose the overall rating")
        elif kind == "kpis":
            kpis = [k for k in answers.get("kpis") or [] if not _blank(k.get("name"))]
            if not kpis:
                problems.append(f"Enter at least one line in {section['title']}")
            if len(kpis) > section.get("max_items", 5):
                problems.append(f"{section['title']} has at most {section.get('max_items', 5)} lines")
            if kpis and sum(Decimal(str(k.get("weight") or 0)) for k in kpis) != 100:
                problems.append(f"{section['title']} weights must total 100%")
            for k in kpis:
                if k.get("rating") not in values:
                    problems.append(f"Rate {k['name']}")
    return problems


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def score(definition: dict, answers: dict) -> dict | None:
    """The calculated score of a form that defines one (PR-RES-04); None otherwise or
    while a part is unrated. Section scores keep two decimals as printed."""
    rules = definition.get("scoring")
    if not rules:
        return None
    kpis = [k for k in answers.get("kpis") or [] if not _blank(k.get("name"))]
    total_weight = sum(Decimal(str(k.get("weight") or 0)) for k in kpis)
    if not kpis or total_weight != 100 or any(k.get("rating") is None for k in kpis):
        return None
    results = sum(Decimal(str(k["weight"])) * Decimal(k["rating"]) for k in kpis) / Decimal(100)
    competencies = next(s for s in definition["sections"] if s["key"] == "competencies")
    ratings = answers.get("ratings") or {}
    values = [ratings.get(i["key"]) for i in competencies["items"]]
    if any(v is None for v in values):
        return None
    comp = Decimal(sum(values)) / Decimal(len(values))
    w = rules["sections"]
    weighted_results = results * Decimal(w["results"]) / 100
    weighted_comp = comp * Decimal(w["competencies"]) / 100
    total = _q2(weighted_results + weighted_comp)
    level = next((b["label"] for b in rules["bands"] if total >= Decimal(str(b["min"]))), rules["bands"][-1]["label"])
    return {
        "results": float(_q2(results)), "results_weighted": float(_q2(weighted_results)),
        "competencies": float(_q2(comp)), "competencies_weighted": float(_q2(weighted_comp)),
        "total": float(total), "level": level,
    }


def scale_label(definition: dict, value) -> str | None:
    return next((s["label"] for s in definition["scale"] if s["value"] == value), None)


EDITABLE_TEXT = ("name", "title", "intro", "acknowledgement", "footer")


def apply_text_edits(definition: dict, edits: dict) -> dict:
    """HR edits texts only (D3): titles, descriptions, scale labels and descriptions.
    Structure and keys stay, so answers stay valid across versions."""
    out = deepcopy(definition)
    for field in EDITABLE_TEXT:
        if field in edits and isinstance(edits[field], str):
            out[field] = edits[field]
    for level in edits.get("scale", []):
        for s in out["scale"]:
            if s["value"] == level.get("value"):
                for f in ("label", "description"):
                    if isinstance(level.get(f), str):
                        s[f] = level[f]
    for patch in edits.get("sections", []):
        section = next((s for s in out["sections"] if s["key"] == patch.get("key")), None)
        if section is None:
            continue
        for f in ("title", "prompt"):
            if isinstance(patch.get(f), str):
                section[f] = patch[f]
        for ipatch in patch.get("items", []):
            item = next((i for i in section.get("items", []) if i["key"] == ipatch.get("key")), None)
            if item is not None:
                for f in ("name", "description"):
                    if isinstance(ipatch.get(f), str):
                        item[f] = ipatch[f]
    return out
