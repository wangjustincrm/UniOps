"""Calendar words and dates in a question, read in code (ISS-0020, ISS-0035, ISS-0048).

The planner was told, in its prompt, that 本月 / this month is a named calendar
period and that the same question must map to the same period. On production
it still did not, often enough to be reported four ways:

  * "本月一共提交了多少张 PR？" — 6 in a new conversation, 153 when asked again:
    once `status = submitted` (PRs still waiting today), once submitted_at in
    this month;
  * "去年同期的采购额是多少？" asked alone returned this year's total — the
    calendar period with no shift_years;
  * "本周提交了哪些请购单？" listed only the PRs still in approval, leaving out
    those submitted this week and approved since;
  * "本月到期待付款的发票总额" ran as `due_date ≤ today` with no start date at
    all, 592 invoices from every earlier month;
  * "10/11" was 10 November 2026 on one page and 10 November 2025 on Portal.

So the words are read here, from the message itself, and the planned query is
corrected to them before it runs (`enforce`). Whatever the planner wrote for
the period, a question that names exactly one calendar period runs over that
period's dates. What the planner may still decide is everything the words do
not settle: a question naming two periods, or a rolling window ("最近 3 个月"),
is left as planned.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from app.core.ontology import DATE, DATETIME, REGISTRY, Entity
from app.services import controlled_query as cq

# (calendar name, patterns). Longer phrases first so 上个月 is not read as 月.
_CALENDAR_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("today", ("今天", "今日", r"\btoday\b")),
    ("yesterday", ("昨天", "昨日", r"\byesterday\b")),
    ("this_week", ("本周", "这周", "这一周", "这个星期", "本星期", "这星期", r"\bthis week\b")),
    ("last_week", ("上周", "上一周", "上个星期", "上星期", r"\blast week\b")),
    ("this_month", ("本月", "这个月", "这月", "当月", r"\bthis month\b")),
    ("last_month", ("上个月", "上月", "上一个月", r"\blast month\b")),
    ("this_quarter", ("本季度", "这个季度", "本季", "这季度", r"\bthis quarter\b")),
    ("last_quarter", ("上季度", "上个季度", "上一季度", r"\blast quarter\b")),
    ("this_year", ("今年", "本年度", "本年", r"\bthis year\b", r"\byear to date\b", r"\bytd\b")),
    ("last_year", ("去年", "上一年", r"\blast year\b")),
)

# "The same period last year": the period moved back one year, not last year.
_SAME_PERIOD_LAST_YEAR = ("去年同期", "上年同期", r"\bsame period last year\b",
                          r"\bsame time last year\b")
# Asked as a comparison, both periods are wanted (compare_previous_year).
_COMPARISON = ("同比", "增长", "增加了多少", "减少了多少", "相比", "对比", "比去年",
               "比上年", "变化", "差多少", "差额", "差异", "多了多少", "少了多少", "涨", "跌", "降了", "升了",
               r"\bcompar", r"\bvs\.?\b", r"\bversus\b", r"\bagainst\b", r"\byear[- ]on[- ]year\b", r"\byoy\b",
               r"\bgrowth\b", r"\bgrew\b", r"\bincreased?\b", r"\bdecreased?\b", r"\bchanged?\b",
               r"\bdifferen", r"\b(?:more|less|higher|lower)\b.*\bthan\b")
# The period and the same period last year asked side by side ("本季度和去年同期的采购额",
# "本季度采购额是多少？去年同期呢？"): both are wanted. Written straight after it ("本季度
# 去年同期的采购额") it only says which period is moved back.
_BOTH = re.compile(r"[，,。；;？?！!、]|和|与|跟|及|\band\b|\bwith\b")
# A rolling window is a different question, planned as last_n_months/days.
_ROLLING = ("最近", "过去", "近一", "近两", "近三", r"近\d", r"\blast \d+", r"\bpast \d+",
            r"\bpast (?:few|several|couple)", r"\brecent", r"\bprevious \d+")

# The event a question counts by, on the entity it is about. "提交了多少张 PR"
# is PRs submitted in the period, whatever has happened to them since — not
# PRs whose status is still `submitted` (ISS-0020 #2, #4).
_EVENT_FIELDS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "purchase_request": (
        ("submitted_at", ("提交", r"\bsubmit")),
        ("approved_at", ("批准", "审批通过", r"\bapproved\b")),
    ),
    "invoice": (
        ("due_date", ("到期", r"\bdue\b")),
    ),
}

# A PA "处理 / 已付 / processed / paid" in a period is one PAID in it (PAY-005), on every
# page and however the planner read it: on one page it counted by the approval date (23)
# and on another by the payment date (0) — ISS-0110. The 付款 of 付款申请 is not a
# payment, and 待付款 / 未付 / to be paid is the opposite of one.
_PA_NAMED = re.compile(
    r"付款申请单?|付款单|付款(?:方式|条件|条款|类型|状态)|预付款?|"
    r"\bpayment applications?\b|\bpayment (?:type|status|method|terms)\b|\bprepay\w*")
_PA_UNPAID = re.compile(
    r"待处理|待付|待支付|未付|未支付|未处理|没付|没有付|没处理|没有处理|还没|尚未|等待|应付|需要付|需付|"
    r"\bunpaid\b|\bunprocessed\b|\bnot\b|n't\b|\bawaiting\b|\bwaiting\b|\bpending\b|\bto be (?:paid|processed)\b|\bto pay\b|"
    r"\bpayable\b|\boutstanding\b")
_PA_PAID = re.compile(r"处理|付款|已付|支付|付了|付过|付出|付清|付给|付的|"
                      r"\bprocess(?:ed)?\b|\bpaid\b|\bpay\b|\bpayments?\b")
# Another event of the PA in the same question: which one the period is on is the planner's.
_PA_OTHER_EVENT = re.compile(
    r"提交|创建|新建|建的|建了|批准|审批|审核|批了|退回|驳回|拒绝|取消|到期|"
    r"\bsubmit|\bcreat|\bapprov|\breject|\breturn|\bcancel|\braised\b|\bdue\b")
PA_PAID_STATUSES = ("processed", "paid")


def _asks_when_paid(text: str) -> bool:
    text = _PA_NAMED.sub(" ", text)
    return bool(_PA_PAID.search(text)) and not _PA_UNPAID.search(text) \
        and not _PA_OTHER_EVENT.search(text)
# Statuses that only restate the event: a PR submitted this week and approved
# since is still one submitted this week. Dropped unless the question also asks
# about the state ("还在审批中的").
_EVENT_STATUS = {"submitted_at": ("submitted", "in_review")}
_STATE_WORDS = ("审批中", "待审批", "审核中", "待审", "未批", "还没批", "pending",
                "in review", "under review", "awaiting approval", "not yet approved")

# 10/11, 10/11/2026, 10-11-2026 (day first, as EPMS shows dates); 11月10日,
# 2026年11月10日. ISO dates (2026-11-10) are unambiguous and left alone.
_SLASHED = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])")
_CHINESE_DAY = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
# Edges are ASCII look-arounds, not \b: in Python 3 a Han character is a word
# character, so "从2026-11-01到" has no word boundary around the date and \b
# missed every question typed without spaces - most Chinese ones.
_A = r"(?<![0-9A-Za-z])"
_Z = r"(?![0-9A-Za-z])"
_ISO_DAY = re.compile(_A + r"\d{4}-\d{1,2}-\d{1,2}" + _Z)
# 2026-NOV-11, the way every screen, PDF and answer shows dates (UI-DATE-002):
# people copy it into their questions. Read in code like the forms above, so
# the day they wrote is the day queried.
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_YMMMD_DAY = re.compile(_A + r"(\d{4})-(" + "|".join(_MONTHS) + r")-(\d{1,2})" + _Z, re.I)
# Any date or month written out, besides the calendar word: then the dates in
# the query may be the person's own, and the query is left as planned.
_WRITTEN_DATE = re.compile(
    r"\d\s*月|\d{1,2}/\d{1,2}|\d{4}-\d{1,2}|\d{4}-[a-z]{3}-\d{1,2}|\d{4}\s*年|" + _A + r"q[1-4]" + _Z + r"|" + _A + r"(?:january|february|"
    r"march|april|june|july|august|september|october|november|december|jan|feb|apr|jun|"
    r"jul|aug|sept?|oct|nov|dec)" + _Z, re.I)


def _found(text: str, patterns) -> bool:
    return any(re.search(p, text) for p in patterns)


def _fold(message: str) -> str:
    return " ".join((message or "").lower().split())


def same_period_last_year(message: str) -> bool:
    return _found(_fold(message), _SAME_PERIOD_LAST_YEAR)


def is_comparison(message: str) -> bool:
    return _found(_fold(message), _COMPARISON)


def is_rolling(message: str) -> bool:
    return _found(_fold(message), _ROLLING)


def calendar_words(message: str) -> list[str]:
    """Every calendar period the message names, in the order of the table."""
    text = _fold(message)
    for p in _SAME_PERIOD_LAST_YEAR:
        text = re.sub(p, " ", text)
    found = []
    for name, patterns in _CALENDAR_WORDS:
        hits = [p for p in patterns if re.search(p, text)]
        if hits:
            found.append(name)
            for p in hits:  # 上个月 must not also count as 本月 / 月
                text = re.sub(p, " ", text)
    return found


def explicit_days(message: str, today: date) -> list[tuple[str, date]]:
    """Days written in the message, read day first. A day without a year is
    in the current (plant) year — the same on every page (ISS-0048)."""
    out: list[tuple[str, date]] = []
    text = message or ""
    for m in _CHINESE_DAY.finditer(text):
        year = int(m.group(1)) if m.group(1) else today.year
        try:
            out.append((m.group(0), date(year, int(m.group(2)), int(m.group(3)))))
        except ValueError:
            continue
    for m in _YMMMD_DAY.finditer(text):
        try:
            out.append((m.group(0), date(int(m.group(1)), _MONTHS.index(m.group(2).lower()) + 1,
                                         int(m.group(3)))))
        except ValueError:
            continue
    for m in _SLASHED.finditer(_ISO_DAY.sub(" ", text)):
        year = int(m.group(3)) if m.group(3) else today.year
        try:
            out.append((m.group(0), date(year, int(m.group(2)), int(m.group(1)))))
        except ValueError:
            continue
    return out


# The day as one end of a range: "10/11 之后", "since 10/11". Which end it is, and
# whether the day itself counts, is left to the planner.
_RANGE_FROM_DAY = re.compile(
    r"(?:以|之)(?:前|后|来)|(?:日|号|\d)\s*(?:前|后|起|开始)|(?:自|从|截至|截止|到|至)\s*\d|"
    r"(?:到|至)\s*(?:现在|目前|今)|"
    r"\b(?:before|after|since|until|till|by|from|between|through|earlier|later|older|newer|than|starting|up to)\b",
    re.I)


def the_day(message: str, today: date) -> date | None:
    """The one day a question is about ("10/11 那天收了哪些货？"), or None: it names
    none, several, a calendar period as well, or a range."""
    if calendar_words(message) or same_period_last_year(message) or is_rolling(message):
        return None
    days = {d for _, d in explicit_days(message, today)}
    if len(days) != 1 or _ISO_DAY.search(message or "") or _RANGE_FROM_DAY.search(message or ""):
        return None
    return days.pop()


def both_periods(message: str) -> bool:
    """A named period AND the same period last year are each asked for."""
    text = _fold(message)
    spl = next((m for p in _SAME_PERIOD_LAST_YEAR if (m := re.search(p, text))), None)
    if spl is None:
        return False
    for _name, patterns in _CALENDAR_WORDS:
        for p in patterns:
            for m in re.finditer(p, text):
                if m.end() <= spl.start():
                    between = text[m.end():spl.start()]
                elif m.start() >= spl.end():
                    between = text[spl.end():m.start()]
                else:
                    continue        # the 去年 of 去年同期 itself
                if _BOTH.search(between):
                    return True
    return False


def same_period_alone(message: str) -> bool:
    """"去年同期的采购额是多少？" — that period only, not a comparison with this one."""
    return same_period_last_year(message) and not is_comparison(message) \
        and not both_periods(message)


def event_field(entity: Entity, message: str) -> str | None:
    text = _fold(message)
    if entity.name == "payment_application":
        return "paid_on" if "paid_on" in entity.fields and _asks_when_paid(text) else None
    for field, patterns in _EVENT_FIELDS.get(entity.name, ()):
        if field in entity.fields and _found(text, patterns):
            return field
    return None


def _date_kind(entity: Entity, name: str) -> bool:
    f = entity.fields.get(name) if "." not in name else None
    return f is not None and f.kind in (DATE, DATETIME)


def _looks_like_a_date(value) -> bool:
    return isinstance(value, str) and bool(re.match(r"^\d{4}-\d{2}-\d{2}", value))


def _date_clauses(entity: Entity, where: list) -> list[dict]:
    """The planner's own comparisons of a date field with a date."""
    return [c for c in where
            if isinstance(c, dict) and _date_kind(entity, str(c.get("field") or ""))
            and (c.get("op") or "eq") in ("lt", "lte", "gt", "gte", "eq", "between")
            and all(_looks_like_a_date(v) for v in (c.get("value") if isinstance(c.get("value"), list)
                                                    else [c.get("value")]))]


