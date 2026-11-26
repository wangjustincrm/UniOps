"""Which language a reply is written in, decided in code rather than by the model.

Every narrator prompt used to carry "answer in the language the question was
asked in" and nothing else. That held for a single question and broke inside a
conversation: after two Spanish questions a Chinese one came back in Spanish,
and "用中文回答" (answer in Chinese) came back in English (ISS-0001, ISS-0003).
The model weighs the whole conversation and its English payload; the rule is
about the CURRENT question only, so the current question is read here and the
decision is handed to the model as a fact.

Script is decisive and cheap: any Han character with no kana or Hangul is
Chinese. Latin-script languages cannot be told apart this way without a real
detector, so for those we only state the rule ("this question, not earlier
turns") and let the model apply it — the failure we saw was CJK drifting, and
an explicit "reply in Spanish/English" request is matched outright.
"""
import re

_HAN = re.compile(r"[一-鿿㐀-䶿]")
_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯ᄀ-ᇿ]")

# Explicit requests win over the script of the sentence they are written in:
# "please answer in English" is an English sentence asking for English, but
# "用英文回答" is a Chinese sentence asking for English.
_EXPLICIT = (
    (re.compile(r"(用|以)?(英文|英语)(回答|回复|说)|in english", re.I), "English"),
    (re.compile(r"(用|以)?(中文|汉语|普通话)(回答|回复|说)|in chinese", re.I), "Chinese (Simplified)"),
    (re.compile(r"en español|in spanish|(用|以)?西班牙语(回答|回复)?", re.I), "Spanish"),
    (re.compile(r"en français|in french|(用|以)?法语(回答|回复)?", re.I), "French"),
)


def detect(message: str) -> str | None:
    """The language to reply in, or None when only the model can tell
    (a Latin-script question with no explicit request)."""
    text = message or ""
    for pattern, language in _EXPLICIT:
        if pattern.search(text):
            return language
    if _HANGUL.search(text):
        return "Korean"
    if _KANA.search(text):
        return "Japanese"
    if _HAN.search(text):
        return "Chinese (Simplified)"
    return None


def is_language_only_request(message: str) -> bool:
    """"用中文回答" / "answer in English" with nothing else to ask — a request to
    repeat the previous answer in another language, not a new question."""
    text = (message or "").strip()
    if not text or len(text) > 40:
        return False
    for pattern, _ in _EXPLICIT:
        if not pattern.search(text):
            continue
        rest = _FILLER.sub("", pattern.sub("", text))
        # Whatever is left once the request and the politeness are gone must be
        # punctuation — any word left over is a question of its own.
        return not re.search(r"[A-Za-z一-鿿]", rest)
    return False


_FILLER = re.compile(r"请|麻烦|再|一下|吧|呢|please|again|can you|could you|answer|reply|responde|contesta|répondez|réponds", re.I)


