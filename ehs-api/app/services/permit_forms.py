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
Reg 833; LEL 10%). ★ Round 21, HSE: "use CO under 25 ppm (O. Reg. 833) and
LEL under 10% for every permit" — the paper's "CO < 35 ppm" and "5% (hot
work)" are not used. ★ Round 22: both strictly under — 25 ppm CO fails. What
IS here is which of the paper's rows must be read before entry
(INITIAL_GAS_REQUIRED).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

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
# The paper's three "Initial Reading" rows.
INITIAL_GAS_PLACES = ("near", "before_vent", "after_vent")
# ★ Round 22, HSE (c21-beforevent): "only the after ventilation is mandatory
# as some confined spaces stay open for weeks." Round 21 required all three.
INITIAL_GAS_REQUIRED = ("after_vent",)
# The rows whose latest reading must pass when there is one. "Before
# ventilation" never blocks: it failing is normal, it is why the space is
# ventilated.
INITIAL_GAS_MUST_PASS = ("near", "after_vent")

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

# The sign-off roster. (min, max) people per role; None is "as many as
# needed" — ★ HSE: "more than 4 entrants possible".
ROSTER_ROLES: dict[str, tuple[str, int, int | None]] = {
    "cs_supervisor": ("Confined Space Supervisor", 1, None),
    # ★ Round 21, HSE: "department supervisor does not need LOTO or Confined
    # space training. they are added to the permit for awareness purposes only."
    "dept_supervisor": ("Department Supervisor", 1, None),
    "first_aid": ("First Aid Attendant", 1, None),
    # Not a line on page 3, but the paper's own "Attendant Requirement" and
    # HSE's "attendant never enters" need somebody named in it. ★ Round 21,
    # HSE: a role "on its own" with "a named person who may or may not have
    # another role on the permit" — any other role but worker (never enters).
    "attendant": ("Attendant (entry watch)", 1, None),
    # The Rescue Team Lead is not in HSE's round 21 order; it leads the rescuers.
    "rescue_lead": ("Rescue Team Lead", 1, 1),
    # ★ HSE: "at least 2 rescuers"; round 21: "there can be more than 3
    # rescuers" — no upper limit.
    "rescuer": ("Rescuer", 2, None),
    "worker": ("Worker", 1, None),
}
GAS_TESTER = "gas_tester"
GAS_TESTER_LABEL = "Pre-entry gas tester"
CS_CAPACITIES = set(ROSTER_ROLES) | {GAS_TESTER}

# ★ Round 21, HSE: "reorder the Confined space signoff to be in this order:
# Confined space supervisor, department supervisor, first aid attendant,
# pre-entry gas tester, attendant, rescuer(s), workers."
SIGNOFF_ORDER = ["cs_supervisor", "dept_supervisor", "first_aid", GAS_TESTER, "attendant",
                 "rescue_lead", "rescuer", "worker"]

# ★ Round 21, HSE: "Contractors can be added as workers and rescuers." They
# have no training record here, so the CS supervisor attests to having seen it.
CONTRACTOR_ROLES = frozenset({"rescuer", "worker"})

# ★ Round 21, HSE: "one who is on the permit may leave when another one comes
# and takes his place" — the rescue team is the one part of the roster that
# changes while the permit is live.
REPLACEABLE_ROLES = frozenset({"rescue_lead", "rescuer"})