def _on_the_payment_date(query: dict, entity: Entity, message: str) -> tuple[dict, list[str]]:
    """A PA question about what was paid, put on the payment date whatever date the
    planner chose, written days and ranges included (ISS-0110). Its status clause goes
    when it names PAs that are not paid: what has a payment date in the period is paid."""
    if event_field(entity, message) != "paid_on":
        return query, []
    period = dict(query.get("period") or {})
    where = list(query.get("where") or [])
    dated = _date_clauses(entity, where)
    fields = {c["field"] for c in dated}
    if not period and not fields:
        return query, []
    if period and (period.get("field") or entity.date_field) != "paid_on":
        period["field"] = "paid_on"
    if len(fields) == 1 and not period:
        where = [{**c, "field": "paid_on",
                  "value": ([v[:10] for v in c["value"]] if isinstance(c["value"], list)
                            else c["value"][:10])} if c in dated else c for c in where]
    kept = []
    for c in where:
        value = c.get("value") if isinstance(c, dict) else None
        values = set(value) if isinstance(value, list) else {value}
        if (isinstance(c, dict) and c.get("field") == "status" and (c.get("op") or "eq") in ("eq", "in")
                and not values <= set(PA_PAID_STATUSES)):
            c = {**c, "op": "in", "value": list(PA_PAID_STATUSES)}
        kept.append(c)
    out = {**query, **({"period": period} if period else {}), **({"where": kept} if kept else {})}
    if out == query:
        return query, []
    return out, ["counted by the payment date (PAY-005)"]


