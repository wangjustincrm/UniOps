"""Finance's own answers for the assistant (split step 3.7): what was paid for a PA.

Moved unchanged from epms-api (services/assistant_answers.py), where it was served
until now. Whether the caller may see the PA itself is EPMS's question, asked there
first; here the caller needs View Finance, checked server-side, as the assistant
always has (the same key the Finance -> Payments pages are behind).
"""
import logging

import sqlalchemy as sa
from uniops_assistant_query import engine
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