"""HSE's two paper permits, as rules: the confined space entry permit
(HSE-CS001 v4) and the group LOTO permit (ENG-F600.01, with its authorized
worker sign on/off sheet ENG-F601.01).

★ Round 20: "Mirror the paper layout." The lists below are the paper's own
boxes, in the paper's order and wording, so the screen and the printout read
like the form HSE already uses. Everything here is pure: what the paper asks
for, which certificate each role needs, and what is still missing. The
database side lives in app/crud/permit_forms.py.

A permit follows a paper form when `details["form"]` names one. It is set when
the permit is raised from the CONFINED_SPACE or LOTO type; a permit raised
before this round has an empty `details` and keeps the rules it was raised
under, so nothing already in progress changes under somebody's feet.

The gas limits are NOT here. They stay in app/services/permit.py (CO 25 ppm,
Reg 833; LEL 10%). The paper prints "CO < 35 ppm" and "LEL 5% (hot work)":
that difference is a question for HSE, and the limit is changed there, once,
after they answer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

FORM_CS = "HSE-CS001"
FORM_LOTO = "ENG-F600.01"

# Which permit type raises which paper form.
FORM_FOR_TYPE = {"CONFINED_SPACE": FORM_CS, "LOTO": FORM_LOTO}


def form_of(details: dict | None) -> str | None:
    return (details or {}).get("form")


# ── Confined space: page 1 ───────────────────────────────────────────────────

VENTILATION = {"mechanical": "Mechanical ventilation", "natural": "Natural ventilation"}

# The atmospheric verification table's rows. The first three are the paper's
# "Initial Reading and initials" rows; anything after is a subsequent reading.
GAS_PLACES = {
    "near": "Near the enclosed space",
    "before_vent": "Before ventilation",
    "after_vent": "After ventilation",
    "subsequent": "Subsequent reading",
}

# TRAINING VERIFICATION CHECKLIST — "Must be confirmed before entry
# authorization".
TRAINING_CHECKS = [
    ("entrants_cs", "Entrants have current confined space entry training "
                    "(O. Reg. 632/05, s. 7; CSA Z1006-16, Clause 7.1.2)"),
    ("entrants_gas", "Entrants trained in atmospheric monitoring and use of gas detectors "
                     "(CSA Z1006-16, Clause 7.5.2)"),
    ("attendant", "Attendant trained in confined space observation and emergency response "
                  "(O. Reg. 632/05, s. 17; CSA Z1006-16, Clause 8.6)"),
    ("rescue_team", "Rescue team trained and competent in entry and non-entry rescue techniques "
                    "(O. Reg. 632/05, s. 11; CSA Z1006-16, Clause 7.6)"),
    ("all_loto", "All personnel trained in Lockout/Tagout (LOTO) procedures "
                 "(O. Reg. 632/05, s. 10; CSA Z460-20)"),
]

# ── Confined space: page 2 ───────────────────────────────────────────────────

RISK_ITEMS = [
    ("spotter", "Spotter"), ("mech_vent", "Mechanical Ventilation"),
    ("natural_vent", "Natural Ventilation"), ("other", "Other: describe below"),
    ("loto", "LOTO"), ("lifting", "Lifting Equipment"),
    ("lighting", "Additional Lighting"), ("extinguisher", "Fire Extinguisher"),
]
HAZARDS = [
    ("slip_trip", "Slip / Trip / Fall"), ("atmospheric", "Atmospheric Risk"),
    ("energy", "Energy Hazards"), ("fall", "Fall Hazard"),
    ("temperature", "Temperature Extremes"), ("visibility", "Poor Visibility"),
    ("access", "Limited Access/Egress"),
]
PPE = [
    ("head", "Head protection – hard hat, helmet, etc"),
    ("fall_harness", "Fall protection/ arrest harness"), ("lifeline", "Lifeline"),
    ("dust_mask", "Dust Mask"), ("canister", "Canister filter mask"),
    ("n95", "N95 dust mask"), ("flashlight", "Flashlight(s)"), ("gloves", "Gloves"),
    ("hearing", "Hearing Protection"), ("gas_detector", "Personal 4 Gas Detector"),
    ("eye", "Eye Protection"), ("tripod", "Rescue Tripod with SRL & Winch (WWTP)"),
    ("xtirpa", "Xtirpa Confined space rescue equipment"),
    ("other_cs_equipment", "Other Confined Space Equipment (list below)"),
]
# Answered Yes or N/A on the paper.
RESCUE_METHOD = [
    ("non_entry_retrieval", "Non-Entry Retrieval Equipment (tripod, lifeline, winch, "
                            "Xtirpa Equip. in use)"),
    ("rescue_staff_onsite", "Rescue Staff On-Site"),
]
ATTENDANT_REQUIREMENT = [
    ("trained_non_entry", "Trained in the use of non-entry equipment"),
    # ★ The paper marks this one "(req'd)": N/A is not an answer to it.
    ("summon_rescue", "Has means to summon additional Rescue Services (req'd)"),
]
ENTRANT_COMM = [("radio", "Radio"), ("cell", "Cell"), ("visual", "Visual contact"),
                ("verbal", "Verbal Contact"), ("other", "Other (specify)")]
ENTRY_WATCH = [("visual", "Visual contact"), ("verbal", "Verbal Contact"),
               ("other", "Other (specify)")]
BACKUP_COMM = [("radio_ch1", "Radio on Channel 1"), ("hand_signals", "Hand signals"),
               ("other", "Other")]

# ── Confined space: page 3 ───────────────────────────────────────────────────

# The sign-off roster, in the paper's order. (min, max) people per role;
# None is "as many as needed" — ★ HSE: "more than 4 entrants possible".
ROSTER_ROLES: dict[str, tuple[str, int, int | None]] = {
    "rescue_lead": ("Rescue Team Lead", 1, 1),
    # ★ HSE: "at least 2 rescuers"; the paper has three lines.
    "rescuer": ("Rescuer", 2, 3),
    "first_aid": ("First Aid Attendant", 1, None),
    "cs_supervisor": ("Confined Space Supervisor", 1, None),
    "dept_supervisor": ("Department Supervisor", 1, None),
    # Not a line on page 3, but the paper's own "Attendant Requirement" and
    # HSE's "attendant never enters" need somebody named in it. Asked of HSE.
    "attendant": ("Attendant (entry watch)", 1, None),
    "worker": ("Worker", 1, None),
}
GAS_TESTER = "gas_tester"
CS_CAPACITIES = set(ROSTER_ROLES) | {GAS_TESTER}

# Confined Space Closing — Yes / No / N/A.
CLOSING_CHECKS = [
    ("gas_alarm", "Did the 4 gas alarm activate while staff were in the space?"),
    ("barriers_reinstalled", "All Doors, hatches and/or LOTO Locks & other security devices "
                             "or barriers have been reinstalled (if removed)"),
    ("feeds_reconnected", "All sourced of feed and process systems have been re-connected to "
                          "the confined space as applicable?"),
    ("loto_removed", "All confined space work crew personnel LOTO personal protection tags "
                     "and lock have been removed from the lock box?"),
    ("crew_accounted", "All confined space work crew have been accounted for at the end of "
                       "this work task, prior to closing the access to a confined space?"),
    ("equipment_removed", "Are all equipment, tools and materials removed from the confined "
                          "space?"),
]

# ── LOTO ─────────────────────────────────────────────────────────────────────

# The four names on the group LOTO permit. ★ HSE: "one set of the 4 checks,
# anyone named ticks (record who ticked)".
LOTO_ROLES = {
    "approved_by": "Approved by (controlling authority)",
    "prepared_by": "LOTO prepared by",
    "completed_by": "LOTO completed by",
    "verified_by": "LOTO verified by",
}


# ── Certificates ─────────────────────────────────────────────────────────────
#
# There is no certificate-type table to point at: a certificate is a training
# record (or a worker certification) whose course name says what it is. So a
# requirement is matched on the name, normalised. Checked against the data on
# 2026-11-30: courses "Confined Space", "Standard First Aid and CPR Level C",
# "Lock Out Tag Out (LOTO)", and records labelled "Lockout Tagout".
#
# ★ The plain "First Aid" course does NOT count for the first aid attendant:
# HSE asked for "Standard First Aid and CPR Level C".

@dataclass(frozen=True)
class CertRequirement:
    key: str
    label: str


CERT_CS = CertRequirement("confined_space", "Confined Space")
CERT_FIRST_AID = CertRequirement("first_aid_cpr_c", "Standard First Aid and CPR Level C")
CERT_LOTO = CertRequirement("loto", "Lockout/Tagout (LOTO)")
CERTS = {c.key: c for c in (CERT_CS, CERT_FIRST_AID, CERT_LOTO)}


def _norm(name: str | None) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip() + " "


def name_meets(requirement: str, name: str | None) -> bool:
    """Whether a course or certificate name is the certificate asked for."""
    n = _norm(name)
    if requirement == CERT_CS.key:
        return " confined space " in n
    if requirement == CERT_FIRST_AID.key:
        return " standard first aid " in n and " cpr " in n and " level c " in n
    if requirement == CERT_LOTO.key:
        return (" loto " in n or " lockout tagout " in n or " lock out tag out " in n
                or " lockout tag out " in n or " lock out tagout " in n)
    return False


def certs_for_cs_role(role: str) -> list[str]:
    """★ HSE: "Every member needs a valid LOTO certificate; all members Confined
    Space training; first aid attendant = Standard First Aid and CPR Level C;
    tester signs + has Confined Space training"."""
    if role == GAS_TESTER:
        return [CERT_CS.key]
    needs = [CERT_CS.key, CERT_LOTO.key]
    if role == "first_aid":
        needs.append(CERT_FIRST_AID.key)
    return needs


