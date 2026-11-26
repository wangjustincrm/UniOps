"""Rule cards: how a system behaves, by area, as the assistant answers from them.

One YAML file per area (app/knowledge/rules/<area>.yaml in the service that enforces the
rules). What a card may hold, and why, is in epms-api/app/services/rule_registry.py, where
this came from (split step 3.7/3.8, 2026-11-25) unchanged; a service passes its own
directory and how to read the values its derived cards name.
"""
from __future__ import annotations

import functools
import inspect
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml

from uniops_assistant_query.answers import Refused

log = logging.getLogger(__name__)

PROVENANCES = ("derived", "pinned", "not_built")
# Areas whose rules are partly served by approval-api's /workflows/rules.
REMOTE_SOURCE = "approval-api"

# The values a derived card's placeholders take, by the name in its `derive`.
Values = Callable[[str], Any | Awaitable[Any]]


@dataclass(frozen=True)
class Area:
    key: str
    label: str
    covers: str
    remote: bool
    cards: tuple[dict, ...] = field(default_factory=tuple)


def normalise(text: str | None) -> str:
    return " ".join((text or "").split())


_CJK_GAP = re.compile(r"(?<=[^\x00-\x7f])\s+(?=[^\x00-\x7f])")


def normalise_zh(text: str | None) -> str:
    """As normalise; a folded line break after a Chinese character or mark is no
    space ("Waiting、 Returned")."""
    return _ZH_MARK_GAP.sub("", _CJK_GAP.sub("", normalise(text)))


_ZH_MARK_GAP = re.compile(r"(?<=[，。、；：！？（）“”])\s+")


def _public(card: dict) -> dict:
    out = {"id": card["id"], "answer": normalise(card.get("answer"))}
    if card.get("topic"):
        out["topic"] = card["topic"]
    return out


class _Read:
    """The values already read for one reply, each name once."""

    def __init__(self, values: Values):
        self._values, self._kept = values, {}

    async def of(self, name: str) -> dict:
        if name not in self._kept:
            got = self._values(name)
            self._kept[name] = await got if inspect.isawaitable(got) else got
        return self._kept[name]


