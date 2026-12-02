"""OA questions, answered from OA's rules — decided in code (ISS-0213).

Asked in OA or on the Portal, most OA questions went wrong in one of three
ways, all of them the planner's choice: "expense claims are handled in OA,
not EPMS, so I have no data", an answer from the purchase-request rules ("can
I submit a claim over budget?" → "No", from the PR over-budget modes), or an
answer from the payment-application rules ("can I claim a refund?" → "No").
Telling the planner harder is not a fix — it is the planner that chose.

So the choice is not left to it:

  * is_oa_question() decides from the words and the app the question was
    asked in whether it is about OA. Such a question never reaches the
    planner.
  * pick() finds the card(s) of app/knowledge/rules/oa.yaml that answer it, by
    each card's `match` patterns, and reply() writes the reply from them. The
    reply is code-written: no model chooses or words the conclusion. The cards
    are written in English and in Chinese, so a Chinese question is answered
    without a model too: translated by one, rules were cut off, left out or
    turned round (ISS-0262, ISS-0285, ISS-0213).
  * A card is a statement, never an answer to a yes/no question: it is also
    shown to questions of another shape, where "No." answered nothing
    (ISS-0262). The Yes/No of a question that asks for one is opening()'s.
  * An OA question no card answers is narrated from the OA cards alone, and
    a narration that refuses ("not part of EPMS", "check OA") or talks about
    purchase requests / orders / payment applications is replaced by a reply
    naming what can be answered (guarded()).
  * An OA approval chain is written by code from the engine's steps, with one
    sentence on the steps that are skipped (chain_text(), CHAIN_NOTE). The
    other approval rules — one approver on two steps, no Recall, approving
    one's own claim — are added only when the question asks for them
    (ISS-0285).

The Assistant cannot read OA claims themselves (expense_claims is not in the
ontology, and OA's own visibility rule — OA.md §1.4 — would have to be
rebuilt to scope them), so a question naming a claim number is told that,
with the rule that answers the rest of it.
"""
from __future__ import annotations

import re

from app.services import assistant_port, reply_language, rule_book

AREA = "oa"

# The OA document types with an approval chain (approval-api /workflows/{key}),
# by the name OA shows and the Chinese one.
PROCESSES: dict[str, str] = {
    "exp": "General Expense",
    "mil": "Mileage Claim",
    "trv": "Travel Expense",
    "tra": "Travel Application",
    "cfm": "Custom Form",
}
PROCESSES_ZH: dict[str, str] = {
    "exp": "一般费用报销单",
    "mil": "里程报销单",
    "trv": "差旅报销单",
    "tra": "出差申请",
    "cfm": "自定义表单",
}

# A claim number as OA writes it: EXP-20261016-0001, CFM_TRAVEL-20261016-0001.
_OA_NUMBER = re.compile(
    r"\b(EXP|MIL|TRV|TRA|CFM_[A-Z0-9_]+)[-\s]?(\d{8})[-\s]?(\d{1,4})\b", re.I)

_OA_WORDS = re.compile(
    r"expense claims?|expense reports?|\bclaims?\b|\bclaiming\b|reimburs|mileage|"
    r"\bkm\b|kilomet|travel (application|expense|request|claim)s?|\btrips?\b|"
    r"travell?ing|travell?ers?|per[ -]?diem|\bmeals?\b|\bOA\b|\bTRA\b|\bTRV\b|"
    r"\bEXP\b|\bMIL\b|报销|里程|出差|差旅|餐费|公里|报账",
    re.I)

# A custom form's name may be anything, so the words alone do not make an OA
# question outside OA; about its approval, or a rule there is a card for, they
# do (ISS-0284: asked on the Portal home, not recognised).
_CUSTOM_FORM = re.compile(r"\bcustom[- ]forms?\b|自定义表单|自定义表格|(?<![A-Za-z])CFM(?![A-Za-z])", re.I)

# Words that put a question in Procurement. Present, they hand the question
# back to the planner unless it is plainly about OA as well.
_EPMS_WORDS = re.compile(
    r"purchase (request|requisition|order)|"
    r"payment application|goods receipt|\bvendors?\b|\bsuppliers?\b|\binvoices?\b|"
    r"\bagreements?\b|procurement|\bEPMS\b|freight|\bMRP\b|\bVMS\b|"
    r"采购|供应商|付款申请|发票|收货|协议",
    re.I)
