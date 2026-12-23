"""What the code looks up, works out and says under a query answer.

The round of 11-10 retests showed one pattern over and over: the data or the
rule was there, and the answer still came out wrong because the narrator
(Haiku) had to (a) think of asking for it, (b) do the arithmetic, or (c)
remember the one sentence that decides the question. GR quantities were
"not in the result" because only the receipt header was queried (ISS-0031,
ISS-0068); "is the invoice over the PO" came back "difference 0.00" (ISS-0016);
a paid, matched, received PO was "not three-way matched" (ISS-0036); an empty
Not to Exceed was "cannot calculate" (ISS-0068); a vendor with no Max
Prepayment % "has no prepayment policy" (ISS-0021, ISS-0066)...

So for each of those the code does the lookup and the sum, and returns the
sentence that must be said. `supplement` runs after the planned query and
before the narrator: it adds the facts for the narrator (`from_code`) and the
sentences to `said_with_this_list`, which the chat layer writes with the
reply (assistant_chat._with_listing_notes, the ISS-0008 mechanism) — so the
statement stands even when the narrator leaves it out.

Standing next to the narrator's sentence was not enough when that sentence
said the opposite: "3-way match 结果：未匹配" above "三单匹配：已通过" (ISS-0036),
"差异为 0.00" above "少 22.60" (ISS-0016), "结果中未包含收货数量" above the
quantities (ISS-0031). So a fact also names, from its own value, the sentences
that contradict it (`_overrule`), and `settle` takes those out of the reply
and puts the fact first, as the conclusion. With the narrator saying the
opposite on every point, the reply carries only what the code worked out.

Every lookup goes through the caller's scope: either the controlled query
(controlled_query.execute, both gates) or an explicit visibility check.

What triggers a supplement is the query's shape (entity, rows, fields) and,
where the shape alone cannot tell "how much was received" from "what status",
a few words of the question (_ASKS). Those lists are deliberately short and
both-language; a miss costs only the extra sentence, never a wrong one.

Facts and words are kept apart (assistant split, step 3.2, 2026-11-24): each
lookup is a `*_facts` function that reads the data and returns plain values
(dicts, lists, strings — never ORM objects), and the wording beside it builds
its sentences from that result alone. The facts functions are what the owning
module will serve; the wording moves to assistant-api. Behaviour is unchanged.
"""
from __future__ import annotations

import logging
import re
from decimal import ROUND_HALF_UP, Decimal

from app.core import doc_numbers
from app.core.display_dates import text_date, text_datetime
from app.core.ontology import REGISTRY
from app.core.plant_time import plant_today
from app.services import assistant_constants, assistant_port, assistant_words, period_words, reply_language
from app.services import calc

log = logging.getLogger(__name__)

# Small answers only: these are facts about one or a few documents, not a
# second report under a list.
_MAX_DOCS = 5

_ASKS = {
    "ceiling": re.compile(r"额度|剩|上限|余额|remaining|left|ceiling|\bNTE\b|not to exceed|limit|consumed|用了多少", re.I),
    "sent": re.compile(r"发给|发送|发出|寄|sent|send|e-?mail|邮件|收到", re.I),
    "payment": re.compile(r"付|账户|账号|account|paid|pay|汇款|remittance|bank|银行", re.I),
    "remittance": re.compile(r"汇款|remittance", re.I),
    "requester": re.compile(r"申请|requester|requested|raised|谁|who", re.I),
    "prepay": re.compile(r"预付|prepay", re.I),
    "yoy": re.compile(r"同比|去年同期|上年同期|same period last year|year[- ]on[- ]year|\byoy\b|vs\.? last year|compared (?:with|to) last year", re.I),
}


def asks(kind: str, message: str) -> bool:
    return bool(_ASKS[kind].search(message or ""))


def _money(value) -> str:
    return f"{Decimal(value or 0):,.2f}"


def _qty(value) -> str:
    d = Decimal(str(value or 0)).normalize()
    return f"{d:f}" if d == d.to_integral() else f"{d:f}".rstrip("0").rstrip(".")


def _say(result: dict, key: str, english: str, chinese: str) -> None:
    listed = result.setdefault("said_with_this_list", [])
    if all(n[0] != key for n in listed):
        listed.append((key, english, chinese))


def _from_code(result: dict, key: str, facts) -> None:
    result.setdefault("from_code", {})[key] = facts


# ── What the code worked out overrules what the narrator wrote ───────────────

def _overrule(result: dict, key: str, patterns, *, first: bool = True,
              opening: bool = False) -> None:
    """The fact `key` is the conclusion: said before the reply (`first`), and
    the narrator's sentences matching `patterns` — the ones that contradict
    THIS value of the fact — taken out. `opening`: the question is a yes/no
    the fact answers, so the narrator's own opening yes/no goes too."""
    o = result.setdefault("overruled_by_code", {}).setdefault(
        key, {"first": first, "opening": opening, "drop": []})
    o["drop"].extend(p for p in patterns if p not in o["drop"])


def settle(text: str, result: dict) -> tuple[str, set]:
    """The narrator's reply with what the code contradicts taken out; and the
    keys of the facts to put before it."""
    from app.services import rule_verdicts

    over = result.get("overruled_by_code") or {}
    if any(o["opening"] for o in over.values()):
        text = rule_verdicts.without_opening_verdict((text or "").strip())
    text = rule_verdicts.without_sentences(text, [p for o in over.values() for p in o["drop"]])
    first = {k for k, o in over.items() if o["first"]}
    for key, english, chinese in result.get("said_with_this_list") or []:
        if key in first:
            text = without_restated(text, (english, chinese))
    text = _with_catalog_currency(text, result)
    return text, first


# ── The same conclusion twice (ISS-0066) ─────────────────────────────────────
#
# "Raise The Standard 没有设置自己的 Max Prepayment %，因此适用系统上限……100%，可以预付"
# by the code, and the narrator's own sentence saying the same under it. Told not
# to repeat it, it did, so a sentence of its own that adds nothing is taken out.

_WORDS = re.compile(r"[A-Za-z][A-Za-z'/&-]*|\d[\d,.:-]*\d|\d|[一-鿿]+")
_STOP = frozenset("a an the of is are it its so and or to in on at by for with that this these as "
                  "was were be been has have had can will not".split())
# How much of a sentence the code's own must already say. Every number, code and
# name in it must be there as well, so a figure or a person of its own is never lost.
_RESTATED = 0.7


def _grams(text: str) -> tuple[set, set]:
    """(what the text says: words and pairs of Chinese characters, its numbers and codes)."""
    said, exact = set(), set()
    for token in _WORDS.findall(text or ""):
        if token[0] >= "一":
            said.update(token[i:i + 2] for i in range(len(token) - 1))
        elif token[0].isdigit():
            exact.add(token.replace(",", "").rstrip(".:-"))
        elif token.lower() not in _STOP:
            said.add(token.lower())
    for token in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+", text or ""):
        if any(c.isdigit() for c in token):
            exact.add(token.upper())
    return said, exact


def _names(text: str) -> set:
    """Its names: words with a capital, the sentence's own first word aside."""
    return {w.lower() for w in re.findall(r"(?<!^)\b[A-Z][A-Za-z'/&-]*", text.strip())}


