"""The rule book: which rule a question is about, decided by the assistant itself.

The rules live with the services that enforce them; the assistant asks for one when
it needs it. What it must have beforehand, to decide which — the areas, the patterns
a card is said on, the verdicts, the OA cards' titles and patterns — is one small
read, the same for everyone (assistant_answers "rule_book"), kept for a few minutes:
the matching below is done many times a question and cannot wait for a request each.
"""
from __future__ import annotations

import functools
import logging
import re
import time
from dataclasses import dataclass, field, fields

from app.services import assistant_port

log = logging.getLogger(__name__)

# It changes when a service is deployed. One that lacks a service's part (it could
# not be reached) is soon read again.
_KEPT_SECONDS = 300
_PARTIAL_KEPT_SECONDS = 30


@dataclass(frozen=True)
class Verdict:
    id: str
    area: str
    rule: str
    asks: tuple[tuple[str, ...], ...]
    unless: tuple[str, ...]
    says_en: str
    says_zh: str
    place: str = "first"
    route: str = "rules"
    derive: str | None = None
    drops: tuple[str, ...] = field(default_factory=tuple)


# A service updated before this one may say more of a verdict than is known here.
_VERDICT_FIELDS = frozenset(f.name for f in fields(Verdict))


class Book:
    def __init__(self, raw: dict):
        self.areas: list[dict] = raw["areas"]
        self._raw = raw

    @functools.cached_property
    def said_when(self) -> tuple[tuple[re.Pattern, str], ...]:
        return tuple((re.compile(s["pattern"], re.I | re.S), s["id"]) for s in self._raw["said_when"])

    @functools.cached_property
    def verdicts(self) -> tuple[Verdict, ...]:
        return tuple(Verdict(**{**{k: x for k, x in v.items() if k in _VERDICT_FIELDS},
                                "asks": tuple(tuple(g) for g in v["asks"]),
                                "unless": tuple(v["unless"]), "drops": tuple(v["drops"])})
                     for v in self._raw["verdicts"])

    @property
    def complete(self) -> bool:
        return not self._raw.get("missing")

    @functools.cached_property
    def matched(self) -> dict[str, dict]:
        """The OA cards by id, in the file's order: title, fallback, patterns."""
        if "oa" in (self._raw.get("missing") or ()):
            # Not "no OA rule answers that": they could not be read.
            raise assistant_port.DataUnavailable("oa")
        return {c["id"]: {**c, "match": tuple(re.compile(p, re.I) for p in c["match"]),
                          "match_last": tuple(re.compile(p, re.I) for p in c.get("match_last") or ())}
                for c in self._raw["matched"]}


_book: Book | None = None
_read_at = 0.0


def current() -> Book:
    global _book
    if _book is None:
        # Nothing was read yet (a test, a script): what this process has itself.
        _book = Book(assistant_port.local_rule_book())
    return _book


async def refresh(port) -> None:
    """Read again when it is old — at the start of a question. One that cannot be
    read leaves the last one in use."""
    global _book, _read_at
    kept = _KEPT_SECONDS if _book is None or _book.complete else _PARTIAL_KEPT_SECONDS
    if _book is not None and _read_at and time.monotonic() - _read_at < kept:
        return
    try:
        book = Book(await port.ask("rule_book"))
        if book.complete or _book is None or not _book.complete:
            _book = book
        _read_at = time.monotonic()
    except assistant_port.DataUnavailable:
        if _book is None:
            raise
        log.warning("assistant | the rule book could not be read; the last one is used")


def catalogue() -> list[dict]:
    """What each area covers — for the planner's tool and for a reply that
    has no rule to give (it names what CAN be answered instead of inventing
    someone to ask)."""
    return current().areas


def area_keys() -> tuple[str, ...]:
    return tuple(a["area"] for a in current().areas)

# A question that asks for data — a list, a count, a period, who did it — is
# not answered with a rule card, whatever rule words it has: "上周有哪些发票被
# 取消匹配了？", "上个月录了多少笔手工贷项？", "谁改了我的请购单？" (round 2 fix,
# 2026-11-11). "收货超时几天会升级？" and "能连续催两次吗？" still ask the rule.
_ASKS_FOR_DATA = re.compile(
    r"哪些|哪几(?:张|笔|个|份|条|家)|多少(?:张|笔|个|份|条|家|单)|几(?:张|笔|份|条|家|单)|"
    r"列出|列一下|上周|本周|这周|上个?月|本月|这个月|今天|昨天|"
    r"谁(?:改|修改|编辑|动)了|"
    r"\bhow many\b|\bwhich\b|\blist\b|\bshow me\b|\blast (?:week|month)\b|"
    r"\bwho (?:changed|edited)\b", re.I)


def pinned_for(message: str) -> list[str]:
    """The ids of the cards whose `said_when` the question matches, in the
    registry's order, each once — none for a question asking for data."""
    text = " ".join((message or "").split())
    if _ASKS_FOR_DATA.search(text):
        return []
    return list(dict.fromkeys(rid for pattern, rid in current().said_when if pattern.search(text)))
