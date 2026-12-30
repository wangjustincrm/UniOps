"""Replies the code writes whole, from the data, for questions the narrator
kept getting wrong even with the right rows in front of it (the 11-11 follow-up, the
points left over from round 2).

The bar (user, 11-10): with Haiku not cooperating at all the reply must still
be right, and it must never carry a sentence that contradicts the code's
facts. Appending the right figure under a wrong one does not meet it, so
each question here gets a reply written entirely by code — no narrator:

  * "供应商 Amazon 还有多少可用贷项？" asked three times: 14 credits each time,
    totals 600.20 / 600.19 / 570.09, the page CAD 570.11. The narrator was
    adding up the rows itself (ISS-0021 ④). Count and total per currency are
    now summed by the controlled query (the Remaining column the Vendor
    Credits → Available tab shows).
  * "PA-20261016-0005 扣掉贷项后实际付多少？" — "数据中并未显示有贷项", then on
    the follow-up "Amazon 没有任何可用贷项", against 14 on the page. A PA that
    is not paid yet has no credits on it: they are netted when the payment
    is executed (VC-005 / PAY-002). Said, with the vendor's available credits
    in the PA's currency (ISS-0056).
  * "PO-576-2610-01 是邮件下单还是在线下单？发给了谁？什么时候发的？" — "下单方式…
    没有记录", the recipient given as the vendor's name, while the History
    tab says "Issue by procurement officer — Forough Salehi — Order placed
    online". The message also splits into three parts, the last two with no
    PO in them. Answered whole from the PO's placement record and its issue
    event (ISS-0045). The email subject is not stored (decided 21/10).
  * "有几个承运商？" — counted on Freight → Carriers (ISS-0021 ③).
  * "PO-079-2605-03 已经发给供应商了吗？" — "已经发给供应商 … 了", then "还没有发给
    供应商", neither on record (ISS-0013). Answered from the placement record.
  * "PA-20261013-0003 的汇款通知发给供应商了吗？" — "尚未发给供应商" twice, over Sent
    in Finance (ISS-0066). Answered from Finance's remittance log.
  * "总用户数、活跃用户数、部门数、各角色的用户数分别是多少？" — three of four answered,
    the fourth "not looked up" (ISS-0037). All from the asker's own dashboard.

And for lists the narrator writes itself, `complete_listing` makes the list
as long as the count it was given (ISS-0050: "18 家" over a table of 17).

Every read goes through the caller's gates: documents via
document_chain.find (the entity's permission and row scope), figures via the
controlled query (both gates). What the caller may not see is left to the
ordinary route, which says so.

Facts and words are kept apart (assistant split, step 3.2, 2026-11-24): each
`*_facts` function reads the data and returns plain JSON values only — no ORM
objects, no sentences — so it can later be served by the module that owns the
data; the functions that write the reply take those facts and do no reading of
their own. Behaviour is unchanged.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from decimal import Decimal

from app.core import doc_numbers
from app.core.display_dates import text_date, text_datetime
from app.core.ontology import BOOL, DATE, DATETIME, ENUM, MONEY, REGISTRY
from app.core.plant_time import plant_today
from app.services import (answer_facts, assistant_constants, assistant_port, code_answers, period_words,
                          query_conditions, question_routes, reply_language, rule_book)

log = logging.getLogger(__name__)

# ── Recognising the questions ────────────────────────────────────────────────

_CREDIT = re.compile(r"贷项|贷记|\bvendor credits?\b|\bcredit(?:s|\s+notes?)?\b", re.I)
# A question about a vendor's credits that asks what there is — not "what do I
# need to record a manual credit" (a rule card) or "how are they netted".
_CREDIT_WHAT = re.compile(
    r"多少|哪些|哪几|几张|几笔|有没有|是否有|有.{0,6}吗|可用|余额|剩|还有|明细|列出|"
    r"\bhow (?:much|many)\b|\bwhich\b|\bwhat credits\b|\bavailable\b|\bremaining\b|"
    r"\blist\b|\bany\b", re.I)
_HOW = re.compile(r"怎么|如何|规则|\bhow (?:are|is|do|does)\b|\brule", re.I)
# Which credits a vendor question is about; available unless it says otherwise.
_CREDIT_STATUS = (
    ("pending_review", re.compile(r"待审|审核|pending", re.I)),
    ("void", re.compile(r"作废|\bvoid", re.I)),
    ("exhausted", re.compile(r"用完|用尽|exhausted|used up", re.I)),
)
_PLACED = re.compile(
    r"邮件下单|在线下单|网上下单|下单方式|怎么下的单|如何下的单|谁下的单|"
    r"什么时候下(?:的)?单|哪天下(?:的)?单|下单时间|"
    r"发给了?谁|发给哪|发到哪|发送给|收件人|什么时候发|何时发|几时发|哪天发|发送时间|"
    r"\bplaced\b|\bplace(?:d)? (?:the )?order|\bby e-?mail\b|\bonline\b|\bsent\b|\brecipient\b",
    re.I)
# A rule question that happens to use placing words (round 2 misroute check).
_RULE_ASKED = re.compile(r"谁可以|谁能|能不能|可不可以|怎么|如何|\bwho can\b|\bcan i\b|\bhow (?:do|can|to)\b", re.I)
# About this page's order itself, when only the page names the PO.
_PLACED_HERE = re.compile(
    r"(?:这张|这个|该|此|本)\s*(?:PO|单|订单|采购订单)|邮件下单|在线下单|网上下单|下单方式|谁下的单|"
    r"发给了?谁|收件人|\bthis (?:po|order)\b", re.I)


_CARRIERS = re.compile(
    r"^(?:系统里|系统中|现在|目前|一共|总共|freight\s*里)?\s*(?:有|共有)?\s*(?:几|多少|哪些|哪几)个?"
    r"(?:快递)?(?:承运商|快递公司)|^\s*(?:how many|which|what) (?:courier )?carriers\b",
    re.I)


def _lang(message: str) -> str:
    return code_answers.lang_of(message)


def _money(value) -> str:
    return f"{Decimal(value or 0):,.2f}"


def _dmy(value) -> str:
    return text_date(str(value)[:10]) if value else ""


def _local(moment: datetime | None) -> str:
    """A moment as the pages show it: plant time (Company Settings time zone),
    2026-NOV-11 14:30 (UI-DATE-002)."""
    return text_datetime(moment)


async def _rows(port, query: dict) -> list[dict] | None:
    """The controlled query's rows, or None when the caller may not see them."""
    try:
        out = await port.query(query)
    except assistant_port.QueryRejected:  # pragma: no cover — the queries here are fixed
        log.exception("fact_replies | fixed query rejected | %s", query)
        return None
    return None if out.get("denied") else (out.get("rows") or [])


# ── Entry point ──────────────────────────────────────────────────────────────

async def answer(port, message: str, context: dict | None,
                 history: list | None = None, whole: bool = True) -> dict | None:
    """The code's whole reply, or None to let the question take its route.

    `whole`: the message as typed (not one part of a split one). A message
    that asks several things is left to be split — except a PO placement
    question, whose parts ("发给了谁？", "什么时候发的？") name no PO of their own,
    a remittance question, the same, and a list of dashboard figures.
    """
    numbers = doc_numbers.find_all(message)
    if not numbers and (out := _which_dates(message, history)) is not None:
        return out      # "这里的'上周'是哪几天？按什么日期算的？" — before any split (ISS-0072)
    if (out := await _remittance(port, message, numbers, context, history)) is not None:
        return out
    if whole and not numbers and (items := dashboard_items(message)):
        if (out := await dashboard(port, items, message)) is not None:
            return out
    parts = question_routes.split(message) if whole else [message]
    if len(parts) >= 2:
        if all(_asks_placing(p) for p in parts):
            return await _placement(port, message, numbers, context)
        return None
    if _asks_placing(message) and (out := await _placement(port, message, numbers,
                                                           context)) is not None:
        return out
    if _CREDIT.search(message) and not rule_book.pinned_for(message):
        pas = [n for p, n, *_ in numbers if p == "PA"]
        others = [n for p, n, *_ in numbers if p != "PA"]
        if others:
            return None
        if len(pas) == 1:
            return await _pa_credits(port, message, pas[0])
        if not pas:
            return await _vendor_credits(port, message, history, context)
        return None
    if not numbers and _CARRIERS.search(message.strip()):
        return await _carriers(port, message)
    if not numbers and asks_paid_pa_invoices(message):
        return await _paid_pa_invoices(port, message)
    return None


