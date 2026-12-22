"""Rules in plain words (components.md §2): a condition ("Owner is Me, or Amount is at least CAD 1,000.00") and a whole
rule ("Zone managers can approve a visit while it is Submitted, for visits where Zone is under My organization units;
a reason is required."), made from the same data the criteria editor edits. Never hand-written.

The web says the same words (base-ui `identity/dataRules.ts` describe(), `criteria/sentence.ts`, `criteria/
criteriaNotes.ts`); both are tested against one file of cases, `base/shared/sentences.json`, so a change to one
renderer without the other fails both. The audit log and e-mails use these words; a page shows the web's.

`fields` is the list the types route sends (name, label, kind, choices, variables, currency): the server and the web
read the same shape.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

# control characters, line and paragraph separators, and the marks that turn the direction of the text
_UNPRINTABLE = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]+")


def one_line(text: Any, limit: int | None = None) -> str:
    """What somebody typed, in one line of printable text: in a mail it never makes a paragraph of its own."""
    out = _UNPRINTABLE.sub(" ", str(text)).strip()
    return out if limit is None or len(out) <= limit else out[:limit - 1].rstrip() + "…"

OP_LABEL: Mapping[str, str] = {
    "eq": "is", "in": "is one of", "contains": "contains", "starts_with": "starts with", "under": "is under",
    "is_empty": "is empty", "gt": "is after / more than", "gte": "is from / at least", "lt": "is before / less than",
    "lte": "is up to / at most", "between": "is between",
}
_DATE_OPS: Mapping[str, str] = {"gt": "is after", "gte": "is on or after", "lt": "is before", "lte": "is on or before"}
_NUMBER_OPS: Mapping[str, str] = {"gt": "is more than", "gte": "is at least", "lt": "is less than", "lte": "is at most"}

MODE_NOTE: Mapping[str, str] = {
    "all": "Every line must be true.", "any": "At least one line must be true.", "none": "No line may be true.",
}
_OP_NOTE: Mapping[str, str] = {
    "eq": "Exactly this value.",
    "in": "Any one of the values picked.",
    "contains": "The text appears anywhere in it (upper or lower case alike).",
    "starts_with": "The text begins with it (upper or lower case alike).",
    "under": "The unit itself and every unit below it.",
    "is_empty": "No value has been set.",
    "between": 'Both ends count. Leave one end empty for "from" or "up to".',
}
_DATE_NOTE: Mapping[str, str] = {"gt": "The day itself does not count.", "gte": "The day itself counts.",
                                  "lt": "The day itself does not count.", "lte": "The day itself counts."}
_NUMBER_NOTE: Mapping[str, str] = {"gt": "The value itself does not count.", "gte": "The value itself counts.",
                                    "lt": "The value itself does not count.", "lte": "The value itself counts."}
_VAR_NOTE: Mapping[str, str] = {
    "me.user_id": "Whoever is using it at the time.",
    "me.org_units": "The person's own units at the time it is used.",
    "me.managed_units": "The units the person manages at the time it is used.",
    "me.managed_people": "The people the person manages, and the person.",
    "source.org_unit": "The unit through which the person holds this role.",
    "today": "The day it is used, not the day it was saved.",
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MORE_AFTER = 2  # a rule names at most this many holders, then "and N more" (the full list is in the detail panel)


def op_words(op: str, kind: str | None) -> str:
    """An operator in the words of the field's kind (a date "is on or after", a number "is at least")."""
    if kind in ("date", "datetime"):
        return _DATE_OPS.get(op) or OP_LABEL.get(op, op)
    if kind == "number":
        return _NUMBER_OPS.get(op) or OP_LABEL.get(op, op)
    return OP_LABEL.get(op, op)


def op_note(op: str, kind: str | None) -> str:
    if kind in ("date", "datetime"):
        return _DATE_NOTE.get(op) or _OP_NOTE.get(op, "")
    if kind == "number":
        return _NUMBER_NOTE.get(op) or _OP_NOTE.get(op, "")
    return _OP_NOTE.get(op, "")


def variable_note(name: str) -> str:
    if name in _VAR_NOTE:
        return _VAR_NOTE[name]
    return "Read from the person's unit at the time it is used." if name.startswith("me.unit_attr.") else ""