# The document abbreviations, in the capitals they are written in: matched in
# any case, French "pas" (not) was a PA, and most French questions were taken
# for Procurement or their whole answer thrown away (ISS-0263).
_ABBREVIATIONS = r"(?<![A-Za-z0-9])(?:PR|PO|PA|GR|NC)s?(?![A-Za-z0-9])"
_EPMS_ABBREVIATION = re.compile(_ABBREVIATIONS)
# In small letters only where they cannot be a word of another language:
# between Chinese characters, after an English "my" / "the", or in a number.
_EPMS_SMALL = re.compile(
    r"(?<=[一-鿿])\s*(?:pr|po|pa|gr|nc)s?(?![a-z0-9])|(?<![a-z0-9])(?:pr|po|pa|gr|nc)s?(?=\s*[一-鿿])|"
    r"\b(?:my|the|this|that|your|which|new)\s+(?:pr|po|pa|gr)s?\b|"
    r"(?<![a-z0-9])(?:pr|po|pa|gr|inv|agr)-?\d", re.I)

_DELEGATION_WORDS = re.compile(
    r"帮我(?:审批|批)|替我(?:审批|批)|代(?:我)?(?:审批|批)|代理|委托|absence cover|delegat|"
    r"cover for me|approve for me|approve on my behalf|stand[ -]in|"
    r"\b(?:let|have|get|ask) (?:a |my |the )?(?:colleague|someone|somebody|deputy)\b.{0,20}\bapprove", re.I)

_PROCESS_WORDS = re.compile(
    r"approval (chain|process|flow|route|routing|workflow|steps?)|"
    r"who (approves|has to approve|needs to approve|must approve)|"
    r"which (steps|approvers)|审批(流程|链|步骤|顺序)|谁(来)?审批|审批人是谁",
    re.I)

_TYPE_WORDS: tuple[tuple[str, re.Pattern], ...] = (
    ("tra", re.compile(r"travel application|travel request|\bTRA\b|出差申请", re.I)),
    ("trv", re.compile(r"travel expense|travel claim|\bTRV\b|差旅", re.I)),
    ("mil", re.compile(r"mileage|\bMIL\b|里程", re.I)),
    ("exp", re.compile(r"general expense|\bEXP\b|一般报销|一般费用|费用报销", re.I)),
    ("cfm", re.compile(r"custom[- ]form|\bCFM|自定义表单|自定义表格", re.I)),
)

# What a narration must not say to an OA question: the refusal this issue is
# about. The cards send people to OA's own pages and say what does not belong
# to a claim, so "open it in OA and look at Approval Status" and "driving is
# not part of a Travel Expense" are right, and were thrown away.
_REFUSAL = re.compile(
    r"not (part of|in|handled in|covered by|available in) (the )?(EPMS|purchasing|procurement)|"
    r"outside (of )?(EPMS|purchasing)|"
    r"(check|ask|look) (in|with|at)? ?(the )?OA\b(?! ?(→|Task Inbox|Expense|Travel))|"
    r"no data (about|on)|not in my data|I have no (rule|data)|"
    r"不属于.{0,6}(EPMS|采购|本系统|这个系统|我的|范围)|不在[^。；;\n]{0,10}(EPMS|采购)|"
    r"(去|到|请)[^。；;\n→]{0,10}OA[^。；;\n→]{0,6}(查|看)(?!看? ?(Approval|My |Task Inbox|审批状态))",
    re.I)
# … and the Procurement documents an OA answer was wrongly built from, unless
# the sentence says they are something else — as the cards themselves do.
# NC is not one: the budget actuals of an OA claim come from it (found 26/11).
_PROCUREMENT_DOC = re.compile(
    r"(?i:purchase requests?|purchase requisitions?|purchase orders?|payment applications?|"
    r"采购申请|请购单|采购订单|付款申请)|(?<![A-Za-z0-9])(?:PR|PO|PA|GR)s?(?![A-Za-z0-9])")
_SAID_APART = re.compile(
    r"do(?:es)? not apply|belongs? to (?:Procurement|EPMS)|plays? no part|unlike|"
    r"not (?:for|about|on) (?:claims|OA)|不适用|不用于|属于\s*(?:采购|Procurement|EPMS)|无关|"
    r"不参与|不同于", re.I)
_SENTENCE = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)(?=\s)")

