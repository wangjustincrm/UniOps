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
import contextvars
import re
from datetime import date

from app.core.display_dates import text_date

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
    (re.compile(r"auf deutsch|in german|(用|以)?德语(回答|回复)?", re.I), "German"),
    (re.compile(r"日本語で|in japanese|(用|以)?日语(回答|回复)?", re.I), "Japanese"),
    (re.compile(r"한국어로|in korean|(用|以)?韩语(回答|回复)?", re.I), "Korean"),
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
    found = latin_language(text)
    if found is None and wordless(text):
        # "S0102" alone in a Chinese conversation was answered in English (ISS-0316):
        # nothing in it to tell a language by, so the conversation's own goes on.
        return _CONVERSATION.get()
    return found


# The language of the user's latest question that had one, for a message with no
# words of its own (ISS-0316). Set per request by the chat endpoint (`carry`).
_CONVERSATION: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "reply_language_conversation", default=None)
# A word: letters only (2 or more), or any Chinese, Japanese or Korean character.
# "S0102", "PO-576-2610-01", "12.5", "#3" are not words.
_WORD = re.compile(r"(?<![\w-])[^\W\d_]{2,}(?![\w-])|[一-鿿㐀-䶿぀-ヿ가-힯]")


def wordless(message: str) -> bool:
    """Only codes, numbers, document numbers and punctuation: no language in it."""
    return bool((message or "").strip()) and not _WORD.search(message or "")


def carry(earlier_questions) -> contextvars.Token:
    """For this request: the language of the latest earlier question that has one.
    Returns the token to reset it with."""
    language = None
    for text in reversed(list(earlier_questions or [])):
        language = detect_alone(text)
        if language:
            break
    return _CONVERSATION.set(language)


def reset(token: contextvars.Token) -> None:
    _CONVERSATION.reset(token)


def detect_alone(message: str) -> str | None:
    """`detect` of the message by itself, without the conversation's language."""
    token = _CONVERSATION.set(None)
    try:
        return detect(message)
    finally:
        _CONVERSATION.reset(token)


# Latin-script languages, told apart by their small words and their letters. An
# English question was answered in German once, left to the model (ISS-0264).
# Unclear (a document number alone, two words) stays None: the model decides.
_LATIN_WORDS: dict[str, frozenset] = {
    "English": frozenset(
        "the an is are was were be been what which who whom how when why where does do did can "
        "could would should will of to in on for with by from and or it this that my our your has "
        "have had i any all there please".split()),
    "French": frozenset(
        "le la les des du de est sont une un pour avec quelle quel quels quelles comment pourquoi "
        "qui que quoi mon ma mes je puis peux pas ne sur dans au aux où été être votre vos nous".split()),
    "Spanish": frozenset(
        "el los las del es son una un para con cómo como qué que cuál cuáles quién por mi mis "
        "puedo está están fue se en y no al dónde cuándo".split()),
    "German": frozenset(
        "der die das den dem des ist sind wurde wie was wer wann warum ich mein meine meinen nicht "
        "und mit für von auf kann können ein eine einen wo".split()),
}
_LATIN_LETTERS = (("French", re.compile(r"[éèêëàâçîïôûœ]", re.I)),
                  ("Spanish", re.compile(r"[ñ¿¡áíóú]", re.I)),
                  ("German", re.compile(r"[äöüß]", re.I)))


def latin_language(text: str) -> str | None:
    words = re.findall(r"[a-zà-öø-ÿß]+", (text or "").lower())
    score = {lang: sum(1 for w in words if w in small) for lang, small in _LATIN_WORDS.items()}
    for lang, letters in _LATIN_LETTERS:
        if letters.search(text or ""):
            score[lang] += 2
    ranked = sorted(score.items(), key=lambda kv: kv[1], reverse=True)
    best, runner = ranked[0], ranked[1]
    return best[0] if best[1] >= 2 and best[1] > runner[1] else None


# ── Dates as the screens show them (ISS-0266, UI-DATE-002) ────────────────────
#
# The sentences code writes already say 2026-NOV-12; the model wrote 2026-10-19,
# "2026 年 9 月 28 日", "19/10/2026" or "October 19, 2026" in the same answer. A
# document number (PR-20261023-0002, INV-2026-0631) is never a date here.

_MONTH_WORD = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
               r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_MONTH_NO = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_ISO_DATE = re.compile(
    r"(?<![\w./-])(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\w/]|-\d)")
_ZH_DATE = re.compile(
    r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"(?:(\s*(?:至|到|~|-|–|—)\s*)(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日)?")
_EN_MONTH_FIRST = re.compile(rf"(?<![\w])\b{_MONTH_WORD}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)", re.I)
_EN_DAY_FIRST = re.compile(rf"(?<![\w/])(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH_WORD}\.?,?\s+(\d{{4}})(?!\d)", re.I)
_DAY_MONTH_YEAR = re.compile(r"(?<![\w/.-])(\d{1,2})/(\d{1,2})/(\d{4})(?![\w/])")


