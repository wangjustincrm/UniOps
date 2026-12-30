"""Finance's own answers for the assistant (split step 3.7): what was paid for a PA.

Moved unchanged from epms-api (services/assistant_answers.py), where it was served
until now. Whether the caller may see the PA itself is EPMS's question, asked there
first; here the caller needs View Finance, checked server-side, as the assistant
always has (the same key the Finance -> Payments pages are behind).
"""
import logging
from datetime import date
from typing import Annotated

import sqlalchemy as sa
from uniops_assistant_query import engine
from pydantic import BaseModel, Field
from uniops_assistant_query.answers import Answers, Caller, Number

import app.core.assistant_ontology  # noqa: F401  — installs the registry the engine reads

log = logging.getLogger(__name__)

ANSWERS = Answers()


async def _payments(c: Caller, pa_number: str) -> list[dict]:
    out = await engine.execute(c.db, {
        "entity": "payment_record",
        "select": ["payment_date", "bank_account.name", "bank_account.account_masked",
                   "payment_method", "amount", "credit_applied", "currency"],
        "where": [{"field": "pa_number", "op": "eq", "value": pa_number}]}, c.scope)
    return [] if out.get("denied") else out.get("rows") or []


async def _remittance(db, pa_number: str) -> list[dict] | None:
    """The remittance advice log (payment_remittance_notifications) for this PA's
    payment records. None when the log cannot be read."""
    try:
        async with db.begin_nested():
            rows = (await db.execute(sa.text(
                "SELECT n.status, n.email, n.party_name, n.sent_at, n.error"
                "  FROM payment_remittance_notifications n"
                "  JOIN payment_records p ON n.payment_record_ids @> to_jsonb(ARRAY[p.id::text])"
                " WHERE p.pa_number = :pa AND n.recipient_kind = 'vendor'"
                " ORDER BY n.sent_at NULLS LAST"), {"pa": pa_number})).mappings().all()
    except Exception:  # noqa: BLE001 — a missing log is "cannot see it", not an error
        log.info("assistant | remittance log not readable", exc_info=True)
        return None
    return [{"status": r["status"], "email": r["email"], "party_name": r["party_name"],
             "sent_at": engine._serialise(r["sent_at"]), "error": r["error"]} for r in rows]


@ANSWERS.serves("payment_records", remote=True)
async def payment_records(c: Caller, number: Number):
    """The payments recorded for a PA and the remittance advice sent for them."""
    if not c.may("view_finance"):
        return {"denied": True}
    return {"payments": await _payments(c, number), "remittance": await _remittance(c.db, number)}

# ── Exchange rates for the assistant's CAD conversion (PRD draft AST-055) ─────
#
# "合计换算成 CAD 是多少": each document at its own date's rate, exactly as Finance
# converts (FIN-FX-04: the day's rate, else the latest within 7 days before; no rate
# is no rate, never 1). The rates are the Bank of Canada's published ones, so any
# signed-in user may have them; which documents are added up is the asker's own
# query, already limited to what they may see.

class _Pair(BaseModel):
    currency: Annotated[str, Field(max_length=8)]
    day: date


_MOST_PAIRS = 400       # as many days as one Finance → Exchange Rates fetch (FIN-FX-02)


@ANSWERS.serves("fx_rates", scoped=False, remote=True)
async def fx_rates(c: Caller, pairs: Annotated[list[_Pair], Field(max_length=_MOST_PAIRS)]):
    """The CAD rate each (currency, document date) gets, or none."""
    from app.services.fx_rates import rate_for

    out = []
    for p in pairs:
        found = await rate_for(c.db, p.currency, p.day)
        out.append({"currency": p.currency, "day": p.day.isoformat(),
                    "rate": str(found.rate) if found else None,
                    "effective_date": found.effective_date.isoformat() if found else None,
                    "source": found.source if found else None})
    return {"rates": out}