def certs_for_loto_role(_role: str) -> list[str]:
    # Every name on a group LOTO holds a LOTO certificate — asked of HSE
    # whether the controlling authority needs one too; until then, yes.
    return [CERT_LOTO.key]


def cert_valid(expires_on: date | None, today: date) -> bool:
    return expires_on is None or expires_on >= today


# ── What a confined space permit still needs ────────────────────────────────

def _answered(value, allowed: set[str]) -> bool:
    return isinstance(value, str) and value in allowed


def cs_detail_problems(details: dict) -> list[str]:
    """The paper's own boxes that must be filled before entry is authorised."""
    d = details or {}
    out: list[str] = []
    if not (d.get("space_name") or "").strip():
        out.append("No space name.")
    if d.get("ventilation") not in VENTILATION:
        out.append("Ventilation method not chosen (mechanical or natural).")
    if d.get("periodic_detection") and not d.get("detection_interval_min"):
        out.append("Periodic gas detection is ticked but has no interval in minutes.")
    if d.get("calibration_days") is None:
        out.append("Number of days till next calibration not entered.")
    elif int(d["calibration_days"]) < 0:
        out.append("The gas detector is past its calibration date.")
    if not (d.get("oxygen_monitor_no") or "").strip():
        out.append("Oxygen monitor number not entered.")
    training = d.get("training") or {}
    for key, label in TRAINING_CHECKS:
        if not training.get(key):
            out.append(f"Training not confirmed: {label}")
    for group, items in (("rescue_method", RESCUE_METHOD),
                         ("attendant_requirement", ATTENDANT_REQUIREMENT)):
        answers = d.get(group) or {}
        for key, label in items:
            if not _answered(answers.get(key), {"yes", "na"}):
                out.append(f"Not answered Yes or N/A: {label}")
    if (d.get("attendant_requirement") or {}).get("summon_rescue") == "na":
        out.append("The attendant must have a means to summon additional rescue services "
                   "(the paper marks it required).")
    if not d.get("entrant_comm"):
        out.append("No entrant communication method chosen.")
    if not d.get("entry_watch"):
        out.append("No entry watch method chosen.")
    if not d.get("backup_comm"):
        out.append("No backup communication method chosen.")
    for group, other in (("entrant_comm", "entrant_comm_other"), ("entry_watch", "entry_watch_other"),
                         ("backup_comm", "backup_comm_other"), ("risk_items", "risk_other")):
        if "other" in (d.get(group) or []) and not (d.get(other) or "").strip():
            out.append(f"'Other' is ticked under {group.replace('_', ' ')} but not described.")
    return out