# ── Fixed Chinese terms for roles and documents (ISS-0007) ────────────────────
#
# Left to itself the model translated "Director" three ways in one afternoon —
# 总监 (right), 主管 (Supervisor: a different approval level) and 董事 (board
# director) — and "AP Review" as 账应收审查, accounts RECEIVABLE. A wrong role
# name is not a style problem: it describes a different approval chain from the
# English answer to the same question. These are the names the plant uses; the
# English stays in parentheses so the reader can match it to the screen.
#
# Keyed by the English label a payload carries. Labels come from workflow
# configuration and from crud.current_step.ROLE_LABELS — a label added there
# without an entry here is caught by tests/test_reply_language.py.
TERMS_ZH: dict[str, str] = {
    # people / approval levels
    "Requester": "申请人",
    "Supervisor": "主管",
    "Dept Manager": "部门经理",
    "Department Manager": "部门经理",
    "Director": "总监",
    "GM": "总经理",
    "General Manager": "总经理",
    "OPM": "运营经理",
    "Operations Manager": "运营经理",
    "GM / OPM": "总经理/运营经理",
    "GM/OPM": "总经理/运营经理",
    "Procurement Manager": "采购经理",
    "Purchasing Manager": "采购经理",
    "Procurement Officer": "采购员",
    "Warehouse Staff": "仓库人员",
    "Service Owner": "服务负责人",
    # Has no Chinese name in use: written in English, as the screens do.
    "ERP PA Officer": "ERP PA Officer",
    "Finance BP": "财务BP",
    "Finance Manager": "财务经理",
    "Finance Director": "财务总监",
    "Finance Director of Oversea Department": "海外部财务总监",
    "Vendor Manager": "供应商经理",
    "AP Clerk": "应付会计",
    "AP Review": "应付审核",
    "Payment Officer": "付款专员",
    "Quality Manager": "质量经理",
    "Zone Manager": "区域负责人",
    "System Admin": "系统管理员",
    "Dept Admin": "部门管理员",
    "Over-Budget — Finance Manager": "超预算审批 — 财务经理",
    "Over-Budget — GM / OPM": "超预算审批 — 总经理/运营经理",
    # documents
    "Purchase Request": "请购单",
    "Purchase Requisition": "请购单",
    "PR": "请购单",
    "Purchase Order": "采购订单",
    "PO": "采购订单",
    "PO sign-off": "采购订单签核",
    "Goods Receipt": "收货单",
    "GR": "收货单",
    "Invoice": "发票",
    "Payment Application": "付款申请",
    "Direct Payment Application": "直接付款申请",
    "Freight Payment Application": "运费付款申请",
    "PA": "付款申请",
    "Purchase Agreement": "采购协议",
    "Agreement": "采购协议",
    "Expense Claim": "费用报销单",
    "EXP": "费用报销单",
    "Mileage Claim": "里程报销单",
    "MIL": "里程报销单",
    "Travel Expense": "差旅报销单",
    "TRV": "差旅报销单",
    "Travel Application": "出差申请",
    "TRA": "出差申请",
    "Budget Plan": "预算计划",
    "Visitor Request": "访客申请",
    "Not to Exceed": "金额上限",
    "House Account": "挂账账户",
    "NTE": "金额上限",
    "Over-Budget": "超预算",
}


# ── System names are never translated (ISS-0051) ─────────────────────────────
#
# "NC" is the company's ERP. Asked "我有哪些待办已经超时了？", the reply put the
# duplicate-invoice task in 北卡州 — North Carolina — in one answer out of
# three, and wrote "NC" correctly in the other two. These names were in no
# protected list: `terms` covers roles and documents only, and "a name that is
# not in terms is kept in English" did not hold for a two-letter acronym that
# also happens to be a US state's.
SYSTEM_NAMES: tuple[str, ...] = (
    "NC", "EPMS", "OA", "VMS", "WMS", "MRP", "PMS", "MDM", "QuickBooks", "UniOps",
)

# The place names NC was turned into. Nothing in this system is in North
# Carolina, so mapping them back cannot change a correct answer. Bare 北卡 is
# matched only when it is not the start of another word (卡车 = truck, 卡片 =
# card ...), so 东北卡车 is left alone.
_NC_AS_A_PLACE = re.compile(
    r"北卡(?:罗来纳|羅來納|罗莱纳|羅萊納)州?|北卡州|北卡(?![车車片住通位拉特尔爾])")


def keep_system_names(text: str) -> str:
    """The last line of defence for ISS-0051, applied to every reply on its way
    out: whatever the model wrote, NC comes back as NC — and so do the fixed
    role names and the Notification Settings page."""
    if not text:
        return text
    return _NOTIFICATION_PAGE.sub(NOTIFICATION_SETTINGS, keep_terms(_NC_AS_A_PLACE.sub("NC", text)))