# ── ISS-0045 / ISS-0013: how a PO was placed, to whom, when; was it sent ─────

def _asks_placing(message: str) -> bool:
    return bool(_PLACED.search(message)) or answer_facts.asks_if_sent(message)


async def placement_facts(port, number: str) -> dict | None:
    """How a PO was placed: its placement record and its latest issue event.
    None when the caller cannot see the PO (or it does not exist)."""
    return await port.ask("placement", number=number)


def _moment(iso: str | None) -> datetime | None:
    return datetime.fromisoformat(iso) if iso else None


def placement_sentences(f: dict) -> tuple[str, str]:
    """(English, Chinese) reply for placement_facts — words only, no reading."""
    who, role = f["issuer_name"], f["issuer_role_label"]
    when = _local(_moment(f["placed_at"]) or (_moment(f["issue_event_at"]) if f["issued"] else None))
    method = f["method"]
    n = f["number"]
    status = f["status"]
    by_en = f" by {who}" + (f" ({role})" if role else "") if who else ""
    by_zh = f"由 {who}" + (f"（{role}）" if role else "") if who else ""
    if method == "email" and f.get("email_failed_at"):
        # ISS-0438: the email could not be sent (ISS-0386) — never "was sent".
        not_en, not_zh = answer_facts.email_not_sent_sentences(
            n, f["email_to"], f["email_failed_at"], f.get("email_error"))
        en = f"{n} was placed by email{by_en} on {when}. " + not_en.split(": ", 1)[1]
        zh = f"{n} 是邮件下单：{when} {by_zh}在 EPMS 下单。" + not_zh.split("：", 1)[1]
    elif method == "email":
        to = f["email_to"]
        en = (f"{n} was placed by email{by_en} on {when}. The order email was sent to "
              f"{to or '(no address recorded)'} at that time ({when}, plant time). EPMS does "
              f"not record whether the vendor received or read it, and does not keep the "
              f"email's subject.")
        zh = (f"{n} 是邮件下单：{when} {by_zh}在 EPMS 下单，订单邮件当时（{when}，工厂本地时间）"
              f"发送到 {to or '（未记录地址）'}。EPMS 不记录供应商是否收到或已读，也不保存邮件主题。")
    elif method == "online":
        ref = f["reference"]
        en = (f"{n} was placed online{by_en} on {when} (History: \"Order placed online\""
              + (f", portal reference {ref}" if ref else "") + "). An online order is placed on "
              f"the vendor's own portal and only confirmed in EPMS, so EPMS sent no email — "
              f"there is no recipient or send time.")
        zh = (f"{n} 是在线下单：{when} {by_zh}在 EPMS 确认下单（History 记录为 \"Order placed online\""
              + (f"，门户订单参考号 {ref}" if ref else "") + "）。在线下单是在供应商自己的网站/门户上下单，"
              f"EPMS 只做确认，没有发送邮件，所以没有收件人和发送时间。")
    elif method == "nc":
        en = (f"{n} was placed in NC (an order mirrored from NC){' on ' + when if when else ''}; "
              f"EPMS sent no email for it, so there is no recipient or send time in EPMS.")
        zh = (f"{n} 是在 NC 下单的（从 NC 同步过来的订单）{'，下单时间 ' + when if when else ''}；"
              f"EPMS 没有为它发送邮件，所以 EPMS 里没有收件人和发送时间。")
    elif answer_facts.not_placed(status, method, f["placed_at"]):
        en = (f"{n} has not been placed with the vendor yet (status {status}), so it has no "
              f"placement method, recipient or send time.")
        zh = f"{n} 还没有向供应商下单（状态 {status}），所以还没有下单方式、收件人和发送时间。"
    else:
        en, zh = answer_facts.no_placement_record(n, status)
    return en, zh


def _sent_sentences(f: dict) -> tuple[str, str]:
    """The answer to "was it sent to the vendor?" alone — the sentence every other
    route says first (answer_facts.say_how_placed)."""
    en, zh = answer_facts.how_placed_sentences([{
        "number": f["number"], "status": f["status"], "place_order_method": f["method"],
        "place_order_email_to": f["email_to"],
        "vendor_email_failed_at": f.get("email_failed_at"),
        "vendor_email_error": f.get("email_error"),
        "placed_at": f["placed_at"] or (f["issue_event_at"] if f["issued"] else None)}])
    return en[0], zh[0]


async def _placement(port, message, numbers, context) -> dict | None:
    pos = [n for p, n, *_ in numbers if p == "PO"]
    if len(numbers) != len(pos) or len(pos) > 1:
        return None
    if _RULE_ASKED.search(message):
        return None     # "谁可以执行 Place Order？" is a rule question, not this PO's record
    if _REMITTANCE.search(message):
        return None     # sent, but not the order
    if not pos and (context or {}).get("doc_type") == "po" and (context or {}).get("doc_number"):
        # Only the open page names the PO: the question must be about this
        # order's placing ("每日摘要邮件什么时候发？" asked on a PO page is not).
        if not (_PLACED_HERE.search(message) or answer_facts.asks_if_sent(message)):
            return None
        pos = [context["doc_number"]]
    if not pos:
        return None
    facts = await placement_facts(port, pos[0])
    if facts is None:
        return None     # "not found / not yours" is said by the ordinary route
    lang = _lang(message)
    en, zh = placement_sentences(facts) if _PLACED.search(message) else _sent_sentences(facts)
    return code_answers.reply(zh if lang == "zh" else en, lang, kind="answer",
                              sources={"document": facts["number"], "complete": True})


# ── ISS-0066: the remittance advice, from Finance's log ──────────────────────

_REMITTANCE = re.compile(r"汇款(?:通知|单|邮件|建议)?|\bremittance", re.I)
# It was (not) sent: said of a payment already talked about, with no number in it.
_SENT_ALREADY = re.compile(
    r"(?:发|寄|送)(?:送|出|过)?(?:给|到)?[^，。,.？?]{0,8}了(?:吗|没|么)|发没发|有没有(?:发|寄|送)|"
    r"是否(?:已经?)?(?:发|寄|送)|(?:发|寄)给了?谁|什么时候发的|"
    r"\b(?:was|has|have|is|did)\b[^?]{0,30}\bremittance\b[^?]{0,30}\b(?:sent|emailed|go out)", re.I)
_NOT_THE_RECORD = re.compile(
    r"怎么|如何|怎样|为什么|为何|谁(?:可以|能|来|负责|发的?)|能不能|可不可以|可以|会(?:不会)?|自动|需要|应该|"
    r"\bhow (?:do|can|to)\b|\bwho (?:can|sends|should)\b|\bwhy\b|\bcan i\b|\bautomatic|\bshould\b|\bwill\b", re.I)
# What a payment answer says: a message asking anything else goes its own way, and
# the facts are said on that route (answer_facts.say_payment).
_OF_A_PAYMENT = re.compile(
    r"付|账户|账号|银行|汇款|发|寄|送|收到|谁|哪|什么时候|何时|几时|多少|邮箱|邮件|供应商|"
    r"\bpaid\b|\bpay|\baccount|\bbank|\bremittance|\bsent\b|\bsend|\bwho|\bwhen|\bwhich|"
    r"\be-?mail|\baddress|\bvendor|\bsupplier|how much|\breceived?\b", re.I)
_SOMETHING_ELSE = re.compile(
    r"贷项|审批|批准|(?<!汇款通知)(?<!汇款通知的)(?<!发送)状态|进度|下一步|到哪|收货|订单|合同|协议|预算|联系人|电话|申请人|到期|"
    r"\bcredits?\b|\bapprov|\bstatus\b|\bnext\b|\bprogress\b|\bpurchase order\b|\bbudget\b|\bdue\b|"
    r"\bcontact\b|\brequester\b", re.I)