def without_restated(text: str, said: tuple[str, ...]) -> str:
    """`text` without the sentences that only say again what `said` (the code's
    sentence, per language) says. Tables and list items stay: they are the detail
    under a conclusion, not the conclusion."""
    from app.services import rule_verdicts

    known = [_grams(s) for s in said if s]
    if not known or not text:
        return text

    def restates(piece: str) -> bool:
        words, exact = _grams(piece)
        if len(words) < 4 or piece.rstrip().endswith((":", "：", "?", "？")):
            return False
        return any(exact <= codes and _names(piece) <= told | _STOP
                   and len(words & told) >= _RESTATED * len(words) for told, codes in known)
    out = []
    for line in text.split("\n"):
        if line.lstrip().startswith("|") or rule_verdicts._LIST_MARKER.match(line):
            out.append(line)
            continue
        pieces = [p for p in rule_verdicts._SENTENCE_END.split(line) if p]
        kept = [p for p in pieces if not restates(p)]
        if len(kept) == len(pieces):
            out.append(line)
        elif "".join(kept).strip(" \t*—-–:：，,"):
            out.append("".join(kept).strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ISS-0057: the vendor summary is figures. "总体合作稳定，完成率很高" and "是一个
# 活跃的供应商……付款情况良好" are opinions the narrator was told not to add and
# added; the clauses that carry one are taken out by code.
_OPINION = re.compile(
    r"合作(关系)?\S{0,2}(稳定|良好|顺利|密切|愉快|健康|紧密)|(稳定|良好|长期|密切|健康)的合作"
    r"|完成率\S{0,2}(很|较|非常|相当)?高|活跃的?(供应商|合作伙伴)|(较为|比较|非常|很)?活跃"
    r"|(付款|交付|交货|履约|表现|合作|信用)(情况|记录|状况)?\S{0,2}(良好|很好|不错|优秀|稳定|正常|健康)"
    r"|值得信赖|可靠的?(供应商|合作伙伴)|重要的?(供应商|合作伙伴)"
    r"|\b(stable|strong|good|healthy|solid|reliable|long-standing|active|important|trusted)\s+"
    r"(relationship|partner|partnership|vendor|supplier|business|history|record)"
    r"|\bpays?\s+(well|on time|promptly|reliably)|\bpayments?\s+(are|is|have been)\s+(good|healthy|on time)"
    r"|\bin good standing\b|\bperforming well\b|\bhigh completion rate\b|\b(very|quite) active\b",
    re.I)
_FILLER = re.compile(r"^\W*(总体|整体|总的|综合)(来看|来说|而言|上)?\W*$|^\W*(总之|另外|此外)\W*$"
                     r"|^\W*(overall|in summary|in general|all in all|generally)\W*$", re.I)


def without_opinions(text: str) -> str:
    out = []
    for line in (text or "").split("\n"):
        # At a comma that ends a clause — not the one in 325,033.75.
        clauses = [c for c in re.split(r"(?<=[，。！？!?；;])|(?<=[,.])(?=\s)", line) if c]
        kept = [c for c in clauses if not _OPINION.search(c)]
        if len(kept) == len(clauses):
            out.append(line)
            continue
        kept = [c for c in kept if not _FILLER.match(c)]
        rest = "".join(kept).rstrip(" ，,；;")
        if kept and kept[0] is not clauses[0]:
            rest = rest.lstrip()
        if rest.strip(" \t-*•—:："):
            out.append(rest if rest[-1] in "。！？!?.:：|" else rest + ("。" if not rest.isascii() else "."))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ISS-0044: the Parts Catalog keeps its prices in CAD (the page heads the
# column "Unit Price (CAD)"; Part has no currency of its own). A catalog price
# the narrator wrote as a bare number gets the currency.
_CURRENCY_BEFORE = re.compile(r"(?:CAD|CA\$|C\$|USD|US\$|EUR|CNY|RMB|€|¥)\s*\$?\s*$", re.I)
_CURRENCY_AFTER = re.compile(r"^\s*(?:CAD|USD|EUR|CNY|RMB|加元|加币|美元)", re.I)
CATALOG_CURRENCY = "CAD"


def _with_catalog_currency(text: str, result: dict) -> str:
    prices = result.get("catalog_prices") or []
    if not text or not prices:
        return text
    for price in sorted(set(prices), key=len, reverse=True):
        d = Decimal(price)
        spelled = {f"{d:,.2f}", f"{d:.2f}"}
        for s in sorted(spelled, key=len, reverse=True):
            rx = re.compile(r"(?<![\d.,])\$?" + re.escape(s) + r"(?![\d])")
            pos, out = 0, []
            for m in rx.finditer(text):
                before, after = text[:m.start()], text[m.end():]
                out.append(text[pos:m.start()])
                if (_CURRENCY_BEFORE.search(before) or _CURRENCY_AFTER.match(after)
                        or (m.group(0).startswith("$") and re.search(r"(?:CA|C|US|A)$", before))):
                    out.append(m.group(0))
                else:
                    out.append(f"{CATALOG_CURRENCY} {s}")
                pos = m.end()
            out.append(text[pos:])
            text = "".join(out)
    return text


def _catalog_prices(port, message, query, result) -> None:
    if result.get("entity") != "part":
        return
    prices = [str(r["unit_price"]) for r in result.get("rows") or []
              if isinstance(r, dict) and r.get("unit_price") not in (None, "")]
    if prices:
        result["catalog_prices"] = prices


async def _numbers(port, query: dict, result: dict, fields: tuple[str, ...]) -> list[str]:
    """The document numbers this answer is about: named in an eq/in filter on
    one of `fields`, else read off the rows, else — the planner did not select
    the number — the same query run again for it (same filters, same scope)."""
    found: list[str] = []
    for clause in query.get("where") or []:
        if clause.get("field") in fields and clause.get("op") in ("eq", "in"):
            values = clause.get("value")
            for v in values if isinstance(values, list) else [values]:
                if isinstance(v, str) and v and v not in found:
                    found.append(v)
    if not found:
        for row in result.get("rows") or []:
            for f in fields:
                v = row.get(f)
                if isinstance(v, str) and v and v not in found:
                    found.append(v)
    if not found and result.get("rows") and not any(f in (result.get("labels") or [])
                                                     for f in fields):
        again = {k: query[k] for k in ("entity", "where", "period") if query.get(k)}
        for row in await _rows(port, {**again, "select": [fields[0]],
                                           "limit": _MAX_DOCS + 1}):
            v = row.get(fields[0])
            if isinstance(v, str) and v and v not in found:
                found.append(v)
    return found


async def _rows(port, query: dict) -> list[dict]:
    try:
        out = await port.query(query)
    except assistant_port.QueryRejected:  # pragma: no cover — the queries below are fixed
        log.exception("answer_facts | fixed query rejected | %s", query)
        return []
    return [] if out.get("denied") else out.get("rows") or []


def _detail(result: dict) -> bool:
    return not result.get("currency_split") and "totals" not in result and \
        "matched_rows" not in result


# ── ISS-0031 / ISS-0068: what each receipt received, per line ────────────────

async def _receipt_lines(port, message, query, result) -> None:
    rows = result.get("rows") or []
    if result.get("entity") not in ("goods_receipt", "gr_line"):
        return      # only receipts have receipt numbers
    if not (_detail(result) and 0 < len(rows) <= _MAX_DOCS):
        return
    # A GR page's own lines (page_document points the planner at gr_line) are
    # named by their receipt's number.
    field = "receipt.number" if result.get("entity") == "gr_line" else "number"
    numbers = await _numbers(port, query, result, (field,))
    if not numbers or len(numbers) > _MAX_DOCS:
        return
    lines = await receipt_lines_facts(port, numbers)
    if not lines:
        return
    _from_code(result, "receipt_lines", lines)
    en, zh = receipt_lines_sentences(numbers, lines)
    if en:
        _say(result, "receipt_lines", " ".join(en), "".join(zh))
        _overrule(result, "receipt_lines", _NO_QUANTITIES)


async def receipt_lines_facts(port, numbers: list[str]) -> list[dict]:
    """The lines of these receipts, as the caller may see them."""
    return await _rows(port, {
        "entity": "gr_line",
        "select": ["receipt.number", "receipt.currency", "receipt.po_number", "description",
                   "qty_counted", "unit", "condition", "line_total"],
        "where": [{"field": "receipt.number", "op": "in", "value": numbers}],
        "order_by": {"field": "sort_order"}, "limit": 100})


def receipt_lines_sentences(numbers: list[str], lines: list[dict]) -> tuple[list[str], list[str]]:
    en, zh = [], []
    for number in numbers:
        mine = [r for r in lines if r["receipt.number"] == number]
        if not mine:
            continue
        cur = mine[0].get("receipt.currency") or ""
        value = sum((Decimal(r["line_total"] or 0) for r in mine), Decimal(0))
        po = mine[0].get("receipt.po_number")
        parts_en = [f"{r['description']} — {_qty(r['qty_counted'])} {r['unit'] or ''}".rstrip()
                    + ("" if r["condition"] in (None, "good") else f" ({r['condition']})")
                    for r in mine]
        en.append(f"{number}{' (' + po + ')' if po else ''} received {len(mine)} "
                  f"line{'s' if len(mine) != 1 else ''}, value {cur} {_money(value)}: "
                  + "; ".join(parts_en) + ".")
        zh.append(f"{number}{'（' + po + '）' if po else ''}收货 {len(mine)} 行，金额 {cur} "
                  f"{_money(value)}：" + "；".join(parts_en) + "。")
    return en, zh


# "结果中未包含每次收货的数量明细。如需了解具体收货数量，请查看收货单的详情" (ISS-0031),
# "系统中没有返回收货数量的信息" (ISS-0068) — said over the lines code read.
_NO_QUANTITIES = (
    r"(没有|未|不|并未|无)(包含|显示|返回|提供|记录|列出|给出|含)\S{0,15}(数量|明细|收了多少)",
    r"(数量|明细)\S{0,10}(不可用|不详|未知|没有(包含|显示|返回|提供|记录)?|未(包含|显示|返回|提供|记录))",
    r"数量字段", r"(如需|如要|如果需要|若需|想)(了解|知道|查看)?\S{0,10}(数量|明细)",
    r"请(到|在)?\S{0,4}(查看|打开)\S{0,25}(收货单|GR|详情)",
    r"\b(does not|doesn't|do not|don't|did not|didn't|not)\s+(include|show|contain|return|provide|list"
    r"|have|give)\w*\b[^.]{0,40}\bquantit",
    r"\bno\s+(received\s+|receipt\s+)?quantit",
    r"\bquantit(y|ies)\b[^.]{0,30}\b(not (included|shown|available|returned|provided|recorded)"
    r"|unavailable|missing)\b")


# ── ISS-0016 / ISS-0036: the PO against its invoices, and three-way match ────

_PO_FIELDS = {"purchase_order": ("number",), "invoice": ("po_number", "order.number"),
              "invoice_allocation": ("order.number",), "po_line": ("order.number",)}
# Does it match, is it over, how far apart. The word 发票 / invoice alone put the check of
# a PO that happened to be on every row on top of "本月到期待付款的发票总额" (ISS-0035).
_COMPARES_PO = re.compile(
    r"匹配|对得上|对不上|三单|三方|超过|超出|超了|超额|多开|少开|差异|差额|差多少|相差|差了|一致|相符|吻合|"
    r"match|3-?way|three[- ]way|exceed|over the (?:po|order|purchase order)|over-?(?:invoic|bill)|"
    r"differ|varian|discrepan|mismatch|(?:more|less|higher|lower) than", re.I)
_NAMES_IT = ("PO", "INV")


def _about_one_document(message: str, query: dict) -> bool:
    """The question names a PO or an invoice, or the query is filtered on one (the page's)."""
    if any(p in _NAMES_IT for p, *_ in doc_numbers.find_all(message or "")):
        return True
    entity = REGISTRY.get(query.get("entity") or "")
    for c in query.get("where") or []:
        f = period_words.field_of(entity, c.get("field"))
        if f is not None and f.doc_number in _NAMES_IT and c.get("op") in ("eq", "in"):
            return True
    return False


async def po_match_facts(port, numbers: list[str]) -> list[dict]:
    """Each PO against its invoices and receipts (po_match_view.compare), for
    the POs the caller may see."""
    return [v for v in [await port.ask("po_match", number=n) for n in numbers] if v]


async def _po_match(port, message, query, result) -> None:
    entity = result.get("entity")
    fields = _PO_FIELDS.get(entity)
    if not fields:
        return
    selected = set(query.get("select") or []) | {
        c.get("field") for c in query.get("where") or []}
    if not (_COMPARES_PO.search(message or "")
            or selected & {"three_way_matched", "order.three_way_matched"}):
        # "Has this invoice been paid?" is not a PO comparison.
        return
    if not _about_one_document(message, query):
        return
    numbers = await _numbers(port, query, result, fields)
    if not numbers or len(numbers) > 2:
        return
    views = await po_match_facts(port, numbers)
    if not views:
        return
    _from_code(result, "po_vs_invoices", views)
    said = [assistant_words.po_match_sentences(v) for v in views]
    _say(result, "po_vs_invoices", " ".join(s[0] for s in said), "".join(s[1] for s in said))
    drop: list[str] = []
    if all(v["three_way_matched"] for v in views):
        drop += _NOT_MATCHED
    elif not any(v["three_way_matched"] for v in views):
        drop += _MATCHED
    if all(Decimal(v["difference_pre_tax"]) != 0 or v["lines_not_invoiced"] for v in views):
        drop += _NO_DIFFERENCE
    if all(v["invoices"] for v in views):
        drop += _NO_INVOICE_DATA
    _overrule(result, "po_vs_invoices", drop, opening=True)


# Said over a PO that code found three-way matched (ISS-0036): "3-way match 结果：
# 未匹配 (Not Matched)", "三方匹配…未成功…结果为否定", "未完成匹配（three_way_matched:
# false）", "因为 PO 部分收货所以不通过".
_NOT_MATCHED = [
    r"(未|没有|不|尚未|无法|没能)(能)?(成功)?(完成)?(三单|三方|3-?way)?\s*匹配",
    r"匹配[^。.!?\n]{0,8}(失败|未通过|不通过|没有通过|未成功|没有成功|未完成|为否|否定|不成功)",
    r"(三单|三方|3-?way)[^。.!?\n]{0,12}(失败|未通过|不通过|没有通过|未成功|未完成|为否|否定)",
    r"\bnot\s+(been\s+|yet\s+)?(three[- ]way\s+|3-?way\s+|fully\s+)?matched\b", r"\bunmatched\b",
    r"three_way_matched\W{0,4}(false|否)",
    r"\bmatch\w*\b[^.]{0,30}\b(failed|fails|negative|false|not passed|did not pass)\b",
    r"结果\S{0,4}(为否|否定)",
    # ... and the reason given for the failure that is not one.
    r"^\W*(原因|理由|因为|由于|这是因为)[^。.!?]{0,40}(部分收货|差\S{0,3}\s*\d|差异|数量)",
    r"^\W*(because|this is because|the reason)\b[^.]{0,60}\b(partially received|difference|gap|quantit)"]
# ... and over one that is not.
_MATCHED = [
    r"(三单|三方|3-?way)\s*匹配\S{0,6}(已|成功|通过|完成)(?!.*(未|没|不))",
    r"(已|成功)(经)?(完成|通过)?\S{0,2}(三单|三方|3-?way)\s*匹配",
    r"\b(is|are|was|been|has been)\s+(fully\s+)?(three[- ]way|3-?way)\s+matched\b"]
# Said over a PO with an uninvoiced line or a difference (ISS-0016): "差异为
# 0.00…与采购订单完全匹配".
_NO_DIFFERENCE = [
    r"差异\S{0,4}?\s*(CAD|CA\$|\$)?\s*(?<![\d.,])0(\.00?)?(?![\d])",
    r"完全(匹配|一致|相同|吻合)|没有(任何)?差异|无差异|零差异|差异为零|一模一样",
    r"\bno (difference|variance|discrepancy)\b|\bexact(ly)?\s+match|\bfully matched\b"
    r"|\bmatch(es)? exactly\b|\b(difference|variance)\s+(of|is)\s+(CAD\s*)?0(\.00?)?(?![\d])"]
# Said over a PO whose invoices code found (ISS-0016 before: "没有发票数据").
_NO_INVOICE_DATA = [
    r"(没有|未|不)(包含|显示|返回|提供|查到|找到)?\S{0,8}发票(的)?(数据|信息|记录)",
    r"(没有|未)(找到|查到)\S{0,6}发票(?!号)", r"\bno invoice (data|information|records?)\b",
    r"(请|需要)(您)?提供\S{0,10}发票"]


# ── ISS-0068: an agreement with no Not to Exceed has no ceiling ──────────────

async def _agreement_ceiling(port, message, query, result) -> None:
    if result.get("entity") != "purchase_agreement" or not _detail(result):
        return
    selected = set(query.get("select") or [])
    if not (asks("ceiling", message) or selected & {"not_to_exceed", "remaining_amount"}):
        return
    numbers = await _numbers(port, query, result, ("number",))
    if not numbers or len(numbers) > _MAX_DOCS:
        return
    rows = await agreement_ceiling_facts(port, numbers)
    en, zh = agreement_ceiling_sentences(rows)
    if en:
        _from_code(result, "agreement_ceiling", rows)
        _say(result, "agreement_ceiling", " ".join(en), "".join(zh))


async def agreement_ceiling_facts(port, numbers: list[str]) -> list[dict]:
    return await _rows(port, {
        "entity": "purchase_agreement",
        "select": ["number", "not_to_exceed", "consumed_amount", "remaining_amount", "used_pct", "currency"],
        "where": [{"field": "number", "op": "in", "value": numbers}]})


def agreement_ceiling_sentences(rows: list[dict]) -> tuple[list[str], list[str]]:
    en, zh = [], []
    for r in rows:
        cur = r.get("currency") or ""
        used = _money(r.get("consumed_amount"))
        if r.get("not_to_exceed") is None:
            en.append(f"{r['number']} has no Not to Exceed ceiling, so there is no limit on what "
                      f"is left (consumed so far {cur} {used}, before tax).")
            zh.append(f"{r['number']} 没有设置 Not to Exceed 上限（No ceiling），所以剩余额度不受限制"
                      f"（目前已使用 {cur} {used}，税前）。")
        else:
            pct = r.get("used_pct")
            share_en = f", {pct}% used" if pct is not None else ""
            share_zh = f"，使用率 {pct}%" if pct is not None else ""
            en.append(f"{r['number']}: Not to Exceed {cur} {_money(r['not_to_exceed'])}, consumed "
                      f"{cur} {used}, remaining {cur} {_money(r.get('remaining_amount'))} (before tax){share_en}.")
            zh.append(f"{r['number']}：Not to Exceed 上限 {cur} {_money(r['not_to_exceed'])}，已使用 "
                      f"{cur} {used}，剩余 {cur} {_money(r.get('remaining_amount'))}（税前）{share_zh}。")
    return en, zh


# ── ISS-0021 #5: the year-on-year change, said by code ───────────────────────

def _year_on_year(port, message, query, result) -> None:
    comparison = result.get("comparison")
    if not comparison:
        return
    entity = REGISTRY.get(result.get("entity") or "")
    split = result.get("currency_split")
    now = (result.get("resolved_period") or {})
    before = ((result.get("previous_year") or {}).get("resolved_period") or {})

    def span(p):
        f, t = p.get("from"), p.get("to")
        fmt = text_date
        return f"{fmt(f)} – {fmt(t)}" if f and t else ""
    en, zh = [], []
    for c in comparison:
        label, label_zh = _metric_words(entity, c["metric"])
        cur = (c.get(split) or "") if split else ""
        change = Decimal(c["change"])
        sign = "+" if change > 0 else ""
        pct = f" ({sign}{c['change_pct']}%)" if c.get("change_pct") is not None else \
            " (no figure last year, so no percent)"
        pct_zh = f"（{sign}{c['change_pct']}%）" if c.get("change_pct") is not None else "（去年同期为 0，无法算百分比）"
        is_count = entity and c["metric"] in entity.metrics and entity.metrics[c["metric"]].fn == "count"
        fmt = _qty if is_count else _money
        en.append(f"{label}: {cur} {fmt(c['current'])} this period ({span(now)}) against "
                  f"{cur} {fmt(c['previous_year'])} a year earlier ({span(before)}), a change of "
                  f"{sign}{cur} {fmt(change)}{pct}.".replace("  ", " "))
        zh.append(f"{label_zh}：本期（{span(now)}）{cur} {fmt(c['current'])}，去年同期（{span(before)}）"
                  f"{cur} {fmt(c['previous_year'])}，变化 {sign}{cur} {fmt(change)}{pct_zh}。".replace("  ", " "))
    _say(result, "year_on_year", " ".join(en), "".join(zh))
    drop = [*_CANNOT_COMPARE, *_another_year(now, before),
            *_other_percents(c.get("change_pct") for c in comparison)]
    if reply_language.detect(message) == "Chinese (Simplified)":
        # The English of it, copied or reworded, at the end of a Chinese answer (ISS-0021).
        drop += [rf"^[\s*•\-–—]*{re.escape(_metric_words(entity, c['metric'])[0])}\b" for c in comparison]
    _overrule(result, "year_on_year", drop)
    _dates_said(result)


def _dates_said(result: dict) -> None:
    """The dates are in the code's own sentence: not once more under the reply."""
    result["said_with_this_list"] = [n for n in result.get("said_with_this_list") or []
                                     if n[0] != "period_used"]


_CANNOT_COMPARE = (
    r"(无法|不能|没法|没有办法|无从)(直接)?\S{0,4}(计算|得出|算出|比较|对比|判断|给出)",
    r"\b(cannot|can't|can not|could not|couldn't|unable to)\b[^.]{0,30}\b(calculat|comput|compar|determin|work)")


def _metric_words(entity, name: str) -> tuple[str, str]:
    metric = entity.metrics.get(name) if entity else None
    return (metric.words("en"), metric.words("zh")) if metric is not None else (name, name)


def _other_percents(allowed) -> list[str]:
    """A sentence with a percentage the code did not work out (AST-055): the model's
    own arithmetic, "852.9%" beside the code's 852.8%. "50%" passes for 50.0."""
    forms = set()
    for value in allowed:
        if value is None:
            continue
        d = calc.number(value).copy_abs()
        forms.update({f"{d:f}", f"{d.normalize():f}"})
    alts = "|".join(sorted((re.escape(f) for f in forms), key=len, reverse=True)) or "(?!)"
    return [rf"(?<![\d.,])(?!(?:{alts})\s*[%％])\d[\d,]*(?:\.\d+)?\s*[%％]"]


# ── Two periods compared (AST-055) ───────────────────────────────────────────

def _two_periods(port, message, query, result) -> None:
    """"10 月比 9 月增长了多少": both figures, the change and the formula, by code
    (assistant_chat._compare_two_periods ran both periods)."""
    comparison = result.get("period_comparison")
    if not comparison:
        return
    entity = REGISTRY.get(result.get("entity") or "")
    split = result.get("currency_split")
    later = result.get("resolved_period") or {}
    earlier = (result.get("compared_with") or {}).get("resolved_period") or {}

    def span(p):
        f, t = p.get("from"), p.get("to")
        return f"{text_date(f)} – {text_date(t)}" if f and t else ""
    en, zh = [], []
    for c in comparison:
        label, label_zh = _metric_words(entity, c["metric"])
        cur = (c.get(split) or "") if split else ""
        is_count = bool(entity and c["metric"] in entity.metrics
                        and entity.metrics[c["metric"]].fn in ("count", "count_distinct"))
        fmt = calc.quantity if is_count else calc.money
        formula = calc.change_formula(c["current"], c["earlier"], fmt, cur)
        none_en = "" if c["change_pct"] is not None else " (nothing in the earlier period, so no percent)"
        none_zh = "" if c["change_pct"] is not None else "（前一期为 0，无法算百分比）"
        en.append(f"{label}: {span(earlier)} {cur} {fmt(c['earlier'])}, {span(later)} {cur} "
                  f"{fmt(c['current'])}; change {formula}{none_en}.".replace("  ", " "))
        zh.append(f"{label_zh}：{span(earlier)} {cur} {fmt(c['earlier'])}，{span(later)} {cur} "
                  f"{fmt(c['current'])}；变化 {formula}{none_zh}。".replace("  ", " "))
    _say(result, "two_periods", " ".join(en), "".join(zh))
    _from_code(result, "two_periods", comparison)
    drop = [*_CANNOT_COMPARE, *_another_year(later, earlier),
            *_other_percents(c["change_pct"] for c in comparison)]
    if reply_language.detect(message) == "Chinese (Simplified)":
        drop += [rf"^[\s*•\-–—]*{re.escape(_metric_words(entity, c['metric'])[0])}\b" for c in comparison]
    _overrule(result, "two_periods", drop)
    _dates_said(result)


def with_two_periods(message: str, query: dict) -> dict:
    """A comparison of two periods the planner ran as one total (or grouped by month,
    to subtract itself) gets both periods run and the change worked out by code."""
    period = query.get("period") or {}
    if (period.get("compare_with") or period.get("compare_previous_year") or asks("yoy", message)
            or not period_words.is_comparison(message) or not query.get("metrics")):
        return query
    pair = period_words.two_periods(message, plant_today())
    if pair is None:
        return query
    entity = REGISTRY.get(query.get("entity") or "")
    currencies = {m.currency for m in (entity.metrics.values() if entity else []) if m.currency}
    # Grouped by month or week to put the two side by side: not needed any more.
    group_by = [g for g in query.get("group_by") or [] if ":" not in str(g)]
    if [g for g in group_by if g not in currencies]:
        return query        # "which vendor grew most": not a total, left as planned
    keep = {k: v for k, v in period.items() if k == "field"}
    out = {**{k: v for k, v in query.items() if k not in ("group_by", "order_by", "limit")},
           "period": {**keep, **pair[0], "compare_with": pair[1]}}
    if group_by:
        out["group_by"] = group_by
    return out


# ── Shares of a total (AST-055) ──────────────────────────────────────────────

_SHARE = re.compile(r"占比|比例|比重|百分比|百分之几|占.{0,8}(?:多少|几成|百分)|\bshare\b|percentage|"
                    r"what percent|which percent|\bproportion|% of (?:the )?total", re.I)
_SHARES_SAID = 10


def _shares(port, message, query, result) -> None:
    """"各供应商占采购总额的比例": each group's share of the query's own total, by code."""
    if not _SHARE.search(message or "") or not query.get("group_by") or result.get("comparison") \
            or result.get("period_comparison"):
        return
    entity = REGISTRY.get(result.get("entity") or "")
    totals, rows = result.get("totals"), result.get("rows") or []
    metrics = [k for k in query.get("metrics") or []
               if entity and k in entity.metrics and entity.metrics[k].fn in ("sum", "count")]
    if not entity or not metrics or not rows or totals is None:
        return
    metric = metrics[0]
    split = result.get("currency_split")
    labels = [g for g in query["group_by"] if g != split]
    if not labels:
        return
    by_cur = ({t.get(split): t for t in totals} if isinstance(totals, list)
              else {None: totals})
    is_count = entity.metrics[metric].fn == "count"
    fmt = calc.quantity if is_count else calc.money
    en, zh, facts = [], [], []
    for row in rows[:_SHARES_SAID]:
        cur = row.get(split) if split else None
        total = (by_cur.get(cur) or {}).get(metric)
        pct = calc.percent(row.get(metric), total)
        if pct is None:
            continue
        name = " / ".join(str(row.get(g) if row.get(g) not in (None, "") else "—") for g in labels)
        unit = f"{cur} " if cur and not is_count else ""
        en.append(f"{name} {pct}% ({unit}{fmt(row.get(metric))} ÷ {unit}{fmt(total)})")
        zh.append(f"{name} {pct}%（{unit}{fmt(row.get(metric))} ÷ {unit}{fmt(total)}）")
        facts.append({"group": name, **({split: cur} if split else {}), "share_pct": str(pct)})
    if not facts:
        return
    # The groups listed, together, per currency (AST-066): "the top 10 vendors are
    # 63.2% of the spend".
    together_en, together_zh, together_pcts = [], [], []
    for cur in dict.fromkeys(row.get(split) if split else None for row in rows[:_SHARES_SAID]):
        shown = [row for row in rows[:_SHARES_SAID] if (row.get(split) if split else None) == cur]
        total = (by_cur.get(cur) or {}).get(metric)
        part = sum((calc.number(row.get(metric)) for row in shown), Decimal(0))
        pct = calc.percent(part, total)
        if pct is None or len(shown) < 2:
            continue
        unit = f"{cur} " if cur and not is_count else ""
        together_en.append(f"the {len(shown)} listed together {pct}% ({unit}{fmt(part)} ÷ {unit}{fmt(total)})")
        together_zh.append(f"以上 {len(shown)} 项合计 {pct}%（{unit}{fmt(part)} ÷ {unit}{fmt(total)}）")
        together_pcts.append(pct)
    label, label_zh = _metric_words(entity, metric)
    more_en = f" (first {_SHARES_SAID} shown)" if len(rows) > _SHARES_SAID else ""
    more_zh = f"（只列前 {_SHARES_SAID} 项）" if len(rows) > _SHARES_SAID else ""
    _say(result, "shares", f"Share of the total {label}{more_en}: " + "; ".join(en + together_en) + ".",
         f"占{label_zh}总额的比例{more_zh}：" + "；".join(zh + together_zh) + "。")
    _from_code(result, "shares", facts)
    _overrule(result, "shares", _other_percents([*(f["share_pct"] for f in facts), *together_pcts]),
              first=False)


def _another_year(*periods: dict) -> list[str]:
    """A sentence naming a year none of these periods is in: "去年同期（2024年7月至9月）"
    over a query of 2025 (ISS-0020). Not the year in a document number or an amount."""
    years = {str(p[k])[:4] for p in periods for k in ("from", "to") if p.get(k)}
    if not years:
        return []
    return [rf"(?<![\d,.\-A-Za-z])(?!{'|'.join(sorted(years))})20\d\d(?![\d,]|\.\d|\s*(?:张|个|条|份|笔))"]


# ── ISS-0020: the same period last year, asked alone ─────────────────────────

def _same_period_total(port, message, query, result) -> None:
    """"去年同期的采购额是多少？": the figures and the dates they are of, by code. The
    narrator named another year, or said there had been none."""
    if not period_words.same_period_alone(message) or result.get("comparison"):
        return
    metrics = query.get("metrics") or []
    covered = result.get("resolved_period") or {}
    rows = result.get("rows") or []
    split = result.get("currency_split")
    if not metrics or not covered.get("from") or not covered.get("to") or any(
            g != split for g in query.get("group_by") or []):
        return
    entity = REGISTRY.get(result.get("entity") or "")
    span = f"{text_date(covered['from'])} – {text_date(covered['to'])}"
    en, zh = [], []
    for row in rows:
        cur = (row.get(split) or "") if split else ""
        for name in metrics:
            if row.get(name) is None or name not in (entity.metrics if entity else {}):
                continue
            count = entity.metrics[name].fn in ("count", "count_distinct")
            label, label_zh = _metric_words(entity, name)
            figure = _qty(row[name]) if count else _money(row[name])
            if cur and not count:
                figure = f"{cur} {figure}"
            en.append(f"{label}{f' ({cur})' if cur and count else ''} {figure}")
            zh.append(f"{label_zh}{f'（{cur}）' if cur and count else ''} {figure}")
    if not en:
        en, zh = ["nothing was found"], ["没有符合条件的记录"]
    by = period_words._field_label(entity, covered.get("field"))
    by_zh = period_words._field_label(entity, covered.get("field"), "zh")
    _say(result, "same_period_last_year",
         f"Same period last year ({span}{f', by {by}' if by else ''}): " + "; ".join(en) + ".",
         f"去年同期（{span}{f'，按 {by_zh}' if by_zh else ''}）：" + "；".join(zh) + "。")
    _dates_said(result)
    drop = _another_year(covered)
    if result.get("matched_rows"):
        drop += [r"没有(任何|发生|产生)?\S{0,6}(采购|记录|订单|数据)", r"\bno (purchas|order|record|data|spend)"]
    _overrule(result, "same_period_last_year", drop)


def with_year_on_year(message: str, query: dict) -> dict:
    """A "same period last year" question planned as a plain total gets the
    comparison anyway: the planner left the flag off and the reply was "cannot
    calculate the growth" (ISS-0021 #5). Only a total with a period qualifies.

    Not one already moved back a year: "去年同期的采购额" was moved to 2025 by the
    period words and compared with the year before that, 2024 (ISS-0020)."""
    period = query.get("period") or {}
    if period.get("compare_previous_year") and period.get("shift_years") == -1 \
            and not re.search(r"前年|two years|year before last", message or "", re.I):
        # Both at once, from the planner: the comparison is with the year before already.
        return {**query, "period": {k: v for k, v in period.items() if k != "shift_years"}}
    if (not asks("yoy", message) or period.get("compare_previous_year") or period.get("shift_years")
            or not query.get("metrics") or not (period.get("calendar") or (
                period.get("from") and period.get("to")))):
        return query
    if period_words.same_period_alone(message) and (
            not period_words._WRITTEN_DATE.search(message or "") or _moved_already(message, period)):
        return query
    # The currency is split off anyway; grouping by anything else is not a
    # total any more, and the comparison refuses it.
    entity = REGISTRY.get(query.get("entity") or "")
    currencies = {m.currency for m in (entity.metrics.values() if entity else []) if m.currency}
    if [g for g in query.get("group_by") or [] if g not in currencies]:
        return query
    return {**{k: v for k, v in query.items() if k != "group_by"},
            "period": {**period, "compare_previous_year": True}}


def _moved_already(message: str, period: dict) -> bool:
    """"2026 年 9 月的去年同期": the planner's dates are already those of 2025."""
    if period.get("calendar"):
        return False
    written = [int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", message or "")]
    return int(str(period["from"])[:4]) < (max(written) if written else plant_today().year)


# ── ISS-0020 / ISS-0021: spend is purchase orders ────────────────────────────
#
# "采购额" was a total of purchase requests one time and of purchase orders the next:
# "no purchases in the same period last year" against 190 POs. Decided 2026-11-25: the
# total of purchase orders including tax, by PO creation date, without cancelled,
# rejected and draft orders (what amount_excludes leaves out).

_SPEND = re.compile(
    r"采购额|采购金额|采购总额|采购总金额|采购支出|采购花费|"
    r"\bpurchas(?:e|es|ing)\s+(?:amounts?|values?|spend|spending|totals?|volume)\b|\btotal purchases\b|"
    r"\bamount (?:purchased|of purchases)\b|\bvalue of purchases\b|\bspen[dt]\b|\bspending\b", re.I)
# The question is about another document, or about the budget: as planned.
_SPEND_NOT = re.compile(
    r"请购|采购申请|预算|报销|(?<![A-Za-z])PRs?(?![A-Za-z])|\brequisitions?\b|\bpurchase requests?\b|"
    r"\bbudget|\bexpenses?\b|\bclaims?\b", re.I)
_OTHER_DOCUMENT = {
    "invoice": re.compile(r"发票|账单|开票|已开|\binvoic|\bbill", re.I),
    "payment_application": re.compile(
        r"付|账单|(?<![A-Za-z])PAs?(?![A-Za-z])|\bpaid\b|\bpay", re.I),
    "po_line": re.compile(r"行|物料|零件|料号|\blines?\b|\bitems?\b|\bparts?\b|\bmaterials?\b", re.I),
}
_PRE_TAX = re.compile(r"税前|不含税|未税|\bbefore tax|\bpre-?tax|\bexcl\w* tax|\bwithout tax|\bnet of tax", re.I)
_ORDER_STATE = re.compile(
    r"状态|草稿|取消|拒绝|驳回|批准|审批|关闭|收货|收完|未收|已下单|奶|"
    r"\bstatus\b|\bdrafts?\b|\bcancel|\breject|\bapprov|\bissued\b|\bclosed\b|\breceived\b|\bopen\b|"
    r"\bpending\b|\bmilk\b", re.I)
_ORDER_DATE = re.compile(r"下单日|下单时间|交货|交期|到货|\bplaced\b|\bdeliver|\barriv", re.I)

# metric and field names of each entity, as they are on purchase_order
_AS_ORDER_METRICS = {
    "purchase_request": {"amount": "amount", "count": "count", "avg_amount": "avg_amount"},
    "pr_line": {"value": "amount"}, "po_line": {"value": "amount"},
    "invoice": {"total": "amount", "pre_tax": "amount", "count": "count", "avg_total": "avg_amount"},
    "payment_application": {"amount": "amount", "count": "count", "avg_amount": "avg_amount"}}
_AS_ORDER_FIELDS = {
    "purchase_request": {
        **{f: f for f in ("vendor_name", "currency", "type", "budget_code", "created_at", "title")},
        "submitted_at": "created_at", "approved_at": "created_at",
        # An order has none of these itself; they are on the requisition it came from.
        **{f: f"originating_pr.{f}" for f in ("department_name", "cost_center_name", "project_code",
                                              "requester_full_name")}},
    "pr_line": {**{f"request.{f}": f for f in ("vendor_name", "currency", "type", "budget_code", "created_at")},
                **{f"request.{f}": f"originating_pr.{f}" for f in ("department_name", "cost_center_name",
                                                                     "project_code")}},
    "po_line": {f"order.{f}": f for f in ("vendor_name", "currency", "type", "budget_code", "created_at")},
    "invoice": {"vendor_name": "vendor_name", "currency": "currency", "invoice_date": "created_at",
                "created_at": "created_at"},
    "payment_application": {"vendor_name": "vendor_name", "currency": "currency", "created_at": "created_at",
                            "submitted_at": "created_at", "approved_at": "created_at", "paid_on": "created_at"}}
_STATUS_FIELDS = ("status", "request.status", "order.status")


def asks_spend(message: str, earlier: str | None = None) -> bool:
    """A question about spend: in its own words, or "那上个月呢？" / "去年同期呢？" after
    one (`earlier`, the question before it)."""
    text = message or ""
    if _SPEND_NOT.search(text):
        return False
    if _SPEND.search(text):
        return True
    return bool(earlier and len(text) <= 30 and _SPEND.search(earlier) and not _SPEND_NOT.search(earlier)
                and (period_words.calendar_words(text) or period_words.same_period_last_year(text))
                and not re.search(r"发票|订单|收货|付|供应商|\bPOs?\b|invoice|order|paid|pay|receipt|vendor",
                                  text, re.I))


def with_spend_from_orders(message: str, query: dict, earlier: str | None = None) -> dict:
    """The planned query of a spend question, run on purchase orders. A total planned on
    another document is rewritten; one on purchase requests that cannot be is sent back
    for the one retry (QueryRejected). A question that names requests, the budget or
    one document is left as planned."""
    entity = query.get("entity") or ""
    if not asks_spend(message, earlier) or doc_numbers.find_all(message or ""):
        return query
    if entity == "purchase_order":
        return _order_total(query, message)
    if entity not in _AS_ORDER_METRICS:
        return query
    requests = entity in ("purchase_request", "pr_line")
    if not requests and (_OTHER_DOCUMENT[entity].search(message) or query.get("group_by")):
        return query
    for c in query.get("where") or []:
        f = period_words.field_of(REGISTRY.get(entity), c.get("field"))
        if f is not None and f.doc_number and c.get("op") in ("eq", "in"):
            return query        # the document on the page
    mapped = _as_order_total(query, entity)
    if mapped is not None:
        log.info("assistant | spend planned on %s, run on purchase_order", entity)
        return _order_total(mapped, message)
    if not requests:
        return query
    raise assistant_port.QueryRejected(
        "Spend / purchase amount (采购额) is the total of purchase orders, never of purchase "
        "requests: query purchase_order with metric amount (total including tax), by created_at; "
        "a department or cost centre is originating_pr.department_name / originating_pr.cost_center_name.")


def _as_order_total(query: dict, entity: str) -> dict | None:
    """The same total asked of purchase_order, or None when part of it has no counterpart."""
    metrics, fields = _AS_ORDER_METRICS[entity], _AS_ORDER_FIELDS[entity]

    def field(name):
        base, sep, grain = str(name or "").partition(":")
        return f"{fields[base]}{sep}{grain}" if base in fields else None

    asked = query.get("metrics") or []
    if (not asked or query.get("select") or any(m not in metrics for m in asked)
            or not {metrics[m] for m in asked} & {"amount", "avg_amount"}):
        return None
    out = {"entity": "purchase_order", "metrics": list(dict.fromkeys(metrics[m] for m in asked))}
    if query.get("group_by"):
        groups = [field(g) for g in query["group_by"]]
        if None in groups:
            return None
        out["group_by"] = groups
    where = []
    for c in query.get("where") or []:
        if c.get("field") in _STATUS_FIELDS:
            continue        # a request's own status says nothing about the order
        name = field(c.get("field"))
        if name is None:
            return None
        where.append({**c, "field": name})
    if where:
        out["where"] = where
    if query.get("period"):
        out["period"] = {k: v for k, v in query["period"].items() if k != "field"}
    order = query.get("order_by")
    if order:
        name = metrics.get(order.get("field")) or field(order.get("field"))
        if name is None:
            return None
        out["order_by"] = {**order, "field": name}
    if query.get("limit"):
        out["limit"] = query["limit"]
    return out


def _order_total(query: dict, message: str) -> dict:
    """The total including tax, by creation date, with the statuses an amount leaves out
    left to the query layer — unless the question says otherwise."""
    metrics = query.get("metrics") or []
    if not set(metrics) & {"amount", "subtotal", "avg_amount"}:
        return query
    out = dict(query)
    if "subtotal" in metrics and not _PRE_TAX.search(message or ""):
        out["metrics"] = list(dict.fromkeys("amount" if m == "subtotal" else m for m in metrics))
        order = query.get("order_by")
        if order and order.get("field") == "subtotal":
            out["order_by"] = {**order, "field": "amount"}
    if not _ORDER_STATE.search(message or "") and "status" not in (query.get("group_by") or []):
        kept = [c for c in query.get("where") or [] if c.get("field") != "status"]
        if kept != list(query.get("where") or []):
            out["where"] = kept
    period = query.get("period") or {}
    if period.get("field") and not _ORDER_DATE.search(message or ""):
        out["period"] = {k: v for k, v in period.items() if k != "field"}
    return out if out != query else query


# ── ISS-0454 ⑦: a vendor's contact is its name, email and phone together ─────
#
# "供应商 Boot-Boy Footwear Cleaner 的 … 联系人 … 是什么？" — "no contact information is
# recorded": the query read contact_name, which is empty on that vendor, and not the
# Contact Email Sales@boot-boy.com the vendor page shows.

_CONTACT_FIELDS = ("contact_name", "contact_email", "phone")
_ASKS_CONTACT = re.compile(r"联系|联络|邮箱|电邮|电话|\bcontact|\be-?mail|\bphone", re.I)


def with_vendor_contact(message: str, query: dict) -> dict:
    """A vendor query that reads any of the contact fields, or a question about the
    contact, reads all three (contact name, contact email, phone)."""
    if query.get("entity") != "vendor" or query.get("metrics") or query.get("group_by"):
        return query
    select = list(query.get("select") or [])
    if not select:
        return query        # every field is read already
    if not (set(select) & set(_CONTACT_FIELDS) or _ASKS_CONTACT.search(message or "")):
        return query
    added = [f for f in _CONTACT_FIELDS if f not in select]
    return {**query, "select": select + added} if added else query


# ── ISS-0035 / ISS-0015: "due this month" is not "overdue" ───────────────────

_OVERDUE_ASKED = re.compile(
    r"逾期|过期|超期|拖欠|已到期|已经到期|到期未付|到期了|过了到期|之前|以前|截至|截止|为止|"
    r"\boverdue\b|\bpast[- ]due\b|\blate\b|\bbefore\b|\balready due\b|\bup to\b|\buntil\b|"
    r"\bby (?:the )?(?:end|today|tomorrow|now|\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|"
    r"wed|thu|fri|sat|sun)", re.I)
_UNPAID_ASKED = re.compile(
    r"待付|未付|没付|还没付|要付|应付|需付|需要付|待支付|未支付|"
    r"\bunpaid\b|\bto (?:be )?pa(?:y|id)\b|\bnot (?:yet )?(?:been )?paid\b|\boutstanding\b|\bpayable\b|\bowe", re.I)
_INVOICE_STATE = re.compile(
    r"匹配|异常|审核|复核|部分付|状态|\bmatch|\bexception|\breview|\bpartial|\bstatus", re.I)
_NOT_OWED = ["paid", "cancelled"]


def with_due_period_only(message: str, query: dict) -> dict:
    """"本月到期待付款的发票总额" asks for what is due in the month, not for what is late:
    the planner added `overdue` (due before today), and invoices due later in the month
    were left out (INV-2026-0795, ISS-0035). Dropped when the question names a due period
    and not lateness; paid and cancelled invoices stay out, as `overdue` had it."""
    entity = REGISTRY.get(query.get("entity") or "")
    text = message or ""
    if entity is None or entity.name != "invoice" or _OVERDUE_ASKED.search(text) \
            or period_words.event_field(entity, text) != "due_date":
        return query
    if not (period_words.calendar_words(text) or period_words.is_rolling(text)
            or re.search(r"未来|接下来|今后|下周|下个?月|下季|\bnext\b|\bcoming\b", text, re.I)
            or period_words._WRITTEN_DATE.search(text)):
        return query
    where = list(query.get("where") or [])
    kept = [c for c in where if c.get("field") != "overdue"]
    dropped = len(kept) != len(where)
    if (dropped or _UNPAID_ASKED.search(text)) and not _INVOICE_STATE.search(text):
        # Whichever way the planner wrote "not paid yet", it is the same invoices.
        kept = [c for c in kept if c.get("field") != "status"]
        kept.append({"field": "status", "op": "not_in", "value": list(_NOT_OWED), "because": "unpaid"})
    elif dropped and not any(c.get("field") == "status" for c in kept):
        kept.append({"field": "status", "op": "not_in", "value": list(_NOT_OWED), "because": "unpaid"})
    return query if kept == where else {**query, "where": kept}


# ── ISS-0013 ③: "past its expected delivery" counts only orders that can receive

_DELIVERY_FIELD = {"purchase_order": ("expected_delivery", "status"),
                   "po_line": ("order.expected_delivery", "order.status")}


def receivable_statuses() -> list[str]:
    """PO statuses a goods receipt may be recorded against (GR-P-001): the
    receipt endpoint's own (kept equal by tests/test_assistant_constants.py)."""
    from app.services.assistant_constants import (PHYSICAL_GR_PO_STATUSES,
                                                  SERVICE_GR_PO_STATUSES)
    return sorted(set(PHYSICAL_GR_PO_STATUSES) | set(SERVICE_GR_PO_STATUSES))


def with_receivable_orders_only(query: dict) -> tuple[dict, bool]:
    """"Which POs are past their expected delivery and not fully received?"
    listed a Draft PO first (PO-442-2607-01, ISS-0013): a PO that has not been
    placed is not late. When a query filters on the expected delivery date
    being before a date and names no status to keep, the orders that cannot
    receive goods are left out, and the answer says so."""
    fields = _DELIVERY_FIELD.get(query.get("entity") or "")
    if not fields:
        return query, False
    where = query.get("where") or []
    late = any(c.get("field") == fields[0] and c.get("op") in ("lt", "lte") for c in where)
    named = any(c.get("field") == fields[1] and c.get("op") in ("eq", "in") for c in where)
    if not late or named:
        return query, False
    return {**query, "where": [*where, {
        "field": fields[1], "op": "in", "value": receivable_statuses(),
        "because": "only orders that can still receive goods (GR-P-001)"}]}, True


def say_receivable_only(result: dict) -> None:
    names = {"approved": "Approved (service orders)", "issued": "Issued",
             "partially_received": "Partial Receipt"}
    zh = {"approved": "已批准（服务类）", "issued": "已下单（Issued）",
          "partially_received": "部分收货"}
    statuses = receivable_statuses()
    _say(result, "when_a_receipt_can_be_created",
         "Only orders that can still receive goods are counted ("
         + ", ".join(names.get(s, s) for s in statuses)
         + "); a draft or unapproved PO has not been placed, so it is not late.",
         "只统计还可以收货的订单（" + "、".join(zh.get(s, s) for s in statuses)
         + "）；草稿或尚未审批的 PO 还没有下单，不算逾期未收货。")


# ── ISS-0024: one digit wrong — offer the real number ────────────────────────

def _did_you_mean(port, message, query, result) -> None:
    if result.get("rows"):
        return
    near = result.get("near_misses") or {}
    entity = REGISTRY.get(result.get("entity") or "")
    for field, values in near.items():
        f = entity.fields.get(field) if entity else None
        if f is None or not f.doc_number or not values:
            continue
        typed = next((c.get("value") for c in query.get("where") or []
                      if c.get("field") == field), "")
        shown = ", ".join(values)
        _say(result, "did_you_mean",
             f"Nothing was found under {typed}. Did you mean {shown}?",
             f"没有找到 {typed}。您是不是指 {shown}？")
        return


# ── ISS-0044: a part with no PO lines still exists ───────────────────────────

async def _part_without_orders(port, message, query, result) -> dict | None:
    """po_line filtered by a material code found nothing: say whether the part
    is in the catalog, in code. "Please check the part code" for a part that is
    there read as "it does not exist" (ISS-0044)."""
    if result.get("entity") != "po_line" or result.get("rows") or not _detail(result):
        return None
    codes = [c.get("value") for c in query.get("where") or []
             if c.get("field") in ("material_id", "supplier_item_id")
             and c.get("op") == "eq" and isinstance(c.get("value"), str)]
    if len(codes) != 1:
        return None
    p = await part_facts(port, codes[0].strip())
    if not p:
        return None
    return part_without_orders_reply(p)


async def part_facts(port, code: str) -> dict | None:
    """The catalog entry for this part code, or None."""
    parts = await _rows(port, {
        "entity": "part", "select": ["code", "name", "supplier", "unit_price", "unit"],
        "where": [{"field": "code", "op": "eq", "value": code}]})
    return parts[0] if parts else None


def part_without_orders_reply(p: dict) -> dict:
    return {"_fixed_text": True, "kind": "answer",
            "answer": (f"{p['code']} ({p['name']}) is in the Parts Catalog — supplier "
                       f"{p['supplier']}, catalog price CAD {_money(p['unit_price'])} per "
                       f"{p['unit']} — but no purchase order line carries this code, so there is "
                       f"no purchase price history for it in EPMS."),
            "answer_zh": (f"{p['code']}（{p['name']}）在零件目录（Parts Catalog）中——供应商 "
                          f"{p['supplier']}，目录单价 CAD {_money(p['unit_price'])}/{p['unit']}——"
                          f"但没有任何采购订单行使用这个代码，所以 EPMS 里没有它的采购价格记录。")}


# ── ISS-0021 #6 / ISS-0066: the prepayment cap that applies ──────────────────

async def prepayment_cap_facts(port, names: list[str]) -> dict | None:
    """The prepayment cap that applies to each vendor. None when none of the
    vendors is visible."""
    return await port.ask("prepayment_caps", names=names)


async def _prepayment_cap(port, message, query, result) -> None:
    if result.get("entity") != "vendor" or not _detail(result):
        return
    if not (asks("prepay", message) or "max_prepayment_pct" in (query.get("select") or [])):
        return
    names = await _numbers(port, query, result, ("name",))
    if not names or len(names) > _MAX_DOCS:
        return
    facts = await prepayment_cap_facts(port, names)
    if not facts:
        return
    en, zh = [], []
    for v in facts["vendors"]:
        r = {"name": v["name"]}
        own = v["max_prepayment_pct"]
        cap, source = Decimal(v["effective_cap"]), v["source"]
        if source == "system":
            en.append(f"{r['name']} has no Max Prepayment % of its own, so the system cap in "
                      f"Admin Panel → Prepayment Config applies: {_qty(cap)}%"
                      + (" — it can be prepaid up to that." if cap > 0 else " — it cannot be prepaid."))
            zh.append(f"{r['name']} 没有设置自己的 Max Prepayment %，因此适用系统上限（Admin Panel → "
                      f"Prepayment Config）：{_qty(cap)}%"
                      + ("，可以预付，最多到这个比例。" if cap > 0 else "，不能预付。"))
        else:
            capped = Decimal(str(own)) > Decimal(str(cap))
            en.append(f"{r['name']}: Max Prepayment % {_qty(own)}"
                      + (f", limited to the system cap of {_qty(cap)}%" if capped else "")
                      + (" — it can be prepaid up to that." if cap > 0 else " — it cannot be prepaid."))
            zh.append(f"{r['name']}：Max Prepayment % 为 {_qty(own)}"
                      + (f"，但不能超过系统上限 {_qty(cap)}%" if capped else "")
                      + ("，可以预付，最多到这个比例。" if cap > 0 else "，不能预付。"))
    # What the narrator is handed: the vendors as read (name, own %), as before.
    _from_code(result, "prepayment_cap", {
        "system_cap_pct": facts["system_cap_pct"],
        "vendors": [{"name": v["name"], "max_prepayment_pct": v["max_prepayment_pct"]}
                    for v in facts["vendors"]]})
    _say(result, "prepayment_cap", " ".join(en), "".join(zh))
    from app.services.assistant_constants import (CAN_PREPAY_PATTERNS as _CAN_PREPAY,
                                                  CANNOT_PREPAY_PATTERNS as _CANNOT_PREPAY)
    caps = [Decimal(v["effective_cap"]) for v in facts["vendors"]]
    # "最大预付款百分比为空，这表示没有建立预付款政策" over a 100% system cap (ISS-0066).
    drop = _CANNOT_PREPAY if all(c > 0 for c in caps) else (
        _CAN_PREPAY if all(c == 0 for c in caps) else ())
    _overrule(result, "prepayment_cap", drop, opening=True)


# ── ISS-0059: invoices of paid PAs ───────────────────────────────────────────

async def paid_pa_invoices_facts(port, query: dict) -> dict:
    """The invoices of paid PAs within this query's other filters (a vendor, a
    period — not every invoice): how many show the payment, and of those that do
    not, how many are on prepayment PAs and how many on others. The query's own
    status is left out: filtered on Paid, every row shows paid (ISS-0059)."""
    where = [c for c in query.get("where") or []
             if c.get("field") not in ("pa_payment_shown", "status", "pa_status")]

    # Counted one by one rather than grouped: pa_type is a correlated subquery,
    # which Postgres will not group by.
    async def count(extra):
        rows = await _rows(port, {"entity": "invoice", "metrics": ["count"],
                                       "where": [*where, *extra],
                                       **({"period": query["period"]} if query.get("period") else {})})
        return int((rows[0] if rows else {}).get("count") or 0)
    not_shown = {"field": "pa_payment_shown", "op": "eq", "value": False}
    total = await count([not_shown])
    prepay = await count([not_shown, {"field": "pa_type", "op": "eq", "value": "prepayment"}])
    shown = await count([{"field": "pa_payment_shown", "op": "eq", "value": True}])
    return {"prepayment": prepay, "other": total - prepay, "shown": shown}


async def _paid_pa_invoices(port, message, query, result) -> None:
    if result.get("entity") != "invoice":
        return
    used = {c.get("field") for c in query.get("where") or []} | set(query.get("select") or [])
    if "pa_payment_shown" not in used:
        return
    by_kind = await paid_pa_invoices_facts(port, query)
    prepay, regular, shown = by_kind["prepayment"], by_kind["other"], by_kind["shown"]
    missing = prepay + regular
    _from_code(result, "invoices_by_pa_kind", by_kind)
    _overrule(result, "paid_pa_invoice_status", ())     # the conclusion, first
    _say(result, "paid_pa_invoice_status",
         f"Of the {shown + missing} invoices on Processed PAs here, {shown} show the payment and "
         f"{missing} do not: {regular} should be Paid, and {prepay}, on Prepayment PAs, should be "
         f"Partially Paid (PAY-005).",
         f"这里 Processed 的 PA 上共有 {shown + missing} 张发票：{shown} 张已显示付款，{missing} 张没有显示，"
         f"其中 {regular} 张应为 Paid，{prepay} 张在 Prepayment PA 上、应为 Partially Paid（PAY-005）。")
    if missing:
        # "是的，已付款 PA 对应的发票都显示为 Paid" over 207 that do not (ISS-0059).
        _overrule(result, "paid_pa_invoice_status", [
            r"(都|全部|均)(已经?)?\S{0,4}(显示|标记|标|为|是|变)\S{0,4}\s*(paid|已付|已支付)",
            r"(都|全部|均|所有)[^。\n]{0,40}(为|=|是)\s*true",
            r"\ball\b[^.]{0,40}\b(show|shown|marked|are|display)\w*\b[^.]{0,15}\b(paid|true)\b"],
            opening=bool(re.search(r"是否|都|全部|\ball\b|\bwhether\b", message or "", re.I)))
    if prepay == 0:
        # "没有将它们标记为部分已付，这可能是数据不一致" (ISS-0059): none is on a
        # prepayment PA, so not one of them should be Partially Paid.
        _overrule(result, "paid_pa_invoice_status", [
            r"^(?=.*(部分已?付|部分付款|部分支付|partially[ _-]?paid))"
            r"(?=.*(不一致|异常|没有|未|不是|inconsisten|\bnot\b|n't|mismatch|wrong))"], first=False)


# ── ISS-0013 ①: Issued is not "the vendor has it" ────────────────────────────

async def _how_it_was_placed(port, message, query, result) -> None:
    if result.get("entity") != "purchase_order" or not _detail(result):
        return
    if not asks_about_placing(message):
        return
    numbers = await _numbers(port, query, result, ("number",))
    if not numbers or len(numbers) > _MAX_DOCS:
        return
    await say_how_placed(port, numbers, result)


# "PO-079-2605-03 已经发给供应商了吗？", "供应商收到了吗？", "下单了吗？", "has the vendor
# received it?" (ISS-0013: the English "sent" was recognised and the Chinese was not,
# so the narrator said "已经发给供应商 …了" once and "还没有发给供应商" the next time).
_ASKS_IF_SENT = re.compile(
    r"(?:发|寄|送|传)(?:送|出|过|达)?(?:给|到|至)?了?\s*(?:供应商|厂商|厂家|卖家|对方|vendor|supplier)"
    r"|通知了\s*(?:供应商|厂商|厂家|对方)|通知过?(?:供应商|厂商|厂家|对方)了"
    r"|(?:供应商|厂商|厂家|卖家|对方)[^，。,.；;？?]{0,6}(?:收到|接到|拿到|看到)"
    r"|(?<!能)(?<!以)(?<!再)(?<!先)下(?:过)?单了?\s*(?:吗|么|没有?(?=\s*(?:[？?。.]|$)))"
    r"|(?:有没有|是否|是不是)\s*(?:已经?)?(?:向供应商)?下(?:过|了)?单"
    r"|\bsent\s+(?:out\s+)?to\s+(?:the\s+|its\s+)?(?:vendor|supplier)"
    r"|\b(?:vendor|supplier)\b[^.?]{0,20}\b(?:receiv|got\b|gotten|acknowledg)"
    r"|\breach(?:ed)?\s+the\s+(?:vendor|supplier)", re.I)
# ... of something else than the order.
_NOT_THE_ORDER = re.compile(
    r"汇款|付款|款项|收款|贷项|发票|退款|退货|样品|货|"
    r"\bremittance|\bpayment|\bpaid\b|\bcredits?\b|\binvoice|\brefund|\bgoods\b|\bmoney\b|\bsamples?\b",
    re.I)


# ... or whether it would be, could be, why it was not: a rule or a reason, not the record.
_MAY_BE_SENT = re.compile(
    r"(?:会|能|可以|可否|应该|需要|自动|怎么|怎样|如何|为什么|为何)[^，。,.；;？?]{0,8}(?:发|寄|送|传|下单|收到)"
    r"|\b(?:will|can|could|should|does|do|how|why|automatically)\b[^.?]{0,30}\b(?:send|sent|receive|get)\b", re.I)


# A polite way in to the question, not part of it: "can you tell me if it was sent"
# asks of the record, as "能帮我看看已经发给供应商了吗" does (found 26/11).
_ASKING_FOR_HELP = re.compile(
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?(?:tell|check|confirm|see|look|let)\b(?:\s+me)?"
    r"|\bdo\s+you\s+know\b"
    r"|(?:能不能|可不可以|能否|可否|能|可以|麻烦)?\s*(?:请|帮我|帮忙|给我)\s*(?:查|看|确认|告诉)"
    r"(?:一下|一查|看|查|我)?", re.I)


def asks_if_sent(message: str) -> bool:
    """Whether the question is if the vendor was sent, or has, the order."""
    text = message or ""
    return (bool(_ASKS_IF_SENT.search(text)) and not _NOT_THE_ORDER.search(text)
            and not _MAY_BE_SENT.search(_ASKING_FOR_HELP.sub(" ", text)))


def asks_about_placing(message: str) -> bool:
    # 收到 / 邮件 alone is as often about the goods or an invoice.
    return bool(_ASKS_IF_SENT.search(message or "")) or (
        asks("sent", message) and not _NOT_THE_ORDER.search(message or ""))


# PO statuses before the order goes out: with no placement record, one of these was
# not placed. Any other without one is a PO EPMS has no record of placing — carried
# over, fully received, closed — and neither sent nor not sent can be said of it.
_NOT_PLACED_STATUSES = ("draft", "submitted", "in_review", "pending_approval", "nc_pending",
                        "approved", "returned", "rejected")


def not_placed(status: str | None, method: str | None, placed_at=None) -> bool:
    return not method and not placed_at and status in _NOT_PLACED_STATUSES


# "是的，已经发给供应商了" over a PO EPMS only records as Issued (ISS-0013 ①).
_SENT_TO_VENDOR = (
    r"(已经?|已)(经)?(发|发送|寄|送|传|邮寄|转)(给|到|至|达)(了)?\S{0,4}(供应商|厂商|厂家|对方|vendor|supplier)",
    r"(供应商|厂商|厂家|对方)\S{0,4}(已经?|已)(经)?(收到|接收|确认|签收|拿到|收悉)",
    r"(已经?|已)(经)?(送达|发出|寄出)", r"送达(了)?供应商",
    r"\b(has|have|was|were|been)\s+(already\s+)?(sent|delivered|emailed|transmitted|issued|forwarded)"
    r"\s+to\s+the\s+(vendor|supplier)",
    r"\b(vendor|supplier)\s+(has\s+|have\s+)?(already\s+)?(received|got|acknowledged|confirmed)\b")
# ... and its opposite, "还没有发给供应商", over one that was placed, or of which EPMS
# has no placement record at all (ISS-0013, 12/11).
_NOT_SENT_TO_VENDOR = (
    r"(还没有?|没有|尚未|并未|未)(被)?(发|发送|寄|送|传)(给|到|至|出)(了)?\S{0,4}(供应商|厂商|厂家|对方|vendor|supplier)",
    r"(供应商|厂商|厂家|对方)\S{0,4}(还没有?|没有|尚未|并未|未)(收到|接收|确认|签收|拿到)",
    r"(还没有?|没有|尚未|并未|未)(向供应商|给供应商)?下(过)?单",
    r"\b(not|n't|never)\s+(yet\s+)?(been\s+)?(sent|delivered|emailed|transmitted|issued|forwarded)"
    r"\s+to\s+the\s+(vendor|supplier)",
    r"\b(vendor|supplier)\s+(has|have)(\s+not|n't)\s+(yet\s+)?(received|got|acknowledged|confirmed)\b",
    r"\b(not|n't)\s+(yet\s+)?(been\s+)?placed\b")


def _sent_to(vendors) -> list[str]:
    """The same said with the vendor's name in place of the word: "已经发给 Raise
    The Standard 了"."""
    out = []
    for v in {v for v in vendors if v}:
        name = re.escape(v)
        out += [r"已经?(经)?(发|发送|寄|送|传)(给|到|至)(了)?\s*" + name,
                r"\b(sent|emailed|delivered|issued|forwarded)\s+to\s+" + name,
                name + r"\s*(已经?|已)(经)?(收到|接收|签收)", name + r"\s+(has\s+)?(already\s+)?received\b"]
    return out


def _not_sent_to(vendors) -> list[str]:
    return [r"(还没有?|没有|尚未|并未|未)(被)?(发|发送|寄|送|传)(给|到|至)\s*" + re.escape(v)
            for v in {v for v in vendors if v}]


async def say_how_placed(port, numbers: list[str], result: dict) -> None:
    """How each PO was placed, said first; a sentence saying the vendor has
    it is taken out — EPMS records at most that an email was sent — and so is one
    saying it was not sent, unless the order was not placed."""
    rows = await how_placed_facts(port, numbers)
    en, zh = how_placed_sentences(rows)
    if en:
        _say(result, "issued_is_not_received", " ".join(en), "".join(zh))
        vendors = [r.get("vendor_name") for r in rows]
        drop = [*_SENT_TO_VENDOR, *_sent_to(vendors)]
        if not any(not_placed(r.get("status"), r.get("place_order_method"), r.get("placed_at"))
                   for r in rows):
            drop += [*_NOT_SENT_TO_VENDOR, *_not_sent_to(vendors)]
        _overrule(result, "issued_is_not_received", drop, opening=True)


async def how_placed_facts(port, numbers: list[str]) -> list[dict]:
    """Status, how and when each PO was placed, and to which email."""
    return await _rows(port, {
        "entity": "purchase_order",
        "select": ["number", "status", "place_order_method", "place_order_email_to", "placed_at",
                   "vendor_name", "vendor_email_failed_at", "vendor_email_error"],
        "where": [{"field": "number", "op": "in", "value": numbers}]})


def how_placed_sentences(rows: list[dict]) -> tuple[list[str], list[str]]:
    en, zh = [], []
    for r in rows:
        when = text_date(r.get("placed_at"))
        method = r.get("place_order_method")
        if method == "email" and r.get("vendor_email_failed_at"):
            en_, zh_ = email_not_sent_sentences(
                r["number"], r.get("place_order_email_to"), r.get("vendor_email_failed_at"),
                r.get("vendor_email_error"))
            en.append(en_)
            zh.append(zh_)
        elif method == "email":
            to = r.get("place_order_email_to") or "the vendor"
            en.append(f"{r['number']}: EPMS records that the order email was sent to {to}"
                      f"{' on ' + when if when else ''}; it does not record that the vendor "
                      f"received or read it.")
            zh.append(f"{r['number']}：EPMS 记录的是订单邮件已于{when + ' ' if when else ''}发送到 "
                      f"{to}，并不记录供应商是否收到或已读。")
        elif method == "online":
            en.append(f"{r['number']}: placed online{' on ' + when if when else ''} and confirmed "
                      f"in EPMS; no email was sent from EPMS.")
            zh.append(f"{r['number']}：{when + ' ' if when else ''}在线下单并在 EPMS 确认，"
                      f"EPMS 没有发送邮件。")
        elif method == "nc" and r.get("status") == "issued":
            en.append(f"{r['number']}: status issued means the order was placed (in NC); EPMS has "
                      f"no record of it being sent to or received by the vendor.")
            zh.append(f"{r['number']}：状态为已下单（Issued）只表示订单已下达（在 NC 下单），"
                      f"EPMS 没有发送给供应商或供应商已收到的记录。")
        elif method == "nc":
            label = _po_status(r.get("status"))
            en.append(f"{r['number']} ({label}) was placed in NC; EPMS has no record of it being "
                      f"sent to or received by the vendor.")
            zh.append(f"{r['number']}（{label}）是在 NC 下单的，EPMS 没有发送给供应商或供应商已收到的记录。")
        elif not_placed(r.get("status"), method, r.get("placed_at")):
            en.append(f"{r['number']} has not been placed with the vendor yet.")
            zh.append(f"{r['number']} 还没有向供应商下单。")
        else:
            said = no_placement_record(r["number"], r.get("status"))
            en.append(said[0])
            zh.append(said[1])
    return en, zh


def email_not_sent_sentences(number: str, to: str | None, failed_at, error: str | None
                             ) -> tuple[str, str]:
    """An email order whose email EPMS could not send and that was not resent
    since (vendor_email_failed_at set; ISS-0386 / ISS-0438). The order is placed
    all the same (PT-005); the PO page shows "Email to vendor not sent" and a
    Resend Email button. Never "was sent"."""
    when = text_date(failed_at)
    to_en = to or "the vendor"
    to_zh = to or "供应商"
    why_en = f" ({error})" if error else ""
    why_zh = f"（原因：{error}）" if error else ""
    return (f"{number}: the order is placed, but the order email to {to_en} could not be sent"
            f"{' on ' + when if when else ''}{why_en}, and it has not been resent. The vendor "
            f"has not received this order from EPMS; use Resend Email on the PO, or send it "
            f"yourself.",
            f"{number}：订单已下达，但{when + ' ' if when else ''}发给 {to_zh} 的订单邮件没有发出去"
            f"{why_zh}，之后也没有重发成功。供应商没有从 EPMS 收到这张订单；"
            f"可以在采购单上点 Resend Email 重发，或自己发给供应商。")


def _po_status(status: str | None) -> str:
    return assistant_constants.status_label("po", status) or "—"


def no_placement_record(number: str, status: str | None) -> tuple[str, str]:
    """A PO EPMS has no placement record of. Whether it was sent cannot be said
    either way: "还没有向供应商下单" of a fully received PO was wrong (ISS-0013)."""
    label = _po_status(status)
    return (f"{number} (status {label}) has no EPMS placement record — no method, recipient "
            f"or send time was recorded for it (for example an order carried over from the "
            f"old system) — so EPMS cannot say whether it was sent to the vendor.",
            f"{number}（状态 {label}）在 EPMS 里没有下单记录——没有记录下单方式、收件人或发送时间"
            f"（例如从旧系统迁移过来的订单），所以无法判断是否已经发给供应商。")


# ── ISS-0013 / ISS-0066: the document chain says neither without a record ────

async def check_chain(port, chain: dict, message: str, result: dict) -> dict:
    """What a document-chain answer must not leave to the narrator: the chain has
    no placement record and no remittance log in it, and it wrote both, either
    way. Returns what Finance's log says per paid PA ("sent", "failed", "none"),
    read only when it is needed; a PA that is not in it is not known."""
    pos = [b["purchase_order"] for b in chain.get("orders") or []
           if (b.get("purchase_order") or {}).get("number")]
    if pos and asks_if_sent(message):
        await say_how_placed(port, [p["number"] for p in pos[:_MAX_DOCS]], result)
    elif pos:
        _overrule(result, "no_placement_record",
                  [_SENT_TO_VENDOR[0], _SENT_TO_VENDOR[1], *_SENT_TO_VENDOR[-2:],
                   *_sent_to(p.get("vendor") for p in pos)], first=False)
    layers = [b.get("payment_applications") or {} for key in ("orders", "agreements")
              for b in chain.get(key) or []]
    pas = list(dict.fromkeys(p["number"] for layer in layers for p in layer.get("items") or []))
    paid = list(dict.fromkeys(p["number"] for layer in layers for p in layer.get("items") or []
                              if p.get("payment") == "paid"))
    asked = asks("remittance", message) or bool(_ACCOUNT_ASKED.search(message))
    if asked and (paid or pas):
        try:
            await say_payment(port, (paid or pas)[:3], message, result)
        except Exception:  # noqa: BLE001 — the chain is still an answer
            log.info("answer_facts | payments of the chain not readable", exc_info=True)
            _say(result, "pa_payment",
                 "Finance's payment records could not be read just now, so the account and whether "
                 "a remittance advice was sent cannot be said.",
                 "Finance 的付款记录现在读不到，所以付款账户和汇款通知有没有发送都不能说。")
    elif asks("remittance", message) and any(layer.get("not_visible") for layer in layers):
        _say(result, "pa_payment",
             "You cannot see this purchase's payment applications (they need View PA), so it "
             "cannot be said here whether a remittance advice was sent.",
             "你没有权限查看这笔采购的付款申请（需要 View PA），所以这里不能说汇款通知有没有发送。")
        _overrule(result, "pa_payment", [*_REMITTANCE_SENT, *_NO_REMITTANCE_SENT], opening=True)
    if not paid:
        return {}
    states: dict[str, str] = {}
    if len(paid) <= _MAX_DOCS and (asked or _next_is_asked(message)):
        read = {f["pa_number"]: f for f in (result.get("from_code") or {}).get("payment") or []}
        for number in paid:
            try:
                f = read.get(number) or await payment_facts(port, number)
            except Exception:  # noqa: BLE001 — not read is not known, never an error here
                log.info("answer_facts | payment of %s not readable", number, exc_info=True)
                f = None
            states[number] = remittance_state(f) if f else "unknown"
    known = set(states.values()) if len(states) == len(paid) else {"unknown"}
    if not (asked and "pa_payment" in (result.get("overruled_by_code") or {})):
        _overrule(result, "no_remittance_record", _remittance_drops(known), first=False)
    return states


_NOTHING_MORE = (
    r"(无需|不需要|不用|无须)(再|进一步|任何|其他|更多)*\S{0,4}(操作|处理|步骤|动作)",
    r"(没有|无)(其他|更多|任何|进一步)?(的)?(后续|下一步)(的)?(步骤|操作|事项|任务)",
    r"\bno (further|more|other|additional) (action|step|approval)s?\b",
    r"\bnothing (more|else|further)\b[^.]{0,20}\b(needed|required|to do|to be done)\b")
# 建 / 创建 a payment application as the next thing, on an order whose prepayment is
# what is settled (PP-008).
_CREATE_A_PA = (
    r"(需要|需|应|应该|请|可以|下一步|接下来|等待)\S{0,12}(创建|新建|建立?|提交|发起)\S{0,6}(付款申请|PA(?!-))",
    r"\b(needs? to|should|must|can now|next)\b[^.]{0,40}\b(creat\w+|rais\w+|submit\w*)\b[^.]{0,20}"
    r"\b(payment application|PA)\b(?!-)")


def say_more_is_to_come(chain: dict, result: dict) -> None:
    """"无需进一步操作" over a purchase with someone still to act (ISS-0030), and
    "create a payment application" over a prepaid one, are taken out."""
    drop = list(_NOTHING_MORE)
    if any(b.get("prepayment") for b in chain.get("orders") or []):
        drop += _CREATE_A_PA
    _overrule(result, "more_is_to_come", drop, first=False)


def _next_is_asked(message: str) -> bool:
    from app.services import next_step

    return next_step.asks_progress(message)


# ── ISS-0043 / ISS-0066: when a PA was paid, from which account, remittance ──

async def _pa_payment(port, message, query, result) -> None:
    # A payments query answers "was the remittance sent" as often (ISS-0066) —
    # only that: what it found is the payments themselves.
    entity = result.get("entity")
    if entity not in ("payment_application", "payment_record") or not _detail(result):
        return
    if not asks("payment", message) or (entity == "payment_record"
                                        and not asks("remittance", message)):
        return
    numbers = await _numbers(port, query, result, ("pa_number",))
    if not numbers or len(numbers) > 3:
        return
    await say_payment(port, numbers, message, result)


async def say_payment(port, numbers: list[str], message: str, result: dict) -> None:
    """When each PA was paid, from which account, and its remittance advice,
    said first; the narrator's sentences that deny what was read go."""
    facts = await payments_facts(port, numbers)
    if not facts:
        return
    _from_code(result, "payment", facts)
    remittance = asks("remittance", message)
    account = not remittance or bool(_PAYMENT_ASKED.search(message))
    said = [payment_sentences(f, remittance=remittance, account=account) for f in facts]
    _say(result, "pa_payment", " ".join(s[0] for s in said), "".join(s[1] for s in said))
    paid = [f for f in facts if f["status"] in ("processed", "paid")]
    drop: list[str] = []
    if len(paid) == len(facts):
        drop += _NO_PAY_DATE
        # The account was read, or code says it needs View Finance (ISS-0043:
        # "数据中没有" three times).
        if all(f.get("finance") == "needs_view_finance" or any(
                p.get("bank_account.name") or p.get("bank_account.account_masked")
                for p in f.get("payments") or []) for f in facts):
            drop += _NO_ACCOUNT
    elif not paid:
        drop += _PAID
    if remittance:
        # ISS-0066: "是的，汇款通知已经发给供应商了" from the payment alone, and "尚未发给
        # 供应商" over one Finance shows as Sent. Not read: neither may stand.
        states = {remittance_state(f) for f in facts}
        drop += _remittance_drops(states)
        if states != {"sent"}:
            drop += _ANY_SENT
        if not states <= {"none", "failed"}:
            drop += _ANY_NOT_SENT
    _overrule(result, "pa_payment", drop, opening=remittance)


# More than the remittance advice is asked about a payment.
_PAYMENT_ASKED = re.compile(
    r"账户|账号|银行|多少|金额|付款方式|什么时候付|何时付|几时付|哪天付|付款(?:时间|日期)|实付|"
    r"\baccount|\bbank\b|how much|\bamount|\bmethod|\bwhen was .{0,30}\bpaid\b|\bpayment date", re.I)
_ACCOUNT_ASKED = re.compile(r"账户|账号|银行|\baccount\b|\bbank\b", re.I)


def remittance_state(f: dict) -> str:
    """What Finance's log says of a PA's remittance advice: "sent", "failed", "none" —
    or "unknown": it needs View Finance, or could not be read. A PA not paid has none."""
    if f["status"] not in ("processed", "paid"):
        return "none"
    log_rows = f.get("remittance")
    if f.get("finance") == "needs_view_finance" or log_rows is None:
        return "unknown"
    sent = [s for s in log_rows if s["status"] == "sent"]
    if sent and len(f.get("payments") or []) > 1 and len(sent) == 1:
        return "unknown"        # paid in parts: which of them it covers is not in the log row
    return "sent" if sent else "failed" if log_rows else "none"


def _remittance_drops(states: set) -> list[str]:
    """The sentences about the remittance advice that cannot stand next to these."""
    if states == {"sent"}:
        return list(_NO_REMITTANCE_SENT)
    if states <= {"none", "failed"}:
        return list(_REMITTANCE_SENT)
    return [*_REMITTANCE_SENT, *_NO_REMITTANCE_SENT]


_NO_PAY_DATE = [
    r"(没有|未|不)(包含|显示|提供|记录|返回)\S{0,8}(付款|支付)(时间|日期)",
    r"(付款|支付)(时间|日期)\S{0,8}(不可用|不详|没有|未(包含|显示|提供|记录))",
    r"没有找到\S{0,25}(付款|支付)", r"\b(no|not|n't)\b[^.]{0,30}\b(payment|paid) (date|time)\b"]
_NO_ACCOUNT = [
    r"(没有|未|不|无)(包含|显示|提供|记录|返回|列出)?\S{0,10}(账户|账号|银行)",
    r"(账户|账号)\S{0,10}(不可用|无法|不详|不明|未知|没有|未(包含|显示|提供|记录))",
    r"\b(no|not|n't)\b[^.]{0,40}\b(account|bank)\b",
    r"\b(account|bank)\b[^.]{0,30}\b(not (available|included|shown|recorded|known)|unavailable|unknown)\b"]
_REMITTANCE_SENT = [
    r"汇款(通知|单)?\S{0,8}(已经?|已)(经)?(被)?(发|发送|寄|送)", r"(已经?|已)(经)?(发|发送)\S{0,6}汇款",
    r"\bremittance\b[^.]{0,40}\b(has been|was|been|were)\s+(already\s+)?(sent|emailed|delivered)\b",
    r"(?<!not )(?<!n't )\b(sent|emailed)\b[^.]{0,20}\bremittance\b"]
_NO_REMITTANCE_SENT = [
    r"汇款(通知|单)?\S{0,8}(没有|未|尚未|还没)(有)?(被)?(发|发送|寄|送)",
    r"(没有|未|尚未|还没)(有)?(发|发送)\S{0,6}汇款", r"汇款(通知|单)?\S{0,4}(待发|未发)",
    r"\bno remittance\b",
    r"\bremittance\b[^.]{0,40}\b(not|n't)\s+(yet\s+)?(been\s+)?(sent|emailed)\b",
    r"\b(not|n't)\s+(yet\s+)?(been\s+)?(sent|emailed)\b[^.]{0,20}\bremittance\b"]
# The same without the word, in the answer to a question about the advice.
_ANY_SENT = [
    r"(?<![未没])(已经?|已)(经)?(被)?(发|发送|寄|送)(给|到|至|出|达)?(了)?",
    r"(?<!not )\b(has|have|was|were)\s+(already\s+)?(been\s+)?(sent|emailed|delivered)\b"]
_ANY_NOT_SENT = [
    r"(还没有?|没有|尚未|并未|未)(被)?(发|发送|寄)(给|到|至|出)?",
    r"\b(not|n't)\s+(yet\s+)?(been\s+)?(sent|emailed|delivered)\b"]
_PAID = [r"(?<![未没])已经?(付款|支付|付清)", r"\b(was|has been|have been)\s+paid\b"]


async def payments_facts(port, numbers: list[str]) -> list[dict]:
    """payment_facts for each PA the caller may see, in the order asked."""
    facts = [await payment_facts(port, n) for n in numbers]
    return [f for f in facts if f]


async def payment_facts(port, pa_number: str) -> dict | None:
    """A PA's payment; None when the caller cannot see the PA. The PA itself is
    EPMS's, what was paid and the remittance advice are Finance's — each under its
    own permission (View PA, View Finance)."""
    out = await port.ask("payment", number=pa_number)
    if out is None or out["status"] not in ("processed", "paid"):
        return out
    finance = await port.ask("payment_records", number=out["pa_number"])
    if finance.get("denied"):
        return {**out, "finance": "needs_view_finance"}
    return {**out, **finance}


def _dmy(iso: str | None) -> str:
    # Name kept for its callers; the format is the on-screen one (UI-DATE-002).
    return text_datetime(iso)


def payment_sentences(f: dict, remittance: bool = True, account: bool = True) -> tuple[str, str]:
    """When a PA was paid, from which account (`account`) and what Finance's log says
    of its remittance advice (`remittance`)."""
    n = f["pa_number"]
    if f["status"] not in ("processed", "paid"):
        return (f"{n} has not been paid yet (status {f['status']})"
                + (", so no remittance advice has been sent for it." if remittance else "."),
                f"{n} 尚未付款（状态 {f['status']}）" + ("，所以还没有汇款通知。" if remittance else "。"))
    en = [f"{n} was paid on {_dmy(f['paid_on'])}."]
    zh = [f"{n} 已于 {_dmy(f['paid_on'])} 付款。"]
    if f.get("finance") == "needs_view_finance":
        en.append("The funding account and the remittance advice are on Finance's payment "
                  "record, which needs View Finance access — ask Finance.")
        zh.append("付款账户和汇款通知记录在 Finance 的付款记录里，需要 View Finance 权限才能查看，请联系财务。")
        if remittance:
            en.append("So it cannot be said here whether the remittance advice was sent.")
            zh.append("所以这里不能说汇款通知有没有发送。")
        return " ".join(en), "".join(zh)
    for p in (f.get("payments") or []) if account else ():
        account_name = " ".join(x for x in (p.get("bank_account.name"), p.get("bank_account.account_masked")) if x)
        credit = Decimal(p.get("credit_applied") or 0)
        en.append(f"Paid from {account_name or 'an account not recorded'} ({p.get('payment_method') or ''}), "
                  f"{p.get('currency') or ''} {_money(p.get('amount'))}"
                  + (f" after {p.get('currency') or ''} {_money(credit)} of vendor credits" if credit else "") + ".")
        zh.append(f"付款账户：{account_name or '未记录'}（{p.get('payment_method') or ''}），实付 "
                  f"{p.get('currency') or ''} {_money(p.get('amount'))}"
                  + (f"（已扣除供应商贷项 {p.get('currency') or ''} {_money(credit)}）" if credit else "") + "。")
    if remittance:
        sent = f.get("remittance")
        if sent is None:
            en.append("Whether the remittance advice was sent cannot be read here.")
            zh.append("这里读不到汇款通知是否已发送。")
        elif not sent:
            en.append("No remittance advice has been sent for this payment: Finance's log has none "
                      "(Finance sends it by hand).")
            zh.append("这笔付款还没有发送汇款通知：Finance 的汇款通知记录里没有（汇款通知由财务手动发送）。")
        else:
            # One per send: a payment made in parts has several, and one advice
            # can cover several payments of the PA (once, not once each).
            for s in [s for i, s in enumerate(sent) if s not in sent[:i]]:
                if s["status"] == "sent":
                    en.append(f"Remittance advice sent to {s['email']} on {_dmy(s['sent_at'])}.")
                    zh.append(f"汇款通知已于 {_dmy(s['sent_at'])} 发送到 {s['email']}。")
                else:
                    en.append(f"Remittance advice to {s['email']} failed: {s.get('error') or s['status']}.")
                    zh.append(f"发送到 {s['email']} 的汇款通知失败：{s.get('error') or s['status']}。")
    return " ".join(en), "".join(zh)


# ── ISS-0015 ①: who requested the purchase behind an invoice ─────────────────

async def _invoice_requester(port, message, query, result) -> None:
    if result.get("entity") != "invoice" or not _detail(result):
        return
    if not asks("requester", message):
        return
    numbers = await _numbers(port, query, result, ("internal_ref",))
    if not numbers or len(numbers) > 3:
        return
    rows = await invoice_requester_facts(port, numbers)
    en, zh = invoice_requester_sentences(rows)
    if en:
        _say(result, "invoice_requester", " ".join(en), "".join(zh))
        # The conclusion; the narrator's own name for the requester (a name from the PR
        # title, "Kristupas") and "look in NC" go (ISS-0015). Said first since the PO check
        # no longer opens this reply (ISS-0035).
        names = [r.get("order.originating_pr.requester_full_name") for r in rows]
        drop = [r"NC\s*(系统|里|中)?\S{0,4}(查|查看|确认)|请\s*(到|去|在)?\s*\S{0,3}\s*NC|\b(check|look)\b[^.]{0,20}\bNC\b"]
        if all(names):
            drop.append(r"^(?!.*(" + "|".join(re.escape(n) for n in names) + r")).*((?<!付款)申请|requester|requested|raised)")
        _overrule(result, "invoice_requester", drop)


async def invoice_requester_facts(port, numbers: list[str]) -> list[dict]:
    """Each invoice's PO, the PR behind it and that PR's requester."""
    return await _rows(port, {
        "entity": "invoice",
        "select": ["internal_ref", "po_number", "order.pr_number",
                   "order.originating_pr.requester_full_name"],
        "where": [{"field": "internal_ref", "op": "in", "value": numbers}]})


def invoice_requester_sentences(rows: list[dict]) -> tuple[list[str], list[str]]:
    en, zh = [], []
    for r in rows:
        who, pr = r.get("order.originating_pr.requester_full_name"), r.get("order.pr_number")
        if who and pr:
            en.append(f"{r['internal_ref']} bills {r['po_number']}, raised from {pr}; the "
                      f"requester on {pr} is {who}.")
            zh.append(f"{r['internal_ref']} 对应 {r['po_number']}，来自请购单 {pr}；{pr} 的申请人"
                      f"（Requester）是 {who}。")
        elif r.get("po_number") and not pr:
            en.append(f"{r['internal_ref']} bills {r['po_number']}, which has no EPMS purchase "
                      f"request behind it, so there is no requester to name.")
            zh.append(f"{r['internal_ref']} 对应 {r['po_number']}，该 PO 没有 EPMS 请购单，所以没有申请人。")
    return en, zh


_SUPPLEMENTS = (_receipt_lines, _po_match, _agreement_ceiling, _prepayment_cap,
                _paid_pa_invoices, _how_it_was_placed, _pa_payment, _invoice_requester)
_PLAIN = (_year_on_year, _two_periods, _shares, _same_period_total, _did_you_mean, _catalog_prices)


async def supplement(port, message: str, query: dict, result: dict) -> dict | None:
    """Add what the code knows to `result`. Returns a whole reply instead when
    the code can write it alone (a part with no PO lines)."""
    if result.get("denied"):
        return None
    fixed = await _part_without_orders(port, message, query, result)
    if fixed:
        return fixed
    for add in _PLAIN:
        add(port, message, query, result)
    for add in _SUPPLEMENTS:
        try:
            await add(port, message, query, result)
        except Exception:  # noqa: BLE001 — a supplement must never cost the answer
            log.exception("answer_facts | %s failed", add.__name__)
    return None


__all__ = ["supplement", "with_year_on_year", "with_two_periods", "asks_in_cad", "tax_estimate", "asks_plus_tax", "budget_balance_sentences", "with_budget_sentences",
           "extra_amount", "with_spend_from_orders", "with_due_period_only", "with_vendor_contact",
           "payment_facts", "payment_sentences",
           "say_payment", "say_how_placed", "check_chain", "say_more_is_to_come", "asks_if_sent", "remittance_state", "settle",
           "without_restated", "without_opinions", "asks", "doc_numbers",
           # the facts half (assistant split, step 3.2)
           "receipt_lines_facts", "po_match_facts", "agreement_ceiling_facts", "part_facts",
           "prepayment_cap_facts", "paid_pa_invoices_facts", "how_placed_facts",
           "email_not_sent_sentences",
           "payments_facts", "invoice_requester_facts"]


# ── Budget: used share and what an extra amount leaves (AST-055) ─────────────
#
# "预算再加 1 万够不够" (production, 2026-11-13): no budget was read; the 10,000 was
# added to the PR's amount and the reply said "not enough". The balance comes from
# the budget service (the PR form's widget); the sums are done here.

_EXTRA = re.compile(
    # A Chinese numeral only with 万 / 千: "再加一个成本中心" adds no money.
    r"(?:再|多|追加|增加|加上?|补)\s*(?:CAD\s*|\$\s*)?(?:(\d[\d,]*(?:\.\d+)?)\s*(万|千|k|K)?"
    r"|([一二两三四五六七八九十])\s*(万|千))"
    r"|(?:\badd(?:ed|ing)?|\banother|\bextra|\bmore|\bincrease(?:d)?\s+by|\btop(?:ped)?\s+up\s+(?:by|with))"
    r"\s*(?:CAD\s*|\$\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?", re.I)
_ZH_NUMBER = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
# Below this it is a count ("another 5 POs"), not an amount added to a budget.
_LEAST_EXTRA = Decimal(100)


def extra_amount(message: str) -> Decimal | None:
    """The amount a what-if adds to the budget ("再加 1 万", "add another 5k"), or None."""
    for m in _EXTRA.finditer(message or ""):
        if m.group(1):
            value, unit = calc.number(m.group(1).replace(",", "")), m.group(2)
        elif m.group(3):
            value, unit = Decimal(_ZH_NUMBER[m.group(3)]), m.group(4)
        else:
            value, unit = calc.number(m.group(5).replace(",", "")), m.group(6)
        value *= {"万": 10000, "千": 1000, "k": 1000, "thousand": 1000}.get((unit or "").lower(), 1)
        if value >= _LEAST_EXTRA:
            return value
    return None


def budget_balance_sentences(result: dict, message: str) -> tuple[str, str, list[str]] | None:
    """(English, Chinese, the percentages they give) for one cost centre × account."""
    if not result.get("found") or result.get("balance_unavailable") or result.get("annual_budget") is None:
        return None
    cur = result.get("currency") or "CAD"
    b, c, a = (result.get(k) for k in ("annual_budget", "committed", "actual_spent"))
    available = calc.number(b) - calc.number(c) - calc.number(a)
    m = calc.money
    used = calc.percent(calc.number(c) + calc.number(a), b)
    where = f"{result.get('cost_center_code') or result.get('cost_center_name')} / {result.get('account_code')}"
    en = (f"{where}, FY{result.get('fiscal_year')} ({cur}): available = annual budget {m(b)} − committed "
          f"{m(c)} − actual {m(a)} = {m(available)}.")
    zh = (f"{where}，{result.get('fiscal_year')} 财年（{cur}）：可用 = 年度预算 {m(b)} − 已承诺 {m(c)} − "
          f"已发生 {m(a)} = {m(available)}。")
    if used is None:
        en += " The annual budget is 0, so no share used can be given."
        zh += "年度预算为 0，无法计算使用率。"
    else:
        en += f" Used = ({m(c)} + {m(a)}) ÷ {m(b)} = {used}%."
        zh += f"使用率 = （{m(c)} + {m(a)}）÷ {m(b)} = {used}%。"
    spend = spend_amount(message)
    extra = None if spend is not None else extra_amount(message)
    if extra is not None:
        after = available + extra
        en += f" With another {cur} {m(extra)}: {m(available)} + {m(extra)} = {m(after)} available."
        zh += f"如再追加 {cur} {m(extra)}：可用 = {m(available)} + {m(extra)} = {m(after)}。"
    if spend is not None:
        # "这个科目再报 500 会不会超" (AST-067): spending takes it off what is left.
        after = available - spend
        en += f" Spending {cur} {m(spend)} more: {m(available)} − {m(spend)} = {m(after)}" + (
            f", over the budget by {cur} {m(-after)}." if after < 0 else ", still within the budget.")
        zh += f"如再花 {cur} {m(spend)}：{m(available)} − {m(spend)} = {m(after)}" + (
            f"，会超出预算 {cur} {m(-after)}。" if after < 0 else "，不会超出预算。")
    return en, zh, [str(used)] if used is not None else []


# Spending against a budget account (AST-067): "再报 500", "还要花 1 万", "spend another 800".
# Not _SPEND: that name is the spend-on-orders words above (ISS-0101 rewrite).
_SPEND_MORE = re.compile(
    r"(?:再|还要|还得|另外|又)\s*(?:报销?|花|用|买|付|支出)\s*(?:CAD\s*|\$\s*)?(\d[\d,]*(?:\.\d+)?)\s*(万|千|k)?"
    r"|\b(?:spend|claim|pay)\s+(?:another|a further|\$|CAD\s*)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?", re.I)


def spend_amount(message: str) -> Decimal | None:
    m = _SPEND_MORE.search(message or "")
    if not m:
        return None
    figure, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    value = calc.number(figure.replace(",", ""))
    value *= {"万": 10000, "千": 1000, "k": 1000, "thousand": 1000}.get((unit or "").lower(), 1)
    return value if value > 0 else None


def with_budget_sentences(text: str, english: str, chinese: str, message: str, percents) -> str:
    """The budget figures worked out by code first, and the narrator's own percentages
    (its arithmetic) taken out of its reply."""
    from app.services import rule_verdicts

    said = chinese if reply_language.detect(message) == "Chinese (Simplified)" else english
    rest = rule_verdicts.without_sentences(text or "", _other_percents(percents))
    rest = without_restated(rest, (english, chinese))
    return f"{said}\n\n{rest}".strip()


# ── A document's tax is the one it records (AST-055) ─────────────────────────
#
# PA-20261111-0004 (a Purolator freight PA, production 2026-11-13): the model took
# the subtotal × 13 % = 32.66 and said the system's tax was "17.32 short". A PA's tax
# is on its lines only and, with invoices linked, is the invoices' own tax (rule card
# pa_tax); a freight PA's comes from the courier invoice. So the tax said is the one
# the document records, and a sentence recomputing it or calling it wrong goes.

_TAX_ASKED = re.compile(r"税|\btax|\bhst\b|\bgst\b|\bpst\b", re.I)
_TAX_DOCUMENTS = ("purchase_order", "payment_application", "invoice", "vendor_credit", "agreement_receipt")
_TAX_REDONE = [
    r"税[^。；;\n]{0,16}(少了|多了|少算|多算|算错|错了|错误|不对|不正确|有误|应为|应该是|应当是|偏低|偏高|不足)",
    r"(少了|多了|少算|多算|差了)\s*(CAD|USD)?\s*\d[\d,.]*[^。；;\n]{0,8}税",
    r"(×|x|\*|乘以|乘)\s*\d{1,2}(\.\d+)?\s*[%％]",
    r"\d{1,2}(\.\d+)?\s*[%％]\s*(的)?(税|HST|GST)",
    r"\btax\b[^.\n]{0,40}\b(short|too low|too high|wrong|incorrect|should (?:be|have been)|understated|"
    r"overstated|undercharged|overcharged|miscalculated|missing)\b",
    r"\b(?:short|under|over)[- ]?(?:charged|stated)\b[^.\n]{0,30}\btax\b",
    r"\b\d{1,2}(?:\.\d+)?\s*%\s*(?:of|on|×|x|times)\b"]
_TAX_SAID = 10


def _document_tax(port, message, query, result) -> None:
    if not _TAX_ASKED.search(message or "") or result.get("entity") not in _TAX_DOCUMENTS:
        return
    rows = [r for r in result.get("rows") or [] if "tax_amount" in r]
    if not rows or query.get("group_by"):
        return
    en, zh = [], []
    for r in rows[:_TAX_SAID]:
        name = r.get("number") or r.get("internal_ref") or r.get("credit_number") or r.get("receipt_number")
        if not name:
            continue
        cur = r.get("currency") or ""
        figure = f"{cur} {calc.money(r['tax_amount'])}".strip() if r.get("tax_amount") is not None else None
        en.append(f"{name}: {figure}" if figure else f"{name}: no tax recorded")
        zh.append(f"{name}：{figure}" if figure else f"{name}：未记录税额")
    if not en:
        return
    pa = result.get("entity") == "payment_application"
    _say(result, "document_tax",
         "Tax as the document records it (not recomputed): " + "; ".join(en) + "."
         + (" On a PA, tax is on the lines only — freight and other charges are never taxed — and with"
            " invoices linked it is the invoices' own tax (for a freight PA, the courier invoice's)."
            if pa else ""),
         "税额以单据记录为准（不另行推算）：" + "；".join(zh) + "。"
         + ("PA 的税只按明细行计算，运费和其他费用不计税；关联了发票时，税额就是发票上的税额（运费 PA 取自快递发票）。"
            if pa else ""))
    _overrule(result, "document_tax", _TAX_REDONE)


# Supplements defined below supplement() join the list here.
_PLAIN = (*_PLAIN, _document_tax)


# ── Totals in CAD, at each document's own date's rate (AST-055) ──────────────
#
# Asked for "in CAD", amounts in other currencies are converted one day at a time at
# the rate Finance gives that day (Finance → Exchange Rates, FIN-FX-04: Bank of Canada,
# a weekend or holiday takes the business day before, no rate is no rate — never 1).
# Never added across currencies otherwise. Totals only.

_IN_CAD = re.compile(
    r"(?:换算|折合|折算|转换|统一)\s*(?:成|为|到)?\s*(?:CAD|加币|加元|加拿大元)|(?:CAD|加币|加元)\s*(?:合计|总额|总计)|"
    r"\b(?:in|into|to)\s+CAD\b|\bCAD\s+equivalent\b|\bconvert(?:ed)?\b[^.?]{0,30}\bCAD\b", re.I)
_MOST_DAYS = 200      # = the engine's MAX_ROWS_GROUPED
_CAD_REDONE = [r"(折合|约合|换算|相当于|合计约|equivalent|approximately|roughly|about|converted)[^。\n]{0,40}"
               r"CAD\s*(?:约为|大约|约|approximately|about|roughly|~)?\s*\d",
               r"CAD\s*(?:约为|大约|约|approximately|about|roughly|~)\s*\d",
               r"(汇率|exchange rate)[^。.\n]{0,30}\d+\.\d+"]


def asks_in_cad(message: str) -> bool:
    return bool(_IN_CAD.search(message or ""))


async def _in_cad(port, message, query, result) -> None:
    if not asks_in_cad(message) or result.get("comparison") or result.get("period_comparison"):
        return
    split = result.get("currency_split")
    entity = REGISTRY.get(result.get("entity") or "")
    if not split or entity is None or [g for g in query.get("group_by") or [] if g != split]:
        return
    metrics = [k for k in query.get("metrics") or []
               if k in entity.metrics and entity.metrics[k].fn == "sum" and entity.metrics[k].currency]
    rows = result.get("rows") or []
    if not metrics or not any((r.get(split) or "CAD").upper() != "CAD" for r in rows):
        return
    metric = metrics[0]
    day_field = (query.get("period") or {}).get("field") or entity.date_field
    if not day_field:
        return
    label, label_zh = _metric_words(entity, metric)
    # Only the other currencies by day: CAD needs no rate, and its days would only use up
    # the rows a grouped query may return (MAX_ROWS_GROUPED).
    by_day = await port.query({**{k: v for k, v in query.items() if k not in ("order_by", "select")},
                               "where": [*(query.get("where") or []),
                                         {"field": split, "op": "ne", "value": "CAD"}],
                               "metrics": [metric], "group_by": [f"{day_field}:day", split],
                               "limit": _MOST_DAYS})
    days = [r for r in by_day.get("rows") or [] if r.get(metric) is not None]
    if by_day.get("truncated") or len(days) >= _MOST_DAYS:
        _say(result, "in_cad",
             f"Not converted to CAD: the amounts in other currencies fall on more than {_MOST_DAYS} "
             "different days; ask for a shorter period.",
             f"未换算成 CAD：外币金额分布在超过 {_MOST_DAYS} 个不同日期上，请缩短查询期间。")
        _overrule(result, "in_cad", _CAD_REDONE, first=False)
        return
    # The CAD amount as the question's own total gave it.
    days += [{split: r.get(split), f"{day_field}:day": None, metric: r.get(metric)}
             for r in rows if (r.get(split) or "CAD").upper() == "CAD" and r.get(metric) is not None]
    pairs = [{"currency": str(r.get(split) or "CAD"), "day": str(r[f"{day_field}:day"])[:10]}
             for r in days if (r.get(split) or "CAD").upper() != "CAD"]
    try:
        got = (await port.ask("fx_rates", pairs=pairs)).get("rates") or []
    except Exception:  # noqa: BLE001 — no rates is said, never guessed
        log.info("answer_facts | fx_rates could not be read", exc_info=True)
        _say(result, "in_cad", "Not converted to CAD: the exchange rates could not be read just now.",
             "未换算成 CAD：暂时读不到汇率。")
        _overrule(result, "in_cad", _CAD_REDONE, first=False)
        return
    rate = {(g["currency"], g["day"]): g for g in got}
    per_cur: dict[str, dict] = {}
    missing: list[str] = []
    for r in days:
        cur = str(r.get(split) or "CAD")
        p = per_cur.setdefault(cur, {"amount": Decimal(0), "cad": Decimal(0), "rates": set()})
        amount = calc.number(r[metric])
        p["amount"] += amount
        if cur.upper() == "CAD":
            p["cad"] += amount
            continue
        found = rate.get((cur, str(r[f"{day_field}:day"])[:10])) or {}
        if found.get("rate") is None:
            missing.append(f"{cur} {text_date(str(r[f'{day_field}:day'])[:10])}")
            continue
        p["cad"] += (amount * calc.number(found["rate"])).quantize(Decimal("0.01"))
        p["rates"].add(calc.number(found["rate"]))
    if missing:
        shown = ", ".join(missing[:5]) + (f" (+{len(missing) - 5})" if len(missing) > 5 else "")
        _say(result, "in_cad",
             f"Not converted to CAD: Finance has no exchange rate for {shown}. Amounts in different "
             "currencies are not added together.",
             f"未换算成 CAD：Finance 没有 {shown} 的汇率。不同币种的金额不直接相加。")
        _overrule(result, "in_cad", _CAD_REDONE, first=False)
        return
    parts_en, parts_zh, total = [], [], Decimal(0)
    for cur, p in sorted(per_cur.items()):
        total += p["cad"]
        if cur.upper() == "CAD":
            parts_en.append(f"CAD {calc.money(p['amount'])}")
            parts_zh.append(f"CAD {calc.money(p['amount'])}")
            continue
        lo, hi = min(p["rates"]), max(p["rates"])
        lo, hi = lo.normalize(), hi.normalize()   # 1.4325, not 1.43250000
        rates = f"{lo:f}" if lo == hi else f"{lo:f}–{hi:f}"
        parts_en.append(f"{cur} {calc.money(p['amount'])} = CAD {calc.money(p['cad'])} (rate {rates})")
        parts_zh.append(f"{cur} {calc.money(p['amount'])} = CAD {calc.money(p['cad'])}（汇率 {rates}）")
    by = period_words._field_label(entity, day_field) or "the document date"
    by_zh = period_words._field_label(entity, day_field, "zh") or "单据日期"
    _say(result, "in_cad",
         f"{label} in CAD, each amount at the Bank of Canada rate of its own {by} (Finance → Exchange "
         f"Rates): " + "; ".join(parts_en) + f"; total CAD {calc.money(total)}.",
         f"{label_zh}换算成 CAD（每笔按其{by_zh}当天的加拿大央行汇率，取自 Finance → Exchange Rates）："
         + "；".join(parts_zh) + f"；合计 CAD {calc.money(total)}。")
    _from_code(result, "in_cad", {"total_cad": str(total)})
    _overrule(result, "in_cad", _CAD_REDONE)


_SUPPLEMENTS = (*_SUPPLEMENTS, _in_cad)


# ── "X 加税是多少": tax at a tax code's rate, by code (AST-062) ────────────────
#
# A PR records no tax, nor does an amount typed in a question. The rate is the one
# master data gives (Finance → Tax Settings; every signed-in user reads the codes, as
# the PR and PO forms do): the code or province the question names, else Ontario HST,
# where the plant is — said in the answer. Never a rate written here, never 13 %
# assumed. A PO, PA or invoice keeps the tax it records (AST-060).

_PLUS_TAX = re.compile(r"加税|含税|税后|连税|加上税|带税|算上税|plus tax|with tax|incl(?:uding|\.)? tax|"
                       r"after tax|tax included|including hst|plus hst|with hst", re.I)
_RECORDED_DOC = re.compile(r"\b(?:PO|PA|INV|GR|AGR)-[\w-]+", re.I)
_PR_NUMBER = re.compile(r"\bPR-\d{8}-\d{4}\b", re.I)
# Not a count ("3 张 PR", "3 POs"), a date or a percentage.
_AMOUNT = re.compile(
    r"(?<![\w.,-])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(万|千|k\b)?"
    r"(?![\d.,]|\s*(?:[%％年月日号张个条份笔次天周项家行]|"
    r"(?:pos?|prs?|pas?|grs?|invoices?|items?|lines?|days?|weeks?|months?|years?|times?|orders?)\b))", re.I)
_PROVINCES = {
    "ON": ("ontario", "安省", "安大略"), "QC": ("quebec", "québec", "魁北克", "魁省"),
    "BC": ("british columbia", "卑诗", "不列颠哥伦比亚"), "AB": ("alberta", "阿尔伯塔", "亚省"),
    "MB": ("manitoba", "曼尼托巴"), "SK": ("saskatchewan", "萨斯喀彻温"),
    "NS": ("nova scotia", "新斯科舍"), "NB": ("new brunswick", "新不伦瑞克"),
    "NL": ("newfoundland", "纽芬兰"), "PE": ("prince edward island", "爱德华王子岛"),
}
_PLANT_PROVINCE = "ON"


def asks_plus_tax(message: str) -> bool:
    return bool(_PLUS_TAX.search(message or "")) and not _RECORDED_DOC.search(message or "")


def _typed_amount(message: str) -> Decimal | None:
    text = _PR_NUMBER.sub(" ", message or "")
    for m in _AMOUNT.finditer(text):
        value = calc.number(m.group(1).replace(",", "") + (m.group(2) or ""))
        value *= {"万": 10000, "千": 1000, "k": 1000}.get((m.group(3) or "").lower(), 1)
        if value > 0:
            return value
    return None


def _codes_for(message: str, codes: list[dict]) -> tuple[list[dict], str]:
    """The codes the question means and how they were chosen: "named", "province", "plant"."""
    text = (message or "").lower()
    def written(code: str) -> str:
        # HST_ON is also typed HST-ON or "HST ON".
        return r"[-_\s]?".join(re.escape(p) for p in re.split(r"[-_\s]+", code.lower()) if p)
    named = [c for c in codes if c.get("code") and re.search(
        rf"(?<![a-z0-9]){written(str(c['code']))}(?![a-z0-9])", text)]
    if named:
        return named, "named"
    for province, words in _PROVINCES.items():
        # The abbreviation only in capitals: "ON" is Ontario, "on" is a word.
        if any(w in text for w in words) or re.search(rf"(?<![A-Za-z]){province}(?![A-Za-z])", message or ""):
            local = [c for c in codes if (c.get("province") or "").upper() == province]
            if local and not any((c.get("tax_type") or "").upper() == "HST" for c in local):
                # PST / QST / RST provinces also charge the federal GST, which has no province.
                local = [c for c in codes if (c.get("tax_type") or "").upper() == "GST"
                         and not c.get("province")] + local
            return local, "province"
    plant = [c for c in codes if (c.get("province") or "").upper() == _PLANT_PROVINCE
             and (c.get("tax_type") or "").upper() == "HST"]
    return plant, "plant"


async def tax_estimate(port, message: str) -> dict | None:
    """A reply for "X 加税是多少" with the amount typed or a PR's; None when it is not
    such a question (the planner takes it)."""
    if not asks_plus_tax(message):
        return None
    chinese = reply_language.detect(message) == "Chinese (Simplified)"
    pr = _PR_NUMBER.search(message or "")
    currency, of_en, of_zh = "CAD", "", ""
    if pr:
        got = await port.query({"entity": "purchase_request", "select": ["number", "amount", "currency"],
                                "where": [{"field": "number", "op": "eq", "value": pr.group(0).upper()}]})
        rows = [] if got.get("denied") else got.get("rows") or []
        if not rows:
            return None     # not visible, or no such PR: answered as usual
        amount, currency = calc.number(rows[0].get("amount")), str(rows[0].get("currency") or "CAD")
        of_en = f"{rows[0]['number']} is {currency} {calc.money(amount)} (a PR records no tax). "
        of_zh = f"{rows[0]['number']} 金额 {currency} {calc.money(amount)}（PR 不记录税额）。"
    else:
        amount = _typed_amount(message)
        if amount is None:
            return None
    if currency.upper() != "CAD":
        en = (of_en + f"Tax is worked out on CAD amounts only; in {currency} UniOps leaves the tax "
              "blank (rule card pa_tax), so no estimate is given.")
        zh = of_zh + f"系统只对 CAD 金额计税；{currency} 的单据税额留空（规则 pa_tax），所以不做估算。"
        return _tax_reply(en, zh, chinese)
    codes = (await port.ask("tax_codes")).get("codes") or []
    chosen, how = _codes_for(message, codes)
    if not chosen:
        en = of_en + "No matching tax code is set up in master data (Finance → Tax Settings), so no estimate is given."
        zh = of_zh + "主数据（Finance → Tax Settings）里没有对应的税码，所以不做估算。"
        return _tax_reply(en, zh, chinese)
    en_parts, zh_parts, taxes = [], [], []
    for c in chosen:
        rate = calc.number(c.get("rate"))
        pct = f"{(rate * 100).normalize():f}%"
        tax = (amount * rate).quantize(Decimal("0.01"))
        taxes.append(tax)
        name = c.get("name") or c.get("tax_type")
        en_parts.append(f"{c.get('code')} ({name}): {calc.money(amount)} × {pct} = {calc.money(tax)}")
        zh_parts.append(f"{c.get('code')}（{name}）：{calc.money(amount)} × {pct} = {calc.money(tax)}")
    total_tax = sum(taxes, Decimal(0))
    if len(chosen) > 1:
        sums = " + ".join(calc.money(t) for t in taxes)
        en_parts.append(f"tax {sums} = {calc.money(total_tax)}")
        zh_parts.append(f"税额合计 {sums} = {calc.money(total_tax)}")
    en_parts.append(f"total with tax {calc.money(amount)} + {calc.money(total_tax)} = "
                    f"{calc.money(amount + total_tax)}")
    zh_parts.append(f"含税合计 {calc.money(amount)} + {calc.money(total_tax)} = {calc.money(amount + total_tax)}")
    note_en = {"named": "", "province": "",
               "plant": " The question names no tax code or province, so Ontario HST is used, as the plant is in Ontario."}[how]
    note_zh = {"named": "", "province": "",
               "plant": "问题没有指定税码或省份，按工厂所在的安大略省 HST 计算。"}[how]
    en = (of_en + "Tax estimated at the master-data rate (CAD): " + "; ".join(en_parts) + "."
          + note_en + " This is an estimate, not a tax recorded on a document.")
    zh = (of_zh + "按主数据税率估算（CAD）：" + "；".join(zh_parts) + "。" + note_zh
          + "这是估算，不是单据上记录的税额。")
    return _tax_reply(en, zh, chinese, len(chosen))


def _tax_reply(en: str, zh: str, chinese: bool, codes_used: int = 0) -> dict:
    out = {"answer": zh if chinese else en, "kind": "tax_estimate", "query": None,
           "sources": {"entity": "tax codes (master data)", "row_count": codes_used, "complete": True}}
    if not chinese:
        out["_fixed_text"] = True
    return out


# ── PO progress: received, invoiced, paid (AST-063) ──────────────────────────
#
# "这张 PO 收了多少、开票多少、付了多少？": each part worked out by code
# (po_match_view.progress), as a share of the PO, with the figures used. A part the
# asker may not see is said to be not shown — never guessed (ISS-0289's lesson).

_ASKS_PROGRESS = re.compile(
    r"进度|执行|收了多少|收货多少|到了多少|开票多少|开了多少|付了多少|付款多少|付了几|还差多少|"
    r"progress|how much (?:has been |was |is )?(?:received|invoiced|billed|paid)|"
    r"(?:received|invoiced|paid) so far", re.I)


async def po_progress_facts(port, numbers: list[str]) -> list[dict]:
    views = [await port.ask("po_progress", number=n) for n in numbers]
    return [v for v in views if v]


def po_progress_sentences(v: dict) -> tuple[str, str]:
    cur, n = v["currency"] or "CAD", v["po_number"]
    lines, received = calc.number(v["lines_value"]), calc.number(v["received_value"])
    en = [f"{n} ({cur}, pre-tax {calc.money(v['po_pre_tax'])}, total {calc.money(v['po_total'])}):"]
    zh = [f"{n}（{cur}，税前 {calc.money(v['po_pre_tax'])}，含税 {calc.money(v['po_total'])}）："]
    pct = calc.percent(received, lines)
    tail = f" ({pct}%)" if pct is not None else ""
    en.append(f"received {calc.money(received)} of {calc.money(lines)} ordered{tail};")
    zh.append(f"已收货 {calc.money(received)} / 订购 {calc.money(lines)}{tail.replace(' (', '（').replace(')', '）')}；")
    inv = v.get("invoiced")
    if inv is None:
        en.append("invoices: not shown — you cannot view invoices;")
        zh.append("发票：你没有查看发票的权限，不显示；")
    else:
        pct = calc.percent(inv["pre_tax"], v["po_pre_tax"])
        tail = f" ({pct}% of the PO pre-tax)" if pct is not None else ""
        en.append(f"invoiced {calc.money(inv['pre_tax'])} pre-tax on {inv['invoices']} invoice(s){tail};")
        zh.append(f"已开票税前 {calc.money(inv['pre_tax'])}，共 {inv['invoices']} 张"
                  + (f"（占 PO 税前的 {pct}%）" if pct is not None else "") + "；")
    pay = v.get("payments")
    if pay is None:
        en.append("payments: not shown — you cannot view payment applications.")
        zh.append("付款：你没有查看付款申请的权限，不显示。")
    else:
        total = calc.number(pay["paid_total"])
        pct = calc.percent(total, v["po_total"])
        own = ", ".join(p["pa_number"] for p in pay["paid_for_this_po"])
        en.append(f"paid {calc.money(total)}" + (f" ({pct}% of the PO total)" if pct is not None else "")
                  + (f" on {own}" if own else "") + ".")
        zh.append(f"已付款 {calc.money(total)}" + (f"（占 PO 含税的 {pct}%）" if pct is not None else "")
                  + (f"，付款申请 {own}" if own else "") + "。")
        shared = pay["paid_with_other_pos"]
        if shared:
            names = ", ".join(f"{p['pa_number']} ({p['currency']} {calc.money(p['amount'])})" for p in shared)
            en.append(f"Also paid with other POs, not counted above because the amount is not split per PO: {names}.")
            zh.append(f"另外，{'、'.join(p['pa_number'] for p in shared)} 同时付了其他 PO，"
                      "系统没有按 PO 拆分金额，所以没有计入上面的已付款。")
    return " ".join(en), "".join(zh)


async def _po_progress(port, message, query, result) -> None:
    if not _ASKS_PROGRESS.search(message or "") or result.get("entity") not in _PO_FIELDS:
        return
    if not _about_one_document(message, query):
        return
    numbers = await _numbers(port, query, result, _PO_FIELDS[result["entity"]])
    if not numbers or len(numbers) > 2:
        return
    views = await po_progress_facts(port, numbers)
    if not views:
        return
    said = [po_progress_sentences(v) for v in views]
    _say(result, "po_progress", " ".join(s[0] for s in said), "".join(s[1] for s in said))
    _from_code(result, "po_progress", views)
    allowed = [p for v in views for p in _progress_percents(v)]
    _overrule(result, "po_progress", _other_percents(allowed))


def _progress_percents(v: dict) -> list:
    out = [calc.percent(v["received_value"], v["lines_value"])]
    if v.get("invoiced"):
        out.append(calc.percent(v["invoiced"]["pre_tax"], v["po_pre_tax"]))
    if v.get("payments"):
        out.append(calc.percent(v["payments"]["paid_total"], v["po_total"]))
    return [p for p in out if p is not None]


_SUPPLEMENTS = (*_SUPPLEMENTS, _po_progress)


# ── Supplier on-time delivery (AST-063, decided by Cassie 2026-12-02) ────────
#
# On time = the PO received in full no later than its expected delivery date
# (the latest counted receipt). A PO past its date and not yet received in full is
# late. POs not yet due are not judged; POs with no expected date are left out and
# counted apart. Physical goods only: Service POs (type 4) are left out. Late and
# partly received POs are listed with their dates and what is still missing.

_ASKS_ON_TIME = re.compile(r"准时|按时|及时|延迟交货|迟交|晚交|交货率|on[- ]?time|late deliver|delivery performance", re.I)
_DONE = ("fully_received", "closed")
_OPEN = ("issued", "partially_received")
_LATE_SHOWN = 10
_MOST_POS = 100      # = the engine's MAX_ROWS_DETAIL


async def _on_time(port, message, query, result) -> None:
    if not _ASKS_ON_TIME.search(message or "") or result.get("entity") != "purchase_order":
        return
    from datetime import date as _date

    keep = [c for c in query.get("where") or [] if c.get("field") not in ("status", "type")]
    asked = {k: query[k] for k in ("period",) if query.get(k)}
    rows = await _rows(port, {"entity": "purchase_order", **asked,
                              "where": [*keep, {"field": "type", "op": "ne", "value": 4},
                                        {"field": "status", "op": "in", "value": [*_DONE, *_OPEN]}],
                              "select": ["number", "vendor_name", "status", "expected_delivery",
                                         "first_received_on", "last_received_on", "days_past_delivery"],
                              "limit": _MOST_POS})
    if not rows:
        return
    today = plant_today()

    def day(v):
        return _date.fromisoformat(str(v)[:10]) if v else None
    on_time, late, undated, not_due = [], [], 0, 0
    for r in rows:
        due, last = day(r.get("expected_delivery")), day(r.get("last_received_on"))
        if due is None:
            undated += 1
        elif r["status"] in _DONE and last is not None:
            (on_time if last <= due else late).append({**r, "late_days": max((last - due).days, 0)})
        elif r["status"] in _OPEN and due < today:
            late.append({**r, "late_days": (today - due).days, "still_open": True})
        else:
            not_due += 1
    judged = len(on_time) + len(late)
    if not judged:
        return
    rate = calc.percent(len(on_time), judged)
    avg_late = (sum(Decimal(x["late_days"]) for x in late) / len(late)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP) if late else None
    missing = await _missing_by_po(port, [x["number"] for x in late[:_LATE_SHOWN] if x.get("still_open")])
    en = [f"On time: {len(on_time)} of {judged} POs ({len(on_time)} ÷ {judged} = {rate}%) were received in full "
          f"by their expected delivery date."]
    zh = [f"准时交货：{judged} 张 PO 中 {len(on_time)} 张按预计交期收齐（{len(on_time)} ÷ {judged} = {rate}%）。"]
    if late:
        en.append(f"Late: {len(late)}, on average {avg_late} days late.")
        zh.append(f"晚交：{len(late)} 张，平均晚 {avg_late} 天。")
    if undated or not_due:
        en.append(f"Not counted: {undated} with no expected date, {not_due} not yet due.")
        zh.append(f"未计入：{undated} 张没有预计交期，{not_due} 张还没到交期。")
    if len(rows) >= _MOST_POS:
        en.append(f"Only the first {_MOST_POS} POs were read; ask for a shorter period or one vendor.")
        zh.append(f"只读了前 {_MOST_POS} 张 PO，请缩短期间或指定供应商。")
    for x in late[:_LATE_SHOWN]:
        f_, l_ = text_date(x.get("first_received_on")) or "—", text_date(x.get("last_received_on")) or "—"
        due = text_date(x["expected_delivery"])
        if x.get("still_open"):
            m = missing.get(x["number"])
            short = (f"; still missing {(m['currency'] + ' ') if m['currency'] else ''}{calc.money(m['outstanding'])}"
                     f" ({m['received_pct']}% received)") if m else ""
            short_zh = (f"；还缺 {(m['currency'] + ' ') if m['currency'] else ''}{calc.money(m['outstanding'])}"
                        f"（已收 {m['received_pct']}%）") if m else ""
            en.append(f"{x['number']} ({x['vendor_name']}): due {due}, first received {f_}, latest {l_}, "
                      f"not yet received in full, {x['late_days']} days past due{short}.")
            zh.append(f"{x['number']}（{x['vendor_name']}）：预计交期 {due}，第一次收货 {f_}，最近一次 {l_}，"
                      f"还没收齐，已过交期 {x['late_days']} 天{short_zh}。")
        else:
            en.append(f"{x['number']} ({x['vendor_name']}): due {due}, first received {f_}, received in full "
                      f"{l_}, {x['late_days']} days late.")
            zh.append(f"{x['number']}（{x['vendor_name']}）：预计交期 {due}，第一次收货 {f_}，{l_} 收齐，"
                      f"晚了 {x['late_days']} 天。")
    if len(late) > _LATE_SHOWN:
        en.append(f"(first {_LATE_SHOWN} of {len(late)} late POs shown)")
        zh.append(f"（晚交的 {len(late)} 张里只列前 {_LATE_SHOWN} 张）")
    _say(result, "on_time", " ".join(en), "".join(zh))
    _from_code(result, "on_time", {"on_time": len(on_time), "late": len(late), "rate_pct": str(rate),
                                   "avg_days_late": str(avg_late) if avg_late is not None else None})
    _overrule(result, "on_time", _other_percents([rate]))


async def _missing_by_po(port, numbers: list[str]) -> dict:
    """Per PO: the value still to receive and the share received, by the database."""
    if not numbers:
        return {}
    got = await _rows(port, {"entity": "po_line", "metrics": ["value", "outstanding"],
                             "group_by": ["order.number"],
                             "where": [{"field": "order.number", "op": "in", "value": numbers}]})
    out = {}
    for r in got:
        value, left = calc.number(r.get("value")), calc.number(r.get("outstanding"))
        pct = calc.percent(value - left, value)
        out[r.get("order.number")] = {"outstanding": str(left),
                                      "currency": r.get("order.currency") or r.get("currency") or "",
                                      "received_pct": str(pct) if pct is not None else "—"}
    return out


_SUPPLEMENTS = (*_SUPPLEMENTS, _on_time)


# ── Invoice aging (AST-064, decided by Cassie 2026-12-02: EPMS invoices) ─────
#
# Overdue invoices (the Invoices page's Overdue filter) by days past due:
# 1–30, 31–60, 61–90, over 90; count and total per currency. A partly paid
# invoice is counted at its full total: EPMS keeps no paid amount on it.

_ASKS_AGING = re.compile(r"账龄|逾期.{0,8}(分段|分一下|按天|多久|多长时间|几天)|aging|ageing|"
                         r"overdue.{0,20}(bucket|by days|how long|age)", re.I)
_BUCKETS = ((1, 30, "1–30"), (31, 60, "31–60"), (61, 90, "61–90"), (91, None, "90+"))


async def _aging(port, message, query, result) -> None:
    if not _ASKS_AGING.search(message or "") or result.get("entity") != "invoice":
        return
    keep = [c for c in query.get("where") or [] if c.get("field") not in ("overdue", "days_overdue", "status")]
    per: dict[str, list] = {}
    for lo, hi, name in _BUCKETS:
        where = [*keep, {"field": "overdue", "op": "eq", "value": True},
                 {"field": "days_overdue", "op": "gte", "value": lo}]
        if hi is not None:
            where.append({"field": "days_overdue", "op": "lte", "value": hi})
        for r in await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": where}):
            cur = r.get("currency") or ""
            per.setdefault(cur, []).append((name, int(r.get("count") or 0), calc.number(r.get("total"))))
    if not per:
        return
    en, zh = ["Overdue invoices by days past due (counted by the system; a partly paid invoice at its full total):"], \
        ["逾期发票按逾期天数分段（系统统计；部分付款的发票按全额计）："]
    for cur, buckets in sorted(per.items()):
        got = {n: (c, t) for n, c, t in buckets}
        parts_en, parts_zh, n_all, t_all = [], [], 0, Decimal(0)
        for _lo, _hi, name in _BUCKETS:
            c, t = got.get(name, (0, Decimal(0)))
            n_all, t_all = n_all + c, t_all + t
            parts_en.append(f"{name} days: {c}, {cur} {calc.money(t)}")
            parts_zh.append(f"{name} 天：{c} 张，{cur} {calc.money(t)}")
        en.append(f"{cur}: " + "; ".join(parts_en) + f"; in all {n_all}, {cur} {calc.money(t_all)}.")
        zh.append(f"{cur}：" + "；".join(parts_zh) + f"；合计 {n_all} 张，{cur} {calc.money(t_all)}。")
    _say(result, "aging", " ".join(en), "".join(zh))
    _from_code(result, "aging", {cur: [{"bucket": n, "count": c, "total": str(t)} for n, c, t in b]
                                 for cur, b in per.items()})
    _overrule(result, "aging", _other_percents([]))


_SUPPLEMENTS = (*_SUPPLEMENTS, _aging)


# ── Freight totals (AST-064, decided by Cassie 2026-12-02: totals, no share) ──
#
# Two kinds, listed apart and never added together: courier invoices (EPMS →
# Freight, paid by Freight PA) and PO fee invoices of type freight (forwarders'
# bills linked to raw-material POs). Customs and other PO fees apart again.

_ASKS_FREIGHT = re.compile(r"运费|快递费|物流费|清关|freight|shipping cost|courier|customs", re.I)
_ASKS_TOTAL = re.compile(r"多少|合计|一共|总共|总额|总计|花了|how much|total|sum|spent", re.I)


async def _freight(port, message, query, result) -> None:
    if not (_ASKS_FREIGHT.search(message or "") and _ASKS_TOTAL.search(message or "")):
        return
    if result.get("entity") != "invoice":
        return
    keep = [c for c in query.get("where") or [] if c.get("field") not in ("billed_against", "fee_type")]
    period = {"period": query["period"]} if query.get("period") else {}
    courier = await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], **period,
                                 "where": [*keep, {"field": "billed_against", "op": "eq", "value": "freight"}]})
    fees = await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "group_by": ["fee_type"], **period,
                              "where": [*keep, {"field": "fee_type", "op": "in",
                                                "value": ["freight", "customs", "other"]}]})
    words = {"freight": ("PO freight invoices", "PO 运费发票"), "customs": ("customs clearance", "清关费"),
             "other": ("other PO fees", "其他 PO 费用")}
    en, zh = [], []
    for r in courier:
        en.append(f"Courier freight: {r.get('count')} invoices, {r.get('currency') or ''} {calc.money(r.get('total'))}")
        zh.append(f"快递运费：{r.get('count')} 张，{r.get('currency') or ''} {calc.money(r.get('total'))}")
    for r in sorted(fees, key=lambda x: (["freight", "customs", "other"].index(x.get("fee_type")), str(x.get("currency")))):
        e, z = words[r.get("fee_type")]
        en.append(f"{e}: {r.get('count')} invoices, {r.get('currency') or ''} {calc.money(r.get('total'))}")
        zh.append(f"{z}：{r.get('count')} 张，{r.get('currency') or ''} {calc.money(r.get('total'))}")
    if not en:
        return
    _say(result, "freight", "Freight, including tax, kept apart by kind (not added together): " + "; ".join(en) + ".",
         "运费（含税），按种类分开列，不相加：" + "；".join(zh) + "。")
    _from_code(result, "freight", {"courier": courier, "po_fees": fees})
    _overrule(result, "freight", _other_percents([]))


