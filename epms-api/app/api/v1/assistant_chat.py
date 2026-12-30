"""Ask a question, get an answer built from rows this person is allowed to see.

The loop is: plan → validate → execute → narrate. Every step in the middle is
code, and the two model calls at the ends cannot reach past it:

  * the schema handed to the planner is already filtered by permission, so an
    entity this caller may not view is never even named to it;
  * the plan is validated name-by-name against the ontology, and the row scope
    is stapled on by the query layer, not by anything the model produced;
  * the narrator is given the rows and nothing else.

So the worst a confused model can do here is answer badly, or say it cannot
answer. It cannot answer with someone else's data.

Responses carry the query that ran. An answer nobody can check is not worth much
in a finance system, and this is the cheapest possible form of showing the work.
"""
import json
import logging
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

import datetime as _dt
import uuid as _uuid
from decimal import Decimal

from app.core import doc_numbers
from app.core.plant_time import plant_today as local_today
from app.core.display_dates import text_date
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.ontology import BOOL, REGISTRY
from app.services import assistant_constants, assistant_port
from app.services import assistant_llm
from app.services import reply_language
from app.services import assistant_words, rule_book, rule_verdicts
from app.services import controlled_query as cq
from app.services import next_step, period_words, query_conditions
from app.services import code_answers, question_routes
from app.services import oa_guide
from app.services import answer_facts
from app.services import fact_replies
from app.services import calc

log = logging.getLogger(__name__)

router = APIRouter(prefix="/assistant", tags=["assistant"])


class ChatContext(BaseModel):
    app: str | None = None
    route: str | None = None
    doc_type: str | None = None
    doc_id: str | None = None


# How much of an earlier turn is kept, and how much of it the planner is sent. An
# answer can be longer than either. Refused, as it was, one long answer ended the
# conversation: every later question carried it back and failed (ISS-0265).
_TURN_TEXT = 20_000
_TURN_TEXT_PLANNED = 4_000


class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    text: str

    @field_validator("text")
    @classmethod
    def _cut(cls, text: str) -> str:
        return text[:_TURN_TEXT]

    # The query an assistant turn ran, as the panel received it. Without it a
    # follow-up — "drop the second rule" — has only the previous answer's prose
    # to rebuild from, and the prose does not say which filters ran. Asked that,
    # the planner kept the vendor and dropped "not fully received" along with
    # the rule it was told to drop.
    query: dict | None = None


def _turn_content(t: ChatTurn) -> str:
    text = (t.text if len(t.text) <= _TURN_TEXT_PLANNED
            else t.text[:_TURN_TEXT_PLANNED] + "…")
    if t.role != "assistant" or not t.query:
        return text
    ran = json.dumps(t.query, ensure_ascii=False, default=str)
    if len(ran) > 4000:
        # A runaway query should cost a truncated receipt, not the whole turn.
        ran = ran[:4000] + "…"
    return f"{text}\n\n[query that ran: {ran}]"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    context: ChatContext | None = None
    # Prior turns, oldest first. Only used to resolve what the person is
    # referring to; it cannot widen what a query reaches, which the row scope
    # settles regardless of what the model was told.
    history: list[ChatTurn] | None = None


# Enough for "it" to have an antecedent without paying for the whole session on
# every question. Six turns is roughly three exchanges.
_MAX_HISTORY_TURNS = 6


async def _execute_in_schema(port, query: dict, schema: list[dict]):
    """Run a planned query, but only against an entity the planner was shown.

    The schema handed to the planner leaves out what this person cannot see
    and what this app does not use; a plan naming anything else is sent back
    for one retry like any other invalid plan.
    """
    names = {e["name"] for e in schema}
    if query.get("entity") not in names:
        raise assistant_port.QueryRejected(
            f"Unknown entity '{query.get('entity')}'. Available: {', '.join(sorted(names))}")
    if (query.get("period") or {}).get("compare_with"):
        return await _compare_two_periods(port, query)
    if (query.get("period") or {}).get("compare_previous_year"):
        return await _compare_with_previous_year(port, query)
    return await port.query(query)


async def _compare_with_previous_year(port, query: dict) -> dict:
    """The same totals for the same period a year earlier, and the change.

    "How much has this quarter's purchasing grown on the same period last
    year" had no answer: one question runs one query, so the planner reached
    for the budget comparison instead (ISS-0021 #5). The subtraction is done
    here, per currency, so the model never does it.
    """
    # Never a period already moved back: the comparison moves it itself, and moved
    # twice "去年同期" was the year before last (ISS-0020; answer_facts.with_year_on_year).
    period = {k: v for k, v in query["period"].items() if k != "compare_previous_year"}
    if query.get("group_by"):
        raise assistant_port.QueryRejected(
            "compare_previous_year works on totals: drop group_by and ask for metrics.")
    if period.get("calendar"):
        earlier = {**period, "shift_years": int(period.get("shift_years") or 0) - 1}
    elif period.get("from") and period.get("to"):
        earlier = {**period,
                   "from": cq._shift_years(_dt.date.fromisoformat(period["from"][:10]), -1).isoformat(),
                   "to": cq._shift_years(_dt.date.fromisoformat(period["to"][:10]), -1).isoformat()}
    else:
        raise assistant_port.QueryRejected(
            "compare_previous_year needs period.calendar or from/to dates.")
    current = await port.query({**query, "period": period})
    previous = await port.query({**query, "period": earlier})

    entity = REGISTRY[query["entity"]]
    split = current.get("currency_split") or previous.get("currency_split")
    additive = [k for k in query.get("metrics") or []
                if k in entity.metrics and entity.metrics[k].fn in ("sum", "count")]

    def by_key(result):
        return {(r.get(split) if split else None): r for r in result.get("rows") or []}

    now, before = by_key(current), by_key(previous)
    comparison = []
    for key in sorted(set(now) | set(before), key=lambda k: str(k)):
        for metric in additive:
            # Worked out in calc (AST-055): the percent rounded half up, none over a zero base.
            c = calc.change((now.get(key) or {}).get(metric), (before.get(key) or {}).get(metric))
            comparison.append({
                **({split: key} if split else {}), "metric": metric,
                "current": c["current"], "previous_year": c["earlier"], "change": c["change"],
                "change_pct": c["change_pct"]})
    return {**current, "comparison": comparison,
            "previous_year": {"rows": previous.get("rows"),
                              "resolved_period": previous.get("resolved_period")}}


def _other_period(period: dict) -> dict:
    """The period to compare with, as the planner (or answer_facts.with_two_periods)
    wrote it: a calendar name or from/to dates, on the same date field."""
    other = period.get("compare_with")
    if not isinstance(other, dict):
        raise assistant_port.QueryRejected("compare_with must be an object with calendar or from/to.")
    out = {k: other[k] for k in ("calendar", "shift_years", "from", "to") if other.get(k) not in (None, "")}
    if not (out.get("calendar") or (out.get("from") and out.get("to"))):
        raise assistant_port.QueryRejected("compare_with needs calendar or from/to dates.")
    if period.get("field"):
        out["field"] = period["field"]
    return out


async def _compare_two_periods(port, query: dict) -> dict:
    """The same totals over two periods — "10 月比 9 月", "this month against last
    month" — and the change from the earlier one to the later one, by code.

    On production the model worked such a change out itself: USD October against
    September was 852.8 %, answered 852.9 % and 852.7 % (2026-11-13). Both periods run
    through the same query and scope; calc does the subtraction and the percent.
    Totals only, like the year-on-year comparison."""
    period = {k: v for k, v in query["period"].items()
              if k not in ("compare_with", "compare_previous_year")}
    other = _other_period(query["period"])
    entity = REGISTRY[query["entity"]]
    currencies = {m.currency for m in entity.metrics.values() if m.currency}
    if [g for g in query.get("group_by") or [] if g not in currencies]:
        raise assistant_port.QueryRejected(
            "compare_with works on totals: drop group_by and ask for metrics.")
    first = await port.query({**query, "period": period})
    second = await port.query({**query, "period": other})

    # Later minus earlier, whichever the question named first: the sentence names both.
    def start(r):
        return str((r.get("resolved_period") or {}).get("from") or "")
    later, earlier = (first, second) if start(first) >= start(second) else (second, first)

    split = later.get("currency_split") or earlier.get("currency_split")
    additive = [k for k in query.get("metrics") or []
                if k in entity.metrics and entity.metrics[k].fn in ("sum", "count")]

    def by_key(result):
        return {(r.get(split) if split else None): r for r in result.get("rows") or []}

    now, before = by_key(later), by_key(earlier)
    comparison = []
    for key in sorted(set(now) | set(before), key=lambda k: str(k)):
        for metric in additive:
            c = calc.change((now.get(key) or {}).get(metric), (before.get(key) or {}).get(metric))
            comparison.append({**({split: key} if split else {}), "metric": metric, **c})
    return {**later, "period_comparison": comparison,
            "compared_with": {"rows": earlier.get("rows"),
                              "resolved_period": earlier.get("resolved_period")}}


async def _timed_out(port, query: dict) -> dict:
    """The query ran past its time limit. An answer, not a 500: the 500 this
    used to be reached the browser without CORS headers and was shown as
    "Failed to fetch", and asking again usually worked because the second run
    found the data cached (ISS-0052). The request's transaction is aborted by
    the cancel, so roll it back before anything else touches the session."""
    await port.abandon()
    log.warning("assistant | query timed out | %s", query)
    return {
        "_fixed_text": True,
        "answer": "That query took too long and was stopped. Try a shorter "
                  "period or a narrower question, or ask again in a moment.",
        "kind": "cannot_answer", "reason": "timeout",
        # No query: it would offer Export to Excel for a query that cannot run.
        "query": None, "sources": None,
    }


def _answered_exchanges(turns: list[ChatTurn]) -> list[ChatTurn]:
    """Only question-and-answer pairs, in order, so roles strictly alternate
    and the history (and any even-length tail of it) starts with a question.

    A question whose request failed comes back with no answer after it. Kept,
    it made consecutive user turns, which the model reads as one request: after
    two failures a PO question was planned as the earlier goods-receipt
    question (ISS-0071). The panel drops such pairs itself; this holds for any
    caller.
    """
    out: list[ChatTurn] = []
    for question, answer in zip(turns, turns[1:]):
        if (question.role == "user" and answer.role == "assistant"
                and question.text.strip() and answer.text.strip()):
            out.extend((question, answer))
    return out


@router.post("/chat")
async def chat(body: ChatRequest, db: SessionDep, user: CurrentUserPayload,
               token: BearerToken) -> dict:
    """A message with no words of its own ("S0102") is answered in the language of
    the conversation's latest question that had one (ISS-0316); see `_answer`.
    The translation calls' usage is written to the usage records at the end
    (ISS-0318; assistant_llm.collect_unrecorded)."""
    carried = reply_language.carry(t.text for t in body.history or [] if t.role == "user")
    kept = assistant_llm.collect_unrecorded()
    try:
        return await _answer(body, db, user, token)
    finally:
        reply_language.reset(carried)
        await assistant_llm.record_unrecorded(
            assistant_port.of(db, user=user, token=token), user.get("sub"), kept)


async def _answer(body: ChatRequest, db, user: dict, token: str) -> dict:
    """Answer, then make sure a reply written by this code — a refusal, a
    "which document do you mean" — reaches the person in their language.

    Those replies are English constants. Every model-written reply already
    follows reply_language; these did not, so "采购协议的审批流程是怎样的？",
    "用中文回答" and a Spanish question all got the same English sentence back
    (ISS-0001). They are marked `_fixed_text` where they are written.
    """
    port = assistant_port.of(db, user=user, token=token)
    asked, english, language = body, None, None
    try:
        await rule_book.refresh(port)
        if (same := await _same_answer_in(body)) is not None:
            return await _finish(same, body.message)
        if (routed := await _english_of(body)) is not None:
            english, language = routed
            asked = body.model_copy(update={"message": english})
        out = await _chat(asked, port, user)
    except assistant_port.DataUnavailable as exc:
        out = await _unreadable(exc.modules, asked.message)
    except assistant_port.Refused as exc:
        out = _refused(exc)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 — see _failed
        out = await _failed(port)
    out = await _finish(out, asked.message)
    if english is not None:
        out = await _in_their_language(out, body.message, english, language)
    return out


async def _same_answer_in(body: ChatRequest) -> dict | None:
    """"Answer in English" / "用中文回答" and nothing else: the previous answer in
    that language, not a new one (PRD AST-009; ISS-0264: a list of every rule of
    the area came back, twice). None when there is no previous answer."""
    if not reply_language.is_language_only_request(body.message):
        return None
    turns = _answered_exchanges(body.history or [])
    if not turns:
        return None
    last = turns[-1]
    language = reply_language.detect(body.message)
    text = last.text
    if not reply_language.already_in(text, language):
        try:
            text = (await assistant_llm.render_fixed_reply(text, body.message, language))["text"] or text
        except assistant_llm.LlmUnavailable:
            pass    # the answer as it was is still the answer
    return {"answer": text, "kind": "answer", "reason": "same_answer_in_another_language",
            "query": last.query, "sources": None}


async def _english_of(body: ChatRequest) -> tuple[str, str | None] | None:
    """The question in English, and the language to answer in, when it is in a
    language the rules are not written in (ISS-0263, ISS-0249, ISS-0262) — any
    language: one code cannot place is restated with the model naming it
    (reply_language.unclear). None to take it as it is — English, Chinese, too
    short to tell, the model unreachable, or a restatement that lost a document
    number."""
    language = reply_language.detect(body.message)
    try:
        if reply_language.needs_english_route(language):
            english = await assistant_llm.restate_in_english(body.message)
        elif reply_language.unclear(body.message):
            language, english = await assistant_llm.restate_and_identify(body.message)
            if not reply_language.needs_english_route(language):
                return None     # English after all (or no language named): as before
        else:
            return None
    except assistant_llm.LlmUnavailable:
        return None
    if not english or len(english) > 2000:
        return None
    named = {n for _p, n, *_ in doc_numbers.find_all(body.message)} | set(oa_guide.numbers(body.message))
    kept = {n for _p, n, *_ in doc_numbers.find_all(english)} | set(oa_guide.numbers(english))
    return (english, language) if named <= kept else None