def _payment_only(message: str) -> bool:
    bare = message
    for *_x, start, end in reversed(doc_numbers.find_all(message)):
        bare = bare[:start] + " " + bare[end:]
    clauses = [c for c in re.split(r"[，,；;。？?\n]|\band\b", bare) if re.search(r"\w", c)]
    return not _SOMETHING_ELSE.search(bare) and all(_OF_A_PAYMENT.search(c) for c in clauses)


async def _remittance(port, message: str, numbers, context: dict | None,
                      history: list | None) -> dict | None:
    """"Was the remittance advice sent?" of a PA — named, on the page, or asked of
    just before — or of the purchase a PO / PR / invoice is of: what Finance's
    log says, or that it cannot be seen here. Never from the payment, the
    approval history or the flow."""
    if (not _REMITTANCE.search(message) or _NOT_THE_RECORD.search(message)
            or not _payment_only(message)):
        return None
    pas = list(dict.fromkeys(n for p, n, *_ in numbers if p == "PA"))
    others = [(p, n) for p, n, *_ in numbers if p != "PA"]
    if not pas and not others:
        if not _SENT_ALREADY.search(message):
            return None         # a rule question: "付款后要发汇款通知吗？"
        page = ((context or {}).get("doc_number")
                if (context or {}).get("doc_type") == "pa" else None)
        pas = [n for n in [_pa_in_history(history) or page] if n]
    if not pas and len(others) == 1:
        pas = await _paid_pas_of(port, *others[0])
    if not pas or len(pas) > 3 or (others and len(others) > 1):
        return None
    facts = await answer_facts.payments_facts(port, pas)
    if len(facts) != len(pas):
        return None             # "not found / not yours" is said by the ordinary route
    account = bool(answer_facts._PAYMENT_ASKED.search(message))
    said = [answer_facts.payment_sentences(f, remittance=True, account=account) for f in facts]
    lang = _lang(message)
    text = "\n\n".join(s[1 if lang == "zh" else 0] for s in said)
    return code_answers.reply(text, lang, kind="answer", sources={
        "document": ", ".join(f["pa_number"] for f in facts),
        "complete": all(answer_facts.remittance_state(f) != "unknown" for f in facts)})


async def _paid_pas_of(port, prefix: str, number: str) -> list[str]:
    """The PAs of the purchase a document is of: the paid ones, else all."""
    doc_type = assistant_constants.PREFIX_TYPES[prefix]
    out = await port.ask("chain", doc_type=doc_type, number=number)
    chain = out["chain"]
    if not chain["found"]:
        return []
    pas = [p for key in ("orders", "agreements") for b in chain.get(key) or []
           for p in (b.get("payment_applications") or {}).get("items") or []]
    if doc_type == "invoice":
        pas = [p for p in pas if number in (p.get("pays_invoices") or [])]
    paid = [p["number"] for p in pas if p.get("payment") == "paid"]
    return list(dict.fromkeys(paid or [p["number"] for p in pas]))


# ── ISS-0037: several figures of the asker's own dashboard ──────────────────

# Each card by its title on the page, and the ways it is asked for in Chinese.
# Left out: the CFO's budget cards, which are not calculated.
_CARDS: dict[str, str] = {
    "Total Users": r"(?:总|全部|所有)用户(?:总)?数?|用户总数|total (?:number of )?users|number of users",
    "Active Users": r"(?:活跃|启用|在用|激活)的?用户数?|active users",
    "Departments": r"部门(?:总)?数|部门数量|departments|(?:total )?number of departments|total departments",
    "Users by Role": r"(?:各|每个?|按)(?:个|种|类)?角色(?:的|分的?)?用户数?|各角色(?:的)?人数|"
                     r"(?:number of )?users (?:by|per|for each|in each) role|user counts? (?:by|per) role",
    "System Health": r"系统健康(?:状态|状况|度)?",
    "Active PRs": r"进行中的?(?:请购单|PR)数?", "Pending Payments": r"待付款(?:金额|总额)?",
    "Paid This Month": r"本月已付(?:款|金额|款金额)?", "Overdue Tasks": r"逾期(?:任务|待办)数?",
    "Pending Approvals": r"待审批(?:数|数量|单据数)?", "Open POs": r"未(?:完成|关闭|结)的?(?:采购订单|PO)数?",
    "Total Committed (FY)": r"total committed", "POs Pending Approval": r"待审批的?(?:采购订单|PO)数?",
    "Open GRs": r"未完成的?(?:收货单|GR)数?", "GRs Awaiting ACK": r"待确认的?(?:收货单|GR)数?",
    "Collection Pending": r"待领取(?:数|的?收货单数?)?", "Discrepancies": r"收货差异数?",
    "Completed This Month": r"本月完成数?", "Invoices to Match": r"待匹配的?发票数?",
    "Exceptions": r"(?:发票|匹配)异常数?", "PAs Pending": r"待处理的?(?:付款申请|PA)数?",
    "Processed This Month": r"本月已?(?:处理|付款)的?(?:付款申请|PA)数?",
    "PAs Awaiting Payment": r"(?:待|等待)付款的?(?:付款申请|PA)数?",
    "Value Awaiting Payment": r"(?:待|等待)付款的?(?:付款申请|PA)(?:总)?金额",
    "Value Processed This Month": r"本月已?(?:处理|付款)的?(?:付款申请|PA)?(?:总)?金额",
    "PAs In Review": r"审批中的?(?:付款申请|PA)数?", "Approved Today": r"今天批准数?",
    "Total PA Value Pending": r"待处理的?(?:付款申请|PA)(?:总)?金额",
    "PAs Pending Approval": r"待审批的?(?:付款申请|PA)数?", "Over-Budget Accounts": r"超预算(?:的)?科目数?",
    "Over-Budget Depts": r"超预算(?:的)?部门数?", "Open POs Value": r"未(?:完成|关闭|结)的?(?:采购订单|PO)(?:总)?金额",
    "Pending Invoices": r"待处理的?发票数?", "Total PRs": r"(?:请购单|PR)总数|总(?:请购单|PR)数",
    "Total POs": r"(?:采购订单|PO)总数|总(?:采购订单|PO)数", "Total Invoices": r"发票总数|总发票数",
    "Total PAs": r"(?:付款申请|PA)总数|总(?:付款申请|PA)数", "Total Vendors": r"供应商总数|总供应商数",
    "Active Vendors": r"(?:启用|活跃|在用)的?供应商数?", "Inactive Vendors": r"(?:停用|不活跃)的?供应商数?",
    "Categories": r"供应商类别数?",
}
_CARD_RX = {title: re.compile(rf"(?:{re.escape(title)}|{words})", re.I) for title, words in _CARDS.items()}
# What a card's title does not say (rules area "dashboard").
_CARD_NOTES = {
    "System Health": ("a fixed label, not a measurement", "固定标签，不是检测结果"),
    "Total Committed (FY)": ("totals incl. tax of every PO that is not cancelled, closed or draft; no "
                             "fiscal-year filter, currencies added as they are",
                             "所有未取消、未关闭、非草稿 PO 的含税总额；没有按财年筛选，不同币种直接相加"),
    "Overdue Tasks": ("always 0: tasks have no due date", "始终为 0：任务没有到期日"),
}
_LEAD = re.compile(
    r"^\s*(?:请问|请|帮我(?:查|看)(?:一下)?|告诉我|查(?:一下|询)?|我(?:的)?|现在|目前|当前|"
    r"系统(?:里|中)?(?:的)?|(?:dashboard|仪表盘|看板)\s*(?:上|里|中)?(?:的)?(?:显示的)?|"
    r"what(?:'s| is| are)|how many|show me|give me|tell me|the|my|on|there (?:is|are)|[,，:：])\s*", re.I)
_TAIL = re.compile(
    r"\s*(?:分别|各自|各)?\s*(?:是|有|为)?\s*(?:多少|几个|几人|什么)?\s*(?:个|人)?\s*"
    r"(?:(?:are|is) there|do (?:we|i) have|in the system|on (?:my|the) dashboard)?\s*[？?。.!！]*\s*$", re.I)


