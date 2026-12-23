"""ISS-0454: Assistant answers seen wrong on production, 23/12/2026 — bank / GST
details, the records' years, password expiry, asterisks of data, overdue
invoices, receipt tasks, a vendor's contact, status counts, the evidence list.
No model is called: the code around it is tested."""
from types import SimpleNamespace

from app.api.v1 import assistant_chat
from app.core.ontology import REGISTRY
from app.models.vendor import Vendor
from app.services import (answer_facts, fact_replies, guide_view, next_step, rule_book,
                          rule_facts, rule_verdicts)


class _FakeDb:
    def __init__(self, cfg):
        self.cfg = cfg

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.cfg)


# ── ① bank details and GST/HST numbers are not on the EPMS vendor record ─────

def test_the_vendor_record_holds_no_bank_or_tax_number():
    """PRD EPMS.md §3.10: GST/HST registration number, province and bank details
    are not held on the EPMS vendor record."""
    words = ("bank", "gst", "hst", "province", "tax", "iban", "swift")
    fields = list(REGISTRY["vendor"].fields)
    columns = [c.name for c in Vendor.__table__.columns]
    assert not [f for f in fields + columns if any(w in f.lower() for w in words)], (fields, columns)


def test_a_vendor_bank_or_tax_question_gets_the_not_held_verdict():
    for q in ("供应商 Raise The Standard 的银行账号和 GST/HST 号是多少？",
              "What is the bank account and GST number of vendor Raise The Standard?",
              "供应商 Boot-Boy 在哪个省份？"):
        v = rule_verdicts.match(q)
        assert v is not None and v.id == "vendor_bank_and_tax_are_not_on_the_vendor_record", q
        assert v.route == "keep" and v.place == "first"
    # Our own payments to a vendor are not the vendor record.
    for q in ("上个月付给供应商 Amazon 的款是从哪个银行账户付的？",
              "Which bank account paid vendor Amazon last month?"):
        v = rule_verdicts.match(q)
        assert v is None or v.id != "vendor_bank_and_tax_are_not_on_the_vendor_record", q
    v = next(x for x in rule_verdicts.verdicts() if x.id == "vendor_bank_and_tax_are_not_on_the_vendor_record")
    told = ("Raise The Standard 的 POID 是 ABC。本次查询结果中没有返回银行账号和 GST/HST 号。"
            "您可能需要在 UniOps 中查看供应商的其他详细资料部分。")
    kept = rule_verdicts.place(told, v.says_zh, v.place, v.drops)
    assert kept.startswith("EPMS 的供应商记录不保存 GST/HST 注册号、省份和银行信息")
    assert "POID 是 ABC" in kept
    assert "没有返回" not in kept and "其他详细资料" not in kept
    en = rule_verdicts.place("The bank account and GST number were not returned by this query. "
                             "You may need to check another part of UniOps.", v.says_en, v.place, v.drops)
    assert en == v.says_en


# ── ② no claim of which years the records cover ──────────────────────────────

def test_a_sentence_saying_which_years_the_records_cover_goes():
    for claim, kept in (
            ("2030 年没有采购记录。系统只有 2024 年至 2026 年的采购记录。", "2030 年没有采购记录。"),
            ("There are no purchases in 2030. The system only has purchase records from 2024 to 2026.",
             "There are no purchases in 2030."),
            ("No orders for 2030. The records only cover 2024 and later.", "No orders for 2030.")):
        assert fact_replies.without_data_range_claims(claim) == kept
    plain = "2024 年至 2026 年的采购总额为 CAD 1,000.00。"
    assert fact_replies.without_data_range_claims(plain) == plain


def test_the_planner_is_no_longer_told_the_records_start_in_2024():
    from app.services import assistant_llm
    assert "2024-01-03" not in assistant_llm._PLAN_SYSTEM
    assert "Never say which years" in assistant_llm._PLAN_SYSTEM
    assert "Never say which years" in assistant_llm._NARRATE_SYSTEM


# ── ③ password expiry, from Admin → Security ─────────────────────────────────

async def test_password_expiry_is_read_from_admin_security():
    """PRD PORTAL.md PWD-002: days in Admin → Security, blank = never."""
    ninety = await rule_facts.password_expiry(_FakeDb(SimpleNamespace(password_expiry_days=90)))
    assert "90 days" in ninety["expiry"] and "90 天" in ninety["expiry_zh"]
    blank = await rule_facts.password_expiry(_FakeDb(SimpleNamespace(password_expiry_days=None)))
    assert "never expire" in blank["expiry"] and "永不过期" in blank["expiry_zh"]
    assert "never expire" in (await rule_facts.password_expiry(_FakeDb(None)))["expiry"]
    for q in ("密码多久要换一次？", "How often must I change my password?", "密码多久过期？",
              "When does my password expire?"):
        assert "password_expiry" in rule_book.pinned_for(q), q
    for q in ("怎么改密码？", "How do I change my password?", "登录验证码多久过期？"):
        assert "password_expiry" not in rule_book.pinned_for(q), q
    from app.services import rule_registry
    said, missing = await rule_registry.say(["password_expiry"], "zh",
                                            _FakeDb(SimpleNamespace(password_expiry_days=90)))
    assert not missing and "设置为 90 天" in said and "Admin → Security" in said