_SUPPLEMENTS = (*_SUPPLEMENTS, _freight)


# ── Budget used against time, and the variance ranking (AST-064) ─────────────
#
# From the budget service's own figures (budget_variance): actual to date against
# the annual plan and against the plan to date, beside the share of the year gone
# (through_month ÷ 12). The plan to date is the service's, so a seasonal plan is
# compared with its own months, not with an even twelfth.

_ASKS_RANKING = re.compile(r"排名|排行|最超|超得最多|超支最多|最省|结余最多|哪个成本中心|哪几个|"
                           r"rank|top|most over|biggest|which cost cent", re.I)
_RANKED = 5


def budget_execution_sentences(result: dict, message: str) -> tuple[str, str, list] | None:
    t = result.get("totals") or {}
    if not t or t.get("annual_plan") is None:
        return None
    m = int(result.get("through_month") or 12)
    cur = result.get("currency") or "CAD"
    annual, to_date, actual = (calc.number(t.get(k)) for k in ("annual_plan", "plan_to_date", "actual_to_date"))
    used, of_plan, time_gone = calc.percent(actual, annual), calc.percent(actual, to_date), calc.percent(m, 12)
    en = [f"FY{result.get('fiscal_year')}, months 1–{m} ({cur}): actual {calc.money(actual)} = "
          + (f"{used}% of the annual plan {calc.money(annual)}" if used is not None else "no annual plan")
          + (f", {of_plan}% of the plan to date {calc.money(to_date)}" if of_plan is not None else "")
          + f"; {m} of 12 months = {time_gone}% of the year."]
    zh = [f"{result.get('fiscal_year')} 财年 1–{m} 月（{cur}）：实际 {calc.money(actual)}，"
          + (f"占全年预算 {calc.money(annual)} 的 {used}%" if used is not None else "没有全年预算")
          + (f"，占到目前为止计划 {calc.money(to_date)} 的 {of_plan}%" if of_plan is not None else "")
          + f"；时间过去 {m} ÷ 12 = {time_gone}%。"]
    pcts = [p for p in (used, of_plan, time_gone) if p is not None]
    if _ASKS_RANKING.search(message or ""):
        rows = [r for r in result.get("rows") or [] if r.get("variance_pct_vs_plan_to_date") is not None]
        rows.sort(key=lambda r: calc.number(r["variance_pct_vs_plan_to_date"]))
        over = [r for r in rows if calc.number(r["variance_pct_vs_plan_to_date"]) < 0][:_RANKED]
        under = [r for r in reversed(rows) if calc.number(r["variance_pct_vs_plan_to_date"]) > 0][:_RANKED]

        def name(r):
            return r.get("cost_center_code") or r.get("cost_center_name") or "—"
        if over:
            en.append("Most over the plan to date: " + "; ".join(
                f"{name(r)} {calc.money(r['actual_to_date'])} against {calc.money(r['plan_to_date'])} "
                f"({r['variance_pct_vs_plan_to_date']}%)" for r in over) + ".")
            zh.append("超出到目前计划最多：" + "；".join(
                f"{name(r)} 实际 {calc.money(r['actual_to_date'])}，计划 {calc.money(r['plan_to_date'])}"
                f"（{r['variance_pct_vs_plan_to_date']}%）" for r in over) + "。")
        if under:
            en.append("Most under: " + "; ".join(
                f"{name(r)} {calc.money(r['actual_to_date'])} against {calc.money(r['plan_to_date'])} "
                f"(+{r['variance_pct_vs_plan_to_date']}%)" for r in under) + ".")
            zh.append("结余最多：" + "；".join(
                f"{name(r)} 实际 {calc.money(r['actual_to_date'])}，计划 {calc.money(r['plan_to_date'])}"
                f"（+{r['variance_pct_vs_plan_to_date']}%）" for r in under) + "。")
        pcts += [r["variance_pct_vs_plan_to_date"] for r in over + under]
    return " ".join(en), "".join(zh), pcts