def dashboard_items(message: str) -> list[str] | None:
    """The figures a message lists ("总用户数、活跃用户数、部门数……分别是多少？"),
    when there are two or more and each is the name of a dashboard card."""
    items = []
    for piece in re.split(r"[、，,；;？?\n]|\s+and\s+|\s*&\s*|以及|和(?!谁)|与", message or ""):
        while (cut := _LEAD.sub("", piece, count=1)) != piece:
            piece = cut
        if piece := _TAIL.sub("", piece).strip():
            items.append(piece)
    if len(items) < 2 or not all(_card(i) for i in items):
        return None
    return items


def _card(item: str) -> str | None:
    return next((t for t, rx in _CARD_RX.items() if rx.fullmatch(" ".join(item.split()))), None)


async def dashboard(port, items: list[str], message: str) -> dict | None:
    """All the figures at once, from the dashboard's own code — when every one is a
    card of the asker's own dashboard; else None, and the message is split."""
    facts = await port.ask("dashboard")
    own = {k["title"]: k for k in facts["kpis"]}
    by_role = facts.get("users_by_role")
    titles = [_card(i) for i in items]
    if not all(t and (by_role if t == "Users by Role" else t in own) for t in titles):
        return None
    lang = _lang(message)
    zh = lang == "zh"
    lines = []
    for item, title in zip(items, titles):
        # The card's title as the page shows it, in Chinese too.
        name = title
        if title == "Users by Role":
            lines.append(f"- {name}" + ("：" if zh else ":"))
            for r in by_role:
                label = assistant_constants.role_label(r["role"])
                term = reply_language.TERMS_ZH.get(label) if zh else None
                lines.append("  - " + (f"{term}（{label}）" if term and term != label else label)
                             + ("：" if zh else ": ") + str(r["count"]))
            continue
        note = _CARD_NOTES.get(title)
        lines.append(f"- {name}" + ("：" if zh else ": ") + str(own[title]["value"])
                     + (f"（{note[1]}）" if note and zh else f" ({note[0]})" if note else ""))
    lead = "您的 Dashboard 上的数字：" if zh else "On your Dashboard:"
    return code_answers.reply(lead + "\n" + "\n".join(lines), lang, kind="dashboard", dashboard=facts,
                              sources={"entity": "dashboard", "row_count": len(items), "complete": True})


# ── ISS-0021 ④ / ISS-0056: vendor credits, summed by the query ───────────────

async def vendor_names_in_facts(port, message: str) -> list[str]:
    """Vendor names written in the message: a credit's vendor first, else one
    of the vendor master. Longest first, so "Amazon Canada" beats "Amazon"."""
    return await port.ask("vendor_names", message=message)


_vendor_names_in = vendor_names_in_facts


async def _credit_figures(port, vendor: str, currency: str | None = None) -> dict | None:
    """Available count and Remaining total per currency, the status counts, and
    the credits in `status` — all from the controlled query."""
    where = [{"field": "vendor_name", "op": "eq", "value": vendor, "because": "vendor"}]
    if currency:
        where.append({"field": "currency", "op": "eq", "value": currency, "because": "currency"})
    by_status = await _rows(port, {"entity": "vendor_credit", "group_by": ["status"],
                                        "metrics": ["count"], "where": where})
    if by_status is None:
        return None
    available = await _rows(port, {
        "entity": "vendor_credit", "metrics": ["count", "remaining"],
        "where": [*where, {"field": "status", "op": "eq", "value": "available",
                           "because": "available"}]})
    return {"vendor": vendor, "by_status": {r["status"]: int(r["count"]) for r in by_status},
            "available": [r for r in available or [] if int(r.get("count") or 0)]}


async def _credit_list(port, vendor: str, status: str, currency: str | None = None) -> list:
    where = [{"field": "vendor_name", "op": "eq", "value": vendor, "because": "vendor"},
             {"field": "status", "op": "eq", "value": status, "because": "status"}]
    if currency:
        where.append({"field": "currency", "op": "eq", "value": currency, "because": "currency"})
    return await _rows(port, {
        "entity": "vendor_credit",
        "select": ["credit_number", "vendor_credit_number", "credit_date", "currency",
                   "total_amount", "remaining_amount"],
        "where": where, "order_by": {"field": "credit_date"}, "limit": 50}) or []


_STATUS_WORDS = {"pending_review": ("Pending Review", "待审核（Pending Review）"),
                 "available": ("Available", "可用（Available）"),
                 "exhausted": ("Exhausted", "已用完（Exhausted）"),
                 "void": ("Void", "已作废（Void）")}


def _credit_sentences(f: dict, lang: str, status: str, listed: list,
                      currency: str | None = None) -> str:
    v = f["vendor"]
    totals = f["available"]
    count = sum(int(r["count"]) for r in totals)
    in_cur = f" {currency}" if currency else ""
    if lang == "zh":
        in_cur = f"{in_cur} " if currency else ""
        if count:
            head = (f"{v} 当前可用（Available）的{in_cur}供应商贷项共 {count} 张，可抵扣余额（Remaining）合计 "
                    + "；".join(f"{r['currency']} {_money(r['remaining'])}" for r in totals)
                    + "（与 Vendor Credits → Available 页面一致）。")
        else:
            head = f"{v} 当前没有可用（Available）的{in_cur}供应商贷项，可抵扣金额为 0。"
        others = [f"{_STATUS_WORDS[s][1]} {c} 张" for s, c in f["by_status"].items()
                  if s != "available" and c]
        if others:
            head += "其他状态：" + "，".join(others) + "（这些不能用于抵扣）。"
    else:
        if count:
            head = (f"{v} has {count} Available{in_cur} vendor credit{'s' if count != 1 else ''}, "
                    f"Remaining in total "
                    + "; ".join(f"{r['currency']} {_money(r['remaining'])}" for r in totals)
                    + " (as on Vendor Credits → Available).")
        else:
            head = f"{v} has no Available{in_cur} vendor credit; nothing can be netted."
        others = [f"{_STATUS_WORDS[s][0]} {c}" for s, c in f["by_status"].items()
                  if s != "available" and c]
        if others:
            head += " Other statuses: " + ", ".join(others) + " (these cannot be netted)."
    if not listed:
        return head
    label = _STATUS_WORDS[status][1 if lang == "zh" else 0]
    lines = [f"{i}. {r['credit_number']}"
             + (f"（{r['vendor_credit_number']}）" if lang == "zh" and r.get("vendor_credit_number")
                else f" ({r['vendor_credit_number']})" if r.get("vendor_credit_number") else "")
             + f" · {_dmy(r.get('credit_date'))} · {r['currency']} {_money(r['remaining_amount'])}"
             for i, r in enumerate(listed, start=1)]
    lead = (f"{label}贷项明细（按贷项日期，金额为 Remaining）：" if lang == "zh"
            else f"{label} credits (by credit date, Remaining amount):")
    return head + "\n\n" + lead + "\n" + "\n".join(lines)


def _asked_status(message: str) -> str:
    for status, words in _CREDIT_STATUS:
        if words.search(message):
            return status
    return "available"


# Credits of every vendor: not a follow-up about one PA.
_EVERY_VENDOR = re.compile(
    r"所有|全部|系统(?:里|中)|公司|各(?:个)?供应商|每(?:个|家)供应商|哪(?:些|几家?|个)供应商|一共|总共|"
    r"\ball vendors?\b|\bevery vendor\b|\bwhich vendors?\b|\bin the system\b|\bin total\b|\boverall\b", re.I)


def _pa_in_history(history: list | None) -> str | None:
    """A follow-up — "那 Amazon 有可用贷项吗？" is caught by its name; "有可用的
    贷项吗？" names nothing, and is about the PA asked of just before. The one the
    person named in their own words, whatever an answer listed since: a table of
    PAs put another PA's payment in the answer (ISS-0056). One an answer named
    counts only when it named no other."""
    turns = [(t.get("role"), t.get("text")) if isinstance(t, dict)
             else (getattr(t, "role", None), getattr(t, "text", None)) for t in history or []]
    for wanted in ("user", "assistant"):
        for role, text in reversed(turns):
            pas = list(dict.fromkeys(n for p, n, *_ in doc_numbers.find_all(text or "") if p == "PA"))
            if role == wanted and pas and (wanted == "user" or len(pas) == 1):
                return pas[-1]
    return None