async def _in_their_language(out: dict, message: str, english: str,
                             language: str | None = None) -> dict:
    """The English reply in the asker's language: names, figures and identifiers
    kept and the conclusion checked, paragraph by paragraph; a paragraph that
    fails that stays in English (assistant_llm.render_fixed_reply)."""
    language = language or reply_language.detect(message)
    if isinstance(out.get("answer"), str) and out["answer"].strip():
        # What folds is decided on the English, where "Background:" is written;
        # a translation keeps the paragraphs, one for one.
        flags = _fold_flags(out["answer"]) if out.get("layers") else None
        try:
            said = await assistant_llm.render_fixed_reply(out["answer"], message, language)
            out["answer"] = reply_language.uniform_dates(
                reply_language.keep_system_names(said["text"] or out["answer"]))
        except assistant_llm.LlmUnavailable:
            pass    # the English answer is still a right one
        _with_layers(out, flags)
    out["understood_as"] = english
    return out


async def _finish(out: dict, message: str) -> dict:
    """A reply on its way out: markup stripped, a code-written reply rendered
    in the language of `message`, system names kept. Applied to the whole
    reply, and to each part of a split one with that part's own question."""
    if isinstance(out.get("answer"), str):
        out["answer"] = assistant_llm.strip_markup(out["answer"])
    if out.pop("_fixed_text", False) and out.get("answer"):
        language = reply_language.detect(message)
        plainly_english = language == "English" or (
            language is None and message.isascii())
        if not plainly_english:
            try:
                said = await assistant_llm.render_fixed_reply(
                    out["answer"], message, language)
                out["answer"] = said["text"] or out["answer"]
            except assistant_llm.LlmUnavailable:
                pass  # the English sentence is still a correct answer
    if isinstance(out.get("answer"), str):
        # Whatever wrote the reply, NC leaves as NC (ISS-0051).
        out["answer"] = reply_language.keep_system_names(out["answer"])
        out["answer"] = one_code_for_yuan(out["answer"])
    if verdict := out.pop("_verdict", None):
        out["answer"] = rule_verdicts.place(
            out.get("answer") or "", await _in_language(verdict["en"], verdict["zh"], message),
            verdict["place"], verdict.get("drops") or ())
        out["verdict"] = verdict["id"]
    if isinstance(out.get("answer"), str):
        # One date format, whoever wrote the sentence (ISS-0266, UI-DATE-002).
        out["answer"] = reply_language.uniform_dates(out["answer"])
    _with_layers(out)
    return out


# ── An answer in layers (the plan's §8: conclusion first, background folded) ──
#
# `answer` stays whole — an older panel shows all of it, and the conversation
# history carries all of it. `layers` says what a panel may fold: a paragraph the
# narrator began with "Background:" (rules and process answers are told to put
# reasons, rule numbers and examples there). Never a short answer, never the
# first paragraph, never one with a table, a list of steps or a document in it:
# when in doubt it is shown.

_LAYERED_KINDS = ("rules", "process")
_LONG_ENOUGH = 400
_BACKGROUND = re.compile(
    r"^\s*(?:\*\*)?\s*(?:背景|原因|依据|举例|例如|Background|Reasons?|Why|For example|Examples?|"
    r"Contexte|Contexto|Hintergrund|Antecedentes|背景情報|배경)\s*(?:\*\*)?\s*[:：]", re.I)
_MUST_SEE = re.compile(r"^\s*\||^\s*(?:[-*•]|\d+[.)、])\s", re.M)


def _fold_flags(answer: str) -> list[bool] | None:
    paragraphs = (answer or "").split("\n\n")
    # A Chinese, Japanese or Korean character says about as much as two letters.
    size = len(answer or "") + len(re.findall(r"[一-鿿぀-ヿ가-힯]", answer or ""))
    if size < _LONG_ENOUGH or len(paragraphs) < 2:
        return None
    flags = [False] + [bool(_BACKGROUND.match(p)) and not _MUST_SEE.search(p)
                       and not doc_numbers.find_all(p) for p in paragraphs[1:]]
    return flags if any(flags) else None


def layered(answer: str, flags: list[bool] | None = None) -> tuple[str, str] | None:
    """(what is always shown, what may fold), or None when nothing folds."""
    flags = flags or _fold_flags(answer)
    paragraphs = (answer or "").split("\n\n")
    if not flags or len(flags) != len(paragraphs):
        return None
    return ("\n\n".join(p for p, f in zip(paragraphs, flags) if not f),
            "\n\n".join(p for p, f in zip(paragraphs, flags) if f))


def _with_layers(out: dict, flags: list[bool] | None = None) -> None:
    out.pop("layers", None)
    if out.get("kind") in _LAYERED_KINDS and isinstance(out.get("answer"), str):
        if said := layered(out["answer"], flags):
            out["layers"] = {"shown": said[0], "more": said[1]}


_RMB = re.compile(r"(?<![A-Za-z])RMB(?![A-Za-z])")


def one_code_for_yuan(text: str) -> str:
    """The yuan written CNY everywhere (ISS-0035: "RMB" for invoices, "CNY"
    for POs in the same conversation). Invoices store the colloquial RMB code,
    POs, PAs and PRs the ISO code CNY; both mean the same currency, and the
    reply now names it one way. The stored codes are not changed."""
    return _RMB.sub("CNY", text)




async def _in_language(english: str, chinese: str, message: str) -> str:
    """A sentence written in code, in the language of `message`: English and
    Chinese are written; any other language is rendered from the English,
    which stays if that fails."""
    language = reply_language.detect(message)
    if language == "Chinese (Simplified)":
        return chinese
    if language in (None, "English"):
        return english
    try:
        return (await assistant_llm.render_fixed_reply(
            english, message, language))["text"] or english
    except assistant_llm.LlmUnavailable:
        return english


# More than one question in a message: a question mark with more after it, or a
# second question word after a comma ("…, and what happens to pending PRs?").
_ANOTHER_QUESTION = re.compile(
    r"[?？]\s*\S|[,，;；]\s*(?:and\s+)?(?:how|what|where|who|when|which|why)\b|"
    r"(?:并且|还有|另外|以及|同时).{0,10}(?:怎么|哪里|在哪|谁|什么|如何)", re.I)


async def _chat(body: ChatRequest, port, user: dict,
                part: dict | None = None) -> dict:
    """Answer one question. A question with a verdict (services/rule_verdicts)
    gets that conclusion placed by code, whatever the model writes; one whose
    verdict says route `rules` is answered from that area's rules without
    asking the planner where to send it (ISS-0249 and the issues under it)."""
    app = body.context.app if body.context else None
    # An OA question is answered from OA's rules, decided here and not by the
    # planner — which answered them from the PR / PA rules or refused them as
    # "not EPMS" (ISS-0213). Before the schema: OA needs no EPMS access.
    # "来回 120 公里能报多少", "晚饭 60 能报吗": worked out from OA's Expense Config by
    # code (AST-067), before the OA rules; any other OA question goes on to them.
    if (oa := await answer_facts.oa_estimate(port, body.message)) is not None:
        return oa
    if oa_guide.is_oa_question(body.message, app):
        return await _answer_oa(port, body, user)
    # "1,000 加税是多少" / "PR-… 含税多少": worked out at the master-data rate by code (AST-062).
    if (taxed := await answer_facts.tax_estimate(port, body.message)) is not None:
        return taxed
    verdict = rule_verdicts.match(body.message)
    said = await rule_verdicts.sentences(verdict, port) if verdict else None
    # Another question beside the verdict's ("…还要走超预算审批吗？这个在哪里改？"): the
    # verdict alone would answer only its own, so the area's rules answer the
    # message, the verdict first (found 26/11).
    alone = bool(verdict and verdict.route == "alone"
                 and not _ANOTHER_QUESTION.search((body.message or "").strip()))
    if alone:
        # The verdict is the whole answer: the narrator's body under it said the
        # opposite of its opening on every attempt (ISS-0025).
        area = next((a for a in rule_book.catalogue() if a["area"] == verdict.area),
                    {"area": verdict.area, "label": verdict.area})
        return {"answer": "", "kind": "rules", "query": None, "_verdict": said,
                "rules": {"areas": [{"area": area["area"], "label": area["label"],
                                     "rules": [{"id": verdict.rule, "answer": said["en"]}]}],
                          "unavailable": []},
                "sources": {"rules": 1, "areas": [area["label"]], "complete": True}}
    if verdict and verdict.route in ("rules", "alone"):
        actor = _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None
        out = await _answer_rules(port, body, [verdict.area], actor, conclusion=said)
    else:
        out = await _route(body, port, user, part)
    if said and out.get("kind") != "parts":
        out["_verdict"] = said
    return out