# ── What is still owed, and what falls due (AST-064; Cassie 2026-12-02: EPMS invoices)
#
# From EPMS's own invoices — the Invoices page's list, complete and current (Finance's
# AP copy can lag). Unpaid = neither paid nor cancelled. A partly paid invoice (an
# invoice on a paid prepayment PA) is listed apart at its full total: EPMS records no
# paid amount on it.

_ASKS_OWED = re.compile(r"欠|应付|未付|没付|还要付|unpaid|owe|outstanding balance|still to pay|payable", re.I)
_ASKS_COMING_DUE = re.compile(r"(下周|下个月|下月|未来|接下来|近期|即将|马上).{0,8}(到期|要付)|"
                              r"(due|payable).{0,20}(next|coming|upcoming)|(next|coming|upcoming).{0,20}due", re.I)
_UNPAID = ["unmatched", "match_review", "matched", "exception"]
_WEEKS = 4


def _sums(rows) -> dict:
    return {r.get("currency") or "": (int(r.get("count") or 0), calc.number(r.get("total"))) for r in rows}


async def _owed(port, message, query, result) -> None:
    if result.get("entity") != "invoice":
        return
    coming = bool(_ASKS_COMING_DUE.search(message or ""))
    if not coming and not _ASKS_OWED.search(message or ""):
        return
    keep = [c for c in query.get("where") or []
            if c.get("field") not in ("status", "overdue", "due_date", "days_overdue")]
    en, zh = [], []
    if coming:
        today = plant_today()
        from datetime import timedelta
        late = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": [
            *keep, {"field": "status", "op": "in", "value": _UNPAID}, {"field": "overdue", "op": "eq", "value": True}]}))
        weeks = []
        for w in range(_WEEKS):
            frm, to = today + timedelta(days=7 * w), today + timedelta(days=7 * w + 6)
            got = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": [
                *keep, {"field": "status", "op": "in", "value": _UNPAID},
                {"field": "due_date", "op": "between", "value": [frm.isoformat(), to.isoformat()]}]}))
            weeks.append((frm, to, got))
        for cur in sorted({c for _, _, g in weeks for c in g} | set(late)):
            parts_en = [f"{text_date(f.isoformat())} – {text_date(t.isoformat())}: {g.get(cur, (0, 0))[0]}, "
                        f"{cur} {calc.money(g.get(cur, (0, 0))[1])}" for f, t, g in weeks]
            parts_zh = [f"{text_date(f.isoformat())} – {text_date(t.isoformat())}：{g.get(cur, (0, 0))[0]} 张，"
                        f"{cur} {calc.money(g.get(cur, (0, 0))[1])}" for f, t, g in weeks]
            lc, lt = late.get(cur, (0, Decimal(0)))
            en.append(f"Unpaid invoices falling due ({cur}), week by week: " + "; ".join(parts_en)
                      + f". Already overdue: {lc}, {cur} {calc.money(lt)}.")
            zh.append(f"未付发票按到期日分周（{cur}）：" + "；".join(parts_zh)
                      + f"。已经逾期的：{lc} 张，{cur} {calc.money(lt)}。")
    elif _lists_overdue(query):
        # "哪些发票已经逾期未付？" — the overdue ones, the same rows as the list: the
        # first line gave every unpaid invoice per currency (CAD 672) above a list
        # of 469 overdue ones, neither said which was which (ISS-0454 ⑤).
        where = list(query.get("where") or [])
        late = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": where}))
        part = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": [
            *[c for c in where if c.get("field") != "status"],
            {"field": "status", "op": "eq", "value": "partially_paid"}]}))
        for cur in sorted(late):
            c, t = late[cur]
            pc, _pt = part.get(cur, (0, Decimal(0)))
            pc = min(pc, c)
            en.append(f"Overdue and not paid ({cur}): {c} invoices, {cur} {calc.money(t)} including tax"
                      + (f", of which {pc} partly paid — their prepayment PA is paid, and EPMS does not "
                         "record how much of the invoice that covers, so they are counted at their full total."
                         if pc else "."))
            zh.append(f"逾期未付（{cur}）：{c} 张，含税 {cur} {calc.money(t)}"
                      + (f"，其中 {pc} 张部分付款——预付款已付，但 EPMS 不记录发票上已付了多少，所以按发票全额计。"
                         if pc else "。"))
    else:
        unpaid = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": [
            *keep, {"field": "status", "op": "in", "value": _UNPAID}]}))
        part = _sums(await _rows(port, {"entity": "invoice", "metrics": ["count", "total"], "where": [
            *keep, {"field": "status", "op": "eq", "value": "partially_paid"}]}))
        for cur in sorted(set(unpaid) | set(part)):
            c, t = unpaid.get(cur, (0, Decimal(0)))
            pc, pt = part.get(cur, (0, Decimal(0)))
            en.append(f"Unpaid ({cur}): {c} invoices, {cur} {calc.money(t)} including tax."
                      + (f" Also {pc} partly paid (on a paid prepayment), {cur} {calc.money(pt)} at full total — "
                         "EPMS does not record how much of such an invoice is paid." if pc else ""))
            zh.append(f"未付（{cur}）：{c} 张，含税 {cur} {calc.money(t)}。"
                      + (f"另有 {pc} 张部分付款的发票（预付款已付），按发票全额计 {cur} {calc.money(pt)}——"
                         "EPMS 不记录发票上已付了多少。" if pc else ""))
    if not en:
        return
    _say(result, "owed", " ".join(en), "".join(zh))
    _overrule(result, "owed", _other_percents([]))