# Said once after every OA approval chain, and no more (the owner's decision on
# ISS-0285). ISS-0213: never "every step always runs", never "you approve it
# yourself".
CHAIN_NOTE = (
    "Steps that do not apply are skipped, and so is a step only the claimant holds.",
    "不适用的步骤会跳过；只有申请人本人持有的步骤也会跳过。")
# OA.md CFM-003. Said when the active forms could not be read; when they can,
# own_chains_note names the forms with a chain of their own (AST-OI-12).
CUSTOM_FORM_NOTE = (
    "A custom form with an approval workflow of its own uses that one instead "
    "(Portal → Admin → Approval Workflows).",
    "如果某个自定义表单有自己的审批流程，就走它自己的（在 Portal → Admin → Approval Workflows 里查看）。")

# The cards that may be added under a chain: about approving. A word in common
# ("which steps does a Travel Application need?") does not ask for the others.
_BESIDE_A_CHAIN = frozenset((
    "oa_claimant_never_approves", "oa_same_approver_next_step", "oa_no_recall",
    "oa_returned_claim", "oa_return_versus_reject", "oa_rejected_claim",
    "oa_edit_only_draft_or_returned", "oa_over_budget_is_a_warning", "oa_meal_limits",
    "oa_send_reminder", "oa_approval_status", "oa_when_am_i_paid", "oa_who_pays_a_claim",
    "oa_only_travel_applications_are_deleted", "oa_task_emails"))
MAX_BESIDE_A_CHAIN = 3

# What CONDITIONAL_ROLES in approval-api's engine says of a step an OA chain
# can have; any other condition is given in the engine's English.
_CONDITIONS_ZH = {
    "Only runs when the department has a Director configured.": "部门设了总监（Director）才走",
    "Only runs when a Supervisor is assigned.": "指定了主管（Supervisor）才走",
}

# Cards a code-written reply may carry at most; more is a page, not an answer.
MAX_CARDS = 4


def numbers(message: str) -> list[str]:
    """OA claim numbers in the message, as OA writes them."""
    return [f"{m.group(1).upper()}-{m.group(2)}-{int(m.group(3)):04d}"
            for m in _OA_NUMBER.finditer(message or "")]


def _names_procurement(text: str) -> bool:
    return bool(_EPMS_WORDS.search(text) or _EPMS_ABBREVIATION.search(text)
                or _EPMS_SMALL.search(text))


def _about_a_custom_form(text: str) -> bool:
    if not _CUSTOM_FORM.search(text):
        return False
    if _PROCESS_WORDS.search(text):
        return True
    try:
        return bool(pick(text))
    except assistant_port.DataUnavailable:
        # OA's rules unreadable: only a chain question is known to be OA's.
        return False


def is_oa_question(message: str, app: str | None) -> bool:
    """Is this a question about OA? Decided here, not by the planner.

    An OA claim number always is. Asked inside OA, anything is, unless it
    names Procurement and nothing of OA. Asked anywhere else, it is when it
    names OA and nothing of Procurement — "what is the difference between OA
    and Procurement" stays with the planner's module guide.
    """
    text = message or ""
    if numbers(text):
        return True
    oa, epms = bool(_OA_WORDS.search(text)), _names_procurement(text)
    if (app or "").lower() == "oa":
        return oa or not epms or bool(_CUSTOM_FORM.search(text))
    # "我要出差，怎么让同事帮我审批？" asked on the Portal is about approval
    # delegation (rule_verdicts delegation_is_set_up_in_portal), not a claim
    # (round 2 fix, 2026-11-11).
    if _DELEGATION_WORDS.search(text):
        return False
    return not epms and (oa or _about_a_custom_form(text))


def process_types(message: str) -> list[str] | None:
    """The OA chains an approval-chain question asks about — every OA type
    when it names none — or None when it is not about a chain."""
    if not _PROCESS_WORDS.search(message or ""):
        return None
    named = [key for key, rx in _TYPE_WORDS if rx.search(message)]
    return named or ["exp", "mil", "trv", "tra"]


def pick(message: str) -> list[str]:
    """The ids of the OA cards that answer this question, in the order the
    rule file gives them. A card's `match_last` patterns count only when no
    card matches otherwise: "… on a business trip. How do I claim?" put the
    Travel Application gate in front of the USD answer (ISS-0262)."""
    text = message or ""
    cards_ = rule_book.current().matched.items()
    return ([cid for cid, c in cards_ if any(p.search(text) for p in c["match"])]
            or [cid for cid, c in cards_ if any(p.search(text) for p in c.get("match_last") or ())])