def format_day(text: str) -> str:
    """A day in the rule words ("Sep 5, 2026"), read from its own Y-M-D (never moved by a time zone) with a fixed month
    table, as the web's dayWords(): no locale data on either side."""
    if len(text) < 10 or text[4] != "-" or text[7] != "-" or not (text[:4] + text[5:7] + text[8:10]).isdigit():
        return text
    y, m, d = int(text[:4]), int(text[5:7]), int(text[8:10])
    return f"{_MONTHS[m - 1]} {d}, {y}" if 1 <= m <= 12 else text


def _js(v: Any) -> str:
    """A value as JavaScript's String() writes it (the web's words): true/false, 1000 not 1000.0."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n == n and n not in (float("inf"), float("-inf")) else None


def _is_var(v: Any) -> bool:
    return isinstance(v, Mapping) and "var" in v


def value_words(field: Mapping[str, Any] | None, v: Any) -> str:
    if v is None or v == "":
        return "…"
    if _is_var(v):
        name = next((x["label"] for x in (field or {}).get("variables", []) if x["name"] == v["var"]), v["var"])
        days = v.get("days")
        if days:
            return f"{name} {'+' if days > 0 else '−'} {abs(days)} days"
        return name
    if isinstance(v, list):
        return ", ".join(value_words(field, x) for x in v) if v else "…"
    choice = next((c for c in (field or {}).get("choices", []) if _js(c["value"]) == _js(v)), None)
    if choice is not None:
        return choice["label"]
    if isinstance(v, bool):
        return "Yes" if v else "No"
    kind = (field or {}).get("kind")
    if isinstance(v, str) and kind in ("date", "datetime"):
        return format_day(v)  # a datetime condition is a day (its start in UTC, as the editor sends it)
    n = _number(v)
    if kind == "number" and (field or {}).get("currency") and n is not None:
        return f"{field['currency']} {n:,.2f}"
    return f'"{v}"' if isinstance(v, str) and kind == "text" else _js(v)


def condition_words(node: Any, fields: Iterable[Mapping[str, Any]]) -> str:
    """A condition in words ("Owner is Me, or Organization unit is under My organization units")."""
    if node is None:
        return "Nothing yet"
    by_name = {f["name"]: f for f in fields}

    def say(x: Any, nested: bool) -> str:
        if "field" in x:
            f = by_name.get(x["field"])
            label = f["label"] if f else f"{x['field']} (no longer offered)"
            op, value = x["op"], x.get("value")
            if op == "is_empty":
                return f"{label} is empty"
            if op == "between" and isinstance(value, list):
                lo, hi = (value + [None, None])[:2]
                if lo is None:
                    return f"{label} is up to {value_words(f, hi)}"
                if hi is None:
                    return f"{label} is from {value_words(f, lo)}"
                return f"{label} is between {value_words(f, lo)} and {value_words(f, hi)}"
            return f"{label} {op_words(op, f['kind'] if f else None)} {value_words(f, value)}"
        if "not" in x:
            return f"not ({say(x['not'], False)})"
        parts = [say(c, True) for c in (x["all"] if "all" in x else x["any"])]
        joined = (", and " if "all" in x else ", or ").join(parts)
        return f"({joined})" if nested and len(parts) > 1 else joined

    return say(node, False)


def _either(items: Sequence[str]) -> str:
    if len(items) <= 2:
        return " or ".join(items)
    return f"{', '.join(items[:-1])} or {items[-1]}"


def holders(who: Sequence[str], system: bool = False) -> str:
    """Who may do it: at most MORE_AFTER names, then "and N more"; none: "No role"."""
    if system:
        return "Only the system"
    if not who:
        return "No role"
    if len(who) <= MORE_AFTER:
        return " or ".join(who)
    return f"{', '.join(who[:MORE_AFTER])} and {len(who) - MORE_AFTER} more"


def rule_sentence(parts: Mapping[str, Any], fields: Iterable[Mapping[str, Any]] = ()) -> str:
    """One sentence for a rule. parts: who (holder labels), system, verb ("approve"), one / many (the record, singular
    and plural, lower case), from (state labels; none: any state), criteria (a condition or None), reason
    (none / optional / required), then (what follows, e.g. "the host is told")."""
    one = parts["one"]
    article = "an" if one[:1] and one[:1].lower() in "aeiou" else "a"
    s = f"{holders(parts.get('who') or [], bool(parts.get('system')))} can {parts['verb']} {article} {one}"
    states = parts.get("from") or []
    if states:
        s += f" while it is {_either(states)}"
    if parts.get("criteria") is not None:
        s += f", for {parts['many']} where {condition_words(parts['criteria'], fields)}"
    reason = parts.get("reason") or "none"
    if reason == "required":
        s += "; a reason is required"
    elif reason == "optional":
        s += "; a reason may be given"
    for t in parts.get("then") or []:
        s += f"; {t}"
    return s.rstrip(".") + "."


def _and(items: Sequence[str]) -> str:
    return " and ".join(items) if len(items) <= 2 else f"{', '.join(items[:-1])} and {items[-1]}"


# ── a rule's steps ──
def _has_check(node: Mapping[str, Any] | None) -> bool:
    return node is not None and ("criteria" in node or _has_check(node.get("next")))


def steps_words(node: Mapping[str, Any] | None, fields: Iterable[Mapping[str, Any]] = ()) -> str:
    """Steps in words, every branch said: "if City is Toronto, send e-mail to Ann; otherwise …". A node is
    {criteria, then, otherwise} or {does: "send e-mail to Ann", next}. What is under Then stands in brackets when it holds a
    check of its own, so an "otherwise" is never read as another check's."""
    fields = list(fields)
    if node is None:
        return "nothing happens"
    if "criteria" not in node:
        rest = node.get("next")
        return node["does"] + (f", then {steps_words(rest, fields)}" if rest is not None else "")
    then = steps_words(node.get("then"), fields)
    s = f"if {condition_words(node['criteria'], fields)}, {f'({then})' if _has_check(node.get('then')) else then}"
    return s + (f"; otherwise, {steps_words(node['otherwise'], fields)}" if node.get("otherwise") is not None else "")