def _lists_overdue(query: dict) -> bool:
    """The query lists overdue invoices (the Invoices page's Overdue filter)."""
    return any((c.get("field") == "overdue" and c.get("value") in (True, "true", 1))
               or c.get("field") == "days_overdue" for c in query.get("where") or [])


_SUPPLEMENTS = (*_SUPPLEMENTS, _owed)


_NO_CONTACT = (
    r"(?:未|没有?|无)(?:记录|登记|填写?|设置)?(?:任何)?(?:的)?联系(?:人|方式|信息|资料)",
    r"联系(?:人|方式|信息|资料)(?:信息)?(?:均|都)?(?:为空|空白|未(?:记录|填写?|登记|设置)|没有(?:记录|填写?))",
    r"\bno contact\b",
    r"\bcontact (?:name|person|details|information|info)?\s*(?:is|are|was|were)?\s*(?:not (?:recorded|available|set|given|listed)|missing|empty|blank)\b",
)


async def _vendor_contact(port, message, query, result) -> None:
    """ISS-0454 ⑦: a vendor with no contact name and a contact email or phone —
    said from the row, and the narrator's "no contact recorded" taken out."""
    if result.get("entity") != "vendor" or not _ASKS_CONTACT.search(message or ""):
        return
    rows = result.get("rows") or []
    if not 1 <= len(rows) <= 5:
        return
    en, zh = [], []
    for r in rows:
        if r.get("contact_name") or not (r.get("contact_email") or r.get("phone")):
            continue
        who = r.get("name") or r.get("code") or "This vendor"
        got_en = [f"Contact Email {r['contact_email']}"] if r.get("contact_email") else []
        got_en += [f"Phone {r['phone']}"] if r.get("phone") else []
        got_zh = [f"联系邮箱（Contact Email）{r['contact_email']}"] if r.get("contact_email") else []
        got_zh += [f"电话 {r['phone']}"] if r.get("phone") else []
        en.append(f"{who} has no contact name recorded; its contact is " + ", ".join(got_en) + ".")
        zh.append(f"{who} 没有填写联系人姓名，联系方式：" + "，".join(got_zh) + "。")
    if not en:
        return
    _say(result, "vendor_contact", " ".join(en), "".join(zh))
    _overrule(result, "vendor_contact", _NO_CONTACT, first=False)