async def _vendor_credits(port, message: str, history: list | None,
                          context: dict | None = None) -> dict | None:
    if not _CREDIT_WHAT.search(message):
        return None
    names = await _vendor_names_in(port, message)
    if not names:
        if _EVERY_VENDOR.search(message):
            return None
        page = ((context or {}).get("doc_number")
                if (context or {}).get("doc_type") == "pa" else None)
        pa = _pa_in_history(history) or page
        return await _pa_credits(port, message, pa, follow_up=True) if pa else None
    figures = await _credit_figures(port, names[0])
    if figures is None:
        return None
    lang = _lang(message)
    status = _asked_status(message)
    listed = await _credit_list(port, names[0], status)
    text = _credit_sentences(figures, lang, status, listed)
    if _HOW.search(message):
        rule, _ = await port.ask("rule_says", rule_ids=["vendor_credit_netting"], lang=lang)
        text = text + ("\n\n" + rule if rule else "")
    return code_answers.reply(text, lang,
                              kind="answer", sources={"entity": "vendor_credit",
                                                      "row_count": len(listed)})


async def pa_brief_facts(port, number: str) -> dict | None:
    """The PA in a credit question: who, how much, and whether it is paid.
    None when the caller cannot see it (or it does not exist)."""
    return await port.ask("pa_brief", number=number)


# Which credits there are — "有可用的贷项吗", not "扣掉贷项后实际付多少".
_ASKS_AVAILABLE = re.compile(
    r"可用|能用|可以用|可抵|余额|剩|(?:有没有|是否有|有哪些|有几|有多少|还有|有)[^扣抵，。,.？?]{0,6}贷项|"
    r"贷项\s*(?:还有|有哪|有几|有多少)|\bavailable\b|\bremaining\b|\bany (?:vendor )?credits?\b|"
    r"\bhow (?:many|much) (?:vendor )?credits?\b|\b(?:what|which) (?:vendor )?credits?\b", re.I)
# What was paid, or is to be.
_ASKS_NET = re.compile(r"扣|抵扣|实付|实际付|付多少|付了|支付|\bafter credits?\b|\bnet\b|\bpaid\b|\bpay\b", re.I)


async def _pa_credits(port, message: str, number: str,
                      follow_up: bool = False) -> dict | None:
    pa = await pa_brief_facts(port, number)
    if pa is None:
        return None     # found_elsewhere / the ordinary route says what is there
    lang = _lang(message)
    paid = pa["paid"]
    gross = f"{pa['currency']} {_money(pa['payment_amount'])}"
    out: list[str] = []
    # Asked which credits there are, the vendor's are listed, paid or not: the
    # follow-up after a paid PA got its payment read out again (ISS-0056).
    list_credits = follow_up or not paid or bool(_ASKS_AVAILABLE.search(message))
    if paid and not follow_up and (_ASKS_NET.search(message) or not list_credits):
        facts = await answer_facts.payment_facts(port, pa["pa_number"])
        if facts:
            en, zh = answer_facts.payment_sentences(facts, remittance=False)
            out.append(zh if lang == "zh" else en)
        if not (facts or {}).get("payments"):
            out.append(f"{pa['pa_number']} 的付款申请金额为 {gross}；扣掉的贷项和实付净额记录在付款记录上。"
                       if lang == "zh" else
                       f"{pa['pa_number']} is for {gross}; the credits applied and the net paid are "
                       f"on its payment record.")
    elif not paid:
        status = pa["status_label"]
        if not follow_up:
            out.append(
                f"{pa['pa_number']}（{pa['vendor_name']}）金额 {gross}，状态 {status}，尚未付款。贷项不在 PA 上扣，"
                f"所以 PA 上没有“扣贷项后”的金额：付款执行时才按下面的规则抵扣，实付净额在付款对话框里显示"
                f"（Gross / Vendor credits applied / Net）。" if lang == "zh" else
                f"{pa['pa_number']} ({pa['vendor_name']}) is for {gross}, status {status}, not paid yet. "
                f"Credits are not deducted on the PA, so it has no after-credit amount: they are "
                f"netted when the payment is executed, by the rule below, and the net shows in the "
                f"payment dialog (Gross / Vendor credits applied / Net).")
        rule, _ = await port.ask("rule_says", rule_ids=["vendor_credit_netting"], lang=lang)
        if rule and not follow_up:
            out.append(rule)
    figures = await _credit_figures(port, pa["vendor_name"], pa["currency"]) if list_credits else None
    if figures is not None:
        listed_status = _asked_status(message) if follow_up else "available"
        listed = await _credit_list(port, pa["vendor_name"], listed_status, pa["currency"])
        if paid:
            lead = (f"{pa['pa_number']} 的供应商（{pa['vendor_name']}）同币种的贷项：" if lang == "zh" else
                    f"The credits of {pa['pa_number']}'s vendor ({pa['vendor_name']}) in its currency:")
        else:
            lead = ("该供应商同币种的可用贷项（付款时会被抵扣的就是这些）：" if lang == "zh"
                    else "The vendor's credits in the PA's currency (these are what the payment "
                         "would net):")
        out.append(lead + "\n" + _credit_sentences(figures, lang, listed_status, listed,
                                                   currency=pa["currency"]))
    elif list_credits:
        out.append("你没有查看供应商贷项的权限（Vendor Credits 需要 View Invoices），所以这里列不出可用贷项。"
                   if lang == "zh" else
                   "You cannot see vendor credits (Vendor Credits needs View Invoices), so the "
                   "available credits cannot be listed here.")
    return code_answers.reply("\n\n".join(out), lang, kind="answer",
                              sources={"document": pa["pa_number"], "complete": True})


# ── ISS-0021 ③: how many carriers ────────────────────────────────────────────

async def carriers_facts(port) -> list[dict] | None:
    """The carriers on Freight → Carriers (code, name, is_active), by name;
    None when the caller may not see them."""
    return await _rows(port, {"entity": "freight_carrier",
                                   "select": ["code", "name", "is_active"],
                                   "order_by": {"field": "name"}, "limit": 100})


async def _carriers(port, message: str) -> dict | None:
    rows = await carriers_facts(port)
    if rows is None:
        return None
    lang = _lang(message)
    inactive = [r["name"] for r in rows if not r.get("is_active")]
    names = "、".join(r["name"] for r in rows) if lang == "zh" else ", ".join(r["name"] for r in rows)
    if lang == "zh":
        text = (f"Freight → Carriers 里共有 {len(rows)} 个承运商" + (f"：{names}" if rows else "")
                + (f"（其中停用 {len(inactive)} 个：{'、'.join(inactive)}）" if inactive else "") + "。")
    else:
        text = (f"Freight → Carriers lists {len(rows)} carrier{'s' if len(rows) != 1 else ''}"
                + (f": {names}" if rows else "")
                + (f" ({len(inactive)} inactive: {', '.join(inactive)})" if inactive else "") + ".")
    return code_answers.reply(text, lang, kind="answer",
                              sources={"entity": "freight_carrier", "row_count": len(rows)})


# ── ISS-0072: which dates a period covers ────────────────────────────────────

def _last_query_over_a_period(history: list | None) -> dict | None:
    for turn in reversed(history or []):
        role, query = ((turn.get("role"), turn.get("query")) if isinstance(turn, dict)
                       else (getattr(turn, "role", None), getattr(turn, "query", None)))
        if role == "assistant" and isinstance(query, dict) and isinstance(query.get("period"), dict) \
                and query["period"]:
            return query
    return None


def _which_dates(message: str, history: list | None) -> dict | None:
    if not period_words.asks_which_dates(message):
        return None
    lang = _lang(message)
    text = period_words.which_dates(message, lang, plant_today(), _last_query_over_a_period(history))
    return code_answers.reply(text, lang, kind="conditions") if text else None