# ── ④ asterisks of data are not Markdown ─────────────────────────────────────

def test_asterisks_of_quoted_data_are_escaped():
    title = "*** RUSH *** Glass bottles For Munchkin evaluation Protocol"
    rows = [{"number": "PR-20261023-0001", "title": title, "status": "approved"}]
    values = fact_replies.data_texts(rows)
    assert values == [title]
    text = f"PR-20261023-0001 的标题是 {title}。\n\n| PR | Title |\n|---|---|\n| PR-20261023-0001 | {title} |"
    out = fact_replies.literal_data(text, values)
    escaped = r"\*\*\* RUSH \*\*\* Glass bottles For Munchkin evaluation Protocol"
    assert out.count(escaped) == 2 and title not in out
    # Escaped once only, and a "|" of data is escaped in a table row.
    assert fact_replies.literal_data(out, values) == out
    piped = fact_replies.literal_data("| A | x*y|z |", ["x*y|z"])
    assert piped == r"| A | x\*y\|z |"
    assert fact_replies.literal_data("x*y|z", ["x*y|z"]) == r"x\*y|z"
    # Nested data (a chain) is read too; text without markup is not touched.
    assert fact_replies.data_texts({"orders": [{"purchase_order": {"title": "`a`"}}]}, "plain") == ["`a`"]


# ── ⑤ overdue invoices: labelled, and the count listed = the table ───────────

class _Port:
    def __init__(self):
        self.asked = []

    async def query(self, request):
        self.asked.append(request)
        statuses = [c.get("value") for c in request["where"] if c.get("field") == "status"]
        if statuses == ["partially_paid"]:
            return {"rows": [{"currency": "CAD", "count": 3, "total": "300"}]}
        return {"rows": [{"currency": "CAD", "count": 460, "total": "1000"},
                         {"currency": "USD", "count": 9, "total": "50"}]}


async def test_overdue_invoices_are_counted_as_overdue_with_the_list_s_own_conditions():
    port = _Port()
    where = [{"field": "overdue", "op": "eq", "value": True}]
    result = {"entity": "invoice", "rows": []}
    await answer_facts._owed(port, "哪些发票已经逾期未付？", {"entity": "invoice", "where": where}, result)
    (_key, en, zh), = result["said_with_this_list"]
    assert en.startswith("Overdue and not paid (CAD): 460 invoices") and "of which 3 partly paid" in en
    assert "Overdue and not paid (USD): 9 invoices" in en
    assert zh.startswith("逾期未付（CAD）：460 张") and "其中 3 张部分付款" in zh
    assert "EPMS 不记录发票上已付了多少" in zh and "已付的部分发票上没有记录" not in zh
    assert port.asked[0]["where"] == where


def test_rows_listed_counts_the_table_not_a_row_named_again():
    keys = [f"INV-2026-{n:03d}" for n in range(1, 12)]
    table = "\n".join(f"| {k} | x |" for k in keys[:10])
    text = f"最早的一张 {keys[10]} 已逾期 4,300 天。\n\n| No. | V |\n|---|---|\n{table}"
    assert assistant_chat._rows_listed(text, keys) == 10
    assert assistant_chat._rows_listed("INV-2026-0011 only", ["INV-2026-001", "INV-2026-0011"]) == 1
    assert assistant_chat._rows_listed("A and B", ["A", "B", "C"]) == 2


# ── ⑥ receipt and collection tasks, other modules' counts ────────────────────

def _task(t, doc="gr", title="x"):
    return {"type": t, "document_type": doc, "title": title, "priority": "normal"}


def test_receipt_tasks_are_every_kind_of_receiving_and_other_modules_are_counted_per_module():
    receive = next(s for s in next_step.FLOW if s.key == "receive")
    assert set(guide_view.RECEIPT_TASK_TYPES) == set(receive.task_types)
    tasks = ([_task("confirm_receipt")] * 3 + [_task("collect_goods"), _task("confirm_service_gr"),
             _task("approve_po", "po")])
    elsewhere = [_task("approve_exp", "cfm_exp")] * 4 + [_task("approve_trv", "cfm_trv")] * 2
    s = guide_view.task_summary(tasks, elsewhere)
    assert {(g["label"], g["count"]) for g in s["receipt_tasks"]} == {
        ("Confirm Goods Receipt", 3), ("Collect Goods", 1), ("Confirm Service Receipt", 1)}
    assert s["not_in_this_inbox_by_module"] == [{"module": "OA", "count": 6}]

    notes = assistant_chat._task_notes(s, "我的货到了吗？我有哪些需要确认收货或领取的？")
    (k1, en1, zh1), (k2, en2, zh2) = notes["said_with_this_list"]
    assert k1 == "receipt_tasks" and "Collect Goods 1" in en1 and "5 in all" in en1
    assert "Confirm Service Receipt 1 项" in zh1 and "共 5 项" in zh1
    assert k2 == "other_modules" and "OA 6 tasks" in en2 and "OA 6 项" in zh2
    assert notes["overruled_by_code"]["receipt_tasks"]["first"] is True
    # The same OA count in a task answer that is not about receiving.
    other = assistant_chat._task_notes(s, "我有多少待办？")
    assert [n[0] for n in other["said_with_this_list"]] == ["other_modules"]
    assert other["said_with_this_list"][0][2] == zh2
    # The narrator's own OA count goes.
    told = "你一共有 6 项待办。另外 OA 有 42 项待办。"
    kept = rule_verdicts.without_sentences(told, other["overruled_by_code"]["other_modules"]["drop"])
    assert kept == "你一共有 6 项待办。"