@dataclass(frozen=True)
class RosterLine:
    role: str
    user_id: str | None
    name: str
    has_signature: bool


def cs_roster_problems(lines: list[RosterLine]) -> list[str]:
    """Who must be named and signed before the CS supervisor can make it live.

    ★ HSE: "at least 2 rescuers + a rescue team lead + CS supervisor + first
    aid attendant"; "An entrant cannot be the first aider"; "Attendant never
    enters".
    """
    out: list[str] = []
    by_role: dict[str, list[RosterLine]] = {}
    for line in lines:
        by_role.setdefault(line.role, []).append(line)
    for role, (label, least, most) in ROSTER_ROLES.items():
        have = len(by_role.get(role, []))
        if have < least:
            out.append(f"{label}: {least} needed, {have} named." if least > 1
                       else f"No {label} named.")
        if most is not None and have > most:
            out.append(f"{label}: at most {most}, {have} named.")
    for line in lines:
        if not line.has_signature:
            out.append(f"{line.name} ({ROSTER_ROLES.get(line.role, (line.role,))[0]}) "
                       "has not signed.")

    def ids(role: str) -> set:
        return {x.user_id or x.name.strip().lower() for x in by_role.get(role, [])}

    workers = ids("worker")
    for role, rule in (("first_aid", "An entrant cannot be the first aid attendant"),
                       ("attendant", "The attendant does not enter the space")):
        for line in by_role.get(role, []):
            if (line.user_id or line.name.strip().lower()) in workers:
                out.append(f"{rule}: {line.name} is also named as a worker.")
    return out