def cs_role_label(role: str) -> str:
    if role == GAS_TESTER:
        return GAS_TESTER_LABEL
    return ROSTER_ROLES.get(role, (role,))[0]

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
# ★ Round 22, HSE (c21-verifier): "a person who completes the isolation can
# not be the same person that verifies it for safety purposes." On the roster
# (these two names) and on each isolation point (app/crud/permit_forms.mark_point).
LOTO_NOT_SAME = {"completed_by": "verified_by", "verified_by": "completed_by"}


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
    """Which certificates each role on the confined space permit needs.

    ★ Round 21, HSE: "staff can only be picked for rescuers or workers if they
    have Confined Space; the first aid attendant must have a valid Standard
    First Aid and CPR Level C … and Confined Space; and Lock Out Tag Out (LOTO)
    is required for all workers on the permit." "department supervisor does
    not need LOTO or Confined space training."
    Unchanged from round 18: the tester has Confined Space; the CS supervisor
    and the attendant Confined Space and LOTO.
    """
    if role == "dept_supervisor":
        return []
    if role in (GAS_TESTER, "rescue_lead", "rescuer"):
        return [CERT_CS.key]
    if role == "first_aid":
        return [CERT_FIRST_AID.key, CERT_CS.key]
    # worker, cs_supervisor, attendant
    return [CERT_CS.key, CERT_LOTO.key]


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
    `lines` are the people on the permit now — not a rescuer who has left.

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
            out.append(f"{line.name} ({cs_role_label(line.role)}) has not signed.")

    def ids(role: str) -> set:
        return {x.user_id or x.name.strip().lower() for x in by_role.get(role, [])}

    workers = ids("worker")
    for role, rule in (("first_aid", "An entrant cannot be the first aid attendant"),
                       ("attendant", "The attendant does not enter the space")):
        for line in by_role.get(role, []):
            if (line.user_id or line.name.strip().lower()) in workers:
                out.append(f"{rule}: {line.name} is also named as a worker.")
    return out


@dataclass(frozen=True)
class GasRow:
    place: str | None
    taken_at: datetime
    acceptable: bool
    failed: tuple[str, ...] = ()


def initial_gas_problems(rows: list[GasRow]) -> list[str]:
    """★ Round 22, HSE: "only the after ventilation is mandatory as some
    confined spaces stay open for weeks." Only "after ventilation" must be
    recorded; "near the space" and "before ventilation" are optional. Where
    "near the space" or "after ventilation" is recorded it must pass (a row
    read again counts by its latest reading); "before ventilation" is a
    record of the space as found, and its values never block. The 120
    minutes and the latest reading's verdict are checked with every permit's
    gas rules (app/crud/permit.blockers)."""
    out: list[str] = []
    for place in INITIAL_GAS_PLACES:
        mine = sorted((r for r in rows if r.place == place), key=lambda r: r.taken_at)
        if not mine:
            if place in INITIAL_GAS_REQUIRED:
                out.append(f"No initial gas reading: {GAS_PLACES[place]}.")
        elif place in INITIAL_GAS_MUST_PASS and not mine[-1].acceptable:
            out.append(f"The initial gas reading '{GAS_PLACES[place]}' failed: "
                       + "; ".join(mine[-1].failed or ("not acceptable",)) + ".")
    return out


# ★ Round 22, HSE (c21-other): "we leave some spaces open for weeks at a time,
# on closing questions 2, 3, a no response is acceptable." Question 2 is the
# doors, hatches and barriers reinstalled; question 3 the feed and process
# systems re-connected. The space may stay open, so they may honestly be No.
CLOSING_NO_ACCEPTED = frozenset({"barriers_reinstalled", "feeds_reconnected"})


def closing_problems(closing: dict) -> list[str]:
    """The area is handed back only when the crew is accounted for and every
    restoring step is Yes or N/A — except questions 2 and 3, where a No is an
    answer (CLOSING_NO_ACCEPTED). The gas alarm question is a record, not a
    condition; a Yes needs a note of what happened. ★ Round 21, HSE: "If the
    4-gas alarm went off, a note is required only" — no incident is raised."""
    out: list[str] = []
    c = closing or {}
    for key, label in CLOSING_CHECKS:
        if not _answered(c.get(key), {"yes", "no", "na"}):
            out.append(f"Not answered: {label}")
    for key, label in CLOSING_CHECKS[1:]:
        if c.get(key) == "no" and key not in CLOSING_NO_ACCEPTED:
            out.append(f"Answered No — put it right before closing: {label}")
    if c.get("crew_accounted") == "na":
        out.append("Every member of the crew must be accounted for — N/A is not an answer.")
    if not c.get("work_completed_at"):
        out.append("No time work completed.")
    return out