def _day(y, m, d) -> str | None:
    try:
        return text_date(date(int(y), int(m), int(d)).isoformat())
    except ValueError:
        return None


def uniform_dates(text: str) -> str:
    """Every date in `text` as 2026-NOV-12 (a time as 2026-NOV-12 14:30)."""
    if not text:
        return text

    def iso(m):
        day = _day(m.group(1), m.group(2), m.group(3))
        if day is None:
            return m.group(0)
        return f"{day} {m.group(4)}:{m.group(5)}" if m.group(4) else day

    def zh(m):
        first = _day(m.group(1), m.group(2), m.group(3))
        if first is None:
            return m.group(0)
        if not m.group(4):
            return first
        second = _day(m.group(5) or m.group(1), m.group(6), m.group(7))
        return f"{first}{m.group(4).strip()}{second}" if second else m.group(0)

    def month_first(m):
        return _day(m.group(3), _MONTH_NO[m.group(1)[:3].lower()], m.group(2)) or m.group(0)

    def day_first(m):
        return _day(m.group(3), _MONTH_NO[m.group(2)[:3].lower()], m.group(1)) or m.group(0)

    def dmy(m):
        return _day(m.group(3), m.group(2), m.group(1)) or m.group(0)

    text = _ISO_DATE.sub(iso, text)
    text = _ZH_DATE.sub(zh, text)
    text = _EN_MONTH_FIRST.sub(month_first, text)
    text = _EN_DAY_FIRST.sub(day_first, text)
    return _DAY_MONTH_YEAR.sub(dmy, text)


def needs_english_route(language: str | None) -> bool:
    """A language with no rules written in it: the question goes by its English
    restatement and the English reply is rendered in it (ISS-0263, the plan's
    "以英文为准")."""
    return language not in (None, "English", "Chinese (Simplified)")


# Scripts that are neither Latin nor Chinese, Japanese or Korean: Greek, Cyrillic,
# Armenian, Hebrew, Arabic, Devanagari, Thai, Georgian.
_OTHER_SCRIPT = re.compile(r"[\u0370-\u03ff\u0400-\u052f\u0530-\u058f\u0590-\u05ff"
                           r"\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f\u10a0-\u10ff]")
# Fewer words than this and a question is too short to tell its language from:
# "PO-576-2610-01 status?" is left as it is, as before.
_UNCLEAR_MIN_WORDS = 3
# English words of a request with no small word in it ("show me every PO", "List
# five PRs"): enough, with plain letters, to take it as English without asking.
_ENGLISH_REQUEST_WORDS = frozenset(
    "show me list give find get every each open total sum count many much last next "
    "pending approved paid unpaid overdue latest recent".split())


def unclear(message: str) -> bool:
    """A question code cannot place (detect gives None) that may be in a language
    the rules are not written in — Italian, Portuguese, Dutch, Russian, … — and so
    is restated in English first, the model naming its language (the plan's
    "以英文为准", for every language). Not when it looks English: plain letters,
    an English small word and no other language's; nor when it is too short."""
    text = message or ""
    if detect(text) is not None:
        return False
    if _OTHER_SCRIPT.search(text):
        return True
    words = re.findall(r"[a-zà-öø-ÿß]{2,}", text.lower())
    if len(words) < _UNCLEAR_MIN_WORDS:
        return False
    score = {lang: sum(1 for w in words if w in small) for lang, small in _LATIN_WORDS.items()}
    score["English"] += sum(1 for w in words if w in _ENGLISH_REQUEST_WORDS)
    looks_english = (text.isascii() and score["English"] >= 1
                     and not any(n for lang, n in score.items() if lang != "English"))
    return not looks_english


def already_in(text: str, language: str | None) -> bool:
    """Whether `text` is written in `language` already."""
    text = text or ""
    if language == "Chinese (Simplified)":
        return bool(_HAN.search(text)) and not _KANA.search(text) and not _HANGUL.search(text)
    if language == "Japanese":
        return bool(_KANA.search(text))
    if language == "Korean":
        return bool(_HANGUL.search(text))
    if _HAN.search(text) or _KANA.search(text) or _HANGUL.search(text):
        return False
    found = latin_language(text)
    return found == language or (language == "English" and found is None)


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
        return not re.search(r"[A-Za-z一-鿿぀-ヿ가-힯]", rest)
    return False


_FILLER = re.compile(r"请|麻烦|再|一下|吧|呢|please|again|can you|could you|answer|reply|responde|contesta|répondez|réponds|"
                     r"bitte|antworte\w*|答えて|ください|お願いします|답해\s*주세요|해\s*주세요|답해", re.I)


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