def _on_the_day(query: dict, entity: Entity, period: dict, where: list,
                day: date, event: str | None = None) -> tuple[dict, list[str]]:
    """The planned query on the one day the question names. However the planner wrote
    it (a period, "from the 10th", from and up to it, the wrong year), it is the same
    day; a query with no date in it, or with dates on two fields, is left alone —
    unless the question says which date it is about (`event`)."""
    clauses = _date_clauses(entity, where)
    fields = {c["field"] for c in clauses}
    dated = bool(period.get("from") or period.get("to") or period.get("calendar"))
    if dated:
        fields.add(period.get("field") or entity.date_field)
    if event:
        fields = {event}
    if len(fields) != 1:
        return query, []
    (field,) = fields
    iso = day.isoformat()
    wanted = {"from": iso, "to": iso,
              **({"field": field} if period.get("field") or field != entity.date_field else {})}
    kept = [c for c in where if c not in clauses]
    if period == wanted and len(kept) == len(where):
        return query, []
    out = {**query, "period": wanted}
    if len(kept) != len(where):
        out["where"] = kept
    return out, [f"day read as {iso}"]


def _base_period(carried, today: date) -> dict:
    """The period 去年同期 is the same period of, asked alone: the conversation's
    (a calendar name, or the period of its last query), else this month to date
    (decided 2026-11-25). Never the planner's own choice: that was this year one
    time and this month the next (ISS-0020)."""
    if isinstance(carried, str):
        return {"calendar": carried}
    if isinstance(carried, dict):
        if carried.get("calendar"):
            return {"calendar": carried["calendar"]}
        if carried.get("from") and carried.get("to"):
            return {"from": str(carried["from"])[:10], "to": str(carried["to"])[:10]}
        days = carried.get("last_n_days") or (
            31 * carried["last_n_months"] if carried.get("last_n_months") else None)
        if days:        # a rolling window, as the engine counts it
            return {"from": (today - timedelta(days=int(days))).isoformat(), "to": today.isoformat()}
    return {"calendar": "this_month"}