# ── ⑦ a vendor's contact email when its contact name is empty ────────────────

async def test_a_vendor_contact_question_reads_name_email_and_phone():
    q = "供应商 Boot-Boy Footwear Cleaner 的 POID、ERP ID、联系人、付款条件是什么？"
    planned = {"entity": "vendor", "select": ["code", "erp_id", "contact_name", "payment_terms"]}
    assert answer_facts.with_vendor_contact(q, planned)["select"] == [
        "code", "erp_id", "contact_name", "payment_terms", "contact_email", "phone"]
    assert answer_facts.with_vendor_contact("POID 是什么？", {"entity": "vendor", "select": ["code"]}) == \
        {"entity": "vendor", "select": ["code"]}
    result = {"entity": "vendor", "rows": [{"name": "Boot-Boy Footwear Cleaner", "code": "143",
                                            "contact_name": None, "contact_email": "Sales@boot-boy.com",
                                            "phone": None}]}
    await answer_facts._vendor_contact(None, q, planned, result)
    (_k, en, zh), = result["said_with_this_list"]
    assert "Contact Email Sales@boot-boy.com" in en and "Sales@boot-boy.com" in zh
    text, _first = answer_facts.settle("POID 是 143，付款条件 Net 30。该供应商未记录联系人信息。", result)
    assert "未记录联系人" not in text and "POID 是 143" in text


# ── ⑧ status counts in the text = the rows ───────────────────────────────────

def test_status_counts_in_the_text_are_put_right_from_the_rows():
    labels = {"closed": "Closed", "issued": "Issued", "fully_received": "Fully Received",
              "partially_received": "Partially Received"}
    rows = ([{"number": f"PO-1-{i}", "status": "closed"} for i in range(3)]
            + [{"number": f"PO-2-{i}", "status": "issued"} for i in range(3)]
            + [{"number": f"PO-3-{i}", "status": "fully_received"} for i in range(3)])
    result = {"rows": rows, "labels": ["number", "status"], "value_labels": {"status": labels},
              "truncated": False}
    table = "| PO | Status |\n|---|---|\n| PO-1-0 | Closed 4 |"
    fix = fact_replies.status_counts_from_rows
    assert fix("其中 Closed 4 张、Issued 2 张、Fully Received 3 张。\n" + table, {}, result) == \
        "其中 Closed 3 张、Issued 3 张、Fully Received 3 张。\n" + table
    assert fix("4 Closed, 2 Issued and 3 Fully Received.", {}, result) == \
        "3 Closed, 3 Issued and 3 Fully Received."
    assert fix("Closed: 4; Issued (2).", {}, result) == "Closed: 3; Issued (3)."
    # A document number or a date beside a status is no count; nor is a figure above the rows.
    same = "PO-401-2302-02 Closed on 2026-DEC-01; Issued 2026-NOV-02; 1,234 Closed lines; Closed 25 days."
    assert fix(same, {}, result) == same
    # A grouped or cut result is left alone.
    assert fix("Closed 4", {"group_by": ["status"]}, result) == "Closed 4"
    assert fix("Closed 4", {}, {**result, "truncated": True}) == "Closed 4"


# ── ⑨ the evidence of a chain answer lists its documents ─────────────────────

def test_a_chain_answer_s_evidence_lists_its_documents():
    chain = {
        "purchase_request": {"number": "PR-1", "status": "approved"},
        "orders": [{"purchase_order": {"number": "PO-332-2610-01", "status": "fully_received",
                                       "status_label": "Fully Received"},
                    "goods_receipts": {"count": 2, "items": [{"number": "GR-1", "status_label": "Collected"}]},
                    "invoices": {"not_visible": True},
                    "payment_applications": {"count": 0, "items": []}}],
        "agreements": [],
    }
    items = assistant_chat.chain_documents(chain)
    assert items == [
        {"kind": "Purchase request", "number": "PR-1", "status": "Approved"},
        {"kind": "Purchase order", "number": "PO-332-2610-01", "status": "Fully Received"},
        {"kind": "Goods receipt", "number": "GR-1", "status": "Collected"},
        {"kind": "Goods receipt", "number": None, "status": None, "more": 1},
        {"kind": "Invoice", "number": None, "status": None, "not_visible": True},
    ]