# ── The fixed role names, whatever the model wrote (ISS-0037, AST-010) ───────
#
# "Procurement Officer" was 采购经理 in one answer and 采购员 in the next; 采购经理
# is the Procurement Manager, an approver. Told in `terms`, the model still
# chose its own, so a name of its own in front of the English is put right here.
_OTHER_NAMES_ZH: dict[str, tuple[str, ...]] = {
    "Procurement Officer": ("采购经理", "采购主管", "采购专员", "采购官员", "采购人员", "采购负责人",
                            "采购办事员", "采购干事", "采购官"),
    "Warehouse Staff": ("仓库工作人员", "仓库管理人员", "仓库管理员", "仓库职员", "仓库员工", "仓库员",
                        "仓管人员", "仓管员", "库管员"),
    "Service Owner": ("服务所有者", "服务所有人", "服务拥有者", "服务责任人", "服务主管", "服务业主",
                      "服务拥有人"),
    "ERP PA Officer": ("ERP 付款申请专员", "ERP付款申请专员", "ERP 付款专员", "ERP付款专员", "ERP PA 专员",
                       "ERP PA专员", "ERP PA 官员", "ERP PA官员", "ERP PA 主管", "ERP PA 负责人",
                       "ERP PA Officer"),
}
_NAMED = {
    english: re.compile(r"(?:" + "|".join(map(re.escape, names)) + r")\s*[（(]\s*"
                        + re.escape(english) + r"s?\s*[)）]")
    for english, names in _OTHER_NAMES_ZH.items()}
# The Chinese name another role has: 采购经理 alone may be the Procurement Manager.
_SHARED_WITH = {"Procurement Officer": ("Procurement Manager", "Purchasing Manager")}


def keep_terms(text: str, given: str | None = None) -> str:
    """The four role names in a Chinese reply, each by its fixed name (TERMS_ZH).
    `given`: what the reply was written from — with it, a name standing alone
    is put right too, when the English role is in it and no role that shares
    the Chinese name is."""
    if not text or not _HAN.search(text):
        return text
    for english, pattern in _NAMED.items():
        term = TERMS_ZH[english]
        text = pattern.sub(english if term == english else f"{term}（{english}）", text)
        if given and term != english and english in given and not any(
                other in given for other in _SHARED_WITH.get(english, ())):
            for name in _OTHER_NAMES_ZH[english]:
                text = re.sub(re.escape(name) + r"(?!\s*[（(])", term, text)
    return text


# Notification settings are in the Portal's admin pages; a reply put them in
# "EPMS → 管理员 → 通知设置" (ISS-0022).
NOTIFICATION_SETTINGS = "Portal → Admin → Notification Settings"
_ARROW = r"\s*(?:→|->|>|›|»)\s*"
_NOTIFICATION_PAGE = re.compile(
    r"(?:(?:EPMS|Portal|UniOps|OA|MRP|VMS|Finance|门户|系统)" + _ARROW + r")?"
    r"(?:(?:管理员(?:面板|后台|页面)?|管理(?:面板|后台|页面)?|系统管理|Admin(?:\s*Panel)?)" + _ARROW + r")"
    r"(?:通知设置|Notification Settings)"
    r"|(?:EPMS|Portal|UniOps|门户)" + _ARROW + r"(?:通知设置|Notification Settings)", re.I)


def instructions(message: str) -> dict:
    """What a narrator payload carries about language. Merged into every payload,
    so each narrator gets the same decision for the same question."""
    language = detect(message)
    out: dict = {"reply_in": language or "the language of `question` (this question only)",
                 "system_names": list(SYSTEM_NAMES)}
    if language == "Chinese (Simplified)":
        out["terms"] = TERMS_ZH
    return out


# Prepended to every narrator's system prompt, so the rule is stated once.
LANGUAGE_RULES = """\
Language — this overrides anything below that says otherwise:
- Write the WHOLE reply in `reply_in`. It was decided from the current question
  alone. Earlier turns of the conversation, the language of the data, and the
  language of these instructions do not count.
- When `terms` is present, every role, approval level and document name that
  appears in it MUST be written with exactly that translation, followed by the
  English name in parentheses the first time it appears, e.g. 总监 (Director).
  Never translate one of these names any other way. A name that is not in
  `terms` is kept in English as it appears in the data.
- Document numbers, codes, people's names and vendor names are identifiers:
  print them exactly as given, never translated.
- `system_names` are the names of software systems (NC is the company's ERP
  system). Write each one exactly as given, in every language — never
  translate, expand or explain it as anything else. NC is never a place: never
  北卡, 北卡罗来纳 or North Carolina.

"""