def moved(period: dict, years: int) -> dict:
    """A from/to period moved by whole years."""
    return {**period, **{k: cq._shift_years(date.fromisoformat(str(period[k])[:10]), years).isoformat()
                         for k in ("from", "to") if period.get(k)}}


def enforce(query: dict, message: str, entity: Entity, today: date,
            carried: str | dict | None = None) -> tuple[dict, list[str]]:
    """The planned query with its period set from the words of the message.

    `carried` is the period the conversation was about (the previous answer's
    query), for a follow-up that names none of its own ("去年同期的呢？" after
    "本季度的采购额").

    Returns (query, what was changed). A message that names no calendar period
    and no single day, names two periods, or asks for a rolling window comes
    back unchanged.
    """
    if not entity.date_field and not any(_date_kind(entity, n) for n in entity.fields):
        return query, []
    query, first = _on_the_payment_date(query, entity, message)
    words = calendar_words(message)
    spl = same_period_last_year(message)
    if is_rolling(message) or len(words) > 1:
        return query, first
    if (words or spl) and _WRITTEN_DATE.search(message or ""):
        return query, first
    period = dict(query.get("period") or {})
    where = list(query.get("where") or [])
    changed: list[str] = list(first)

    if not words and not spl:
        day = the_day(message, today)
        if day is not None:
            event = event_field(entity, message) if entity.name == "payment_application" else None
            out, done = _on_the_day(query, entity, period, where, day, event)
            return out, first + done
        days = {d for _, d in explicit_days(message, today)}
        if len(days) == 1 and period.get("from") and period.get("to") \
                and period["from"] == period["to"] and not period.get("calendar"):
            (day,) = days
            if period["from"] != day.isoformat():
                period["from"] = period["to"] = day.isoformat()
                changed.append(f"day read as {day.isoformat()}")
                return {**query, "period": period}, changed
        return query, first

    # Which date the period is on: the event the question names, else a date
    # the planner filtered on itself, else what it chose, else the default.
    event = event_field(entity, message)
    date_clauses = _date_clauses(entity, where)
    field = (event or (date_clauses[0]["field"] if date_clauses else None)
             or period.get("field"))
    if field:
        dropped = [c for c in date_clauses if c["field"] == field]
        if dropped:
            where = [c for c in where if c not in dropped]
            changed.append(f"dates on {field} worked out by the planner replaced")
    if event in _EVENT_STATUS and not _found(_fold(message), _STATE_WORDS):
        restating = set(_EVENT_STATUS[event])
        kept = []
        for c in where:
            value = c.get("value") if isinstance(c, dict) else None
            values = set(value) if isinstance(value, list) else {value}
            if (isinstance(c, dict) and c.get("field") == "status"
                    and c.get("op") in ("eq", "in") and values and values <= restating):
                changed.append(f"status {sorted(values)} dropped: the question counts by {event}")
                continue
            kept.append(c)
        where = kept

    # 去年同期 alone is that period only; a comparison, or both asked for, runs both.
    alone = same_period_alone(message)
    compare = not alone and (spl or bool(period.get("compare_previous_year")))
    base = {"calendar": words[0]} if words else _base_period(carried, today)
    if alone and not base.get("calendar"):
        base = moved(base, -1)
    wanted = {**base, **({"field": field} if field else {}),
              **({"shift_years": -1} if alone and base.get("calendar") else {}),
              **({"compare_previous_year": True} if compare else {}),
              # The other period of a two-period comparison is the planner's (or
              # answer_facts.with_two_periods'): this period word does not settle it.
              **({"compare_with": period["compare_with"]}
                 if period.get("compare_with") and not compare else {})}
    if period != wanted:
        changed.append(f"period {period or None} -> {wanted}")
    out = {**query, "period": wanted}
    if where != list(query.get("where") or []):
        out["where"] = where
    return (out, changed) if changed else (query, [])