# ── ISS-0059: do the invoices of paid PAs all show paid ──────────────────────
#
# Answered from a query filtered on status Paid ("是的，都显示为 Paid", 207 that are not),
# from its first page, and with internal text in it. Counted and written here (PAY-005).

_PA = r"(?<![A-Za-z])PAs?(?![A-Za-z])|付款申请|payment applications?"
_PA_IS_PAID = re.compile(
    rf"(?:已经?付款?|付过款|付了款|付完款?|已支付|已处理|\bpaid\b|\bprocessed\b)\s*的?\s*.{{0,6}}?(?:{_PA})|"
    rf"(?:{_PA}).{{0,8}}?(?:已经?付|付了款|已支付|已处理|\b(?:is|are|was|were|been)\s+(?:paid|processed)\b)", re.I)
_PA_INVOICE = re.compile(r"发票|\binvoices?\b", re.I)
_SHOWS = re.compile(
    r"(?:都|全部?|均|是否|是不是|有没有|有无|没有?|未|不).{0,12}?(?:显示|标记|标为|标成|状态|是|为|成|变|更新)?\s*"
    r".{0,4}?(?:\bpaid\b|已付|已支付|付款状态|partially)|"
    r"\b(?:all|each|every|any|which|not|n't|whether)\b.{0,60}?\b(?:show|shown|shows|marked|status|display\w*|flagged)\b"
    r".{0,20}?\b(?:paid|payment)\b|\b(?:all|not|n't)\s+(?:\w+\s+)?paid\b", re.I)
# How it works, or why: a rule question, or one for the planner.
_SHOWS_NOT = re.compile(
    r"会变|会怎么|会怎样|变成什么|什么状态|为什么|为何|怎么|如何|什么时候|"
    r"\bwhat status\b|\bwhat happens\b|\bwhy\b|\bhow\b|\bwhen\b|\bwill\b", re.I)
# The PA types as the PA list names them; other: what the list shows under another name.
_PA_KINDS = (("regular", "Regular", "Regular"), ("prepayment", "Prepayment", "Prepayment"),
             ("settlement", "Settlement", "Settlement"), ("other", "other PAs", "其他 PA"))
_PAID_PA_COLUMNS = ("internal_ref", "vendor_name", "status", "pa_number", "pa_type", "currency", "total_amount")
_PAID_PA_LISTED = 10


def asks_paid_pa_invoices(message: str) -> bool:
    """"已付款 PA 对应的发票是否都显示 paid？" — of the PAs in general: one naming a document,
    a period or a written date is its own query."""
    text = message or ""
    if (not _PA_INVOICE.search(text) or not _PA_IS_PAID.search(text) or _SHOWS_NOT.search(text)
            or doc_numbers.find_all(text) or period_words.calendar_words(text)
            or period_words.is_rolling(text) or period_words._WRITTEN_DATE.search(text)):
        return False
    # What is left once "paid PAs" is taken out must still ask whether paid is shown.
    return bool(_SHOWS.search(_PA_IS_PAID.sub(" ", text, count=1)))


async def paid_pa_invoices_facts(port, vendor: str | None) -> dict | None:
    """The invoices of paid (processed) PAs: how many, how many do not show the payment,
    by kind of PA, and the first of those. None: the caller may not see invoices."""
    only = [{"field": "vendor_name", "op": "eq", "value": vendor, "because": "vendor"}] if vendor else []
    query = {"entity": "invoice", "select": list(_PAID_PA_COLUMNS),
             "where": [*only, {"field": "pa_payment_shown", "op": "eq", "value": False,
                               "because": "on a paid PA, its payment not shown"}],
             "order_by": {"field": "internal_ref"}}
    listed = await port.query(query)
    if listed.get("denied"):
        return None

    async def count(*extra) -> int:
        out = await port.query({"entity": "invoice", "metrics": ["count"], "where": [*only, *extra]})
        return int(((out.get("rows") or [{}])[0] or {}).get("count") or 0)
    rows = listed.get("rows") or []
    missing = int(listed.get("total_rows") or len(rows))
    not_shown = {"field": "pa_payment_shown", "op": "eq", "value": False}
    kinds = {}
    for kind in ("regular", "prepayment", "settlement"):
        kinds[kind] = (sum(1 for r in rows if r.get("pa_type") == kind) if not listed.get("truncated")
                       else await count(not_shown, {"field": "pa_type", "op": "eq", "value": kind}))
    kinds["other"] = missing - sum(kinds.values())
    shown = await count({"field": "pa_payment_shown", "op": "eq", "value": True})
    return {"total": shown + missing, "shown": shown, "missing": missing, "kinds": kinds,
            "rows": rows, "truncated": bool(listed.get("truncated")), "query": query,
            "value_labels": listed.get("value_labels") or {}}


async def _paid_pa_invoices(port, message: str) -> dict | None:
    names = await _vendor_names_in(port, message)
    try:
        f = await paid_pa_invoices_facts(port, names[0] if names else None)
    except assistant_port.QueryTimedOut:
        await port.abandon()
        log.warning("fact_replies | the invoices of paid PAs: timed out")
        return None
    if f is None:
        return None
    lang = _lang(message)
    en, zh = paid_pa_invoices_sentences(f, names[0] if names else None)
    text = zh if lang == "zh" else en
    if f["rows"]:
        text += "\n\n" + _table(list(_PAID_PA_COLUMNS), f["rows"][:_PAID_PA_LISTED],
                                {"entity": "invoice", "value_labels": f["value_labels"]}, lang)
    return {**code_answers.reply(text, lang, kind="answer"), "query": f["query"],
            "sources": {"entity": "invoice", "row_count": len(f["rows"]), "truncated": f["truncated"],
                        "total_rows": f["missing"] if f["truncated"] else None}}


def paid_pa_invoices_sentences(f: dict, vendor: str | None) -> tuple[str, str]:
    """(English, Chinese) reply for paid_pa_invoices_facts, without its table."""
    of_en, of_zh = (f" of {vendor}", f"{vendor} 的") if vendor else ("", "")
    rule_en = "An invoice on a Processed PA should be Paid, or Partially Paid when the PA is a Prepayment (PAY-005)."
    rule_zh = "Processed 的 PA，其发票应为 Paid；Prepayment PA 的发票应为 Partially Paid（PAY-005）。"
    if not f["total"]:
        return (f"There are no invoices{of_en} on Processed PAs.", f"{of_zh}Processed 的 PA 上没有发票。")
    if not f["missing"]:
        return (f"Yes. All {f['total']} invoices{of_en} on Processed PAs show the payment. {rule_en}",
                f"是的。{of_zh}Processed 的 PA 上共有 {f['total']} 张发票，都已显示付款。{rule_zh}")
    kinds_en = ", ".join(f"{en} {f['kinds'][k]}" for k, en, _zh in _PA_KINDS if f["kinds"].get(k))
    kinds_zh = "，".join(f"{zh} {f['kinds'][k]} 张" for k, _en, zh in _PA_KINDS if f["kinds"].get(k))
    first = min(len(f["rows"]), _PAID_PA_LISTED)
    more_en = (f"The first {first} of the {f['missing']} are below — click Export to Excel for the full list."
               if f["missing"] > first else f"The {f['missing']}:")
    more_zh = (f"这 {f['missing']} 张中的前 {first} 张如下，完整列表请点击下方 Export to Excel 下载查看。"
               if f["missing"] > first else f"这 {f['missing']} 张：")
    return (f"Not all of them. Of the {f['total']} invoices{of_en} on Processed PAs, {f['shown']} show the "
            f"payment and {f['missing']} do not (by PA type: {kinds_en}). {rule_en} {more_en}",
            f"没有全部显示。{of_zh}Processed 的 PA 上共有 {f['total']} 张发票：{f['shown']} 张已显示付款，"
            f"{f['missing']} 张没有显示（按 PA Type：{kinds_zh}）。{rule_zh}{more_zh}")


# ── ISS-0056: "not found" of a document that exists ─────────────────────────