_SUPPLEMENTS = (*_SUPPLEMENTS, _vendor_contact)


# ── MRP: how long the stock lasts, what to order now, stock age (AST-065) ────
#
# How long the stock lasts (Cassie 2026-12-02, option A: down the plan week by
# week): the MRP run has already taken the planned weekly need off the stock and
# raised a purchase suggestion for each week that falls short, so the first such
# week of a material is where its stock runs out. Read from the latest run, never
# worked out again here. Said as "by the current MRP plan".

_ASKS_COVER = re.compile(r"够用|能撑|撑多久|撑几周|用到什么时候|还能用几|多久会缺|什么时候缺|"
                         r"how long .{0,20}last|weeks? of (stock|supply)|run out|cover", re.I)
_ASKS_ORDER_NOW = re.compile(r"该下单|要下单|需要下单|什么时候下单|下单日期|过了下单|来不及|"
                             r"order (now|today|this week)|order date|should (we|i) order|overdue order", re.I)
_ASKS_STOCK_AGE = re.compile(r"库龄|放了多久|存放.{0,4}(多久|多长)|stock age|ageing stock|aging stock|"
                             r"how long .{0,10}(in stock|stored)", re.I)
_MRP_ENTITIES = ("wms_inventory_lot", "mrp_purchase_suggestion", "mrp_mps_line", "mrp_forecast_line")
_ORDER_SOON_DAYS = 7
_SHOWN = 10