async def _route(body: ChatRequest, port, user: dict,
                 part: dict | None = None) -> dict:
    app = body.context.app if body.context else None
    said = await port.ask("schema")
    schema, missing = said["entities"], said.get("unavailable")
    # Entities this app's assistant does not use (ISS-0015: Finance's AP copy
    # of the invoices is kept out of EPMS).
    if app:
        schema = [e for e in schema if app not in REGISTRY[e["name"]].hidden_in_apps]
    if not schema:
        # No visible entities at all. Say so rather than letting the planner
        # hallucinate against an empty schema.
        if missing:
            raise assistant_port.DataUnavailable(*missing)
        return {
            "_fixed_text": True, "answer": "You do not currently have access to any purchasing data "
                      "I can query.",
            "kind": "denied", "query": None, "sources": None,
        }

    context = body.context.model_dump(exclude_none=True) if body.context else {}
    # With EPMS out of reach the other modules still answer: without the number of the
    # document on screen and without who is asking, which only EPMS can say.
    without_epms = "epms" in (missing or ())
    if not without_epms:
        context = await _with_document_number(port, context)
    actor = _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None
    exchanges = _answered_exchanges(body.history or [])
    history = [
        {"role": t.role, "content": _turn_content(t)}
        for t in exchanges[-_MAX_HISTORY_TURNS:]
    ]
    # Whether anything came before, and how much of it the planner sees
    # (ISS-0038, ISS-0067).
    context = {**context, "conversation": {"earlier_questions": len(exchanges) // 2,
                                           "shown_questions": len(history) // 2}}
    # Who is asking (ISS-0073).
    me = None if without_epms else await port.ask("caller")
    if me:
        context["caller"] = me
    if part:
        # One question of several in the message (ISS-0037, ISS-0069).
        context["question_part"] = part

    # ── Decided by code, before the planner is asked (round 2, 2026-11-10) ──
    # The planner was trusted to call recall_conversation and split_question;
    # on production it split no message Cassie tried and took a follow-up for
    # a question about the conversation. See services/question_routes.
    # Replies the code writes whole: a PO's placement, a vendor's or a PA's
    # credits, the carriers (ISS-0045, ISS-0021, ISS-0056). Before the split:
    # "…发给了谁？什么时候发的？" are parts with no PO of their own.
    if (written := await fact_replies.answer(port, body.message, context, body.history,
                                             whole=part is None)) is not None:
        return written
    if part is None:
        position = question_routes.recall_position(body.message)
        if position is not None:
            # Only explicit wording reaches the conversation (ISS-0067).
            return _answer_recall(body, {"position": position}, exchanges)
        parts = question_routes.split(body.message)
        if len(parts) >= 2:
            # ISS-0037, ISS-0069, ISS-0019, ISS-0050. The planner's own
            # split_question stays for what these rules do not catch.
            return await _answer_parts(body, port, user, {"parts": parts}, None)
    # One named document, answered from its data (ISS-0022, ISS-0034).
    if (written := await code_answers.answer(port, body.message, context)) is not None:
        return written
    # A rule question the model kept answering differently, or against the
    # rule: the rule card's own answer, written by code (rule_registry.say).
    pinned = rule_book.pinned_for(body.message)
    if pinned and not doc_numbers.find_all(body.message):
        if (said := await _answer_pinned(port, body.message, pinned)) is not None:
            return said
    out = await _planned(body, port, user, part, schema, context, actor,
                         history, me, exchanges)
    if missing and out.get("kind") == "cannot_answer":
        out = await _said_unreadable(out, missing, body.message)
    if pinned and isinstance(out.get("answer"), str):
        # A document is named as well: its own answer, under the rule's.
        lead, _ = await port.ask(
            "rule_says", rule_ids=pinned, lang=code_answers.lang_of(body.message))
        if lead:
            out = {**out, "answer": lead + "\n\n" + out["answer"]}
    return out


_MODULE_DATA = {"epms": ("Procurement (EPMS) data", "采购（EPMS）数据"),
                "finance": ("Finance data", "财务数据"), "budget": ("Budget data", "预算数据"),
                "mrp": ("MRP data", "MRP 数据"), "mdm": ("Master data", "主数据"),
                "oa": ("OA data", "OA 数据")}


def _unreadable_words(missing: list[str]) -> tuple[str, str]:
    names = [_MODULE_DATA.get(m, (f"{m} data", f"{m} 数据")) for m in missing]
    return (", ".join(n for n, _ in names) + " could not be read just now, so a question "
            "about it cannot be answered at the moment — please try again later.",
            "、".join(n for _, n in names) + "现在读不到，相关的问题暂时答不了，请稍后再试。")


async def _unreadable(missing: list[str], message: str) -> dict:
    """The whole reply to a question whose data could not be read, in its language."""
    return {"answer": await _in_language(*_unreadable_words(missing), message),
            "kind": "cannot_answer", "reason": "unavailable", "unavailable": list(missing),
            "query": None, "sources": None}


def _refused(exc: Exception) -> dict:
    """A module would not take what it was asked: said, not an error."""
    log.warning("assistant | refused | %s", exc)
    return {"_fixed_text": True, "kind": "cannot_answer", "reason": "refused", "query": None, "sources": None,
            "answer": "I could not look that up as it was asked. Please ask it again in fewer words, "
                      "with the document number, the product or the date written out."}


async def _failed(port) -> dict:
    """An error of ours while answering. It is logged with its traceback, and the person
    is told in words: the panel used to show "Internal server error" (ISS-0101)."""
    log.exception("assistant | no answer: an error while answering")
    try:
        # What it left of the request's own session reads nothing more.
        await port.abandon()
    except Exception:  # noqa: BLE001 — nothing more can be done about it
        log.exception("assistant | the session could not be reset")
    return {"_fixed_text": True, "kind": "cannot_answer", "reason": "error", "query": None, "sources": None,
            "answer": "Something went wrong while I was answering, so I have no answer to give. Please ask "
                      "it again, or in other words. If it keeps happening, tell the System Admin what you "
                      "asked and when."}


async def _said_unreadable(out: dict, missing: list[str], message: str) -> dict:
    """"I cannot answer that", when part of the data was not on offer because its
    module could not be reached: said, so it does not read as data UniOps lacks."""
    en, zh = _unreadable_words(missing)
    # A code-written reply is put in the person's language whole (_finish).
    said = en if out.get("_fixed_text") else await _in_language(en, zh, message)
    return {**out, "answer": "\n\n".join(p for p in (out.get("answer"), said) if p),
            "unavailable": list(missing)}


async def _answer_pinned(port, message: str, rule_ids: list[str]) -> dict | None:
    lang = code_answers.lang_of(message)
    text, unavailable = await port.ask("rule_says", rule_ids=rule_ids, lang=lang)
    if not text:
        return None
    return code_answers.reply(text, lang, pinned_rules=[
        r for r in rule_ids if r not in unavailable])


async def _planned(body: ChatRequest, port, user: dict, part: dict | None,
                   schema: list[dict], context: dict, actor, history: list,
                   me: dict | None, exchanges: list[ChatTurn]) -> dict:
    """The planner's route, and the answer along it."""
    # "Which questions have I marked?" is recognised here, not left to the
    # planner, which answered it with the task inbox three times (ISS-0102).
    # The planner still runs first so a message that also asks something else
    # can be split; every other tool it picks is overridden.
    asks_marked = assistant_words.asks_for_marked(body.message)
    try:
        planned = await assistant_llm.plan(schema, body.message, context,
                                           history=history)
    except assistant_llm.LlmUnavailable as exc:
        if asks_marked:
            return await _answer_marked(port, body, actor)
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "plan", planned.get("usage") or {})

    if planned["kind"] == "recall":
        # The conversation is reached only through the code's own reading of
        # the question (above); the planner is no longer offered the tool. A
        # follow-up about the previous answer's data was answered "your first
        # question was…" (ISS-0067). Ask once more, as a question about the data.
        try:
            planned = await assistant_llm.plan(
                schema, body.message, context, history=history, retry_error=(
                    "recall_conversation is not available: this message is not a "
                    "question about the conversation itself. It asks about the "
                    "data or the earlier answer — plan it as such."))
        except assistant_llm.LlmUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        if planned["kind"] == "recall":
            planned = {"kind": "cannot", "reason": "too_ambiguous",
                       "explanation": "I could not tell what this asks about."}

    if (earlier := _conditions_of_the_last_answer(body.message, exchanges)) is not None:
        return earlier

    # Whatever the planner chose, "where is it / what's next / who does it" is
    # answered in code (ISS-0030, ISS-0247, ISS-0248, ISS-0250): next_step.
    page_doc = ((context.get("doc_type"), context["doc_number"])
                if context.get("doc_number") and context.get("doc_type") in assistant_constants.CHAIN_DOC_TYPES
                else None)
    routed = next_step.route(body.message, page_doc)
    if routed and routed[0] == "chain":
        doc_type, number = routed[1]
        return await _answer_trace(port, body, {"doc_type": doc_type, "doc_number": number},
                                   context, actor)
    if routed and routed[0] == "flow":
        return _answer_flow(routed[1], body.message)

    if planned["kind"] == "split" and not part:
        return await _answer_parts(body, port, user, planned, part)

    if asks_marked:
        return await _answer_marked(port, body, actor)

    if planned["kind"] == "split":
        return await _answer_parts(body, port, user, planned, part)

    if planned["kind"] == "me":
        return _answer_who_am_i(me)

    if planned["kind"] == "trace":
        return await _answer_trace(port, body, planned, context, actor)

    if planned["kind"] == "next":
        return await _answer_whats_next(port, user, body, actor, me)

    if planned["kind"] == "process":
        return await _answer_process(port, user, body, planned, actor)

    if planned["kind"] == "doc_types":
        return await _answer_doc_types(port, body, planned, actor)

    if planned["kind"] == "rules":
        return await _answer_rules(port, body, planned.get("areas") or [], actor)

    if planned["kind"] == "dashboard":
        return await _answer_dashboard(port, user, body, actor)

    if planned["kind"] == "modules":
        return await _answer_modules(port, body, actor)

    if planned["kind"] == "report":
        return await _answer_report_lineage(port, body, planned, actor)

    if planned["kind"] == "vendor_summary":
        return await _answer_vendor_summary(port, body, planned, actor, schema)

    if planned["kind"] == "receiving":
        return await _answer_receiving_report(port, body, planned, actor)

    if planned["kind"] == "variance":
        return await _answer_budget_variance(port, body, planned, actor)

    if planned["kind"] == "producible":
        return await _answer_producible(port, body, planned, actor)

    if planned["kind"] == "plan":
        return await _answer_plan_question(port, body, planned, actor)

    if planned["kind"] == "workflow":
        return await _answer_workflow_question(port, user, body, planned)

    if planned["kind"] == "check":
        return await _answer_gate_question(port, user, body, planned)

    if planned["kind"] == "cannot":
        # A refusal is a real answer, and worth returning as one — "I can't
        # answer that" beats a confident wrong reply, and beats a 500. But a
        # question about how the system behaves gets the rules first (ISS-0022).
        return await _refusal(port, body, planned, actor)

    query = None
    try:
        query, receivable_only = _query_to_run(planned["query"], body.message, exchanges)
        result = await _execute_in_schema(port, query, schema)
    except assistant_port.QueryTimedOut:
        return await _timed_out(port, query)
    except assistant_port.QueryRejected as exc:
        # Hand the rejection back once. It names what IS available, so the
        # second attempt usually lands; a second failure is reported rather
        # than retried forever.
        log.info("assistant | plan rejected, retrying once | %s", exc)
        try:
            planned = await assistant_llm.plan(
                schema, body.message, context, retry_error=str(exc), history=history)
        except assistant_llm.LlmUnavailable as exc2:
            raise HTTPException(status_code=503, detail=str(exc2))
        if planned["kind"] == "cannot":
            return await _refusal(port, body, planned, actor)
        if planned["kind"] != "query":
            # A retry that picked another route is not a query to run.
            return {"_fixed_text": True, "answer": "I could not build a valid query for that. "
                    "Try naming the document type or the field explicitly.",
                    "kind": "cannot_answer", "reason": "invalid_plan",
                    "query": None, "sources": None}
        try:
            query, receivable_only = _query_to_run(planned["query"], body.message, exchanges)
            result = await _execute_in_schema(port, query, schema)
        except assistant_port.QueryTimedOut:
            return await _timed_out(port, query)
        except assistant_port.QueryRejected as exc2:
            log.warning("assistant | plan rejected twice | %s", exc2)
            return {
                "_fixed_text": True, "answer": "I could not build a valid query for that. "
                          "Try naming the document type or the field explicitly.",
                "kind": "cannot_answer", "reason": "invalid_plan",
                "query": None, "sources": None,
            }

    if result.get("denied"):
        # Permission gate fired between planning and execution — possible if the
        # matrix changed, and the honest answer is the gate's, not a guess.
        return {
            "_fixed_text": True, "answer": "You do not have permission to view that kind of document.",
            "kind": "denied", "query": query, "sources": None,
        }

    _say_the_period(result, query)
    # A document the question names that this query did not return, though it
    # exists: a payments query for an unpaid PA, a PA number looked up among
    # PRs. Its empty result read as "未找到付款申请" (ISS-0056, ISS-0069).
    elsewhere = await code_answers.found_elsewhere(port, body.message, query, result)
    if elsewhere:
        result = {**result, "documents_found_elsewhere": elsewhere}
    # What the code looks up and works out for this answer, and the sentences
    # it says under the reply (ISS-0016, 0031, 0036, 0043, 0059, 0066, 0068 ...).
    if receivable_only:
        answer_facts.say_receivable_only(result)
    written = await answer_facts.supplement(port, body.message, query, result)
    if written:
        chinese = reply_language.detect(body.message) == "Chinese (Simplified)"
        answer = written.pop("answer_zh") if chinese else written.pop("answer")
        written.pop("answer_zh", None)
        if chinese:
            written.pop("_fixed_text", None)
        return {**written, "answer": answer, "query": query,
                "sources": {"entity": result.get("entity"), "row_count": 0,
                            "truncated": False, "total_rows": None}}
    result = _with_totals_notes(result, query)
    # Cut at the query limit, not at a top N the question asked for.
    cut = bool(result.get("truncated") and result.get("total_rows")
               and not (query.get("limit") and int(query["limit"]) < cq.MAX_ROWS_DETAIL))
    if cut:
        # Said under the reply once the reply is written (_listing_footer).
        _say_listing_placeholder(result)

    try:
        told = await assistant_llm.narrate(body.message, query, result)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate", told.get("usage") or {})

    text = _without_field_names(_without_internal_notes(told["text"], result), result,
                                code_answers.lang_of(body.message))
    # Which years the records cover is not known to the narrator (ISS-0454 ②).
    text = fact_replies.without_data_range_claims(text)
    if cut:
        text = _listing_footer(text, result)
    else:
        # As many rows listed as were found (ISS-0050).
        text = fact_replies.complete_listing(text, query, result, body.message)
        # Each status's count as the rows count it (ISS-0454 ⑧).
        text = fact_replies.status_counts_from_rows(text, query, result)
    text = await _with_listing_notes(text, result, body.message)
    # "*** RUSH ***" in a title is shown as it is, not as bold (ISS-0454 ④).
    text = fact_replies.literal_data(text, fact_replies.data_texts(result.get("rows")))
    if elsewhere:
        # Said by code, whatever the narrator made of it — and its "未找到 …"
        # about these documents taken out (ISS-0056).
        text = fact_replies.without_not_found(text, elsewhere)
        text = text.rstrip() + "\n\n" + code_answers.found_elsewhere_text(
            elsewhere, code_answers.lang_of(body.message))
    return {
        "answer": text,
        "kind": "answer",
        # The receipt: what ran, over how many rows, and whether the cap bit.
        "query": query,
        "sources": {
            "entity": result.get("entity"),
            "row_count": result.get("row_count"),
            "truncated": result.get("truncated"),
            "total_rows": result.get("total_rows"),
        },
    }


def _query_to_run(planned: dict, message: str, exchanges: list[ChatTurn]) -> tuple[dict, bool]:
    """The planned query as it will run — its shape checked first (QueryRejected,
    ISS-0101), then what the code decides about it — and whether only orders that can
    be received are counted."""
    query = answer_facts.with_spend_from_orders(message, cq.tidy(planned), _question_before(exchanges))
    query = answer_facts.with_due_period_only(message, query)
    query = answer_facts.with_vendor_contact(message, query)
    query = _period_from_the_words(query, message, exchanges)
    query = answer_facts.with_year_on_year(message, query)
    query = answer_facts.with_two_periods(message, query)
    query = _median_beside_mean(query)
    return answer_facts.with_receivable_orders_only(query)


def _median_beside_mean(query: dict) -> dict:
    """An average is given with the median of the same field beside it (PRD draft
    AST-066 #29, Cassie 2026-12-02): a few very slow or very large documents pull
    the mean up, and the middle one says what is usual."""
    entity = REGISTRY.get(str(query.get("entity") or ""))
    metrics = list(query.get("metrics") or [])
    if entity is None or not metrics:
        return query
    added = []
    for key in metrics:
        mean = entity.metrics.get(key)
        if mean is None or mean.fn != "avg":
            continue
        median = next((name for name, m in entity.metrics.items()
                       if m.fn == "median" and m.field == mean.field), None)
        if median and median not in metrics and median not in added:
            added.append(median)
    return {**query, "metrics": metrics + added} if added else query


def _question_before(exchanges: list[ChatTurn]) -> str | None:
    return next((t.text for t in reversed(exchanges) if t.role == "user"), None)


def _carried_period(exchanges: list[ChatTurn]) -> dict | None:
    """The period the conversation was about: the last answer's that had one. One that
    was itself 去年同期 is given as the period it was moved back from, so asking again
    gives the same dates and not a year earlier each time (ISS-0020)."""
    for question, answer in zip(exchanges[-2::-2], exchanges[-1::-2]):
        period = answer.query.get("period") if isinstance(answer.query, dict) else None
        if not isinstance(period, dict) or not period:
            continue
        if not period.get("calendar") and period_words.same_period_alone(question.text):
            try:
                return period_words.moved(period, 1)
            except (TypeError, ValueError):
                return None
        return period
    return None


def _period_from_the_words(query: dict, message: str, exchanges: list[ChatTurn]) -> dict:
    """The planned query, its period set from the calendar words of the
    message in code (services/period_words; ISS-0020, ISS-0035, ISS-0048)."""
    entity = REGISTRY.get(str(query.get("entity") or ""))
    if entity is None:
        return query
    fixed, changed = period_words.enforce(query, message, entity, local_today(),
                                          carried=_carried_period(exchanges))
    if changed:
        log.info("assistant | period set from the question | %s", "; ".join(changed))
    return fixed


def _conditions_of_the_last_answer(message: str, exchanges: list[ChatTurn]) -> dict | None:
    """"这个结果用的到期日范围和发票状态条件是什么？" — read from the query the
    previous answer ran, in code (ISS-0035: it was planned again and the
    previous answer repeated). None when the message is not that question or
    the previous answer ran no query."""
    if not query_conditions.asks_for_conditions(message):
        return None
    last = next((t for t in reversed(exchanges) if t.role == "assistant"), None)
    if last is None or not isinstance(last.query, dict):
        return None
    said = query_conditions.describe(last.query, local_today())
    if said is None:
        return None
    english, chinese = said
    if reply_language.detect(message) == "Chinese (Simplified)":
        return {"answer": chinese, "kind": "conditions", "query": None, "sources": None}
    return {"_fixed_text": True, "answer": english, "kind": "conditions",
            "query": None, "sources": None}


def _say_the_period(result: dict, query: dict) -> None:
    """Put the dates the query covered under the reply, in code (ISS-0020 #1):
    added with the listing notes, so the narrator is told not to repeat it."""
    entity = REGISTRY.get(str(query.get("entity") or ""))
    said = period_words.stated(result.get("resolved_period"), entity,
                               (result.get("previous_year") or {}).get("resolved_period"))
    if said:
        result["said_with_this_list"] = [*(result.get("said_with_this_list") or []),
                                         ("period_used", *said)]


def _amount(value) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _figures(totals, currency_key: str | None) -> tuple[str, str]:
    """`totals` / `totals_shown` as (English, Chinese) text, per currency."""
    entries = totals if isinstance(totals, list) else [totals or {}]
    en, zh = [], []
    for entry in entries:
        cur = entry.get(currency_key) if currency_key else None
        for k, v in entry.items():
            if k == currency_key or v is None:
                continue
            if k == "count":
                en.append(f"{v} records" + (f" ({cur})" if cur else ""))
                zh.append(f"{v} 笔" + (f"（{cur}）" if cur else ""))
            else:
                figure = f"{cur} {_amount(v)}" if cur else f"{k} {_amount(v)}"
                en.append(figure)
                zh.append(figure)
    return "; ".join(en), "；".join(zh)


def _with_totals_notes(result: dict, query: dict | None) -> dict:
    """The totals of a list cut to its first rows, written by code (ISS-0032).

    `totals` is every group the query matched, `totals_shown` the groups
    listed. Only `totals` used to reach the narrator, and after the top-10
    list it wrote the all-vendor figure as "采购总额", one run in two, with
    nothing to say it was not the ten's. Both are now said under the reply,
    each labelled; the narrator gets neither, so it cannot mislabel one.

    And a ranking over amounts in several currencies orders them by their
    face value — 536,139 USD above 402,955 CAD — which is said too, since no
    rate is applied anywhere in the assistant.
    """
    notes = list(result.get("said_with_this_list") or [])
    cur = result.get("currency_split")
    if result.get("totals_shown") is not None and result.get("totals") is not None:
        n = result.get("row_count")
        shown_en, shown_zh = _figures(result["totals_shown"], cur)
        all_en, all_zh = _figures(result["totals"], cur)
        notes.append(("listed_totals",
                      f"Total of the {n} rows listed: {shown_en}. Total of everything "
                      f"the question matched (not only these {n}): {all_en}.",
                      f"以上 {n} 行合计：{shown_zh}。查询匹配到的全部结果合计（不只是以上 {n} 行）：{all_zh}。"))
        result = {k: v for k, v in result.items() if k not in ("totals", "totals_shown")}
    if (cur and (query or {}).get("order_by")
            and len({r.get(cur) for r in result.get("rows") or [] if isinstance(r, dict)}) > 1):
        notes.append(("ranked_across_currencies",
                      "The ranking orders amounts by their face value in their own "
                      "currencies; no exchange rate is applied, so amounts in different "
                      "currencies are not comparable with each other.",
                      "注意：排名按各自币种的原币金额排序，没有做汇率换算，不同币种的金额之间不能直接比较。"))
    if notes:
        result = {**result, "said_with_this_list": notes}
    return result


def _without_internal_notes(text: str, result: dict) -> str:
    """A code's note is for the narrator; it is told never to copy one, and
    any it copies anyway is taken out here (ISS-0013: the PO status note,
    field name included, was pasted into a table column and into a sentence).
    A copy standing alone (a table cell) becomes the code's page name; one in
    brackets after the name is dropped. Only verbatim copies can be caught —
    the prompt covers the rest."""
    labels = result.get("value_labels") or {}
    pairs = {}
    for column, by_code in (result.get("value_notes") or {}).items():
        for code, note in by_code.items():
            if note:
                pairs[note] = (labels.get(column) or {}).get(code) or ""
    for note in sorted(pairs, key=len, reverse=True):
        if note in text:
            for bracketed in (f" ({note})", f"({note})", f"（{note}）"):
                text = text.replace(bracketed, "")
            text = text.replace(note, pairs[note])
    return text


_LISTING_KEY = "list_cut"
_LIST_SHOWN = 10


def _say_listing_placeholder(result: dict) -> None:
    """Tell the narrator the count sentence is written under its reply; the
    sentence itself depends on what the reply lists (_listing_footer)."""
    result.setdefault("said_with_this_list", []).append((
        _LISTING_KEY,
        f"There are {result['total_rows']} in total; the system says before your list how many "
        f"are listed here and points to Export to Excel — state no count and no Export yourself.",
        ""))


def _row_key(result: dict) -> str | None:
    """The column that names a row: its document number, else a name."""
    entity = REGISTRY.get(result.get("entity") or "")
    labels = result.get("labels") or []
    for label in labels:
        f = entity.fields.get(label) if entity else None
        if f is not None and f.doc_number:
            return label
    for label in ("number", "internal_ref", "pa_number", "name", "code"):
        if label in labels:
            return label
    return labels[0] if labels else None


def _cell(result: dict, label: str, value) -> str:
    coded = (result.get("value_labels") or {}).get(label) or {}
    if str(value) in coded:
        return coded[str(value)]
    if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-" and value[7:8] == "-":
        return text_date(value[:10])
    return str(value)


def _rows_listed(text: str, keys: list[str]) -> int:
    """How many of these rows the reply lists: by its table when it has one — a row
    named again in a sentence ("the oldest, INV-…, is 4,300 days overdue") is not
    one more listed — each key as a whole word ("INV-2026-001" is not in
    "INV-2026-0011"). "11 are listed here" over a table of ten (ISS-0454 ⑤)."""
    lines = (text or "").split("\n")
    table = "\n".join(line for line in lines if line.lstrip().startswith("|"))

    def named(where: str) -> int:
        return len({k for k in keys if re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", where)})
    return (named(table) if table else 0) or named(text or "")


def _listing_footer(text: str, result: dict) -> str:
    """A list cut at the query limit: the real total, how many rows the reply
    actually lists, and Export to Excel — stated in code. Told the same thing,
    the narrator wrote "here are the first 100" over 0 and over 10 rows
    (ISS-0013). When the reply lists none of them, the first ten are listed
    here, from the rows."""
    listed = [n for n in result.get("said_with_this_list") or [] if n[0] != _LISTING_KEY]
    result["said_with_this_list"] = listed
    rows = result.get("rows") or []
    key = _row_key(result)
    keys = [str(r[key]) for r in rows if key and r.get(key) not in (None, "")]
    shown = _rows_listed(text, keys)
    # Its own counts and its own pointer go: "here are the first 100" over ten rows,
    # and the Export sentence said twice.
    text = fact_replies.without_list_counts(
        text, keys, {result["total_rows"], len(rows), result.get("row_count"), shown, _LIST_SHOWN})
    if shown == 0 and rows:
        labels = result.get("labels") or []
        text = text.rstrip() + "\n\n" + "\n".join(
            f"{i}. " + " · ".join(_cell(result, k, r[k]) for k in labels if r.get(k) not in (None, ""))
            for i, r in enumerate(rows[:_LIST_SHOWN], start=1))
        shown = min(len(rows), _LIST_SHOWN)
    total = result["total_rows"]
    listed.append((_LISTING_KEY,
                   f"There are {total} in total; {shown} are listed here — click Export to "
                   f"Excel below for the full list.",
                   f"一共 {total} 条，这里列出了 {shown} 条，完整列表请点击下方 Export to Excel 下载查看。"))
    # The only sentence about it, and the first.
    answer_facts._overrule(result, _LISTING_KEY, ())
    return text


def _without_field_names(text: str, result: dict, lang: str = "en") -> str:
    """A column's internal name copied into the reply ("placed_at and
    expected_delivery", ISS-0013) becomes the field's name in words — its short
    one: "For an invoice on a paid" was the start of a label (ISS-0059)."""
    entity = REGISTRY.get(result.get("entity") or "")
    if entity is None:
        return text
    for label in sorted(result.get("labels") or [], key=len, reverse=True):
        f = entity.fields.get(label)
        if f is None or label not in text and f.kind != BOOL:
            continue
        if "_" in label:
            text = re.sub(rf"`?(?<![A-Za-z0-9_.]){re.escape(label)}(?![A-Za-z0-9_])`?",
                          lambda _m, words=f.words(lang): words, text)
        if f.kind == BOOL:
            # "… 为 true", and a column of true / false: yes and no (ISS-0059).
            text = re.sub(rf"({re.escape(f.words(lang))}`?\s*(?:为|是|=|:|：|is|are)?\s*)(true|false)\b",
                          lambda m: m.group(1) + query_conditions.yes_no(m.group(2), lang), text, flags=re.I)
            text = re.sub(r"(?<=\|)(\s*)(true|false)(\s*)(?=\|)",
                          lambda m: m.group(1) + query_conditions.yes_no(m.group(2), lang) + m.group(3),
                          text, flags=re.I)
    return text


async def _with_listing_notes(text: str, result: dict, message: str) -> str:
    """The sentences a list of these values must always carry, added under the
    narrator's reply in code (ISS-0008: "系统里有哪几种采购类型？" answered as a
    count per type left out, 1 time in 7, that Type 1 cannot be chosen in
    EPMS). The narrator is told they will be added and not to repeat them.
    English and Chinese are written in the ontology; any other language is
    rendered from the English, which stays if that fails."""
    notes = result.get("said_with_this_list") or []
    # What the code worked out overrules the narrator: the sentences that say
    # the opposite go, and those facts open the reply (answer_facts.settle).
    text, first = answer_facts.settle(text, result)
    if not notes:
        return text
    text = _without_copies(text, notes)
    language = reply_language.detect(message)
    said = []
    for _rule, english, chinese in notes:
        if language == "Chinese (Simplified)":
            said.append(chinese)
        elif language in (None, "English"):
            said.append(english)
        else:
            try:
                said.append((await assistant_llm.render_fixed_reply(
                    english, message, language))["text"] or english)
            except assistant_llm.LlmUnavailable:
                said.append(english)
    before = [x for n, x in zip(notes, said) if n[0] in first]
    after = [x for n, x in zip(notes, said) if n[0] not in first]
    return "\n\n".join(p for p in [*before, (text or "").strip(), *after] if p)


_SAID_PIECES = re.compile(r"(?<=[。！？!?；;])|(?<=\.)(?=\s)")


def _plain_words(text: str) -> str:
    return re.sub(r"[\s*_`>#.。;；:：,，\-–—•]+", "", text).lower()


def _without_copies(text: str, notes: list) -> str:
    """The narrator's copies of the sentences code adds: it is told not to repeat them
    and pasted them, in English, at the end of a Chinese answer (ISS-0021)."""
    copies = {c for _key, *said in notes for s in said for c in (
        _plain_words(s), *(_plain_words(p) for p in _SAID_PIECES.split(s or ""))) if len(c) >= 12}
    if not copies:
        return text
    out = []
    for line in (text or "").split("\n"):
        if not line.lstrip().startswith("|"):
            if _plain_words(line) in copies:
                continue
            pieces = [p for p in _SAID_PIECES.split(line) if p]
            kept = [p for p in pieces if _plain_words(p) not in copies]
            if len(kept) != len(pieces):
                line = "".join(kept).rstrip()
                if not line.strip(" \t*_#>-•"):
                    continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


async def _with_document_number(port, context: dict | None) -> dict | None:
    """Add the on-screen document's NUMBER to the context.

    The panel sends the document's id, and the schema the planner queries by is
    keyed on numbers — so on PR-20261015-0003 "这张单的供应商是谁？金额多少？"
    could not be written as a query at all, and the planner fell back to the one
    route that accepts "the document on screen" without a number: its approval
    history (ISS-0004). Resolved with the same visibility rule as everything
    else, so a document this person cannot see adds nothing.

    Every detail page, not only PR / PO / PA: GR, invoice, agreement and
    agreement-receipt pages were not recognised at all (ISS-0068) — see
    page_document.
    """
    if not context or context.get("doc_number"):
        return context
    found = await port.ask(
        "page_document", doc_type=context.get("doc_type"), doc_id=context.get("doc_id"))
    return {**context, **found} if found else context


async def _gate_facts(port, user, number: str | None,
                      context: dict | None) -> dict | None:
    """The PR the question is about and what its gates say. None: no such PR
    for this caller."""
    return await port.ask(
        "gate", number=number, context=context)


# The narrator's "nothing is in the way", under a list that says otherwise. Not "once it
# is filled in, it can be submitted": a sentence with a condition stays.
_NOTHING_IN_THE_WAY = [
    r"^(?!.*\b(?:once|after|before|until|unless|when|if|then|not|cannot|can't|and then)\b).*"
    r"(?:nothing (?:is |else )?(?:blocking|in the way|prevent\w*|stopping)|no (?:blockers?|obstacles?)\b|"
    r"can (?:now )?be submitted|ready (?:to submit|to be submitted|for submission)|you can submit)",
    r"^(?!.*(?:才|后|就|再|先|如果|只要|不能|不可以|不可|还不|无法)).*"
    r"(?:没有(?:任何|什么)?(?:阻碍|阻挡|障碍)|可以(?:直接|正常)?提交|随时(?:可以)?提交|能(?:够)?(?:直接|正常)提交)"]


async def _with_gate_conclusion(text: str, number: str, result: dict, message: str) -> str:
    """A PR the checks refuse: that it cannot be submitted, and why, is said first and in
    code (ISS-0269: "nothing is blocking it" over a draft the form refuses). A complete
    list only — a partial one settles nothing."""
    failed = [c["message"] for c in result.get("checks") or [] if not c.get("passed") and c.get("message")]
    if result.get("allowed") or not result.get("complete") or not failed:
        return text
    why = "; ".join(m.rstrip(".") for m in failed)
    said = await _in_language(f"{number} cannot be submitted yet: {why}.", f"{number} 现在还不能提交：{why}。", message)
    return rule_verdicts.place(text, said, "first", _NOTHING_IN_THE_WAY)


async def _answer_gate_question(port, user, body, planned) -> dict:
    """Run the real gates and explain them. No guessing at the reason."""
    doc_type = planned.get("doc_type", "pr")
    context = body.context.model_dump(exclude_none=True) if body.context else None

    actor = _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None
    if doc_type == "po":
        return await _answer_po_check(port, user, body, planned, actor)
    if doc_type != "pr":
        # Was a fixed "I can only check purchase requests" (ISS-0017).
        return (await _rules_instead(port, body, actor)
                or _no_rule_reply())

    facts = await _gate_facts(port, user, planned.get("doc_number"), context)
    if facts is None:
        asked = planned.get("doc_number")
        if not asked and (rescued := await _rules_instead(port, body, actor)):
            return rescued
        return {
            "_fixed_text": True,
            "answer": (await _not_found(port, "pr", asked) if asked else
                       "Tell me which document you mean — a PR number works best."),
            "kind": "cannot_answer", "reason": "document_not_found",
            "query": None, "sources": None,
        }

    number, result = facts["number"], facts["result"]
    try:
        told = await assistant_llm.narrate_preflight(body.message, number, result)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(
        port, _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None,
        "narrate_preflight", told.get("usage") or {})

    return {
        "answer": await _with_gate_conclusion(told["text"], number, result, body.message),
        "kind": "preflight",
        "query": None,
        # The receipt for a gate question is the gate list itself.
        "preflight": result,
        "sources": {"document": number, "allowed": result["allowed"],
                    "complete": result["complete"]},
    }


async def _workflow_facts(port, doc_type: str, number: str | None,
                          ctx_id: str | None, *, number_only: bool) -> dict | None:
    """The document and, unless only its number is wanted, its chain and
    history. None: no such document for this caller."""
    return await port.ask(
        "workflow", doc_type=doc_type, number=number, ctx_id=ctx_id, number_only=number_only)


async def _answer_workflow_question(port, user, body, planned) -> dict:
    """Where the document stands, from the engine's chain and its own history."""
    doc_type = (planned.get("doc_type") or "").lower()
    context = body.context.model_dump(exclude_none=True) if body.context else None

    actor = _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None
    if doc_type not in assistant_constants.WORKFLOW_DOC_TYPES:
        # "协议 … 这个月的服务确认了吗？" got "I can only trace approvals for
        # PR, PO, PA" (ISS-0022 #1). A rule question gets the rules.
        if rescued := await _rules_instead(port, body, actor):
            return rescued
        return {
            "_fixed_text": True, "answer": f"I can only trace approvals for "
                      f"{', '.join(t.upper() for t in assistant_constants.WORKFLOW_DOC_TYPES)}.",
            "kind": "cannot_answer", "reason": "not_supported",
            "query": None, "sources": None,
        }

    # Fall back to the document on screen only when it is the same type, so
    # "who is this with?" on a PO page cannot resolve to an unrelated PR.
    ctx_id = (context or {}).get("doc_id") if (context or {}).get("doc_type") == doc_type else None
    asks_next = next_step.asks_next(body.message)
    facts = await _workflow_facts(port, doc_type, planned.get("doc_number"),
                                  ctx_id, number_only=asks_next)
    if facts is None:
        asked = planned.get("doc_number")
        # No document named and none on screen: a general question ("what do
        # I see if someone else approved first?") gets the rule rather than
        # "which document do you mean" (ISS-0061, ISS-0026).
        if not asked and not ctx_id and (
                rescued := await _rules_instead(port, body, actor)):
            return rescued
        return {
            "_fixed_text": True,
            "answer": (await _not_found(port, doc_type, asked) if asked else
                       "Tell me which document you mean — its number works best."),
            "kind": "cannot_answer", "reason": "document_not_found",
            "query": None, "sources": None,
        }

    if asks_next:
        # "下一步该谁做什么" is not answered from one document's approval: an
        # approved PR "needs no further action" while its PA waits to be paid
        # (ISS-0030). The chain, with the next step worked out in code.
        context = body.context.model_dump(exclude_none=True) if body.context else {}
        return await _answer_trace(port, body,
                                   {"doc_type": doc_type, "doc_number": facts["number"]},
                                   context, actor)

    view = facts["view"]
    try:
        told = await assistant_llm.narrate_workflow(body.message, view)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(
        port, _uuid.UUID(str(user.get("sub"))) if user.get("sub") else None,
        "narrate_workflow", told.get("usage") or {})

    text = told["text"]
    said: dict = {}
    if doc_type == "pa" and answer_facts.asks("payment", body.message):
        # When it was paid, from which account, and the remittance advice —
        # from Finance's payment record, said by code (ISS-0043, ISS-0066).
        await answer_facts.say_payment(port, [view["document_number"]], body.message, said)
    if doc_type == "po" and answer_facts.asks("sent", body.message):
        # "Has it been sent to the vendor?" answered from the approval
        # history is still not "the vendor has it" (ISS-0013 ①).
        await answer_facts.say_how_placed(port, [view["document_number"]], said)
    if said:
        text = await _with_listing_notes(text, said, body.message)
    return {
        "answer": text,
        "kind": "workflow",
        "query": None,
        "workflow": view,
        "sources": {
            "document": view["document_number"],
            "status": view["status"],
            "steps": len(view["steps"]),
            "events": len(view["history"]),
            "complete": view["steps_available"],
        },
    }


async def _not_found_facts(port, doc_type: str, asked: str) -> dict:
    """The number as stored, and the real numbers one slip away from it."""
    entity = {"pr": "purchase_request", "po": "purchase_order",
              "pa": "payment_application"}.get(doc_type)
    stored = doc_numbers.normalize(doc_type.upper(), asked)
    near = []
    if entity:
        near = await port.near_numbers(
            entity, assistant_constants.WORKFLOW_NUMBER_ATTR[doc_type], stored)
    return {"stored": stored, "near": near}


async def _not_found(port, doc_type: str, asked: str) -> str:
    """"I could not find X", with the real numbers one slip away — "did you
    mean …" was promised and the workflow route never offered it (ISS-0024)."""
    facts = await _not_found_facts(port, doc_type, asked)
    stored, near = facts["stored"], facts["near"]
    if near:
        return f"I could not find {stored}. Did you mean {', '.join(near)}?"
    return f"I could not find {stored}."


async def _inbox_facts(port, user) -> dict:
    """The caller's open tasks: what the EPMS Task Inbox lists, by its own
    filter, other modules' tasks apart (ISS-0011), and their counts."""
    return await port.ask("inbox")


async def _answer_whats_next(port, user, body, actor, me: dict | None = None) -> dict:
    """Their own inbox, explained. No arguments — it is always about the asker."""
    facts = await _inbox_facts(port, user)
    tasks, elsewhere = facts["tasks"], facts["elsewhere"]
    # Counted here, not by the model — see guide_view.task_summary (ISS-0011).
    payload = {"question": body.message, "kind": "tasks",
               **facts["summary"]}
    # Receiving / collecting, and other modules' tasks: counted and said by code
    # (ISS-0454 ⑥), the narrator told so.
    notes = _task_notes(facts["summary"], body.message)
    if notes["said_with_this_list"]:
        payload["added_below_your_reply"] = [
            (n[2] if reply_language.detect(body.message) == "Chinese (Simplified)" else n[1])
            for n in notes["said_with_this_list"]]
    if me:
        # Asked "who am I" and routed here, the reply guessed roles from the
        # tasks (ISS-0073). The roles are given, so nothing is left to guess.
        payload["me"] = {**{k: v for k, v in me.items() if k != "email"}, "roles_are": (
            "the complete list of this person's roles — primary_role plus "
            "additional_roles. A task's assigned_role is the role the task was "
            "sent to, not a role of theirs: never name a role from a task.")}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    # No raw type key (approve_exp) reaches the person, whatever the narrator
    # printed (ISS-0102): the inbox's own types become its headers, other
    # modules' a readable name. An EPMS type the inbox has no header for is
    # shown by the page as its key, and stays so.
    known = {t["type"] for t in elsewhere} | set(assistant_constants.TASK_TYPE_LABELS)
    text = assistant_words.with_task_labels(told["text"], known)
    if notes["said_with_this_list"]:
        text = await _with_listing_notes(text, notes, body.message)
    return {
        "answer": text,
        "kind": "tasks", "query": None,
        "tasks": tasks,
        "sources": {"open_tasks": len(tasks)},
    }


_ASKS_RECEIPT = re.compile(
    r"收货|领取|领货|到货|货到|签收|取货|\breceip|\breceiv|\bcollect|\barriv|\bdeliver", re.I)


def _task_notes(summary: dict, message: str) -> dict:
    """The sentences a task answer carries from code (ISS-0454 ⑥): for a question
    about receiving, every kind of receipt / collection task in the inbox, first;
    and other modules' tasks, per module, under the reply — one count each, the same
    in every answer. Shaped as a result for _with_listing_notes."""
    notes, over = [], {}
    receipt = summary.get("receipt_tasks")
    if receipt is not None and _ASKS_RECEIPT.search(message or ""):
        if receipt:
            total = sum(g["count"] for g in receipt)
            notes.append(("receipt_tasks",
                          "Receipt and collection tasks in your EPMS Task Inbox: "
                          + ", ".join(f"{g['label']} {g['count']}" for g in receipt)
                          + (f" — {total} in all." if len(receipt) > 1 else "."),
                          "EPMS 任务箱里收货 / 领取相关的待办："
                          + "、".join(f"{g['label']} {g['count']} 项" for g in receipt)
                          + (f"，共 {total} 项。" if len(receipt) > 1 else "。")))
        else:
            notes.append(("receipt_tasks",
                          "You have no receipt or collection task in your EPMS Task Inbox.",
                          "你的 EPMS 任务箱里没有收货或领取相关的待办。"))
        over["receipt_tasks"] = {"first": True, "opening": False, "drop": []}
    modules = [m for m in summary.get("not_in_this_inbox_by_module") or [] if m.get("count")]
    if modules:
        kinds = summary.get("not_in_this_inbox") or []

        def of(m, sep):
            listed = [f"{g['label']} {g['count']}" for g in kinds if g.get("module") == m["module"]]
            return f" ({sep.join(listed)})" if listed else ""
        notes.append(("other_modules",
                      "Not in the EPMS Task Inbox: " + "; ".join(
                          f"{m['module']} {m['count']} task{'s' if m['count'] != 1 else ''}{of(m, ', ')}"
                          for m in modules) + " — open them in that module.",
                      "不在 EPMS 任务箱里的其他模块待办：" + "；".join(
                          f"{m['module']} {m['count']} 项{of(m, '、').replace(' (', '（').replace(')', '）')}"
                          for m in modules) + "，请到对应模块处理。"))
        # The narrator's own count of them goes: it added them up itself.
        over["other_modules"] = {"first": False, "opening": False, "drop": [
            rf"(?<![A-Za-z]){re.escape(m['module'])}(?![A-Za-z]).{{0,40}}\d|\d.{{0,20}}(?<![A-Za-z]){re.escape(m['module'])}(?![A-Za-z])"
            for m in modules if m["module"] != "Other"]}
    return {"said_with_this_list": notes, "overruled_by_code": over}


async def _plan_facts(port, planned) -> dict:
    """The plan lines asked about, each with its derivation; or denied."""
    return await port.ask(
        "plan", material=planned.get("material_code"), month=planned.get("month"),
        week=planned.get("week_start"))


async def _answer_plan_question(port, body, planned, actor) -> dict:
    """Why the production plan says what it says."""
    facts = await _plan_facts(port, planned)
    if facts.get("denied"):
        return {
            "_fixed_text": True, "answer": "I cannot see the production plan.",
            "kind": "denied", "reason": "no_permission",
            "query": None, "sources": None,
        }

    explained = facts["explained"]
    if not explained:
        return {
            "_fixed_text": True, "answer": "There is no line in the plan currently in force for "
                      "that. Note that only the plan in force is readable — a "
                      "superseded run is not.",
            "kind": "cannot_answer", "reason": "no_such_line",
            "query": None, "sources": None,
        }

    try:
        told = await assistant_llm.narrate_plan(body.message, explained)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_plan",
                                     told.get("usage") or {})

    return {
        "answer": told["text"], "kind": "plan", "query": None,
        "plan_lines": explained,
        "sources": {"entity": "mrp_mps_line", "row_count": len(explained),
                    "complete": all(e["arithmetic_accounts_for_it"]
                                    or e["reasons"] for e in explained)},
    }


async def _producible_facts(port, product: str, exclude: list) -> dict:
    """How many of a product the material on hand would support; or why not."""
    return await port.ask("producible", product=product, exclude=exclude)


async def _answer_producible(port, body, planned, actor) -> dict:
    """How many of a product the material on hand would support."""
    product = (planned.get("product") or "").strip()
    facts = await _producible_facts(port, product, planned.get("exclude") or [])
    if facts.get("denied"):
        return {
            "_fixed_text": True, "answer": "I cannot see recipes or warehouse stock.",
            "kind": "denied", "reason": "no_permission",
            "query": None, "sources": None,
        }

    if facts.get("no_product"):
        return {
            "_fixed_text": True, "answer": "Tell me which product — its material code works best.",
            "kind": "cannot_answer", "reason": "no_product",
            "query": None, "sources": None,
        }

    if two := facts.get("ambiguous"):
        return {
            "_fixed_text": True, "answer": (f"{two['product']} has {len(two['options'])} recipes marked as "
                       f"the default ({', '.join(two['options'])}). I cannot tell "
                       f"which one applies, and picking one would give you a "
                       f"confident answer about the wrong recipe."),
            "kind": "cannot_answer", "reason": "ambiguous_recipe",
            "query": None, "sources": None,
        }

    result = facts["result"]
    if result is None:
        return {
            "_fixed_text": True, "answer": (f"There is no default recipe for {product}, so there is "
                       f"nothing to explode. If it is a raw material rather "
                       f"than something we make, ask about its stock instead."),
            "kind": "cannot_answer", "reason": "no_recipe",
            "query": None, "sources": None,
        }

    payload = {"question": body.message, "kind": "producible", **result}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    return {
        "answer": told["text"], "kind": "producible", "query": None,
        "producible": result,
        "sources": {
            "entity": "bom_line + wms_inventory_lot",
            "row_count": len(result["materials"]),
            "levels_deep": result["levels_deep"],
            "complete": not result["could_not_compute"],
        },
    }


async def _answer_modules(port, body, actor) -> dict:
    """What the system is made of. Ungated for the same reason as the types
    below: it describes scope, reads no rows and names no document."""
    guide = await port.ask("modules")
    payload = {"question": body.message, "kind": "modules", **guide}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    return {
        "answer": told["text"], "kind": "modules", "query": None,
        "modules": guide,
        "sources": {"modules": len(guide["modules"])},
    }


async def _answer_doc_types(port, body, planned, actor) -> dict:
    """What kinds of a document exist and what differs when you create one.

    Ungated, unlike every other route here, and deliberately: this describes the
    shape of a form, not anyone's documents. It reads no rows, takes no scope
    and names no PR — a requester who cannot see a single purchase request still
    has to know what a type 5 is before they raise one. Gating it would have
    meant the people most likely to ask were the ones who could not.
    """
    doc_type = (planned.get("doc_type") or "").lower()
    if doc_type not in assistant_constants.DOC_TYPE_GUIDE_KINDS:
        if rescued := await _rules_instead(port, body, actor):
            return rescued
        return {
            "_fixed_text": True, "answer": ("I can explain purchase requests, purchase orders, goods "
                       "receipts, payment applications, invoices and purchase "
                       "agreements — not that."),
            "kind": "cannot_answer", "reason": "not_supported",
            "query": None, "sources": None,
        }

    guide = await port.ask("doc_types", doc_type=doc_type)
    payload = {"question": body.message, "kind": "document_types", **guide}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    return {
        "answer": told["text"], "kind": "document_types", "query": None,
        "document_types": guide,
        "sources": {"document": guide["label"], "types": len(guide["types"])},
    }


# What a vendor summary covers: (section, entity, [(label, extra where, metrics,
# group_by)]). Each runs as an ordinary scoped query, so nothing here can show
# what the person could not have queried one by one.
_VENDOR_SECTIONS = (
    ("purchase_orders", "purchase_order", (
        ("totals", [], ["count", "amount"], []),
        ("by_status", [], ["count"], ["status"]))),
    ("agreements", "purchase_agreement", (
        ("totals", [], ["count", "consumed"], []),)),
    ("invoices", "invoice", (
        ("totals", [], ["count", "total"], []),
        ("unpaid", [{"field": "status", "op": "not_in", "value": ["paid", "cancelled"]}],
         ["count", "total"], []))),
    ("payment_applications", "payment_application", (
        ("totals", [], ["count", "amount"], []),
        ("paid", [{"field": "status", "op": "eq", "value": "processed"}],
         ["count", "amount"], []))),
    ("vendor_credits", "vendor_credit", (
        ("available", [{"field": "status", "op": "eq", "value": "available"}],
         ["count", "remaining"], []),)),
)


_KIND_NAMES = {"purchase_order": ("PO", "张 PO"), "purchase_agreement": ("agreement", "份协议"),
               "invoice": ("invoice", "张发票"), "payment_application": ("PA", "张付款申请"),
               "vendor_credit": ("credit", "笔贷项")}
_STATUS_ZH = {"cancelled": "已取消", "rejected": "已驳回", "draft": "草稿"}


async def _vendor_left_out(port, vendor: str, shown: set) -> list[dict]:
    """What each section's totals left out, counted per status — the totals
    exclude cancelled, rejected and draft documents (amount_excludes), and the
    answer never said so: 111 POs above a status list adding up to 113, and a
    cancelled PA nowhere (ISS-0057)."""
    out = []
    for _section, entity, _parts in _VENDOR_SECTIONS:
        excludes = REGISTRY[entity].amount_excludes
        if entity not in shown or not excludes:
            continue
        field, values, _note = excludes
        res = await port.query({
            "entity": entity, "metrics": ["count"], "group_by": [field],
            "where": [{"field": "vendor_name", "op": "eq", "value": vendor},
                      {"field": field, "op": "in", "value": list(values)}]})
        for row in res.get("rows") or []:
            if int(row.get("count") or 0):
                out.append({"entity": entity, "status": row.get(field),
                            "count": int(row["count"])})
    return out


def _vendor_left_out_note(left_out: list[dict] | None) -> list:
    if left_out is None:
        return []
    if not left_out:
        return [("vendor_totals_exclude",
                 "No cancelled, rejected or draft documents were left out of these totals.",
                 "这些合计没有排除任何已取消、已驳回或草稿单据。")]
    en = ", ".join(f"{x['count']} {x['status']} {_KIND_NAMES[x['entity']][0]}"
                   f"{'s' if x['count'] != 1 else ''}" for x in left_out)
    zh = "、".join(f"{_STATUS_ZH.get(x['status'], x['status'])} {x['count']} "
                  f"{_KIND_NAMES[x['entity']][1]}" for x in left_out)
    return [("vendor_totals_exclude",
             f"The totals above leave out cancelled, rejected and draft documents: {en} "
             f"(they still appear in the counts per status).",
             f"以上合计不含已取消、已驳回和草稿单据：{zh}（按状态的数量里仍会列出）。")]


async def _vendor_summary_facts(port, asked: str, shown: set) -> dict:
    """Everything with one vendor, per kind of document (ISS-0057), or the
    vendors the name could mean."""
    found = await port.query({"entity": "vendor", "select": ["name"],
                              "where": [{"field": "name", "op": "like", "value": asked}],
                              "limit": 10})
    names = [r["name"] for r in found["rows"]]
    exact = [n for n in names if n.lower() == asked.lower()]
    if len(exact) == 1:
        names = exact
    result: dict = {"vendor_asked": asked}
    if len(names) != 1:
        result["candidates"] = names
    else:
        vendor = names[0]
        result["vendor"] = vendor
        sections = {}
        asked_for = []
        for section, entity, parts in _VENDOR_SECTIONS:
            if entity not in shown:
                sections[section] = {"not_visible": True}
                continue
            sections[section] = {}
            for label, where, metrics, group_by in parts:
                asked_for.append((section, label, {
                    "entity": entity, "metrics": metrics, "group_by": group_by,
                    "where": [{"field": "vendor_name", "op": "eq", "value": vendor}, *where]}))
        answered = await port.query_many([request for _s, _l, request in asked_for])
        for (section, label, _request), res in zip(asked_for, answered):
            sections[section][label] = {
                "rows": res.get("rows"),
                **({"assumption": res["assumption"]} if res.get("assumption") else {})}
        result["sections"] = sections
        result["left_out_of_totals"] = await _vendor_left_out(port, vendor, shown)
    return result


async def _answer_vendor_summary(port, body, planned, actor, schema) -> dict:
    """Everything with one vendor, per kind of document (ISS-0057).

    Summarised from POs alone, with two cancelled orders in the total and no
    currency, the answer left out agreements, invoices, PAs and credits.
    """
    result = await _vendor_summary_facts(port, (planned.get("vendor") or "").strip(),
                                         {e["name"] for e in schema})
    notes = _vendor_left_out_note(result.get("left_out_of_totals"))
    payload = {"question": body.message, "kind": "vendor_summary", **result}
    if notes:
        payload["added_below_your_reply"] = [notes[0][1]]
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    # Figures, not opinions: "合作稳定" / "付款情况良好" are taken out by code (ISS-0057).
    text = answer_facts.without_opinions(told["text"])
    if notes:
        text = await _with_listing_notes(text, {"said_with_this_list": notes}, body.message)
    text = fact_replies.literal_data(text, fact_replies.data_texts(result))
    return {"answer": text, "kind": "vendor_summary", "query": None,
            "vendor_summary": result,
            "sources": {"entity": "vendor summary", "row_count": len(result.get("sections") or {}),
                        "complete": True}}


async def _receiving_facts(port, frm: str | None, to: str | None) -> dict:
    """The Receiving Report's window totals and how many lines it lists; or denied."""
    return await port.ask("receiving", date_from=frm, date_to=to)


async def _answer_receiving_report(port, body, planned, actor) -> dict:
    """The Receiving Report's window totals, from its own crud (ISS-0021 #4, #7).

    Asked as a goods_receipt count it gave 101 "lines" (receipt records)
    against the report's 87 lines / 58 receipts / 56 POs / 18 days.
    """
    words = period_words.calendar_words(body.message)
    if len(words) == 1 and not period_words.is_rolling(body.message):
        # The message's own calendar word, whatever the planner chose (ISS-0020).
        planned = {**planned, "calendar": words[0]}
    day = period_words.the_day(body.message, local_today())
    if day:
        # The one day it names, whatever the planner made of it (ISS-0048).
        frm = to = day.isoformat()
    elif planned.get("calendar") in cq.CALENDAR_PERIODS:
        frm, to = (d.isoformat() for d in cq.calendar_range(planned["calendar"]))
    else:
        frm, to = planned.get("from") or None, planned.get("to") or None
    facts = await _receiving_facts(port, frm, to)
    if facts.get("denied"):
        return {"_fixed_text": True,
                "answer": "You do not have permission to view goods receipts.",
                "kind": "denied", "query": None, "sources": None}
    total, result = facts["total"], facts["result"]
    payload = {"question": body.message, "kind": "receiving_report", **result}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    said = period_words.stated(result["period"])
    text = await _with_listing_notes(
        told["text"], {"said_with_this_list": [("period_used", *said)] if said else []},
        body.message)
    return {"answer": text, "kind": "receiving_report", "query": None,
            "receiving_report": result,
            "sources": {"entity": "Receiving Report", "row_count": total, "complete": True}}


async def _answer_account_balance(port, body, planned, actor, year) -> dict:
    """One cost centre × account, from the PR budget widget's own source."""
    result = await port.ask(
        "account_balance", fiscal_year=year, cost_center=planned["cost_center"],
        account_code=planned["account_code"])
    if not result.get("allowed"):
        return {
            "_fixed_text": True, "answer": result.get("why") or "You cannot see budget figures.",
            "kind": "denied", "query": None, "sources": None,
        }
    payload = {"question": body.message, "kind": "budget_account_balance", **result}
    worked = answer_facts.budget_balance_sentences(result, body.message)
    if worked:
        payload["from_code"] = {"budget_sums": worked[0]}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    text = told["text"]
    if worked:
        # The sums by code, first (AST-055); the narrator's own percentages go.
        text = answer_facts.with_budget_sentences(text, worked[0], worked[1], body.message, worked[2])
    return {
        "answer": text, "kind": "budget_variance", "query": None,
        "budget_variance": result,
        "sources": {"entity": "budget balance (cost centre × account)",
                    "row_count": 1 if result.get("found") else 0,
                    "complete": "balance_unavailable" not in result},
    }


# "How much is left" — the PR form's balance, which needs a cost centre AND an account.
_ASKS_LEFT = re.compile(r"剩|余额|还有多少|可用|够不够|够吗|\bleft\b|remaining|available|balance|enough", re.I)


def _which_half(planned: dict, message: str) -> dict:
    """"CRM01001 还剩多少预算" with only an account (or only a cost centre): the balance
    is one cost centre × one account, so the other half is asked for. Answered with
    every cost centre's variance instead, it was another figure, and asked another
    way the same question got a third answer (ISS-0317, production 2026-11-13)."""
    cc, account = planned.get("cost_center"), planned.get("account_code")
    if account:
        en = (f"The budget left is kept per cost centre and budget account (the figure the PR "
              f"form's Budget Balance shows). Which cost centre do you mean for account {account}? "
              f"For example: \"How much budget is left on <cost centre> / {account}?\"")
        zh = (f"剩余预算是按\"成本中心 × 预算科目\"算的（就是 PR 表单上 Budget Balance 显示的数）。"
              f"科目 {account} 是哪个成本中心的？可以这样问：\"<成本中心> / {account} 还剩多少预算？\"")
    else:
        en = (f"The budget left is kept per cost centre and budget account (the figure the PR "
              f"form's Budget Balance shows). Which budget account of {cc} do you mean? "
              f"For example: \"How much budget is left on {cc} / <account>?\"")
        zh = (f"剩余预算是按\"成本中心 × 预算科目\"算的（就是 PR 表单上 Budget Balance 显示的数）。"
              f"请问是 {cc} 的哪个预算科目？可以这样问：\"{cc} / <科目> 还剩多少预算？\"")
    chinese = reply_language.detect(message) == "Chinese (Simplified)"
    out = {"answer": zh if chinese else en, "kind": "clarify", "reason": "budget_needs_both",
           "query": None, "sources": None}
    if not chinese:
        out["_fixed_text"] = True
    return out


def _percent_values(data) -> list:
    """Every percentage a service result gives (keys with "pct"), at any depth."""
    out = []
    if isinstance(data, dict):
        for k, v in data.items():
            if "pct" in str(k) and isinstance(v, (str, int, float)) and v not in ("", None):
                out.append(v)
            else:
                out.extend(_percent_values(v))
    elif isinstance(data, list):
        for v in data:
            out.extend(_percent_values(v))
    return out


async def _answer_budget_variance(port, body, planned, actor) -> dict:
    """Budget against spending, with the subtraction already done.

    Gated on the budget entities' own keys, inside the service, so this cannot
    hand back through arithmetic what a query would have refused. The row scope
    is the ontology's own department rule for the same reason.
    """
    today = local_today()
    year = int(planned.get("fiscal_year") or today.year)
    if planned.get("cost_center") and planned.get("account_code"):
        return await _answer_account_balance(port, body, planned, actor, year)
    if (planned.get("cost_center") or planned.get("account_code")) and _ASKS_LEFT.search(body.message or ""):
        return _which_half(planned, body.message)
    # Unasked, the current year runs to the current month: "至 12 月" in
    # October read as though the year were over (ISS-0014).
    through = planned.get("through_month") or (today.month if year == today.year else 12)
    result = await port.ask(
        "budget_variance", fiscal_year=year, through_month=int(through))
    if not result.get("allowed"):
        return {
            "_fixed_text": True, "answer": result.get("why") or "You cannot see budget figures.",
            "kind": "denied", "query": None, "sources": None,
        }

    payload = {"question": body.message, "kind": "budget_variance", **result}
    worked = answer_facts.budget_execution_sentences(result, body.message)
    if worked:
        payload["from_code"] = {"budget_execution": worked[0]}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    # Only the budget service's own percentages and the code's (AST-055, AST-064):
    # one the narrator worked out goes; the code's sentence comes first.
    if worked:
        text = answer_facts.with_budget_sentences(
            told["text"], worked[0], worked[1], body.message, [*_percent_values(result), *worked[2]])
    else:
        text = rule_verdicts.without_sentences(
            told["text"], answer_facts._other_percents(_percent_values(result)))

    return {
        "answer": text, "kind": "budget_variance", "query": None,
        "budget_variance": result,
        "sources": {
            "entity": "budget_plan_line + journal_voucher_line",
            "row_count": len(result.get("rows") or []),
            "complete": "actual_unavailable" not in result,
        },
    }


async def _answer_report_lineage(port, body, planned, actor) -> dict:
    """Where the numbers on a report come from, and by what rule.

    Half gated, and the halves are drawn where the sensitivity is. How a figure
    is arrived at is explained to anyone — someone reading a budget number is
    owed the rule behind it, and refusing that while showing them the number is
    the worse of the two answers. The mapping rows themselves are gated, inside
    report_lineage, by the same ontology keys the query layer uses, so the guide
    and a direct query cannot disagree about who may see them.
    """
    report = (planned.get("report") or "").lower()
    if report not in assistant_constants.REPORT_LINEAGE_REPORTS:
        return {
            "_fixed_text": True, "answer": ("I can explain how the Budget Dashboard's Plan vs Actual "
                       "figures are arrived at. I do not have the workings of "
                       "any other report."),
            "kind": "cannot_answer", "reason": "not_supported",
            "query": None, "sources": None,
        }

    guide = await port.ask("report_lineage", report=report)
    payload = {"question": body.message, "kind": "report_lineage", **guide}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    mapping = guide["cost_centre_mapping"]
    return {
        "answer": told["text"], "kind": "report_lineage", "query": None,
        "report_lineage": guide,
        "sources": {
            "report": guide["label"],
            "figures": len(guide["figures"]),
            "mapping_rules": mapping.get("count") if mapping.get("available") else None,
            # A half-answer says so here as well as in the text, so the evidence
            # line cannot look complete when it is not.
            "complete": not guide["unavailable"],
        },
    }


async def _answer_process(port, user, body, planned, actor) -> dict:
    """How a kind of document flows, read from the engine's configuration."""
    doc_type = (planned.get("doc_type") or "").lower()
    if doc_type in oa_guide.PROCESSES:
        # OA chains carry OA's approval facts, not EPMS's (ISS-0213).
        return await _answer_oa_chains(port, body, [doc_type])
    if (doc_type not in assistant_constants.SUPPORTED_PROCESSES
            and doc_type in assistant_constants.DOC_TYPE_GUIDE_KINDS):
        # A goods receipt or an invoice has no approval chain, but asked "how
        # does a GR work" the planner still reached for this route, and the
        # reply was only the list of processes (ISS-0029). The document guide
        # carries how it works, so answer from that.
        return await _answer_doc_types(port, body, {"doc_type": doc_type}, actor)
    if doc_type not in assistant_constants.SUPPORTED_PROCESSES:
        if rescued := await _rules_instead(port, body, actor):
            return rescued
        return {
            # Derived from what is wired up, so it cannot omit one (it left out
            # PO sign-off) or name one that is not.
            "_fixed_text": True,
            "answer": "I can describe these approval processes: "
                      + ", ".join(assistant_constants.PROCESS_LABELS.values()) + ".",
            "kind": "cannot_answer", "reason": "not_supported",
            "query": None, "sources": None,
        }

    process = await port.ask("process", doc_type=doc_type)
    payload = {"question": body.message, "kind": "process", **process}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})

    return {
        "answer": told["text"], "kind": "process", "query": None,
        "process": process,
        "sources": {"process": process["label"], "steps": len(process["steps"]),
                    "complete": process["steps_available"]},
    }