_NOT_FOUND = re.compile(
    r"未找到|没有找到|没找到|找不到|查不到|未查到|不存在|没有.{0,6}记录|"
    r"\bnot found\b|\bcould not find\b|\bcouldn't find\b|\bcannot find\b|\bcan't find\b|"
    r"\bdoes not exist\b|\bdoesn't exist\b|\bno such\b|\bno record|\bno\b[^.]{0,40}\bfound\b",
    re.I)
_SENTENCE = re.compile(r"(?<=[。！？!?\n])|(?<=\.)(?=\s)")


_TYPE_WORDS = {
    "pr": r"请购单|\bPR\b|purchase request", "po": r"采购订单|\bPO\b|purchase order",
    "gr": r"收货单|\bGR\b|goods receipt", "invoice": r"发票|invoice",
    "pa": r"付款申请|\bPA\b|payment application", "agreement": r"协议|agreement",
}


def without_not_found(text: str, found: list[dict]) -> str:
    """The narrator's sentences saying a document is not there, for documents
    the code has just found (code_answers.found_elsewhere): "未找到付款申请
    PA-20261016-0005" over a payments query, with the PA Approved and unpaid
    (ISS-0056). A sentence goes when it says "not found" and names one of
    them — by number, or by its kind ("未找到这份付款申请") with no other
    document number in it. "没有付款记录" stays: that is true."""
    numbers = [str(d.get("number") or "").upper() for d in found if d.get("number")]
    kinds = [re.compile(_TYPE_WORDS[d["doc_type"]], re.I) for d in found
             if d.get("doc_type") in _TYPE_WORDS]

    def about_them(sentence: str) -> bool:
        if not _NOT_FOUND.search(sentence):
            return False
        upper = sentence.upper()
        if any(n in upper for n in numbers):
            return True
        return not doc_numbers.find_all(sentence) and any(k.search(sentence) for k in kinds)
    return "".join(s for s in _SENTENCE.split(text or "") if not about_them(s)).strip()


# ── ISS-0050: a list as long as its count ────────────────────────────────────

_KEYS = ("number", "internal_ref", "pa_number", "credit_number", "name", "code")
# A list under the row cap is listed whole (AST-015).
_MAX_COMPLETED = 100


def _squeeze(text: str) -> str:
    return re.sub(r"[\s\\*`_|]+", "", str(text or "")).lower()


def _cell(entity, result: dict, label: str, value, lang: str) -> str:
    """A value of the result as the pages show it."""
    if value in (None, ""):
        return ""
    coded = (result.get("value_labels") or {}).get(label) or {}
    if str(value) in coded:
        return coded[str(value)]
    f = period_words.field_of(entity, label)
    kind = f.kind if f is not None else None
    if kind == BOOL:
        words = query_conditions.yes_no(value, lang)
        return words if lang == "zh" else words.capitalize()
    if kind in (DATE, DATETIME):
        return text_date(value) or str(value)
    if kind == ENUM:
        return str(value).replace("_", " ").title()     # collection_pending: Collection Pending
    if kind == MONEY:
        try:
            return f"{Decimal(str(value)):,f}"
        except ArithmeticError:
            return str(value)
    return " ".join(str(value).replace("|", "/").split())


def _table(labels: list[str], rows: list[dict], result: dict, lang: str) -> str:
    entity = REGISTRY.get(result.get("entity") or "")

    def head(label):
        f = period_words.field_of(entity, label)
        return f.words(lang) if f is not None else label
    lines = ["| " + " | ".join(head(label) for label in labels) + " |",
             "|" + "---|" * len(labels)]
    lines += ["| " + " | ".join(_cell(entity, result, label, r.get(label), lang) for label in labels) + " |"
              for r in rows]
    return "\n".join(lines)


# What the narrator says about how much of a list it shows, and the pointer to Export.
_EXPORT = re.compile(
    r"export to excel|\bexport\b.{0,30}\b(?:excel|full list|list|all)\b|导出|下载.{0,8}(?:excel|完整|全部)|"
    r"(?:完整|全部)\s*(?:的)?\s*(?:列表|清单|名单|数据|结果).{0,12}(?:excel|点击|下方|查看|下载)", re.I)
_UNIT = r"(?:条|张|个|份|笔|行|项|家|款|名|批|单|份)"
_FIRST_N = re.compile(
    rf"(?:前|最近的?|最新的?|头|开头的?)\s*[\d,]+\s*{_UNIT}|"
    r"\b(?:first|latest|most recent|top)\s+[\d,]+\b", re.I)
_COUNTED = re.compile(
    rf"(?:一?共|总共|共有|合计|总计|共计|总数)\S{{0,6}}?\s*([\d,]+)|([\d,]+)\s*{_UNIT}|"
    r"\b(?:there (?:are|were)|a total of|total of|showing|listing|found|here are)\s+(?:the\s+)?([\d,]+)\b|"
    r"\b([\d,]+)\s+(?:in total|records?|rows?|results?|of them|match\w*)\b", re.I)
_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)、])\s+")
_SENTENCE_PIECES = re.compile(r"(?<=[。！？!?；;])|(?<=\.)(?=\s)")


def without_list_counts(text: str, keys: list[str], counts: set[int] | None,
                        first_n: bool = True) -> str:
    """The narrator's own "here are the first 100", "共 12 张" and "click Export to Excel"
    taken out: code says it once, with the numbers that are true of this reply
    (ISS-0013, ISS-0059, ISS-0072). `counts`: the numbers that are about the list (any other
    number stays); None leaves every count alone. A table row is never touched, and a
    sentence that lists rows only loses what stands before its colon."""
    def about_the_list(piece: str) -> bool:
        if _EXPORT.search(piece) or (first_n and _FIRST_N.search(piece)):
            return True
        if counts is None or re.search(r"其中|\bof which\b|\bamong\b", piece, re.I):
            return False
        return any(int(n.replace(",", "")) in counts
                   for m in _COUNTED.finditer(piece) for n in m.groups() if n and n.strip(","))

    def only_the_rows(piece: str) -> str:
        head, colon, rest = piece.partition("：" if "：" in piece else ":")
        if colon and not any(k in head for k in keys):
            piece = rest.lstrip()
        if export := _EXPORT.search(piece):
            # "… — click Export to Excel below" at the end of the sentence.
            cut = max(piece.rfind(s, 0, export.start()) for s in ("，", ",", "—", "–", "；", ";", "（", "("))
            if cut > 0 and not any(k in piece[cut:] for k in keys):
                piece = piece[:cut].rstrip(" —–，,；;（(")
        return piece
    out = []
    for line in (text or "").split("\n"):
        if line.lstrip().startswith("|"):
            out.append(line)
            continue
        pieces = [p for p in _SENTENCE_PIECES.split(line) if p]
        kept = []
        for piece in pieces:
            if not about_the_list(piece):
                kept.append(piece)
            elif any(k in piece for k in keys):
                kept.append(only_the_rows(piece))
        rest = "".join(kept).strip() if len(kept) != len(pieces) else "".join(kept)
        if len(kept) == len(pieces) or rest.strip(" \t*_#>-•—–:：，,.。"):
            out.append(rest)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def complete_listing(text: str, query: dict, result: dict, message: str) -> str:
    """A list the narrator wrote that leaves rows out is written again by code with
    every row, so what is listed adds up to what was found. "有哪些供应商已经停用？" —
    "18 家" and a table of 17 names (ISS-0050); 20 PRs as a table of ten, the other
    ten as text under it and a pointer to Export for "the full list" (ISS-0020). Only
    an uncut detail list, of which the reply names at least one row (a reply that only
    gives the count is left as it is); a list that is not cut needs no Export (AST-015)."""
    rows = result.get("rows") or []
    if (query.get("metrics") or query.get("group_by") or result.get("truncated")
            or not 1 <= len(rows) <= _MAX_COMPLETED):
        return text

    labels = result.get("labels") or []
    entity = REGISTRY.get(result.get("entity") or "")
    key = next((label for label in labels if entity is not None and label in entity.fields
                and entity.fields[label].doc_number), None) or next(
                    (k for k in _KEYS if k in labels), None)
    keys = [str(r[key]) for r in rows if key and r.get(key) not in (None, "")]
    text = without_list_counts(text, keys, None, first_n=False) or text
    if key is None or len(rows) < 2:
        return text
    body = _squeeze(text)
    named = [r for r in rows if r.get(key) not in (None, "") and _squeeze(r[key]) in body]
    missing = [r for r in rows if r.get(key) not in (None, "") and r not in named]
    if not named or not missing:
        return text
    lang = _lang(message)
    lead = f"共 {len(rows)} 条：" if lang == "zh" else f"All {len(rows)}:"
    table = lead + "\n\n" + _table(labels, rows, result, lang)
    before, after = _around_the_list(text, [_squeeze(r[key]) for r in named])
    counts = {len(rows), len(named), len(missing)}
    return "\n\n".join(p for p in (without_list_counts(before, keys, counts), table,
                                   without_list_counts(after, keys, counts)) if p)