def _material(query: dict) -> str | None:
    for c in query.get("where") or []:
        if c.get("field") == "material_code" and c.get("op") == "eq" and isinstance(c.get("value"), str):
            return c["value"]
    return None


async def _read_or_none(port, query: dict) -> list[dict] | None:
    """The rows, or None when they cannot be read: refused (a field this Assistant's
    copy of mrp.yaml lacks — the computed MRP fields are mrp-api's, AST-065) or not
    the caller's to see. Never "no rows", which the MRP sentences would take for
    "nothing short" or "nothing to order"."""
    try:
        out = await port.query(query)
    except assistant_port.QueryRejected:
        return None
    return None if out.get("denied") else out.get("rows") or []


async def _stock_cover(port, message, query, result) -> None:
    if not _ASKS_COVER.search(message or "") or result.get("entity") not in _MRP_ENTITIES:
        return
    code = _material(query)
    if not code:
        return
    stock = await _read_or_none(port, {"entity": "wms_inventory_lot", "metrics": ["available"], "group_by": ["uom"],
                                       "where": [{"field": "material_code", "op": "eq", "value": code}]})
    short = await _read_or_none(port, {"entity": "mrp_purchase_suggestion",
                                       "select": ["need_week", "net_qty", "gross_qty"],
                                       "where": [{"field": "material_code", "op": "eq", "value": code},
                                                 {"field": "net_qty", "op": "gt", "value": 0}],
                                       "order_by": {"field": "need_week"}, "limit": 1})
    if stock is None or short is None:
        return
    have_parts = [f"{calc.quantity(r.get('available'))} {r.get('uom') or ''}".strip() for r in stock]
    have, have_en = "；".join(have_parts) or "0", "; ".join(have_parts) or "0"
    if short:
        week = str(short[0]["need_week"])[:10]
        en = (f"{code}: available {have_en} (as the Inventory page counts it). By the current MRP plan the stock "
              f"covers the planned need up to the week of {text_date(week)}; that week it is short "
              f"{calc.quantity(short[0]['net_qty'])} (planned need that week {calc.quantity(short[0]['gross_qty'])}).")
        zh = (f"{code}：可用 {have}（和 Inventory 页面的算法一样）。按目前的 MRP 计划，库存能满足到 "
              f"{text_date(week)} 那一周之前；那一周开始缺 {calc.quantity(short[0]['net_qty'])}"
              f"（那周计划需求 {calc.quantity(short[0]['gross_qty'])}）。")
    else:
        en = (f"{code}: available {have_en}. The current MRP plan has no week in which it falls short, so the stock "
              f"covers the plan's whole horizon (or the material has no planned need).")
        zh = (f"{code}：可用 {have}。目前的 MRP 计划里没有哪一周会缺，库存能满足整个计划期"
              f"（或者计划里没有这个物料的需求）。")
    en += " This follows the MRP plan: if the plan changes, so does the answer."
    zh += "这是按 MRP 计划算的，计划变了结果也会变。"
    _say(result, "stock_cover", en, zh)
    _overrule(result, "stock_cover", _other_percents([]))