# ── System rules (ISS-0022) ──────────────────────────────────────────────────
#
# How the system behaves, from the rule registry (services/rule_registry.py):
# each rule tied to the code that enforces it, settings filled in live, the
# approval engine's own rules fetched from approval-api. The refusals above —
# the planner's "not a data question", a document type outside a tool's
# list, "which document do you mean" with none named — come here first.

async def _answer_rules(port, body, areas: list[str], actor,
                        conclusion: dict | None = None) -> dict:
    if oa_guide.AREA in areas:
        # The OA rules are said by code (ISS-0213).
        return await _answer_oa(port, body, None)
    rules = await port.ask("rules", areas=areas)
    if not rules["areas"]:
        return _no_rule_reply()
    payload = {"question": body.message, "kind": "rules", **rules}
    if conclusion:
        # Placed by the chat layer whatever the narrator writes (rule_verdicts);
        # told here only so it is not said twice.
        payload[("placed_before_your_reply" if conclusion["place"] == "first"
                 else "added_below_your_reply")] = conclusion["en"]
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        if not conclusion:
            raise HTTPException(status_code=503, detail=str(exc))
        # The verdict alone is a correct answer.
        told = {"text": "", "usage": {}}
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    return {
        "answer": told["text"], "kind": "rules", "query": None,
        "rules": rules,
        "sources": {"rules": sum(len(a["rules"]) for a in rules["areas"]),
                    "areas": [a["label"] for a in rules["areas"]],
                    "complete": not rules["unavailable"]},
    }