# ── Saying which dates were used (ISS-0020 #1) ───────────────────────────────
#
# The narrator was told to state `resolved_period` — and was never given it:
# narrate()'s payload is a whitelist and the key was not on it, so no answer
# on production said which dates it used. The sentence is now written here and
# added under the reply by the chat layer, like when_listed (ISS-0008).

def _ddmmyyyy(iso: str | None) -> str:
    if not iso:
        return "…"
    # Name kept for its callers; on-screen format (UI-DATE-002): 2026-NOV-11.
    from app.core.display_dates import text_date
    return text_date(str(iso)[:10]) or "…"


def field_of(entity: Entity | None, name: str | None):
    """The Field behind a name, following its links; None when there is none."""
    if entity is None or not name:
        return None
    parts = name.partition(":")[0].split(".")
    current = entity
    for step in parts[:-1]:
        link = current.links.get(step)
        if link is None or link.target not in REGISTRY:
            return None
        current = REGISTRY[link.target]
    return current.fields.get(parts[-1])


def _field_label(entity: Entity | None, name: str | None, lang: str = "en") -> str | None:
    """The date a period is on, when it is not the entity's usual one. The short
    name: "Payment date", not the planner's paragraph about it (ISS-0110)."""
    if entity is None or not name or name == entity.date_field:
        return None
    f = field_of(entity, name)
    return f.words(lang) if f is not None else None