def pick_beside_a_chain(message: str) -> list[str]:
    """The cards an approval-chain question asks for besides the chain."""
    rest = _PROCESS_WORDS.sub(" ", message or "")
    return [i for i in pick(rest) if i in _BESIDE_A_CHAIN][:MAX_BESIDE_A_CHAIN]


async def cards(port, ids: list[str]) -> list[dict]:
    """{id, title, answer, answer_zh} for each id, derived settings filled. A
    derived card whose settings cannot be read is said by its `fallback`.
    `answer_zh` is None when the service that states the rules has no Chinese
    text yet."""
    if not ids:
        return []
    filled, missing = await port.ask("rules_filled", ids=ids)
    by_id = {r["id"]: r for r in filled}
    out = []
    for i in ids:
        src = rule_book.current().matched[i]
        if i in missing:
            answer, chinese = src["fallback"], src.get("fallback_zh")
        else:
            got = by_id.get(i) or {}
            answer, chinese = got.get("answer"), got.get("answer_zh")
        if answer:
            out.append({"id": i, "title": src["title"], "answer": answer, "answer_zh": chinese or None})
    return out


# ── The Yes or No a question asks for ────────────────────────────────────────

_ASKED = re.compile(r"[^.?!。？！\n]+[.?!。？！]?")
# A sentence that can be answered with Yes or No.
_YES_NO = re.compile(
    r"^\W*(?:(?:and|but|so|then|or|if so|please|hi|hello)\W+)*"
    r"(?:can|could|may|do|does|did|is|are|am|must|should|will|would|shall)\b|"
    r"吗|么\s*[？?]?\s*$|是否|能否|可否|能不能|可不可以|可以不可以|要不要|需不需要|用不用|会不会|"
    r"必须.{0,12}(?:对吧|是吧)", re.I)
# "Why can't I …", "what … do I need": asks for more than a yes or no. And a
# question put in the negative, whose Yes and No change places.
_NOT_YES_NO = re.compile(
    r"\b(?:why|what|which|who|whom|whose|when|where|how)\b|\b(?:not|never|cannot)\b|n['’]t\b|"
    r"为什么|为何|怎么|怎样|如何|什么|哪|谁|多少|几(?:天|步|个|张)|"
    r"(?<!能)不能|(?<!可)(?<!可以)不可以|不行|不让|不允许|无法|(?<!需)不需要|(?<!用)不用|不必|(?<!会)不会", re.I)


def opening(card_id: str, message: str) -> tuple[str, str] | None:
    """(English, Chinese) "No." / "Yes." for a question that asks this card for
    one — by the card's `opens` — or None. It is never part of the card."""
    card = rule_book.current().matched.get(card_id) or {}
    for said in _ASKED.findall(message or ""):
        said = said.strip()
        if not _YES_NO.search(said) or _NOT_YES_NO.search(said):
            continue
        for o in card.get("opens") or ():
            if re.search(o["when"], said, re.I) and not (
                    o.get("unless") and re.search(o["unless"], said, re.I)):
                return o["en"], o["zh"]
    return None


def with_opening(picked: list[dict], message: str) -> list[dict]:
    """The cards with the Yes / No of the first one, where the question asks for
    it. Only of the first: in the middle of a reply it answers nothing."""
    said = opening(picked[0]["id"], message) if picked else None
    # A card that still begins with its own (a service not yet updated) has it.
    if not said or re.match(r"(?:yes|no)\b", picked[0]["answer"], re.I):
        return picked
    first = dict(picked[0])
    first["answer"] = f"{said[0]} {first['answer']}"
    if first["answer_zh"]:
        first["answer_zh"] = said[1] + first["answer_zh"]
    return [first, *picked[1:]]


# ── Texts ────────────────────────────────────────────────────────────────────

def not_readable(nums: list[str]) -> tuple[str, str]:
    listed = ", ".join(nums)
    return (f"I cannot read OA claims themselves, so I cannot say where "
            f"{listed} stands or what is on it. Open it in OA → Expense "
            f"Claims (a Travel Application under Travel Applications): its Approval "
            f"Status shows each step, who approved it and the one it is waiting on.",
            f"我不能读取 OA 的单据本身，所以说不出 {listed} 到了哪一步、内容是什么。请在 OA → Expense "
            f"Claims 里打开它（出差申请在 Travel Applications 里）：Approval Status 会列出每一步、"
            f"谁批了，以及现在在等哪一步。")