def closing_problems(closing: dict) -> list[str]:
    """★ Safest reading, asked of HSE: the area is handed back only when every
    restoring step is Yes or N/A and the crew is accounted for — a "No" there
    means the space is not left safe. The gas alarm question is a record, not
    a condition; a Yes needs a note of what happened."""
    out: list[str] = []
    c = closing or {}
    for key, label in CLOSING_CHECKS:
        if not _answered(c.get(key), {"yes", "no", "na"}):
            out.append(f"Not answered: {label}")
    for key, label in CLOSING_CHECKS[1:]:
        if c.get(key) == "no":
            out.append(f"Answered No — put it right before closing: {label}")
    if c.get("crew_accounted") == "na":
        out.append("Every member of the crew must be accounted for — N/A is not an answer.")
    if not c.get("work_completed_at"):
        out.append("No time work completed.")
    return out


# ── LOTO document number ─────────────────────────────────────────────────────

_BUILDING = re.compile(r"(?<!\d)(\d{3})(?!\d)")


def building_from_path(path: str | None) -> str | None:
    """A suggestion only: the plant areas carry no building field, but most
    names start with one ("103 – Dryer", "106 – Utilities"). The nearest
    segment that has a three-digit number wins. The person raising the permit
    can change it — some names disagree with their codes (102-EVAP is named
    "103 – Evaporator")."""
    for segment in reversed((path or "").split("/")):
        m = _BUILDING.search(segment)
        if m:
            return m.group(1)
    return None


def loto_document_number(building: str, day: date) -> str:
    """★ ENG-F600.01: "DOCUMENT NUMBER = (building number)(Year)(month)(Day)"."""
    return f"{building.strip()}{day:%Y%m%d}"