def stated(resolved: dict | None, entity: Entity | None = None,
           previous: dict | None = None) -> tuple[str, str] | None:
    """(English, Chinese) sentence naming the dates a query covered, or None."""
    if not resolved or not (resolved.get("from") or resolved.get("to")):
        return None
    span = f"{_ddmmyyyy(resolved.get('from'))} – {_ddmmyyyy(resolved.get('to'))}"
    label = _field_label(entity, resolved.get("field"))
    label_zh = _field_label(entity, resolved.get("field"), "zh")
    en = f"Period used: {span}" + (f" (by {label})" if label else "") + "."
    zh = f"查询期间：{span}" + (f"（按 {label_zh}）" if label_zh else "") + "。"
    if previous and (previous.get("from") or previous.get("to")):
        before = f"{_ddmmyyyy(previous.get('from'))} – {_ddmmyyyy(previous.get('to'))}"
        en += f" Same period last year: {before}."
        zh += f"去年同期：{before}。"
    return en, zh

# ── "Which dates does last week cover?" (ISS-0072) ───────────────────────────
#
# Answered "上一个自然周（周一至周日）" with no dates, "19/01/2025 – 25/01/2025" and
# "16/12/2024 – 22/12/2024" in October 2026, or "ask your system administrator". The
# dates are the same ones the query layer uses, so they are said by code.

_WHICH_DATES = re.compile(
    r"哪几天|哪几日|哪些天|哪些日期|哪天到哪天|哪一天到哪一天|几号到几号|几号至几号|从几号|从哪天|到几号|到哪天|"
    r"什么日期|哪个日期|哪些日子|日期范围|起止日期|时间范围|哪段时间|哪一段时间|什么时间段|"
    r"which (?:dates?|days?)|what (?:are the |is the )?(?:exact )?(?:dates?|days?)|date range|"
    r"(?:what|which) period")
# "本月是什么意思" / "What does last week mean?": of a period the message names only.
_WHAT_IT_MEANS = re.compile(r"什么意思|指(?:的)?(?:是)?什么|怎么算|\bwhat does\b|\bwhat is\b|\bwhat's\b")
_BY_WHICH_DATE = re.compile(
    r"按(?:照)?(?:的)?(?:是)?(?:什么|哪个|哪种|哪一个|哪一种)(?:日期|时间)(?:字段)?|"
    r"根据(?:什么|哪个)(?:日期|时间)|(?:by|on) (?:which|what) date")
# What such a question may say besides: anything else in it makes it a question about
# data ("上周收货的是哪几天？", "Which days last week had receipts?").
_NOT_A_SUBJECT = re.compile(
    r"这里|里面|所说|所指|你说|我说|你用|您用|用的|上面|刚才|前面|这些|那些|这个|那个|结果|回答|答案|数字|包括|包含|涵盖|覆盖|"
    r"具体|到底|究竟|请问|请|指|统计|计算|计|算|怎么|如何|日期|时间|范围|什么|意思|分别|各|"
    r"[的是从到至在里中吗呢啊按照和又都了一下这那它为有]|"
    r"\b(?:which|what|dates?|days?|does|do|did|is|are|was|were|the|an?|exact|exactly|here|mean|means|"
    r"meant|covers?|covered|includes?|included|refers?|to|in|this|that|it|these|those|answer|result|number|total|you|use|"
    r"used|using|by|on|for|of|and|from|counted|calculated|measured|based|range|period|time|please|tell|me|"
    r"above|span|run|runs|start|starts|end|ends|as|s)\b")