def titles() -> list[str]:
    return [c["title"] for c in rule_book.current().matched.values()]


def what_i_can_answer() -> str:
    return ("I have no OA rule that answers that exactly. About OA I can explain: "
            + "; ".join(titles()) + ".")


def what_i_can_answer_zh() -> str | None:
    """None when the rule book has no Chinese titles."""
    said = [c.get("title_zh") for c in rule_book.current().matched.values()]
    if not said or not all(said):
        return None
    return "没有哪条 OA 规则能准确回答这个问题。关于 OA，我可以说明：" + "；".join(said) + "。"


def acceptable(text: str) -> bool:
    """Whether a narrated OA answer may be passed on: it neither refuses nor
    answers from Procurement's documents."""
    if not text or _REFUSAL.search(text):
        return False
    return not any(_PROCUREMENT_DOC.search(s) and not _SAID_APART.search(s)
                   for s in _SENTENCE.split(text) if s)


def guarded(text: str) -> str:
    """A narrated OA answer, unless it refuses or answers from Procurement's
    documents — then the list of what can be answered, written here."""
    return text if acceptable(text) else what_i_can_answer()


# ── Approval chains ──────────────────────────────────────────────────────────

def label_of(process: dict) -> str:
    """What OA calls it: "General Expense" (ISS-0285: "Expense Claim" in the
    answer to a question about General Expense)."""
    return PROCESSES.get(process.get("doc_type") or "") or process.get("label") or ""


def _step_zh(label: str) -> str:
    chinese = reply_language.TERMS_ZH.get(label)
    return f"{chinese}（{label}）" if chinese else label


def chain_text(process: dict, chinese: bool = False) -> str:
    """One OA approval chain as the engine serves it, in a sentence."""
    label = label_of(process)
    name = PROCESSES_ZH.get(process.get("doc_type") or "", label)
    name = f"{name}（{label}）" if name != label else label
    if not process.get("steps_available"):
        # "Just now" only when it may be different in a minute: a chain the
        # engine does not serve was "could not be read just now" every time
        # (ISS-0284).
        if process.get("steps_unavailable") == "unreachable":
            return (f"现在读不到{name}的审批流程，请稍后再试。" if chinese else
                    f"The {label} approval chain could not be read just now.")
        return (f"我读不到{name}的审批流程，请在 Portal → Admin → Approval Workflows 里查看。" if chinese else
                f"I cannot read the {label} approval chain. It is set in Portal → Admin → "
                f"Approval Workflows.")
    steps = process.get("steps") or []
    if not steps:
        return (f"{name}的审批流程没有设置任何步骤。" if chinese else
                f"The {label} approval chain has no steps configured.")
    said = []
    for s in steps:
        bit = f"{s['index']}. {_step_zh(s['label']) if chinese else s['label']}"
        if s.get("conditional") and s.get("condition"):
            bit += (f"（{_CONDITIONS_ZH.get(s['condition'], s['condition'])}）" if chinese
                    else f" ({s['condition']})")
        said.append(bit)
    return (f"{name}现在设置的审批流程：" + "；".join(said) + "。" if chinese else
            f"{label} approval chain, as configured now: " + "; ".join(said) + ".")


def chain_notes(processes: list[dict],
                custom_form_note: tuple[str, str] | None = CUSTOM_FORM_NOTE) -> list[tuple[str, str]]:
    """The one sentence after the chains that could be read, and the custom
    forms' when one of them is theirs."""
    read = [p for p in processes if p.get("steps_available") and p.get("steps")]
    if not read:
        return []
    return [CHAIN_NOTE] + ([custom_form_note] if custom_form_note and any(p.get("doc_type") == "cfm" for p in read) else [])


# ── Custom forms by name (OA CFM-003; PRD draft AST-OI-12, Cassie 2026-12-02) ─
# Which forms exist, and whether one has an approval chain of its own, is OA's
# data (custom_forms / custom_form_process): never a remembered list.

WHERE_CHAINS_ARE_SET = ("Approval chains are set in Portal → Admin → Approval Workflows.",
                        "审批流程在 Portal → Admin → Approval Workflows 里设置。")