def _order_line(r: dict, zh: bool) -> str:
    d = int(r.get("days_to_order_date") or 0)
    if zh:
        when = f"已过下单日期 {-d} 天" if d < 0 else ("今天" if d == 0 else f"还有 {d} 天")
        return (f"{r['material_code']}（{r.get('partner_code') or '无供应商'}）下单日期 {text_date(r['order_date'])}，"
                f"{when}，建议量 {calc.quantity(r['suggested_qty'])}")
    when = f"{-d} days past the order date" if d < 0 else ("today" if d == 0 else f"in {d} days")
    return (f"{r['material_code']} ({r.get('partner_code') or 'no supplier'}) order by "
            f"{text_date(r['order_date'])}, {when}, suggested {calc.quantity(r['suggested_qty'])}")


async def _order_now(port, message, query, result) -> None:
    if not _ASKS_ORDER_NOW.search(message or "") or result.get("entity") not in _MRP_ENTITIES:
        return
    keep = [c for c in query.get("where") or [] if c.get("field") in ("material_code", "partner_code")]
    rows = await _read_or_none(port, {"entity": "mrp_purchase_suggestion",
                                      "select": ["material_code", "partner_code", "need_week", "order_date",
                                                 "days_to_order_date", "suggested_qty"],
                                      "where": [*keep, {"field": "days_to_order_date", "op": "lte",
                                                        "value": _ORDER_SOON_DAYS}],
                                      "order_by": {"field": "order_date"}, "limit": 100})
    if rows is None:
        return
    if not rows:
        en = f"No purchase suggestion of the current MRP run has to be ordered within {_ORDER_SOON_DAYS} days."
        zh = f"目前 MRP 结果里没有 {_ORDER_SOON_DAYS} 天内需要下单的采购建议。"
    else:
        late = sum(1 for r in rows if int(r.get("days_to_order_date") or 0) < 0)
        more_en = f" (first {_SHOWN} of {len(rows)})" if len(rows) > _SHOWN else ""
        more_zh = f"（共 {len(rows)} 条，只列前 {_SHOWN} 条）" if len(rows) > _SHOWN else ""
        en = (f"Order date passed: {late}; due within {_ORDER_SOON_DAYS} days: {len(rows) - late}. "
              + "; ".join(_order_line(r, False) for r in rows[:_SHOWN]) + "." + more_en)
        zh = (f"已过下单日期 {late} 条，{_ORDER_SOON_DAYS} 天内要下单 {len(rows) - late} 条。"
              + "；".join(_order_line(r, True) for r in rows[:_SHOWN]) + "。" + more_zh)
    _say(result, "order_now", en, zh)


_STOCK_AGE = ((0, 30, "0–30"), (31, 90, "31–90"), (91, 180, "91–180"), (181, None, "180+"))


async def _stock_age(port, message, query, result) -> None:
    if not _ASKS_STOCK_AGE.search(message or "") or result.get("entity") not in _MRP_ENTITIES:
        return
    keep = [c for c in query.get("where") or [] if c.get("field") in ("material_code", "warehouse_id")]
    per: dict = {}
    for lo, hi, name in _STOCK_AGE:
        where = [*keep, {"field": "days_in_stock", "op": "gte", "value": lo}]
        if hi is not None:
            where.append({"field": "days_in_stock", "op": "lte", "value": hi})
        rows = await _read_or_none(port, {"entity": "wms_inventory_lot", "metrics": ["count", "qty"],
                                          "group_by": ["uom"], "where": where})
        if rows is None:
            return
        for r in rows:
            per.setdefault(r.get("uom") or "", {})[name] = (int(r.get("count") or 0), r.get("qty"))
    if not per:
        return
    en, zh = ["Stock by days since inbound:"], ["库存按入库天数分段："]
    for uom, got in sorted(per.items()):
        cells = [(n, got.get(n, (0, 0))) for _a, _b, n in _STOCK_AGE]
        en.append(f"{uom}: " + "; ".join(f"{n} days {c} lots, {calc.quantity(q)}" for n, (c, q) in cells) + ".")
        zh.append(f"{uom}：" + "；".join(f"{n} 天 {c} 批，{calc.quantity(q)}" for n, (c, q) in cells) + "。")
    _say(result, "stock_age", " ".join(en), "".join(zh))


_SUPPLEMENTS = (*_SUPPLEMENTS, _stock_cover, _order_now, _stock_age)


# ── Batch 4: trends, shares so far, prices, receipt discrepancies (AST-066) ──

_ASKS_DISCREPANCY = re.compile(r"差异率|差异比例|有问题的比例|损坏率|破损率|收货问题|"
                               r"discrepancy rate|damage rate|how often .{0,20}(damaged|short|discrepan)", re.I)


async def _receipt_discrepancy(port, message, query, result) -> None:
    """Receipt lines marked discrepancy or damaged (the line's condition, as on the
    receipt) out of all receipt lines asked about."""
    if not _ASKS_DISCREPANCY.search(message or "") or result.get("entity") not in ("gr_line", "goods_receipt"):
        return
    entity = result["entity"]
    keep = [c for c in query.get("where") or [] if c.get("field") not in ("condition", "lines.condition")]
    period = {"period": query["period"]} if query.get("period") else {}
    cond = "condition" if entity == "gr_line" else "lines.condition"
    if entity != "gr_line":
        return          # counted on lines: a receipt can hold good and damaged lines
    every = await _rows(port, {"entity": "gr_line", "metrics": ["count"], **period, "where": keep})
    bad = await _rows(port, {"entity": "gr_line", "metrics": ["count"], "group_by": [cond], **period,
                             "where": [*keep, {"field": cond, "op": "in", "value": ["discrepancy", "damaged"]}]})
    total = sum(int(r.get("count") or 0) for r in every)
    if not total:
        return
    by = {r.get(cond): int(r.get("count") or 0) for r in bad}
    n = sum(by.values())
    pct = calc.percent(n, total)
    _say(result, "receipt_discrepancy",
         f"Receipt lines marked on arrival: {by.get('discrepancy', 0)} with a discrepancy and {by.get('damaged', 0)} "
         f"damaged, {n} of {total} lines ({n} ÷ {total} = {pct}%).",
         f"收货时标记的问题行：差异 {by.get('discrepancy', 0)} 行，损坏 {by.get('damaged', 0)} 行，"
         f"共 {total} 行中的 {n} 行（{n} ÷ {total} = {pct}%）。")
    _overrule(result, "receipt_discrepancy", _other_percents([pct]))


# Month after month: the change from each month to the next, by code, for a total
# grouped by month (created_at:month and the like), per currency.

_ASKS_TREND = re.compile(r"趋势|环比|每月|每个月|逐月|按月|月度|变化|trend|month over month|monthly|by month|each month", re.I)
_TREND_SHOWN = 12


def _trend(port, message, query, result) -> None:
    grain = next((g for g in query.get("group_by") or [] if str(g).endswith(":month")), None)
    if not grain or not _ASKS_TREND.search(message or "") or result.get("comparison") \
            or result.get("period_comparison"):
        return
    entity = REGISTRY.get(result.get("entity") or "")
    metrics = [k for k in query.get("metrics") or []
               if entity and k in entity.metrics and entity.metrics[k].fn in ("sum", "count")]
    if not metrics or [g for g in query.get("group_by") or [] if g not in (grain, result.get("currency_split"))]:
        return
    metric, split = metrics[0], result.get("currency_split")
    count = entity.metrics[metric].fn == "count"
    fmt = calc.quantity if count else calc.money
    series: dict = {}
    for r in result.get("rows") or []:
        series.setdefault(r.get(split) if split else "", []).append((str(r.get(grain))[:7], r.get(metric)))
    en, zh, pcts = [], [], []
    label, label_zh = _metric_words(entity, metric)
    for cur, points in sorted(series.items(), key=lambda kv: str(kv[0])):
        points.sort()
        points = points[-_TREND_SHOWN:]
        unit = f"{cur} " if cur and not count else ""
        e, z = [f"{points[0][0]} {unit}{fmt(points[0][1])}"], [f"{points[0][0]} {unit}{fmt(points[0][1])}"]
        for (_m0, v0), (m1, v1) in zip(points, points[1:]):
            c = calc.change(v1, v0)
            p = f", {calc.signed(c['change_pct'], c['change_pct'])}%" if c["change_pct"] is not None else ""
            pz = f"，{calc.signed(c['change_pct'], c['change_pct'])}%" if c["change_pct"] is not None else ""
            e.append(f"{m1} {unit}{fmt(v1)} ({calc.signed(fmt(c['change']), c['change'])}{p})")
            z.append(f"{m1} {unit}{fmt(v1)}（{calc.signed(fmt(c['change']), c['change'])}{pz}）")
            if c["change_pct"] is not None:
                pcts.append(c["change_pct"])
        en.append(f"{label}{f' ({cur})' if cur else ''}, month by month with the change from the month before: "
                  + "; ".join(e) + ".")
        zh.append(f"{label_zh}{f'（{cur}）' if cur else ''}按月及比上月的变化：" + "；".join(z) + "。")
    if not en:
        return
    _say(result, "trend", " ".join(en), "".join(zh))
    _overrule(result, "trend", _other_percents(pcts), first=False)


# A material's purchase price, order after order: each change and its percent, and
# the average, lowest and highest, from the PO lines the asker may see.

_ASKS_PRICE = re.compile(r"单价|价格|价钱|price", re.I)
_ASKS_PRICE_CHANGE = re.compile(r"变化|涨|降|波动|历史|走势|最近几次|每次|change|history|trend|went up|went down|rise|drop", re.I)
_PRICES = 20


async def _price_change(port, message, query, result) -> None:
    if not (_ASKS_PRICE.search(message or "") and _ASKS_PRICE_CHANGE.search(message or "")):
        return
    if result.get("entity") != "po_line":
        return
    material = next((c.get("value") for c in query.get("where") or []
                     if c.get("field") in ("material_id", "supplier_item_id") and c.get("op") == "eq"), None)
    if not material:
        return
    field = next(c.get("field") for c in query["where"] if c.get("value") == material)
    rows = await _rows(port, {"entity": "po_line",
                              "select": ["order.number", "order.created_at", "unit_price", "unit", "order.currency"],
                              "where": [{"field": field, "op": "eq", "value": material}],
                              "order_by": {"field": "order.created_at", "desc": True}, "limit": _PRICES})
    rows = [r for r in rows if r.get("unit_price") is not None][::-1]
    if len(rows) < 2:
        return
    by_cur: dict = {}
    for r in rows:
        by_cur.setdefault((r.get("order.currency") or "", r.get("unit") or ""), []).append(r)
    en, zh, pcts = [], [], []
    for (cur, unit), rs in by_cur.items():
        prices = [calc.number(r["unit_price"]) for r in rs]
        e, z = [], []
        for prev, r in zip(rs, rs[1:]):
            c = calc.change(r["unit_price"], prev["unit_price"])
            p = f" ({calc.signed(c['change_pct'], c['change_pct'])}%)" if c["change_pct"] is not None else ""
            e.append(f"{r['order.number']} {text_date(str(r['order.created_at'])[:10])} {cur} {r['unit_price']}{p}")
            z.append(f"{r['order.number']}（{text_date(str(r['order.created_at'])[:10])}）{cur} {r['unit_price']}"
                     + (f"（{calc.signed(c['change_pct'], c['change_pct'])}%）" if c["change_pct"] is not None else ""))
            if c["change_pct"] is not None:
                pcts.append(c["change_pct"])
        avg = (sum(prices) / len(prices)).quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
        first = rs[0]
        en.append(f"{material}, price per {unit or 'unit'} in {cur} over {len(rs)} PO lines: first "
                  f"{first['order.number']} {cur} {first['unit_price']}; then " + "; ".join(e)
                  + f". Average {cur} {avg:f}, lowest {cur} {min(prices):f}, highest {cur} {max(prices):f}.")
        zh.append(f"{material} 每{unit or '单位'}单价（{cur}，共 {len(rs)} 行 PO）：最早 {first['order.number']} "
                  f"{cur} {first['unit_price']}；之后 " + "；".join(z)
                  + f"。平均 {cur} {avg:f}，最低 {cur} {min(prices):f}，最高 {cur} {max(prices):f}。")
    _say(result, "price_change", " ".join(en), "".join(zh))
    _overrule(result, "price_change", _other_percents(pcts), first=False)


_PLAIN = (*_PLAIN, _trend)
_SUPPLEMENTS = (*_SUPPLEMENTS, _receipt_discrepancy, _price_change)


# ── OA: mileage and meal caps from the Expense Config (AST-067) ──────────────
#
# Worked out by code from OA's own Expense Config (oa_policy — the figures the claim
# forms use), never from remembered defaults. Mileage: km × the policy rate, a round
# trip counted twice, a warning past the most km per claim (it does not block,
# OA MIL). Meals and incidentals: caps apply per line (OA TRV-004); several days of
# caps added together are only that — OA has no per-day total (OI-04); a line over
# its cap is flagged, not blocked (TRV-005). Decided by Cassie 2026-12-02.

_KM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:公里|千米|km|kilomet)", re.I)
_ROUND_TRIP = re.compile(r"来回|往返|往返程|round[- ]trip|there and back|return trip", re.I)
_ASKS_CLAIM = re.compile(r"报|能报|可以报|报销|claim|reimburs|how much|多少", re.I)
_MEALS = (("breakfast", re.compile(r"早餐|早饭|breakfast", re.I), "早餐", "Breakfast"),
          ("lunch", re.compile(r"午餐|午饭|中饭|lunch", re.I), "午餐", "Lunch"),
          ("dinner", re.compile(r"晚餐|晚饭|dinner|supper", re.I), "晚餐", "Dinner"),
          ("incidental", re.compile(r"杂费|incidental", re.I), "杂费", "Incidental"))
_ASKS_MEAL = re.compile(r"餐|饭|饭费|伙食|meal|per diem|杂费|incidental|breakfast|lunch|dinner", re.I)
_DAYS = re.compile(r"(\d+)\s*(?:天|日|days?)", re.I)
# A meal question is a calculation only when it asks for a limit or names an amount:
# "餐费需要收据吗" stays a rule question for OA's own answer.
_ASKS_CAP = re.compile(r"上限|限额|最多|最高|能报多少|可以报多少|报多少|超|标准|limit|cap|max|how much|allowance", re.I)
_MONEY_IN = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:块|元|加币|刀|cad|\$|dollars?)?(?![\d%])", re.I)


async def oa_estimate(port, message: str) -> dict | None:
    """A reply for a mileage or a meal-cap question worked out by code; None for any
    other question (or when the Expense Config cannot be read — then the usual OA
    answer says the rule without figures)."""
    text = message or ""
    km = _KM.search(text)
    meal = bool(_ASKS_MEAL.search(text)) and not km and bool(
        _ASKS_CAP.search(text) or _MONEY_IN.search(_DAYS.sub(" ", text)))
    if not (km and _ASKS_CLAIM.search(text)) and not meal:
        return None
    try:
        p = await port.ask("oa_policy")
    except Exception:  # noqa: BLE001 — no figures is said by the usual OA answer
        log.info("answer_facts | oa_policy could not be read", exc_info=True)
        return None
    chinese = reply_language.detect(message) == "Chinese (Simplified)"
    if km:
        return _mileage(text, km, p, chinese)
    return _meals(text, p, chinese)


def _mileage(text: str, km, p: dict, chinese: bool) -> dict:
    one_way = calc.number(km.group(1).replace(",", ""))
    trips = 2 if _ROUND_TRIP.search(text) else 1
    total_km = one_way * trips
    rate = calc.number(p["rate"])
    amount = (total_km * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    most = calc.number(str(p.get("max_km") or "0").replace(",", ""))
    km_en = (f"{calc.quantity(one_way)} km × 2 (round trip) = {calc.quantity(total_km)} km" if trips == 2
             else f"{calc.quantity(total_km)} km")
    km_zh = (f"{calc.quantity(one_way)} 公里 × 2（来回）= {calc.quantity(total_km)} 公里" if trips == 2
             else f"{calc.quantity(total_km)} 公里")
    en = (f"Mileage claim: {km_en} × CAD {p['rate']}/km (the policy rate in Expense Config) = "
          f"CAD {calc.money(amount)}.")
    zh = (f"里程报销：{km_zh} × 每公里 CAD {p['rate']}（Expense Config 里的政策费率）= CAD {calc.money(amount)}。")
    if most and total_km > most:
        en += (f" That is more than the {p['max_km']} km a claim may carry by policy: the form shows a warning "
               f"but does not stop the submission.")
        zh += f"超过了政策规定的单次最多 {p['max_km']} 公里：表单会提示，但不会阻止提交。"
    return _oa_reply(en, zh, chinese)


def _meals(text: str, p: dict, chinese: bool) -> dict:
    named = [(k, zh_, en_) for k, rx, zh_, en_ in _MEALS if rx.search(text)]
    amounts = [calc.number(m.group(1)) for m in _MONEY_IN.finditer(_DAYS.sub(" ", text))]
    days = _DAYS.search(text)
    caps_en = "; ".join(f"{en_} CAD {p[k]}" for k, _rx, _z, en_ in _MEALS)
    caps_zh = "；".join(f"{zh_} CAD {p[k]}" for k, _rx, zh_, _e in _MEALS)
    if len(named) == 1 and amounts:
        k, zh_, en_ = named[0]
        spent, cap = amounts[0], calc.number(p[k])
        if spent > cap:
            over = spent - cap
            en = (f"{en_} CAD {calc.money(spent)} is over its cap of CAD {p[k]} by CAD {calc.money(over)} "
                  f"({calc.money(spent)} − {p[k]}). The line can still be claimed: it is flagged Over limit and "
                  f"the claim marked over budget, not blocked.")
            zh = (f"{zh_} CAD {calc.money(spent)} 超过上限 CAD {p[k]}，超出 CAD {calc.money(over)}"
                  f"（{calc.money(spent)} − {p[k]}）。仍然可以报：这一行会标\"超限\"，报销单标为超预算，但不会被阻止。")
        else:
            en = f"{en_} CAD {calc.money(spent)} is within its cap of CAD {p[k]}."
            zh = f"{zh_} CAD {calc.money(spent)} 没有超过上限 CAD {p[k]}。"
        return _oa_reply(en, zh, chinese)
    en = f"Meal and incidental caps per line (Expense Config): {caps_en}."
    zh = f"餐费和杂费每一行的上限（Expense Config）：{caps_zh}。"
    if days:
        n = int(days.group(1))
        keys = [k for k, *_ in named] or [k for k, *_ in _MEALS]
        per_day = sum((calc.number(p[k]) for k in keys), Decimal(0))
        total = per_day * n
        parts = " + ".join(p[k] for k in keys)
        en += (f" Over {n} days at most: ({parts}) × {n} = CAD {calc.money(total)} — the caps added together; "
               f"OA checks each line, not a total per day.")
        zh += (f"{n} 天最多：（{parts}）× {n} = CAD {calc.money(total)}。这只是把每项上限加起来，"
               f"OA 是逐行检查上限的，没有每天合计的限制。")
    return _oa_reply(en, zh, chinese)


def _oa_reply(en: str, zh: str, chinese: bool) -> dict:
    out = {"answer": zh if chinese else en, "kind": "oa_estimate", "query": None,
           "sources": {"entity": "OA Expense Config", "row_count": 1, "complete": True}}
    if not chinese:
        out["_fixed_text"] = True
    return out