_PERIOD_NAMES = {
    "today": ("Today", "今天"), "yesterday": ("Yesterday", "昨天"),
    "this_week": ("This week", "本周"), "last_week": ("Last week", "上周"),
    "this_month": ("This month", "本月"), "last_month": ("Last month", "上个月"),
    "this_quarter": ("This quarter", "本季度"), "last_quarter": ("Last quarter", "上季度"),
    "this_year": ("This year", "今年"), "last_year": ("Last year", "去年")}
_WEEKDAY = (("Monday", "周一"), ("Tuesday", "周二"), ("Wednesday", "周三"), ("Thursday", "周四"),
            ("Friday", "周五"), ("Saturday", "周六"), ("Sunday", "周日"))


def _bare(text: str) -> str:
    """What the question says besides the period and the asking words."""
    for p in _SAME_PERIOD_LAST_YEAR:
        text = re.sub(p, " ", text)
    for _name, patterns in _CALENDAR_WORDS:
        for p in patterns:
            text = re.sub(p, " ", text)
    for rx in (_BY_WHICH_DATE, _WHICH_DATES, _NOT_A_SUBJECT):
        text = rx.sub(" ", text)
    return re.sub(r"[\W_]+", "", text)


def asks_which_dates(message: str) -> bool:
    """Only which dates a period covers (or which date it is counted by) is asked."""
    text = _fold(message).replace("’", "'")
    named = bool(calendar_words(message) or same_period_last_year(message))
    return bool(_WHICH_DATES.search(text) or _BY_WHICH_DATE.search(text)
                or (named and _WHAT_IT_MEANS.search(text))) and not _bare(text)


def _range_words(frm: date, to: date, lang: str, weekday: bool) -> str:
    def one(d: date) -> str:
        day = _ddmmyyyy(d.isoformat())
        if not weekday:
            return day
        en, zh = _WEEKDAY[d.weekday()]
        return f"{day}（{zh}）" if lang == "zh" else f"{day} ({en})"
    return one(frm) if frm == to else f"{one(frm)} – {one(to)}"


def which_dates(message: str, lang: str, today: date,
                asked_before: dict | None = None) -> str | None:
    """The dates, or None when nothing says which period is meant. `asked_before` is
    the query of the last answer over a period: which date it counted by is read from
    it, and it is the period meant when the message names none."""
    zh = lang == "zh"
    words = calendar_words(message)
    spl = same_period_last_year(message)
    period = (asked_before or {}).get("period") if isinstance(asked_before, dict) else None
    period = period if isinstance(period, dict) else {}
    entity = REGISTRY.get(str((asked_before or {}).get("entity") or "")) if asked_before else None
    out: list[str] = []
    if spl:
        base = {"calendar": words[0]} if words else _base_period(period, today)
        if base.get("calendar"):
            frm, to = cq.calendar_range(base["calendar"], -1, today=today)
        else:
            back = moved(base, -1)
            frm, to = date.fromisoformat(back["from"]), date.fromisoformat(back["to"])
        span = _range_words(frm, to, lang, False)
        out.append(f"“去年同期”是 {span}。" if zh else f"The same period last year is {span}.")
    else:
        for name in words:
            frm, to = cq.calendar_range(name, today=today)
            en_name, zh_name = _PERIOD_NAMES[name]
            span = _range_words(frm, to, lang, name.endswith("week"))
            so_far = name.startswith("this_")
            out.append(f"“{zh_name}”是 {span}" + ("（到今天为止）" if so_far else "") + "。" if zh else
                       f"{en_name} is {span}" + (" (to today)" if so_far else "") + ".")
    by_asked = bool(_BY_WHICH_DATE.search(_fold(message)))
    used = _period_of(period, entity, today) if (
        not words or period.get("calendar") in words or spl) else None
    if used:
        first, last, field = used
        f = field_of(entity, field)
        by = f.words(lang) if f is not None else None
        span = _range_words(first, last, lang, False)
        if out and (first, last) == (frm, to):
            if by_asked and by:
                out.append(f"上一个回答按 {by} 统计。" if zh else f"The previous answer counted by {by}.")
        elif zh:
            out.append(f"上一个回答的查询期间是 {span}" + (f"，按 {by} 统计。" if by else "。"))
        else:
            out.append(f"The previous answer covered {span}" + (f", counted by {by}." if by else "."))
    elif by_asked and out:
        out.append("按工厂本地日期计算" + ("，一周从周一到周日。" if any(n.endswith("week") for n in words) else "。")
                   if zh else "It is worked out in the plant's local dates"
                   + (", a week running from Monday to Sunday." if any(n.endswith("week") for n in words) else "."))
    return "".join(out) if zh and out else " ".join(out) or None