_LIST_WORDS = re.compile(
    r"(有哪些|哪些|几个|多少个|列出|列一下)(启用的|可用的|能用的)?(自定义表单|自定义表格)|"
    r"(自定义表单|自定义表格)(有哪些|都有什么|有什么|一共有|有几个|清单|列表)|"
    r"\b(list|which|what)\b.{0,25}\bcustom[- ]forms\b|\ball (the )?custom[- ]forms\b|"
    r"\bcustom[- ]forms\b.{0,15}\b(are there|do we have|exist|available)\b", re.I)
# Custom forms whose chains are looked up one by one under a chain answer. More
# are named, and the reader is asked to name one.
MAX_FORMS_CHECKED = 8


def asks_form_list(message: str) -> bool:
    """"有哪些自定义表单？" — the forms, not a chain or a rule."""
    text = message or ""
    return bool(_CUSTOM_FORM.search(text) and _LIST_WORDS.search(text)
                and not _PROCESS_WORDS.search(text))


def named_forms(message: str, forms: list[dict]) -> list[dict]:
    """The active forms the message names, by name or by code."""
    text = (message or "").lower()
    out = []
    for f in forms:
        name, code = (f.get("name") or "").strip().lower(), (f.get("code") or "").strip()
        by_name = len(name) >= 3 and name in text
        by_code = bool(code) and re.search(
            rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", message or "", re.I)
        if by_name or by_code:
            out.append(f)
    return out


def form_list_text(forms: list[dict]) -> tuple[str, str]:
    if not forms:
        return ("There are no active custom forms in OA at the moment.",
                "OA 里目前没有启用的自定义表单。")
    names = [f["name"] for f in forms]
    return (f"OA has {len(names)} active custom form{'s' if len(names) != 1 else ''}: "
            + "; ".join(names) + ". You find them under Custom Forms in OA; ask me about "
            "one by its name to see its approval chain.",
            f"OA 里现在启用的自定义表单共 {len(names)} 个：" + "；".join(names)
            + "。在 OA 的 Custom Forms 里可以找到；问我某个表单的名字，可以告诉您它的审批流程。")


def form_chain_note(process: dict) -> tuple[str, str] | None:
    """Under one named form's chain: its own, or the default Custom Form chain."""
    name = process.get("name") or process.get("label") or ""
    if not process.get("steps_available"):
        return None
    if process.get("own_chain") is True:
        return (f"{name} has an approval chain of its own (Portal → Admin → Approval Workflows).",
                f"{name} 有自己单独设置的审批流程（在 Portal → Admin → Approval Workflows 里查看）。")
    if process.get("own_chain") is False:
        return (f"{name} has no approval chain of its own, so it runs the default Custom Form chain.",
                f"{name} 没有单独设置审批流程，所以走自定义表单的默认流程。")
    return None


def own_chains_note(checked: list[dict], unchecked: int) -> tuple[str, str]:
    """Under the default Custom Form chain: which active forms run their own."""
    where = WHERE_CHAINS_ARE_SET
    if not checked and not unchecked:
        none_en, none_zh = form_list_text([])
        return f"{none_en} {where[0]}", none_zh + where[1]
    own = [p["name"] for p in checked if p.get("own_chain") is True]
    unread = [p["name"] for p in checked if p.get("own_chain") is None]
    en = ("These custom forms have an approval chain of their own: " + "; ".join(own) + "."
          if own else "No active custom form has an approval chain of its own; all run this one."
          if not unread and not unchecked else "")
    zh = ("这些自定义表单有自己单独的审批流程：" + "；".join(own) + "。"
          if own else "目前启用的自定义表单都没有单独设置审批流程，都走这条默认流程。"
          if not unread and not unchecked else "")
    if own and not unread and not unchecked:
        en += " The others run this one."
        zh += "其他的走这条默认流程。"
    if unread:
        en += (" " if en else "") + "Whether these have their own could not be read: " + "; ".join(unread) + "."
        zh += "这些表单是否有自己的流程没能读到：" + "；".join(unread) + "。"
    if unchecked:
        en += (" " if en else "") + (f"{unchecked} more custom form(s) were not checked; ask me about one "
                                     "by its name to see its chain.")
        zh += f"还有 {unchecked} 个自定义表单没有逐个查看；问我具体表单名可以告诉您它的流程。"
    # Where a chain is seen and set, said every time (ISS-0284).
    return f"{en} {where[0]}", zh + where[1]


def named_types(message: str) -> list[str]:
    """The OA claim types the message names itself (no defaults)."""
    return [key for key, rx in _TYPE_WORDS if rx.search(message or "")]
