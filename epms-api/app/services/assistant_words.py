"""Sentences the code writes itself, from data it was given (no data read here).

Who is signed in, the Marked list, task-type names and a PO against its invoices.
They were written next to the code that reads the data (caller_view, marked_view,
guide_view, po_match_view), which stays in EPMS when the assistant moves; the words
move with the assistant (split, before step 3.8).
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.services.assistant_constants import (MAX_SAVED_QUESTIONS, PASSED_MATCHING,
                                              task_type_label)

# ── Who is asking (ISS-0073) ─────────────────────────────────────────────────

def caller_text(me: dict) -> str:
    """The answer to "who am I", written in code: nothing in it is guessed."""
    lines = [f"You are signed in as **{me.get('name') or 'an unnamed user'}**"
             + (f" ({me['email']})." if me.get("email") else ".")]
    lines.append("")
    lines.append(f"- Department: {me.get('department') or 'none set'}")
    lines.append(f"- Primary role: {me.get('primary_role') or 'none'}")
    extra = [r["label"] + (f" ({r['how']})" if r.get("how") else "")
             for r in me.get("additional_roles") or []]
    lines.append(f"- Additional roles: {', '.join(extra) if extra else 'none'}")
    return "\n".join(lines)


# ── The Marked list (ISS-0102) ───────────────────────────────────────────────

# "What's in my Marked list?" names the list rather than the questions.
_THE_LIST = re.compile(r"(?<![a-z])marked\s*(?:list|\(\d+\))|收藏(?:夹|列表)", re.I)

# Or the person's own questions, with a word for marking, in the forms people
# type it, next to "question": "mark the PO as received", "发票被标记为有问题怎么办？"
# and "How do I save a draft PR? I have a question." are not about this list
# (the last two: round 2 fix, 2026-11-11). Latin words are bounded by
# non-letters only, so "我mark问题" (no spaces in Chinese) still reads as "mark".
_MINE = re.compile(r"我|(?<![a-z])(?:my|i|me)(?![a-z])", re.I)
_MARKED_QUESTIONS = re.compile(
    r"(?:收藏|标记|星标|加星|保存|存下|(?<![a-z])(?:mark|marked|bookmark|bookmarked|save|saved|"
    r"star|starred))\s*(?:了|过|的|过的|了的)?\s*(?:哪些|哪几个|什么|几个|多少)?\s*(?:个)?\s*的?\s*"
    r"(?:问题|提问|questions?(?![a-z]))"
    r"|(?<![a-z])questions?\s+(?:that\s+)?(?:have\s+|did\s+)?i(?:'ve|\s+have)?\s+"
    r"(?:marked|saved|starred|bookmarked)(?![a-z])",
    re.I)


def asks_for_marked(message: str) -> bool:
    text = message or ""
    return bool(_THE_LIST.search(text)
                or (_MINE.search(text) and _MARKED_QUESTIONS.search(text)))


_MARKED_ZH = {
    "some": "您收藏了 {n} 个问题（每人最多 {limit} 个），最近收藏的在前：",
    "none": "您还没有收藏任何问题（每人最多可收藏 {limit} 个）。",
    "how": ("在您提的问题旁点星标即可收藏或取消收藏；点面板右上角的「Marked」"
            "可以一键再问其中任何一个。"),
}
_MARKED_EN = {
    "some": "You have marked {n} question(s) (up to {limit} each), newest first:",
    "none": "You have not marked any questions yet (you can keep up to {limit}).",
    "how": ("Click the star next to a question you asked to mark or unmark it; "
            "click \"Marked\" at the top right of this panel to ask any of them "
            "again with one click."),
}


def marked_sentences(language: str | None) -> dict | None:
    """The fixed sentences for `language`, or None when they must be rendered
    into it (anything but Chinese and English)."""
    if language == "Chinese (Simplified)":
        return _MARKED_ZH
    if language in (None, "English"):
        return _MARKED_EN
    return None


def marked_text(questions: list[str], said: dict) -> str:
    n = len(questions)
    lead = (said["some"] if n else said["none"]).format(n=n, limit=MAX_SAVED_QUESTIONS)
    listed = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, start=1))
    return "\n\n".join(p for p in (lead, listed, said["how"]) if p)


# ── Task types in a reply (ISS-0102) ─────────────────────────────────────────

def with_task_labels(text: str, task_types) -> str:
    """Every raw task-type key in a reply replaced by its label (ISS-0102).
    The narrator is given the labels, but is also given each task's `type`;
    this holds whichever it prints."""
    if not text:
        return text
    for key in sorted({k for k in task_types if k and "_" in k}, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9_`]){re.escape(key)}(?![A-Za-z0-9_])",
                      task_type_label(key), text)
        # `approve_exp` in backticks too.
        text = text.replace(f"`{key}`", task_type_label(key))
    return text


# ── A PO against its invoices (ISS-0016, ISS-0036) ───────────────────────────

_STATUS_ZH = {"unmatched": "未匹配", "match_review": "待审核", "matched": "已匹配",
              "exception": "异常", "paid": "已付款", "partially_paid": "部分付款",
              "cancelled": "已取消"}


def _money(value) -> str:
    return f"{Decimal(value or 0):,.2f}"


def po_match_sentences(view: dict) -> tuple[str, str]:
    """What must be said about the comparison, in English and Chinese."""
    cur = view["currency"] or ""
    if not view["invoices"]:
        return (f"{view['po_number']} has no invoice yet (cancelled ones not counted).",
                f"{view['po_number']} 还没有发票（已取消的不计）。")
    diff = Decimal(view["difference_pre_tax"])
    diff_total = Decimal(view["difference_total"])
    numbers = ", ".join(i["number"] for i in view["invoices"])
    if diff > 0:
        en_v, zh_v = (f"invoiced {cur} {_money(diff)} MORE than the PO before tax",
                      f"税前比 PO 多开 {cur} {_money(diff)}")
    elif diff < 0:
        en_v, zh_v = (f"{cur} {_money(-diff)} below the PO before tax "
                      f"({cur} {_money(-diff_total)} including tax) — not over the PO",
                      f"税前比 PO 少 {cur} {_money(-diff)}（含税少 {cur} {_money(-diff_total)}），没有超过 PO")
    else:
        en_v, zh_v = ("exactly the PO's pre-tax amount", "与 PO 税前金额完全相同")
    en = [f"Code check of {view['po_number']}: PO before tax {cur} {_money(view['po_pre_tax'])}, "
          f"invoiced before tax {cur} {_money(view['invoiced_pre_tax'])} ({numbers}) — {en_v}."]
    zh = [f"系统核对 {view['po_number']}：PO 税前 {cur} {_money(view['po_pre_tax'])}，"
          f"已开票税前 {cur} {_money(view['invoiced_pre_tax'])}（{numbers}）——{zh_v}。"]
    missing = view["lines_not_invoiced"]
    if missing:
        en.append("Not invoiced: " + "; ".join(
            f"line {r['line']} {r['description']} ({cur} {_money(r['value'])})" for r in missing) + ".")
        zh.append("未开票的行：" + "；".join(
            f"第 {r['line']} 行 {r['description']}（{cur} {_money(r['value'])}）" for r in missing) + "。")
    other = [r for r in view["lines"] if r not in missing and Decimal(r["difference"]) != 0]
    if other:
        en.append("Other line differences: " + "; ".join(
            f"line {r['line']} {cur} {_money(r['difference'])}" for r in other) + ".")
        zh.append("其他行差异：" + "；".join(
            f"第 {r['line']} 行 {cur} {_money(r['difference'])}" for r in other) + "。")
    en.append("Invoice status: " + "; ".join(
        f"{i['number']} {i['status_name']}" + (f", matched {i['matched_on']}" if i["matched_on"] else "")
        for i in view["invoices"]) + ".")
    zh.append("发票状态：" + "；".join(
        f"{i['number']} {_STATUS_ZH.get(i['status'], i['status_name'])}"
        + (f"，{i['matched_on']} 匹配" if i["matched_on"] else "") for i in view["invoices"]) + "。")
    grs = ", ".join(view["goods_receipts"])
    if view["three_way_matched"]:
        en.append(f"Three-way matched (INV-3WM-006: an invoice matched to the PO and a goods "
                  f"receipt linked{' — ' + grs if grs else ''}; quantities are not compared and "
                  f"invoicing less than the PO passes).")
        zh.append(f"三单匹配：已通过（INV-3WM-006：发票已匹配到该 PO 且有收货"
                  f"{'——' + grs if grs else ''}；不比较数量，少开票也算通过）。")
    else:
        why_en = ("no invoice has been matched" if not any(
            i["status"] in PASSED_MATCHING for i in view["invoices"]) else "nothing has been received")
        why_zh = "还没有已匹配的发票" if why_en.startswith("no invoice") else "还没有收货"
        en.append(f"Not three-way matched yet: {why_en} (INV-3WM-006).")
        zh.append(f"三单匹配：尚未通过——{why_zh}（INV-3WM-006）。")
    return " ".join(en), "".join(zh)