def _period_of(period: dict, entity: Entity | None, today: date):
    """(first day, last day, date field) of a query's period, or None."""
    if entity is None or not period:
        return None
    field = period.get("field") or entity.date_field
    f = field_of(entity, field)
    try:
        if period.get("calendar"):
            frm, to = cq.calendar_range(period["calendar"], int(period.get("shift_years") or 0),
                                        today=today, whole=bool(f is not None and f.scheduled))
        elif period.get("from") and period.get("to"):
            frm, to = (date.fromisoformat(str(period[k])[:10]) for k in ("from", "to"))
        else:
            return None
    except (ValueError, TypeError, cq.QueryRejected):
        return None
    return frm, to, field


# ── Two periods compared (PRD draft AST-055) ─────────────────────────────────
#
# "10 月比 9 月增长了多少", "本月和上月相比", "Q3 vs Q2": the change was worked out by
# the model (852.9 % and 852.7 % for 852.8 %, production 2026-11-13). Read here, so
# the chat layer runs both periods and calc works out the change.

_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august",
                "september", "october", "november", "december")
_ZH_MONTH = re.compile(r"(?:(20\d\d)\s*年\s*)?(?<![\d个])(1[0-2]|0?[1-9])\s*月(?!份?\s*(?:内|以来|之内|天))")
_EN_MONTH = re.compile(_A + r"(" + "|".join(m[:3] for m in _MONTH_NAMES) + r")[a-z]*\.?(?:\s+(20\d\d))?" + _Z, re.I)
_QUARTER = re.compile(r"(?:(20\d\d)\s*年?\s*)?(?:" + _A + r"q([1-4])" + _Z + r"|第?([一二三四1-4])\s*季度)", re.I)
_ZH_DIGIT = {"一": 1, "二": 2, "三": 3, "四": 4}


def _month_span(year: int, month: int) -> dict:
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return {"from": date(year, month, 1).isoformat(), "to": date(year, month, last).isoformat()}


def _year_of(written: str | None, month: int, today: date) -> int:
    """A month without a year is the latest one by today: in January, "12 月" is last December."""
    if written:
        return int(written)
    return today.year if month <= today.month else today.year - 1


def two_periods(message: str, today: date) -> list[dict] | None:
    """The two periods a comparison names — calendar words, months or quarters — or
    None unless there are exactly two. Each is {"calendar": …} or {"from", "to"}."""
    text = message or ""
    found: list[dict] = [{"calendar": w} for w in calendar_words(text)]
    for m in _ZH_MONTH.finditer(text):
        month = int(m.group(2))
        found.append(_month_span(_year_of(m.group(1), month, today), month))
    for m in _EN_MONTH.finditer(text):
        name = m.group(1).lower()
        if name == "may" and not re.search(r"\bmay\s+(?:20\d\d|vs|and|against|compared)\b|\b(?:vs\.?|and|than|with|to)\s+may\b",
                                           text, re.I):
            continue        # "may" the verb
        month = [n[:3] for n in _MONTH_NAMES].index(name) + 1
        found.append(_month_span(_year_of(m.group(2), month, today), month))
    for m in _QUARTER.finditer(text):
        q = int(m.group(2)) if m.group(2) else _ZH_DIGIT.get(m.group(3)) or int(m.group(3))
        first = 3 * (q - 1) + 1
        year = int(m.group(1)) if m.group(1) else (today.year if first <= today.month else today.year - 1)
        found.append({"from": date(year, first, 1).isoformat(),
                      "to": _month_span(year, first + 2)["to"]})
    unique: list[dict] = []
    for p in found:
        if p not in unique:
            unique.append(p)
    return unique if len(unique) == 2 else None