def _around_the_list(text: str, names: list[str]) -> tuple[str, str]:
    """What the narrator wrote before its list and after it: the list is its tables and
    the list items that name a row, from the first to the last of them. A sentence that
    names one ("the largest is PO-1") is not a list, and stays."""
    lines = text.rstrip().split("\n")
    listing = [i for i, line in enumerate(lines)
               if line.lstrip().startswith("|") or (_ITEM.match(line) and any(n in _squeeze(line) for n in names))]
    if not listing:
        return text, ""
    end = listing[-1] + 1
    while end < len(lines) and lines[end][:1] in (" ", "\t") and lines[end].strip():
        end += 1        # what hangs under the last item
    return "\n".join(lines[:listing[0]]).strip(), "\n".join(lines[end:]).strip()


# ── Data shown as it is, not read as Markdown (ISS-0454 ④) ───────────────────
#
# PR-20261023-0001's title is "*** RUSH *** Glass bottles …". Copied into the reply
# as it is, the panel read its asterisks as bold: "*** RUSH * … Protocol**", and in a
# table "* RUSH *". A value of the data that the reply quotes is written with its
# markup characters escaped ("\*"), which the panel's renderer shows as the character
# (packages/shell/src/assistant/markdown.tsx). A "|" is escaped in a table row only,
# where it would split the cell.

_MARKUP_IN_DATA = re.compile(r"[*`]")


def data_texts(*sources) -> list[str]:
    """Every text value in these rows / documents (nested lists and dicts too) that
    holds a Markdown character — the ones a reply may not quote raw."""
    out: list[str] = []

    def walk(x):
        if isinstance(x, str):
            if _MARKUP_IN_DATA.search(x) and len(x.strip()) >= 2:
                out.append(x.strip())
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    for s in sources:
        walk(s)
    return out


def _escaped(value: str, in_table: bool) -> str:
    chars = "\\*`|" if in_table else "\\*`"
    return "".join("\\" + c if c in chars else c for c in value)


def literal_data(text: str, values) -> str:
    """`text` with each quoted data value's markup characters escaped (see above).
    Only values the reply quotes verbatim; already escaped ones are left alone."""
    wanted = sorted({v for v in values or () if isinstance(v, str) and v}, key=len, reverse=True)
    if not text or not wanted:
        return text
    out = []
    for line in text.split("\n"):
        in_table = line.lstrip().startswith("|")
        for v in wanted:
            if v in line:
                line = line.replace(v, _escaped(v, in_table))
        out.append(line)
    return "\n".join(out)


# ── Counts by status said in the text = the rows (ISS-0454 ⑧) ────────────────
#
# "供应商 Raise The Standard 有哪些采购订单？" — a table of 9 POs, 3 Closed, 3 Issued,
# 3 Fully Received, and under it "4 Closed, 2 Issued, 3 Fully Received": the narrator
# counted the rows itself. For a list that is not cut, the count beside each status
# name in the text is put right from the rows (a table row is never touched).

_COUNT_UNIT = r"(?:张|个|笔|条|份|单|项|家|件)"
_NUMBER_AFTER = re.compile(
    r"^([」”\"'*）)]*\s*(?:状态)?\s*(?:[:：]|[（(]|为|有|共|是|：\s*共)?\s*)(\d{1,4})(?!\d|[.,/:]\d|-[A-Za-z0-9])")
_NUMBER_BEFORE = re.compile(
    rf"(?<![\w.,/-])(\d{{1,4}})(\s*{_COUNT_UNIT}?\s*(?:为|是|处于|状态为|状态是)?\s*[「“\"'*(（]*)$")


def status_counts_from_rows(text: str, query: dict, result: dict) -> str:
    """The narrator's count next to each status name, as the rows count it."""
    rows = result.get("rows") or []
    if (not text or not rows or query.get("metrics") or query.get("group_by")
            or result.get("truncated") or "status" not in (result.get("labels") or [])):
        return text
    coded = (result.get("value_labels") or {}).get("status") or {}
    counts: dict[str, int] = {}
    for r in rows:
        value = r.get("status")
        if value in (None, ""):
            continue
        name = coded.get(str(value)) or str(value)
        counts[name] = counts.get(name, 0) + 1
    names = sorted(set(coded.values()) | set(counts), key=len, reverse=True)
    if not names:
        return text
    label = re.compile(r"(?<![A-Za-z])(?:" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z])")
    out = []
    for line in text.split("\n"):
        if line.lstrip().startswith("|"):
            out.append(line)
            continue
        fixes: list[tuple[int, int, str]] = []
        used: set[int] = set()
        for m in label.finditer(line):
            want = str(counts.get(m.group(0), 0))
            after = _NUMBER_AFTER.match(line[m.end():])
            if after:
                start = m.end() + len(after.group(1))
                if start not in used and int(after.group(2)) <= len(rows):
                    used.add(start)
                    fixes.append((start, start + len(after.group(2)), want))
                continue
            before = _NUMBER_BEFORE.search(line[:m.start()])
            if before and before.start(1) not in used and int(before.group(1)) <= len(rows):
                used.add(before.start(1))
                fixes.append((before.start(1), before.end(1), want))
        for start, end, want in sorted(fixes, reverse=True):
            line = line[:start] + want + line[end:]
        out.append(line)
    return "\n".join(out)


# ── No claim of which years the records cover (ISS-0454 ②) ───────────────────
#
# "2030 年的采购总额是多少？" — "the system only has purchase records from 2024 to
# 2026", while Purchase Orders sorted oldest first starts on 2023-FEB-21. The reply
# is never told the earliest record, so a sentence saying what years the records
# cover is a guess, and it goes.

_DATA_RANGE_CLAIMS = (
    r"(?:只有|仅有|只包含|仅包含|只保存|仅保存|只记录|仅记录|只存有|仅存有|只涵盖|仅涵盖|只覆盖|仅覆盖)(?:了)?"
    r".{0,16}(?:19|20)\d\d\s*年?.{0,6}(?:至|到|—|–|-|~|和)\s*(?:19|20)\d\d",
    r"(?:数据|记录|采购记录|订单)(?:只|仅)?(?:是)?(?:从|自)\s*(?:19|20)\d\d\s*年?.{0,8}(?:开始|起)",
    r"\b(?:only|just)\b.{0,50}\b(?:records?|data|purchases?|orders?|history)\b.{0,30}"
    r"\b(?:from|between|for|covering)\s+(?:19|20)\d\d\s*(?:to|and|-|–|through|until)\s*(?:19|20)\d\d",
    r"\b(?:records?|data|history)\b.{0,30}\b(?:only )?(?:covers?|spans?|goes back to|go back to|starts?|begins?)\b"
    r".{0,12}(?:19|20)\d\d",
)


def without_data_range_claims(text: str) -> str:
    """`text` without its sentences saying which years the records cover (see above)."""
    from app.services import rule_verdicts
    return rule_verdicts.without_sentences(text, _DATA_RANGE_CLAIMS) if text else text


__all__ = ["answer", "complete_listing", "dashboard", "dashboard_items", "without_not_found",
           "data_texts", "literal_data", "status_counts_from_rows", "without_data_range_claims"]
