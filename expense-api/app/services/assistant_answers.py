"""What OA answers for the assistant (split, with step 3.8, 2026-11-25): its rule cards
and its approval chains.

app/knowledge/rules/oa.yaml came from epms-api, which still answers from its own copy
while the assistant runs there. Every card is for everyone signed in and none is about a
claim: the assistant cannot read claims (who sees one is OA.md 1.4, and stays here).
Any signed-in user can ask these over HTTP.
"""
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import Field
from sqlalchemy import select
from uniops_assistant_query.answers import Answers, Caller, Ids
from uniops_assistant_query.rules import RuleSet

from app.core.config import settings
from app.models.policy import ExpensePolicyConfig

ANSWERS = Answers()
serves = ANSWERS.serves

RULES = RuleSet(Path(__file__).resolve().parent.parent / "knowledge" / "rules", matched_area="oa")

# Values a card names that are EPMS settings: asked there, under the caller's token.
_EPMS_VALUES = ("oa_reminder", "oa_email_policy")
_TIMEOUT = httpx.Timeout(10.0, connect=2.0)
# Two settings: not worth holding up the other cards when EPMS hangs.
_EPMS_TIMEOUT = httpx.Timeout(3.0, connect=2.0)


def _money(value) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.01')):f}"


async def oa_policy(db) -> dict:
    """The Expense Config row — read only: crud.policy.get_policy would add one. No row
    is an error: the card is then said without figures, not with remembered ones."""
    p = (await db.execute(select(ExpensePolicyConfig).limit(1))).scalar_one_or_none()
    if p is None:
        raise LookupError("no expense policy row")
    return {
        "breakfast": _money(p.meal_breakfast_limit), "lunch": _money(p.meal_lunch_limit),
        "dinner": _money(p.meal_dinner_limit), "incidental": _money(p.meal_incidental_limit),
        "rate": _money(p.mileage_rate_per_km), "max_km": f"{int(p.max_km_per_claim):,}",
    }


async def _epms_values(name: str, token: str | None) -> dict:
    async with httpx.AsyncClient(timeout=_EPMS_TIMEOUT) as client:
        r = await client.post(f"{settings.epms_api_url}/assistant-data/answer/rule_values",
                              json={"name": name}, headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return r.json()


def _values(c: Caller):
    async def value(name: str) -> dict:
        if name in _EPMS_VALUES:
            return await _epms_values(name, c.token)
        return await {"oa_policy": oa_policy}[name](c.db)
    return value


@serves("rule_book", scoped=False, remote=True)
async def _rule_book(c: Caller):
    return RULES.book()


@serves("rules", scoped=False, remote=True)
async def _rules(c: Caller, areas: Ids):
    return await RULES.build(areas, _values(c))


@serves("rules_filled", scoped=False, remote=True)
async def _rules_filled(c: Caller, ids: Ids):
    """These cards' answers with their settings filled in, and the ids whose settings
    could not be read. The text is the card's own, never the caller's."""
    return await RULES.filled(ids, _values(c))


# ── Approval chains ──────────────────────────────────────────────────────────

# As epms-api's guide_view names them.
_PROCESSES = {"exp": "Expense Claim", "mil": "Mileage Claim", "trv": "Travel Expense",
              "tra": "Travel Application", "cfm": "Custom Form"}


@serves("process", scoped=False, remote=True)
async def _process(c: Caller, doc_type: Literal["exp", "mil", "trv", "tra", "cfm"]):
    """The chain the engine actually runs for this kind of claim, under the caller's
    token. Steps marked conditional are skipped per claim, so it is the shape of the
    process rather than a promise about any one claim."""
    steps, available = [], True
    # Why it could not be read: the engine would not serve it (asking again gives the
    # same), or could not be reached (it may in a minute). ISS-0284.
    why = "unreachable"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.get(f"{settings.approval_engine_url}/workflows/{doc_type}",
                                 headers={"Authorization": f"Bearer {c.token}"})
        if r.status_code >= 400:
            available = False
            why = "refused" if r.status_code < 500 else "unreachable"
        else:
            steps = r.json().get("steps") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        # Saying the chain could not be read beats describing one from memory.
        available = False
    return {
        "doc_type": doc_type, "label": _PROCESSES[doc_type],
        "steps": [{"index": n, "role": s.get("role"),
                   "label": s.get("label") or (s.get("role") or "").replace("_", " ").title(),
                   "conditional": bool(s.get("conditional")), "condition": s.get("condition")}
                  for n, s in enumerate(steps, start=1)],
        "steps_available": available,
        **({} if available else {"steps_unavailable": why}),
    }


@serves("oa_policy", scoped=False, remote=True)
async def _oa_policy(c: Caller):
    """The Expense Config as the claim forms read it — meal caps, mileage rate, most
    km per claim — for the Assistant's OA calculations (AST-067). The same figures
    for every signed-in user."""
    return await oa_policy(c.db)


# ── Custom forms (OA.md §6, CFM-003; PRD draft AST-OI-12, Cassie 2026-12-02) ──

async def _active_forms(db):
    from app.models.custom_form import CustomFormDefinition
    rows = await db.execute(select(CustomFormDefinition)
                            .where(CustomFormDefinition.is_active.is_(True))
                            .order_by(CustomFormDefinition.name))
    return list(rows.scalars())


@serves("custom_forms", scoped=False, remote=True)
async def _custom_forms(c: Caller):
    """The active custom forms — what every employee sees under Custom Forms
    (inactive ones are hidden from employees, OA.md §6.1, so never listed here)."""
    return {"forms": [{"code": f.code, "name": f.name, "description": f.description}
                      for f in await _active_forms(c.db)]}


@serves("custom_form_process", scoped=False, remote=True)
async def _custom_form_process(c: Caller, code: Annotated[str, Field(max_length=20)]):
    """The chain the engine runs for one active custom form: its own chain when it
    has one, else the default Custom Form chain — the engine says which (own_chain).
    A code that is not an active form answers found: False, nothing else."""
    form = next((f for f in await _active_forms(c.db) if f.code.lower() == code.strip().lower()),
                None)
    if form is None:
        return {"found": False, "code": code}
    from app.api.v1.expenses import _action_key
    key = _action_key(f"CFM_{form.code}")
    steps, available, own, why = [], True, None, "unreachable"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.get(f"{settings.approval_engine_url}/workflows/{key}",
                                 headers={"Authorization": f"Bearer {c.token}"})
        if r.status_code >= 400:
            available = False
            why = "refused" if r.status_code < 500 else "unreachable"
        else:
            body = r.json()
            steps, own = body.get("steps") or [], body.get("own_chain")
    except (httpx.HTTPError, ValueError, AttributeError):
        available = False
    return {
        "found": True, "code": form.code, "name": form.name, "label": form.name, "doc_type": key,
        "own_chain": own,
        "steps": [{"index": n, "role": s.get("role"),
                   "label": s.get("label") or (s.get("role") or "").replace("_", " ").title(),
                   "conditional": bool(s.get("conditional")), "condition": s.get("condition")}
                  for n, s in enumerate(steps, start=1)],
        "steps_available": available,
        **({} if available else {"steps_unavailable": why}),
    }