async def _rules_instead(port, body, actor) -> dict | None:
    """The rules, when the question turns out to be about them; else None."""
    picked = await assistant_llm.pick_rule_areas(body.message)
    await assistant_llm.record_usage(port, actor, "pick_rule_areas", picked.get("usage") or {})
    if not picked["areas"]:
        return None
    return await _answer_rules(port, body, picked["areas"], actor)


# ── OA (ISS-0213) ────────────────────────────────────────────────────────────
#
# services/oa_guide.py decides that a question is about OA and which OA rule
# answers it; the reply is written here from the rule cards. The model is used
# only for an OA question no card answers, and what it says then is guarded.

def _oa_said(message: str, said: list[tuple[str, str | None]]) -> dict:
    """An OA reply the code wrote, its paragraphs in both languages: the Chinese
    ones for a Chinese question — nothing then is translated by a model
    (ISS-0262, ISS-0285) — else the English ones, as a fixed reply. A paragraph
    with no Chinese (an OA service not updated yet) makes it the English."""
    if code_answers.lang_of(message) == "zh" and all(zh for _, zh in said):
        return {"answer": "\n\n".join(zh for _, zh in said)}
    return {"_fixed_text": True, "answer": "\n\n".join(en for en, _ in said)}


async def _answer_oa(port, body, user) -> dict:
    message = body.message
    nums = oa_guide.numbers(message)
    said: list[tuple[str, str | None]] = []
    if nums:
        said.append(oa_guide.not_readable(nums))
    if oa_guide.asks_form_list(message):
        # "有哪些自定义表单？" — OA's active forms (AST-OI-12).
        forms = await _custom_forms(port)
        if forms is not None:
            return {**_oa_said(message, [*said, oa_guide.form_list_text(forms)]),
                    "kind": "rules", "query": None, "custom_forms": forms,
                    "sources": {"custom_forms": len(forms), "areas": ["OA"], "complete": True}}
    if chains := oa_guide.process_types(message):
        return await _answer_oa_chains(port, body, chains, before=said)
    ids = oa_guide.pick(message)
    picked = await oa_guide.cards(port, ids[:oa_guide.MAX_CARDS])
    said += [(c["answer"], c["answer_zh"])
             for c in (picked if said else oa_guide.with_opening(picked, message))]
    if said:
        return {**_oa_said(message, said),
                "kind": "rules", "query": None,
                "rules": {"areas": [{"area": oa_guide.AREA, "rules": picked}]},
                "sources": {"rules": len(picked), "areas": ["OA"], "oa_rules": ids,
                            "complete": True}}
    # No card answers it: the narrator, over the OA cards only, guarded.
    rules = await port.ask("rules", areas=[oa_guide.AREA])
    payload = {"question": message, "kind": "rules", **rules}
    try:
        told = await assistant_llm.narrate_guide(message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    actor = _uuid.UUID(str(user.get("sub"))) if user and user.get("sub") else None
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    if oa_guide.acceptable(told["text"]):
        said_so = {"answer": told["text"], "_fixed_text": False}
    else:
        said_so = _oa_said(message, [(oa_guide.what_i_can_answer(),
                                      oa_guide.what_i_can_answer_zh())])
    return {**said_so, "kind": "rules", "query": None, "rules": rules,
            "sources": {"rules": sum(len(a["rules"]) for a in rules["areas"]),
                        "areas": ["OA"], "complete": not rules["unavailable"]}}


async def _answer_oa_chains(port, body, doc_types: list[str],
                            before: list[tuple[str, str | None]] = ()) -> dict:
    """OA approval chains, written by code: the engine's steps and one sentence
    on the steps that are skipped (OA.md §7.1, WF-SELF-001). Three whole rules
    used to follow every chain, and only its first line answered the question
    (ISS-0285): a rule card is added when the question asks for it. The
    engine's general rules are not given here: "a requester who is also the
    first approver must still approve" and "the submitter can recall" are
    EPMS's, and were said of OA (ISS-0213)."""
    # A custom form named by its name or code: that form's own chain, or the
    # default one it runs, as the engine says (OA CFM-003; AST-OI-12).
    forms = await _custom_forms(port)
    named = oa_guide.named_forms(body.message, forms or [])[:oa_guide.MAX_FORMS_CHECKED]
    if named:
        types_named = oa_guide.named_types(body.message)
        doc_types = [dt for dt in doc_types if dt in types_named and dt != "cfm"]
    form_chains = [p for f in named
                   if (p := await port.ask("custom_form_process", code=f["code"])).get("found")]
    processes = [await port.ask("process", doc_type=dt) for dt in doc_types] + form_chains
    custom_form_note = oa_guide.CUSTOM_FORM_NOTE
    if "cfm" in doc_types and forms is not None:
        # Under the default chain: which active forms run one of their own.
        checked = [await port.ask("custom_form_process", code=f["code"])
                   for f in forms[:oa_guide.MAX_FORMS_CHECKED]]
        custom_form_note = oa_guide.own_chains_note(
            [p for p in checked if p.get("found")], max(len(forms) - oa_guide.MAX_FORMS_CHECKED, 0))
    picked = await oa_guide.cards(port, oa_guide.pick_beside_a_chain(body.message))
    chains = []
    for p in processes:
        chains.append((oa_guide.chain_text(p), oa_guide.chain_text(p, chinese=True)))
        if p in form_chains and (note := oa_guide.form_chain_note(p)):
            chains.append(note)
    said = [*before, *chains, *oa_guide.chain_notes(processes, custom_form_note),
            *((c["answer"], c["answer_zh"]) for c in picked)]
    return {**_oa_said(body.message, said), "kind": "process", "query": None,
            "process": processes[0] if len(processes) == 1 else processes,
            "sources": {"process": ", ".join(oa_guide.label_of(p) for p in processes),
                        "steps": sum(len(p["steps"]) for p in processes),
                        "complete": all(p["steps_available"] for p in processes),
                        "oa_rules": [c["id"] for c in picked]}}


def _no_rule_reply() -> dict:
    """Written here, not by the model: no "ask the System Admin", no role
    that does not exist — what CAN be answered instead."""
    areas = "; ".join(c["label"] for c in rule_book.catalogue())
    return {
        "_fixed_text": True,
        "answer": ("I have no rule or data that answers that. I can explain how "
                   f"the system behaves in these areas: {areas}."),
        "kind": "cannot_answer", "reason": "no_rule",
        "query": None, "sources": None,
    }


async def _refusal(port, body, planned, actor) -> dict:
    reason = planned.get("reason")
    if reason in ("not_a_data_question", "not_in_schema"):
        if rescued := await _rules_instead(port, body, actor):
            return rescued
    if reason == "not_a_data_question":
        # The model's own text here was "not in my data, ask the System
        # Admin" (ISS-0022) — never shown again.
        return _no_rule_reply()
    # "The system only has records from 2024 to 2026" is a guess (ISS-0454 ②).
    return {
        "answer": fact_replies.without_data_range_claims(planned.get("explanation") or "")
                  or "I cannot answer that from the purchasing data.",
        "kind": "cannot_answer", "reason": reason,
        "query": None, "sources": None,
    }


async def _po_check_facts(port, user, number: str | None, ctx_id: str | None,
                          action: str) -> dict | None:
    """The PO and what its checks say. None: no such PO for this caller."""
    return await port.ask(
        "po_check", number=number, ctx_id=ctx_id, action=action)


async def _answer_po_check(port, user, body, planned, actor) -> dict:
    """Why a PA, a GR or a sign-off cannot be done on this PO (ISS-0017)."""
    action = planned.get("action")
    context = body.context.model_dump(exclude_none=True) if body.context else None
    ctx_id = (context or {}).get("doc_id") if (context or {}).get("doc_type") == "po" else None
    if action not in assistant_constants.PO_ACTIONS:
        return await _answer_rules(port, body, ["po"], actor)
    facts = await _po_check_facts(port, user, planned.get("doc_number"), ctx_id,
                                  action)
    if facts is None:
        asked = planned.get("doc_number")
        if not asked and (rescued := await _rules_instead(port, body, actor)):
            return rescued
        return {
            "_fixed_text": True, "answer": (f"I could not find {asked}." if asked else
                       "Tell me which purchase order you mean — its number works best."),
            "kind": "cannot_answer", "reason": "document_not_found",
            "query": None, "sources": None,
        }
    number, result = facts["number"], facts["result"]
    try:
        told = await assistant_llm.narrate_preflight(body.message, number, result)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_preflight", told.get("usage") or {})
    return {
        "answer": told["text"], "kind": "preflight", "query": None,
        "preflight": result,
        "sources": {"document": number, "allowed": result["allowed"],
                    "complete": result["complete"]},
    }


async def _dashboard_facts(port, user) -> dict:
    """The asker's own dashboard cards, from the Dashboard page's own code."""
    return await port.ask("dashboard")


async def _answer_dashboard(port, user, body, actor) -> dict:
    """The asker's own dashboard cards, from the Dashboard page's own code
    (ISS-0022 #2: "my dashboard numbers" was refused as "look at the screen",
    while each card asked singly was answered)."""
    result = await _dashboard_facts(port, user)
    payload = {"question": body.message, "kind": "dashboard", **result}
    try:
        told = await assistant_llm.narrate_guide(body.message, payload)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_guide", told.get("usage") or {})
    return {"answer": told["text"], "kind": "dashboard", "query": None,
            "dashboard": result,
            "sources": {"entity": "dashboard", "row_count": len(result["kpis"]),
                        "complete": True}}


async def _answer_marked(port, body: ChatRequest, actor) -> dict:
    """The asker's marked questions, read from the Marked list (ISS-0102).

    Not `_fixed_text`: the questions are quoted in the words they were saved
    in, so only the sentences around them are ever rendered into another
    language."""
    questions = await port.ask("marked") if actor else []
    language = reply_language.detect(body.message)
    # Same reading as _finish: an unrecognised language is English only when
    # the question is plain ASCII.
    said = (None if language is None and not body.message.isascii()
            else assistant_words.marked_sentences(language))
    if said is None:
        said = {}
        for key, text in assistant_words.marked_sentences("English").items():
            try:
                said[key] = (await assistant_llm.render_fixed_reply(
                    text, body.message, language))["text"] or text
            except assistant_llm.LlmUnavailable:
                said[key] = text
    return {"answer": assistant_words.marked_text(questions, said), "kind": "marked",
            "marked": questions, "query": None,
            "sources": {"entity": "Marked list", "row_count": len(questions),
                        "complete": True}}


# ── The conversation itself (ISS-0067) ────────────────────────────────────────
#
# "我在这次对话里问的第一个问题是什么？" after 20 questions named the 18th: the
# planner sees only the last _MAX_HISTORY_TURNS turns and took the earliest of
# those for the first. The panel sends the whole conversation, so the answer
# is read from that, in code, rather than from what the model was shown.

# How much of an earlier answer is quoted back. The question is "what did you
# answer", not "answer it again"; a table cut mid-row is avoided by cutting at
# a line break when one is close enough.
_RECALL_ANSWER_CHARS = 600


def _excerpt(text: str, limit: int = _RECALL_ANSWER_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    head, sep, _ = cut.rpartition("\n")
    return (head if sep and len(head) > limit // 2 else cut).rstrip() + "\n\n…"


def _answer_recall(body: ChatRequest, planned: dict, exchanges: list[ChatTurn]) -> dict:
    pairs = [(exchanges[i], exchanges[i + 1]) for i in range(0, len(exchanges) - 1, 2)]
    n = len(pairs)
    try:
        position = int(planned.get("position") or 1)
    except (TypeError, ValueError):
        position = 1
    index = position - 1 if position > 0 else n + position
    if n == 0:
        return {"_fixed_text": True,
                "answer": "This is the first question of this conversation — "
                          "nothing was asked before it.",
                "kind": "cannot_answer", "reason": "nothing_earlier",
                "query": None, "sources": None}
    if not 0 <= index < n:
        return {"_fixed_text": True,
                "answer": f"This conversation has only {n} earlier question"
                          f"{'' if n == 1 else 's'}.",
                "kind": "cannot_answer", "reason": "nothing_earlier",
                "query": None, "sources": None}

    question, answer = pairs[index]
    ordinal = index + 1
    quoted = _excerpt(answer.text)
    if reply_language.detect(body.message) == "Chinese (Simplified)":
        which = ("第一个问题" if ordinal == 1 else
                 "上一个问题" if position == -1 else f"第 {ordinal} 个问题")
        return {"answer": f"你在这次对话里问的{which}是：「{question.text.strip()}」\n\n"
                          f"我当时的回答：\n\n{quoted}",
                "kind": "recall", "query": None, "sources": None}
    which = ("first question" if ordinal == 1 else
             "previous question" if position == -1 else f"question {ordinal}")
    return {"_fixed_text": True,
            "answer": f"Your {which} in this conversation was: “{question.text.strip()}”\n\n"
                      f"My answer was:\n\n{quoted}",
            "kind": "recall", "query": None, "sources": None}


# ── Who is asking (ISS-0073) ──────────────────────────────────────────────────

def _answer_who_am_i(me: dict | None) -> dict:
    """Their own record, written in code: name, department, every role."""
    if not me:
        return {"_fixed_text": True, "answer": "I cannot see who is signed in.",
                "kind": "cannot_answer", "reason": "no_user",
                "query": None, "sources": None}
    return {"_fixed_text": True, "answer": assistant_words.caller_text(me),
            "kind": "me", "me": me, "query": None, "sources": None}


# ── A purchase from requisition to payment (ISS-0030) ────────────────────────

async def _trace_facts(port, doc_type: str, number: str) -> dict | None:
    """The chain around one document and the open tasks on its documents.
    None: no such document for this caller."""
    out = await port.ask("chain", doc_type=doc_type, number=number)
    if not out["chain"]["found"]:
        return None
    return {**out, "tasks": next_step.open_tasks(out["tasks"])}


async def _answer_trace(port, body: ChatRequest, planned: dict, context: dict,
                        actor) -> dict:
    """The whole chain around one document, each document within its own
    entity's scope (services/document_chain)."""
    doc_type = (planned.get("doc_type") or "").lower()
    number = (planned.get("doc_number") or "").strip()
    if not number and context.get("doc_number") and (
            not doc_type or context.get("doc_type") == doc_type):
        # "这张单从请购到付款到哪一步了？" on the document's own page.
        number, doc_type = context["doc_number"], context.get("doc_type") or doc_type
    if doc_type not in assistant_constants.CHAIN_DOC_TYPES:
        return {"_fixed_text": True,
                "answer": "I can follow the chain from a purchase request, purchase "
                          "order, goods receipt, invoice, payment application or "
                          "agreement — tell me its number.",
                "kind": "cannot_answer", "reason": "not_supported",
                "query": None, "sources": None}
    if not number:
        return {"_fixed_text": True,
                "answer": "Tell me which document you mean — its number works best.",
                "kind": "cannot_answer", "reason": "document_not_found",
                "query": None, "sources": None}

    facts = await _trace_facts(port, doc_type, number)
    if facts is None:
        return {"_fixed_text": True, "answer": f"I could not find {number}.",
                "kind": "cannot_answer", "reason": "document_not_found",
                "query": None, "sources": None}
    # Where it stands and who acts next: from the chain and the open tasks on
    # its documents, in code, added under the narration (ISS-0030) — when the
    # question asks for it: a status question on three documents carried three
    # such blocks (ISS-0037).
    chain, tasks = facts["chain"], facts["tasks"]
    said: dict = {}
    remittance = await answer_facts.check_chain(port, chain, body.message, said)
    asked = next_step.asks_progress(body.message)
    english, chinese = next_step.for_chain(chain, tasks, remittance)
    if next_step.waits_on_someone(chain, tasks, remittance):
        answer_facts.say_more_is_to_come(chain, said)
    given = {**chain, "next_step_added_below": english} if asked else chain
    try:
        told = await assistant_llm.narrate_chain(body.message, given)
    except assistant_llm.LlmUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    await assistant_llm.record_usage(port, actor, "narrate_chain", told.get("usage") or {})
    hidden = '"not_visible": true' in json.dumps(chain, default=str)
    notes = said.setdefault("said_with_this_list", [])
    pr = chain.get("purchase_request") or {}
    if answer_facts.asks("requester", body.message) and pr.get("requester"):
        # Said from the PR's Requester field, whatever the narrator read
        # (ISS-0015).
        notes.append(("pr_requester", f"The requester on {pr['number']} is {pr['requester']}.",
                      f"{pr['number']} 的申请人（Requester）是 {pr['requester']}。"))
    if asked:
        notes.append(("next_step", english, chinese))
    # "Procurement Officer" 采购经理 in one answer, 采购员 in the next (ISS-0037).
    told_text = reply_language.keep_terms(told["text"], given=json.dumps(
        [given, english, tasks], ensure_ascii=False, default=str))
    text = await _with_listing_notes(told_text, said, body.message)
    text = fact_replies.literal_data(text, fact_replies.data_texts(chain))
    return {
        "answer": text, "kind": "document_chain", "query": None,
        "document_chain": chain, "next_tasks": tasks,
        "sources": {"document": chain["asked_about"]["number"],
                    "documents": facts["documents"],
                    # What "Show evidence" opens to: the chain's documents, one
                    # line each. Without them it opened to nothing (ISS-0454 ⑨).
                    "items": chain_documents(chain),
                    "complete": not hidden},
    }


_CHAIN_LAYERS = (("goods_receipts", "Goods receipt"), ("invoices", "Invoice"),
                 ("payment_applications", "Payment application"))


def chain_documents(chain: dict) -> list[dict]:
    """The documents of a chain as the evidence list shows them: kind, number,
    status — in the chain's order (PR, then each PO with its receipts, invoices and
    payment applications, then agreements). A layer the caller may not see is one
    line saying so; one listed in part says how many more there are."""
    out: list[dict] = []

    def add(kind: str, doc: dict | None):
        if not doc:
            return
        if doc.get("not_visible"):
            out.append({"kind": kind, "number": None, "status": None, "not_visible": True})
        elif doc.get("number"):
            out.append({"kind": kind, "number": doc["number"],
                        "status": doc.get("status_label") or doc.get("status")})

    def layer(kind: str, got: dict | None):
        got = got or {}
        if got.get("not_visible"):
            out.append({"kind": kind, "number": None, "status": None, "not_visible": True})
            return
        for item in got.get("items") or []:
            add(kind, item)
        more = (got.get("count") or 0) - len(got.get("items") or [])
        if more > 0:
            out.append({"kind": kind, "number": None, "status": None, "more": more})

    pr = chain.get("purchase_request")
    if pr:
        add("Purchase request", {**pr, "status_label": pr.get("status_label")
                                 or str(pr.get("status") or "").replace("_", " ").title() or None})
    for branch in chain.get("orders") or []:
        add("Purchase order", branch.get("purchase_order"))
        for key, kind in _CHAIN_LAYERS:
            layer(kind, branch.get(key))
    for branch in chain.get("agreements") or []:
        add("Agreement", branch.get("agreement"))
        for key, kind in _CHAIN_LAYERS[1:]:
            layer(kind, branch.get(key))
    return out


def _answer_flow(step_key: str, message: str) -> dict:
    """The purchase from the point the question names to the end, who does
    each step — written in code from next_step.FLOW (ISS-0247, ISS-0248,
    ISS-0250). No task table, no "still needs approval"."""
    english, chinese = next_step.general_answer(step_key, message)
    steps = [s.key for s in next_step.after(step_key)]
    if reply_language.detect(message) == "Chinese (Simplified)":
        return {"answer": chinese, "kind": "next_steps", "steps": steps,
                "query": None, "sources": None}
    return {"_fixed_text": True, "answer": english, "kind": "next_steps", "steps": steps,
            "query": None, "sources": None}


# ── One message, several questions (ISS-0037, ISS-0069) ──────────────────────

_NOT_LOOKED_UP = {
    "Chinese (Simplified)": "以下部分这次没有去查（不代表没有数据），请单独再问一次：",
}
_NOT_LOOKED_UP_DEFAULT = ("Not looked up this time (that does not mean there is no "
                          "data) — please ask these separately:")


async def _answer_parts(body: ChatRequest, port, user: dict, planned: dict,
                        part: dict | None) -> dict:
    """Plan and answer each question of the message on its own, in order.

    Each part goes through the whole loop — plan, the schema and row scope of
    whatever it reaches, narration — exactly as if it had been asked alone, so
    splitting can neither widen what is read nor skip a check. At most
    MAX_PARTS are answered: every part costs a plan and a narration.
    """
    parts = [str(p).strip() for p in planned.get("parts") or [] if str(p).strip()]
    if part:
        # A part is never split again (the tool is not offered for one).
        return {"_fixed_text": True, "kind": "cannot_answer", "reason": "too_ambiguous",
                "answer": "I could not tell what this part of the question asks.",
                "query": None, "sources": None}
    if len(parts) >= 2:
        # Figures of the asker's own dashboard, however many: one read answers
        # them all (ISS-0037: the fourth of four was "not looked up").
        if (items := fact_replies.dashboard_items("\n".join(parts))) and (
                out := await fact_replies.dashboard(port, items, body.message)) is not None:
            return out
    if len(parts) < 2:
        # A "split" into one part is just the question.
        lone = {"index": 1, "of": 1, "whole": body.message}
        return await _chat(ChatRequest(message=(parts[0] if parts else body.message)[:2000],
                                       context=body.context, history=body.history),
                           port, user, part=lone)

    answered, rest = parts[:assistant_llm.MAX_PARTS], parts[assistant_llm.MAX_PARTS:]
    replies = []
    said: dict[str, int] = {}     # rule written by code -> the part that said it
    first_out, repeats = None, 0
    seen: list[str | None] = []
    # What was asked and answered before a part is the parts before it too: "那有可用的
    # 贷项吗？" after "PA-… 实际付多少？" in the same message is about that PA (ISS-0056).
    history = list(body.history or [])
    for i, question in enumerate(answered, start=1):
        one = ChatRequest(message=question[:2000], context=body.context, history=history)
        try:
            out = await _chat(one, port, user,
                              part={"index": i, "of": len(parts), "whole": body.message})
        except assistant_port.DataUnavailable as exc:
            out = await _unreadable(exc.modules, question)
        except assistant_port.Refused as exc:
            out = _refused(exc)
        except HTTPException as exc:
            # One part failing must not lose the others' answers.
            out = {"_fixed_text": True, "kind": "cannot_answer", "reason": "unavailable",
                   "answer": f"This part could not be answered just now ({exc.detail}).",
                   "query": None, "sources": None}
        except Exception:  # noqa: BLE001 — nor one that broke
            out = await _failed(port)
        # A part answered exactly as an earlier one — "我是谁？我有哪些角色？",
        # "我能连续催审批人两次吗？PA 能催办吗？" (one rule answers both) — points
        # back to it instead of repeating it.
        pinned = out.get("pinned_rules") or []
        # Only a reply the code wrote is compared: two model narrations can
        # read alike and still answer different questions.
        written = out.get("_fixed_text") or pinned or out.get("kind") in ("me", "recall")
        raw = out.get("answer") if written and isinstance(out.get("answer"), str) else None
        earlier = next((j for j, prev in enumerate(seen, start=1) if raw and prev == raw), None)
        if earlier is None and pinned and all(r in said for r in pinned):
            earlier = said[pinned[0]]
        seen.append(raw)
        for r in pinned:
            said.setdefault(r, i)
        if i == 1:
            first_out = out
        if earlier is not None:
            repeats += 1
            out = code_answers.reply(
                f"见第 {earlier} 部分的回答。" if code_answers.lang_of(question) == "zh"
                else f"See the answer to part {earlier}.",
                code_answers.lang_of(question), pinned_rules=pinned)
        replies.append({"question": question, **await _finish(out, question)})
        answer = replies[-1].get("answer")
        if isinstance(answer, str) and answer.strip():
            query = replies[-1].get("query")
            history = [*history, ChatTurn(role="user", text=question),
                       ChatTurn(role="assistant", text=answer,
                                query=query if isinstance(query, dict) else None)]

    if not rest and repeats == len(answered) - 1 and first_out is not None:
        # Every part had the first part's answer: the message asked one thing.
        return first_out
    sections = [f"**{i}. {r['question']}**\n\n{r.get('answer') or ''}"
                for i, r in enumerate(replies, start=1)]
    if rest:
        language = reply_language.detect(body.message)
        lead = _NOT_LOOKED_UP.get(language, _NOT_LOOKED_UP_DEFAULT)
        if language not in (None, "English", "Chinese (Simplified)"):
            try:
                lead = (await assistant_llm.render_fixed_reply(
                    lead, body.message, language))["text"] or lead
            except assistant_llm.LlmUnavailable:
                pass
        sections.append(lead + "\n" + "\n".join(f"- {q}" for q in rest))
    return {
        "answer": "\n\n".join(sections),
        "kind": "parts",
        "parts": replies,
        "not_looked_up": rest,
        "query": None, "sources": None,
    }


async def _custom_forms(port) -> list[dict] | None:
    """OA's active custom forms, or None when OA cannot say (AST-OI-12)."""
    try:
        return (await port.ask("custom_forms")).get("forms") or []
    except Exception:  # noqa: BLE001 — unread is said as the general note, never guessed
        return None
