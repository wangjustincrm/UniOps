"""How the system behaves, by area — the rules the Assistant answers from.

Questions about behaviour ("does a returned PR restart from step 1?", "how
often does NC sync?", "can I edit a PO that came from NC?") had about twenty
hand-written rules to go on, spread over the document guides. Everything else
fell through to cannot_answer, whose free text was shown as the reply — "not
in my data, ask the System Admin", once "ask the Vendor Manager", a role that
does not exist (ISS-0022 and the issues grouped under it).

This module is the one place those rules live. Each area is a file in
app/knowledge/rules/, each rule a card saying:

  answer       what the system does, in words a requester can use
  provenance   derived   — the facts in it are read from the running code or
                           configuration when the rule is served ({name}
                           placeholders, filled by app.services.rule_facts);
               pinned    — a test holds the code to the statement;
               not_built — the statement is that something does not exist,
                           and a test holds THAT (no route, no reader).
  enforced_in  where in the code it is decided
  test         the test(s) that would fail if the code stopped doing it
  said_when    (optional) patterns; a question matching one is answered with
               `says` — written here, in English and Chinese, by code — and
               the model is not asked at all (rule_book.pinned_for / say below). For
               the questions on which a model-written answer kept coming out
               differently or opposite to the rule (round 2 of the review,
               2026-11-10: ISS-0018, ISS-0019, ISS-0050, ISS-0069, ISS-0022).
               A question asking for data (a list, a count, a period, who
               did it) is never answered this way (rule_book._ASKS_FOR_DATA).
  says         {en, zh}: that answer; a derived card fills its {placeholders}
               like `answer` (a `_zh` value for the Chinese text when the fact
               is words)

tests/test_rule_registry.py fails for a card without a test or with a test
that does not exist, so a rule cannot be added here on someone's say-so.

Two areas also carry rules served by approval-api (GET /workflows/rules):
the engine's general behaviour and approval delegation. Those are stated
beside the engine code there and are not copied here.
"""
from __future__ import annotations

import inspect
from pathlib import Path

from uniops_assistant_query.rules import PROVENANCES, REMOTE_SOURCE, Area, RuleSet  # noqa: F401

RULES_DIR = Path(__file__).resolve().parent.parent / "knowledge" / "rules"
RULES = RuleSet(RULES_DIR, matched_area="oa")

all_cards = RULES.all_cards
static_rules = RULES.static_rules
catalogue = RULES.catalogue
book = RULES.book


def areas() -> dict[str, Area]:
    return RULES.areas


def area_keys() -> tuple[str, ...]:
    return tuple(RULES.areas)


def card(rule_id: str) -> dict:
    return RULES.by_id[rule_id]


def verdicts() -> tuple[dict, ...]:
    return RULES.verdicts


async def _derived_values(name: str, db) -> dict:
    from app.services import rule_facts

    fn = getattr(rule_facts, name)
    result = fn(db)
    if inspect.isawaitable(result):
        result = await result
    return result


def _values(db):
    return lambda name: _derived_values(name, db)


async def resolve(rules: list[dict], db) -> tuple[list[dict], list[str]]:
    return await RULES.resolve(rules, _values(db))


async def filled(ids: list[str], db) -> tuple[list[dict], list[str]]:
    return await RULES.filled(ids, _values(db))


async def _remote_rules(token: str | None) -> list[dict] | None:
    from app.services import approval_client

    try:
        status, body = await approval_client.forward("GET", "/workflows/rules", token)
    except Exception:  # noqa: BLE001 — the engine being down is an answer, not a 500
        return None
    if status >= 400 or not isinstance(body, dict):
        return None
    return [r for r in body.get("rules") or [] if isinstance(r, dict) and r.get("id")]


async def build(area_list: list[str], db, token: str | None) -> dict:
    """The payload for an explain_rules answer."""
    return await RULES.build(area_list, _values(db), lambda: _remote_rules(token))


async def say(rule_ids: list[str], lang: str, db) -> tuple[str, list[str]]:
    return await RULES.say(rule_ids, lang, _values(db))