class RuleSet:
    def __init__(self, directory: Path, matched_area: str | None = None):
        # `matched_area`: the area whose cards are found by their `match` patterns.
        self.directory, self._matched_area = directory, matched_area

    def _documents(self):
        for path in sorted(self.directory.glob("*.yaml")):
            yield path, yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    @functools.cached_property
    def areas(self) -> dict[str, Area]:
        out: dict[str, Area] = {}
        for path, doc in self._documents():
            key = doc.get("area") or path.stem
            if key != path.stem:
                raise ValueError(f"{path.name}: area {key!r} must match the file name")
            out[key] = Area(
                key=key, label=doc.get("label") or key,
                covers=normalise(doc.get("covers")),
                remote=doc.get("remote") == REMOTE_SOURCE,
                cards=tuple(doc.get("rules") or ()),
            )
        return out

    def all_cards(self) -> list[tuple[str, dict]]:
        """(home area, card) for every card, each once."""
        return [(a.key, c) for a in self.areas.values() for c in a.cards]

    @functools.cached_property
    def by_id(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for _area, card in self.all_cards():
            if card["id"] in out:
                raise ValueError(f"rule id {card['id']!r} is defined twice")
            out[card["id"]] = card
        return out

    @functools.cached_property
    def verdicts(self) -> tuple[dict, ...]:
        """Every verdict (rule_verdicts) with its area, in the files' order."""
        out = []
        for path, doc in self._documents():
            for v in doc.get("verdicts") or ():
                says = v.get("says") or {}
                out.append({
                    "id": v["id"], "area": path.stem, "rule": v["rule"],
                    "asks": [[str(t) for t in group] for group in v.get("asks") or ()],
                    "unless": [str(t) for t in v.get("unless") or ()],
                    "says_en": normalise(says.get("en")), "says_zh": normalise_zh(says.get("zh")),
                    "place": v.get("place") or "first", "route": v.get("route") or "rules",
                    "derive": v.get("derive"), "drops": [str(x) for x in v.get("drops") or ()],
                    "test": list(v.get("test") or ()),
                })
        return tuple(out)

    @functools.cached_property
    def derived(self) -> frozenset[str]:
        """The values a card or a verdict names (`derive:`) — and nothing else."""
        return frozenset(x["derive"] for x in (*(c for _a, c in self.all_cards()), *self.verdicts)
                         if x.get("derive"))

    def static_rules(self, area: str) -> list[dict]:
        """The area's own cards plus cards from other areas listed `also_in` it,
        as {id, answer[, topic]}. Derived cards still carry their {placeholders};
        resolve() fills them."""
        out = [_public(c) for c in self.areas[area].cards] if area in self.areas else []
        for home, c in self.all_cards():
            if home != area and area in (c.get("also_in") or []):
                out.append(_public(c))
        return out

    async def resolve(self, rules: list[dict], values: Values) -> tuple[list[dict], list[str]]:
        """Fill derived cards' placeholders from the running system.

        A value that cannot be read leaves the rule out and names it in the second
        list, so the narrator says that part could not be checked rather than
        stating a placeholder or a remembered value.
        """
        out, unavailable, read = [], [], _Read(values)
        for r in rules:
            src = self.by_id.get(r["id"])
            if not src or src.get("provenance") != "derived":
                out.append(r)
                continue
            try:
                values_read = await read.of(src["derive"])
                got = {**r, "answer": r["answer"].format(**values_read)}
            except Exception:  # noqa: BLE001 — one unreadable setting must not lose the rest
                log.exception("assistant: could not derive rule %s", r["id"])
                unavailable.append(r["id"])
                continue
            if "answer_zh" in r:
                try:
                    got["answer_zh"] = r["answer_zh"].format(**values_read)
                except (KeyError, IndexError):
                    # The service that gives the values has no Chinese words for one yet:
                    # the English answer still stands.
                    del got["answer_zh"]
            out.append(got)
        return out, unavailable

    def _known(self, rule_id: str) -> dict:
        if rule_id not in self.by_id:
            raise Refused(f"no rule {rule_id!r}")
        return self.by_id[rule_id]

    async def filled(self, ids: list[str], values: Values) -> tuple[list[dict], list[str]]:
        """These cards' answers with their settings filled in, and the ids whose
        settings could not be read. A card written in Chinese as well has `answer_zh`."""
        return await self.resolve(
            [{"id": i, "answer": normalise(self._known(i)["answer"]),
              **({"answer_zh": normalise_zh(self._known(i)["answer_zh"])}
                 if self._known(i).get("answer_zh") else {})} for i in ids], values)

    async def build(self, area_list: list[str], values: Values,
                    remote_rules: Callable[[], Awaitable[list[dict] | None]] | None = None) -> dict:
        """The payload for an explain_rules answer: each asked area with its rules,
        derived facts filled, the engine's own rules fetched where the area has
        them. Unknown areas are dropped."""
        known = [a for a in dict.fromkeys(area_list) if a in self.areas]
        remote = None
        if remote_rules and any(self.areas[a].remote for a in known):
            remote = await remote_rules()
        result, unavailable = [], []
        for key in known:
            area = self.areas[key]
            rules, missing = await self.resolve(self.static_rules(key), values)
            unavailable += missing
            if area.remote:
                if remote is None:
                    unavailable.append(f"{key}: the approval engine's rules could not be read")
                else:
                    rules = [{"id": r["id"], "answer": r["answer"]}
                             for r in remote if r.get("area") == key] + rules
            result.append({"area": key, "label": area.label, "rules": rules})
        return {"areas": result, "unavailable": unavailable}

    async def say(self, rule_ids: list[str], lang: str, values: Values) -> tuple[str, list[str]]:
        """The cards' `says` in `lang` ("zh" or "en"), joined, derived facts
        filled — and the ids of any whose facts could not be read (left out, as
        resolve() does)."""
        parts, unavailable, read = [], [], _Read(values)
        for rid in rule_ids:
            src = self._known(rid)
            text = (src.get("says") or {}).get(lang)
            text = normalise(text)
            if lang == "zh":
                # A folded line break between two Chinese characters is not a space.
                text = _CJK_GAP.sub("", text)
            if src.get("provenance") == "derived":
                try:
                    text = text.format(**await read.of(src["derive"]))
                except Exception:  # noqa: BLE001 — same as resolve()
                    log.exception("assistant: could not derive rule %s", rid)
                    unavailable.append(rid)
                    continue
            parts.append(text)
        return "\n\n".join(parts), unavailable

    def catalogue(self) -> list[dict]:
        """What each area covers."""
        return [{"area": a.key, "label": a.label, "covers": a.covers} for a in self.areas.values()]

    def book(self) -> dict:
        """What decides which rule a question is about — the same for everyone. The
        rules themselves stay here: they are asked for when one is needed."""
        matched = self.areas[self._matched_area].cards if self._matched_area in self.areas else ()
        return {
            "areas": self.catalogue(),
            # In the registry's order: the first match is said first.
            "said_when": [{"area": a, "pattern": pattern, "id": c["id"]} for a, c in self.all_cards()
                          for pattern in c.get("said_when") or ()],
            "verdicts": [{k: x for k, x in v.items() if k != "test"} for v in self.verdicts],
            # Past `fallback`: not known to an assistant that has not been updated, and
            # not given by a service that has not.
            "matched": [{"area": self._matched_area, "id": c["id"], "title": c.get("title") or c["id"],
                         "match": list(c.get("match") or ()), "fallback": normalise(c.get("fallback")),
                         "title_zh": c.get("title_zh") or "", "fallback_zh": normalise_zh(c.get("fallback_zh")),
                         "match_last": list(c.get("match_last") or ()),
                         "opens": [{k: str(o[k]) for k in ("when", "unless", "en", "zh") if o.get(k)}
                                   for o in c.get("opens") or ()]}
                        for c in matched],
        }


def merged(books: list[dict]) -> dict:
    """Several services' books as one: in the order of one that held every area."""
    return {part: sorted((x for b in books for x in b[part]), key=lambda x: x["area"])
            for part in ("areas", "said_when", "verdicts", "matched")}
