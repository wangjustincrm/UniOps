"""Where the numbers on a report come from.

Moved from epms-api/app/services/report_lineage.py (assistant split step 3.7,
2026-11-24). Three layers:

  prose    knowledge/report_budget_plan_vs_actual.yaml — why there are the figures
           there are, which to trust, what to check when one is wrong. A finance
           decision; no code states it.

  derived  the rules themselves, from whoever owns them: services/lineage.py for
           plan and actual (docs), finance-api for the NC figure and the
           cost-centre resolver's own precedence.

  live     the mapping rules, from finance-api's own controlled query under the
           caller's token. Finance edits those rows without a deploy.

What could not be reached is reported as unavailable, never filled in from memory.
"""
from __future__ import annotations

import asyncio
import functools
from pathlib import Path

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import finance_client, lineage

_KNOWLEDGE = Path(__file__).resolve().parent.parent / "knowledge"

# report key -> prose file.
_REPORTS = {"budget_plan_vs_actual": "report_budget_plan_vs_actual.yaml"}

# Any of these opens the mapping rules — the keys finance-api's nc_cost_center_map
# asks for. It checks them again; checked here first so that someone without one is
# told why, whether finance-api answers or not.
MAP_KEYS = ("finance.budget.view_all", "finance.budget.view_dept", "view_finance")
_MAP_FIELDS = ("account_code", "dept_code", "nc_cc_code", "uniops_cc_code")


@functools.lru_cache(maxsize=None)
def _load(report: str) -> dict:
    name = _REPORTS.get(report)
    if name is None:
        raise LookupError(report)
    with (_KNOWLEDGE / name).open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


async def _mapping_rules(perms: dict, token: str | None) -> dict:
    """The live map, if this caller is allowed to see it. Someone who is not still
    gets the whole explanation of how the mapping works."""
    refused = {
        "available": False,
        "why": ("Listing the rules needs budget or finance access. How the "
                "mapping works is not restricted; which cost centre each "
                "department maps to is."),
    }
    if not any(perms.get(k, False) for k in MAP_KEYS):
        return refused
    data = await finance_client.nc_cost_center_map(bearer_token=token)
    if data is not None and data.get("denied"):
        return refused
    if data is None or data.get("truncated"):
        # A list cut short is not given: a code missing from it would read as
        # "no rule for it".
        return {"available": False, "unreachable": True,
                "why": "The mapping rules could not be read from finance-api just now."}
    rows = sorted(([r[f] for f in _MAP_FIELDS] for r in data["rows"]),
                  key=lambda r: [v or "" for v in r])
    return {
        "available": True,
        "count": len(rows),
        "wildcard": "ALL means 'any', not a code — a rule with ALL applies to "
                    "every department or every cost-centre code under it.",
        "rules": [{"expense_account": a, "nc_department": d,
                   "nc_cost_centre": c, "uniops_cost_centre": u}
                  for a, d, c, u in rows],
    }


def _reported(nc: dict | None, docs: dict) -> tuple[dict, list[str]]:
    """Every figure the owning services can describe, keyed by its own name.

    Nothing here renames them, so `shows` in the knowledge file addresses them by
    the owner's key and a renamed one shows up as missing rather than as silence."""
    by_key: dict[str, dict] = {fig.get("figure"): fig for fig in docs["figures"]}
    unavailable: list[str] = []
    if nc:
        by_key[nc.get("figure")] = nc
    else:
        unavailable.append("the NC posted figure, owned by finance-api")
    return by_key, unavailable


async def build(db: AsyncSession, report: str, perms: dict, token: str | None) -> dict:
    """The prose, the rules as their owners state them, and the live map."""
    doc = _load(report)
    docs = await lineage.describe(db)
    nc, mapping = await asyncio.gather(
        finance_client.budget_actual_lineage(bearer_token=token),
        _mapping_rules(perms, token))
    reported, unavailable = _reported(nc, docs)

    # What the screen shows, in the order it shows it — not everything that can be
    # computed. The doc-side actual is still computed; the dashboard stopped showing
    # it in 2026-09.
    figures: list[dict] = []
    everything_answered = not unavailable
    for key in doc.get("shows") or []:
        fig = reported.get(key)
        if fig is not None:
            figures.append(fig)
        elif everything_answered:
            # Only a rename or a removal when everyone DID answer.
            unavailable.append(
                f"the {key} figure — every service answered and none reported it, "
                f"so it has been renamed or dropped on the side that owns it")
    if mapping.pop("unreachable", False):
        unavailable.append("the cost-centre mapping rules, owned by finance-api")

    # Retired figures: described, but never as part of the cell.
    retired = []
    for entry in doc.get("retired") or []:
        item = {"figure": entry["figure"], "label": entry.get("label"),
                "removed": str(entry.get("removed") or ""),
                "why_it_went": (entry.get("why") or "").strip(),
                "still_shown": False}
        was = reported.get(entry["figure"])
        if was:
            item["what_it_was"] = was
        retired.append(item)

    return {
        "report": report,
        "label": doc.get("label", report),
        "where_it_lives": (doc.get("where_it_lives") or "").strip(),
        "what_it_is": (doc.get("what_it_is") or "").strip(),
        "why_these_figures": (doc.get("why_these_figures") or "").strip(),
        "which_one_is_the_truth": (doc.get("which_one_is_the_truth") or "").strip(),
        "figures": figures,
        "no_longer_shown": retired,
        "cost_centre_mapping": mapping,
        "notes": doc.get("notes") or [],
        "when_a_cell_looks_wrong": (doc.get("when_a_cell_looks_wrong") or "").strip(),
        "who_maintains_it": (doc.get("who_maintains_it") or "").strip(),
        # Said out loud, so a missing half is reported as missing.
        "unavailable": unavailable,
        "sources_are": (
            "Every rule under `figures` is reported by the service that "
            "computes that figure, and `cost_centre_mapping.rules` is the live "
            "table. `figures` is what the cell holds today — do not describe "
            "anything else as being on the screen. `no_longer_shown` is for "
            "answering where a figure someone remembers has gone, and nothing "
            "in it is on the report any more. Anything listed in `unavailable` "
            "could not be reached — say so rather than describing that part."
        ),
    }