def notification_sentence(parts: Mapping[str, Any], fields: Iterable[Mapping[str, Any]] = ()) -> str:
    """One sentence for a notification rule. parts: happens ("a contact is deactivated"), steps (steps_words)."""
    steps = parts.get("steps")
    colon = ":" if steps is not None and "criteria" in steps else ","
    return f"When {parts['happens']}{colon} {steps_words(steps, fields)}."


def steps_summary(steps: Mapping[str, Any] | None, criteria: Callable[[Mapping[str, Any]], str],
                  action: Callable[[Mapping[str, Any]], str]) -> list[tuple[int, str]]:
    """"What this rule does", a line for every branch with how deep it stands (the web's stepSummary.ts). `criteria` and
    `action` say a check's criteria and an action ("Send e-mail to the owner")."""
    out: list[tuple[int, str]] = []

    def inside(s: str) -> str:
        return s[0].lower() + s[1:] if s[:1].isupper() and s[1:2].islower() else s

    def say(first: Mapping[str, Any] | None, lead: str, level: int) -> None:
        done, n = [], first
        while n is not None and n["kind"] == "action":
            done.append(inside(action(n)))
            n = n["next"]
        if first is None:
            out.append((level, f"{lead}: nothing happens."))
        elif done:
            out.append((level, f"{lead}: {'; then '.join(done)}."))
        if n is None:
            return
        chained, top = not done and lead == "Otherwise", lead == "Always"
        if not done and not chained and not top:
            out.append((level, f"{lead}:"))
        under = level if chained or top else level + 1
        say(n["then"], f"{'Otherwise, if' if chained else 'If'} {criteria(n)}", under)
        say(n["otherwise"], "Otherwise", under)
    if steps is None:
        return [(0, "Nothing happens.")]
    say(steps, "Always", 0)
    return out


def email_words(tell: Sequence[str]) -> str:
    """What an e-mail action does; nobody named: "send e-mail to nobody"."""
    return f"send e-mail to {_and(list(tell) or ['nobody'])}"


def task_words(tell: Sequence[str], due_days: int | None = None) -> str:
    """What an "Open a task" action does: "open a task for the record's owner, due in 3 days"."""
    due = "" if due_days is None else ", due today" if due_days == 0 else \
        f", due in {due_days} day{'s' if due_days != 1 else ''}"
    return f"open a task for {_and(list(tell) or ['nobody'])}{due}"


__all__ = ["MODE_NOTE", "MORE_AFTER", "OP_LABEL", "condition_words", "email_words", "task_words", "format_day", "holders",
           "notification_sentence", "op_note", "op_words", "rule_sentence", "steps_summary", "steps_words",
           "value_words", "variable_note"]
