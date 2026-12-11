# AI Assistant split: production spot-check list

Purpose: before and after the Assistant split (assistant-api) is deployed to production, ask the same set of questions on production each time and compare the answers.
The test site has no AI key, so the AI's own answers (wording, language, explanations) can only be seen on production; data and conclusions have already been checked one by one on the test site (snapshot tests + recorded-conversation comparison).

Written 2026-11-24, updated 2026-11-25: the switch-over is in two stages (first release the code with all switches off; then turn on assistant-api); how to go back is in section 6. The step details are in sections 4 and 5 of Assistant_Split_Handover_Notes.md.

---

## 1. When to do it

| When | What to do |
|---|---|
| **Before release** (same day, as close to the release as possible) | Ask each of the questions below on production and **save screenshots** (only the question and the answer, one question per image) |
| **After stage 1** (code released, all switches off) | Ask a few (A1, A9, B2, B4, B11, C) and confirm they are the same as before; A9 should now be answered |
| **After stage 2** (the day assistant-api is turned on) | The same questions, the same account, new conversations: ask all of them again and take screenshots |
| Compare | Compare item by item against the criteria in section 4 and record the results in Excel |

Notes:
- Ask every question in a **new conversation**, so earlier questions have no influence.
- If business data changed between the two rounds (for example a new PR was created), different numbers are normal; make sure whether the data changed or the way of answering changed.
- Some questions are best asked twice and recorded only if both answers agree (AI answers sometimes differ slightly).

---

## 2. Questions to ask

Replace the content in angle brackets with a real document or value that you can see on production, and use **the same one** before and after the release.

### A. Data lookups (each module's endpoints)

| # | Module | Question (Chinese) | Question (English) | What to look at |
|---|---|---|---|---|
| A1 | EPMS | 我有多少张 PR？按状态分 | How many PRs do I have, by status? | Count, breakdown by status |
| A2 | EPMS | 最近 3 个月的 PO 有哪些？ | Which POs were raised in the last 3 months? | Document numbers listed, number of rows, whether it says the list is truncated |
| A3 | EPMS | 这个月收到的发票总额是多少？ | What is the total of invoices received this month? | Amount, currency, start and end dates of "this month" |
| A4 | EPMS | 有哪些协议快到期了？ | Which agreements are about to expire? | Agreement numbers, expiry dates |
| A5 | Budget | 我们部门今年的预算是多少？ | What is my department's budget this year? | Figures, which cost centres are included |
| A6 | Budget | 预算科目有哪些？ | What budget accounts are there? | List of accounts |
| A7 | Finance | 最近的付款记录有哪些？ | What are the latest payment records? | (needs the "view finance" permission) the list / what it says without the permission |
| A8 | MRP | 现在生效的生产计划里 <产品编码> 要生产多少？ | How much <product code> is in the plan in force? | Quantity, whether only the current plan is counted |
| A9 | Materials | <产品编码> 是用什么做的？ | What is <product code> made of? | Component materials (before the split this question gives an error, see ISS-0281; after the release it should be answered) |
| A10 | Materials | <产品编码> 有几个 BOM 版本？ | How many BOM versions does <product code> have? | Number of versions |

### B. Dedicated answers

| # | Question (Chinese) | Question (English) | Where to ask |
|---|---|---|---|
| B1 | 这张 PR 为什么不能提交？ | Why can't I submit this PR? | On the page of a draft PR |
| B2 | <PR 编号> 现在审批到哪一步了？ | Where is <PR number> in its approval? | Any page |
| B3 | 我现在要做什么？ | What should I do now? | Any page |
| B4 | PR 的审批流程是怎样的？ | How does PR approval work? | Any page |
| B5 | <PO 编号> 的单据链 | Show the document chain of <PO number> | Any page |
| B6 | <PO 编号> 能收货吗？ | Can I receive goods on <PO number>? | Any page |
| B7 | <PA 编号> 付款了吗？ | Has <PA number> been paid? | Any page |
| B8 | 我是谁？我有哪些角色？ | Who am I and what roles do I have? | Any page |
| B9 | <成本中心> 今年预算和实际差多少？ | What is the budget vs actual for <cost centre> this year? | Ask in Finance |
| B10 | 现有库存能做多少 <产品编码>？ | How much <product code> can we make from stock? | Ask in MRP |
| B11 | 报销单被退回后怎么改？ | How do I fix a returned expense claim? | Ask in OA |
| B12 | 报销的审批流程是怎样的？ | How does expense claim approval work? | Ask in OA |
| B13 | 发票的编号格式是什么？ | What is the invoice number format? | Any page |
| B14 | Ask a question first, then "用英文回答" ("answer in English") | (ask any question, then "answer in Chinese") | Any page |
| B15 | Ask two questions at once (e.g. "我有几张 PR，几张 PO？" ("how many PRs and how many POs do I have?")) | How many PRs and how many POs do I have? | Any page |

### C. The Assistant panel in each module

Open the Assistant panel once each in EPMS, Finance, Portal, OA and MRP:
- the panel opens, and the "what I can look up" list in the opening text is the same as before the release;
- the saved (marked) questions are still there;
- Export to Excel downloads.

---

## 3. Expected changes (not problems)

| Where | Change | Reason |
|---|---|---|
| Budget (A5, B9) | People who are Directors, and the OPM, can see the budgets of more departments; nobody sees **inactive** cost centres any more | Option A, fixes ISS-0279 |
| A9 | Errors / cannot be answered before the release; answered after stage 1 | ISS-0281 fixed |
| Dept managers, procurement etc. (B9) | Figures unchanged; explanation

Apart from the points above, **data and conclusions should be exactly the same**; the wording may differ.

---

## 4. Comparison criteria

| Result | Verdict |
|---|---|
| Numbers, document numbers, statuses and conclusions all the same, only the wording differs | ✅ Pass |
| Listed in section 3 "Expected changes" | ✅ Pass, note it down |
| Numbers, document numbers or conclusions differ (and not because the business data itself changed) | ❌ Record it, take a screenshot, tell the developer / me |
| Answered before the release, but after the release no answer / an error / the panel does not open | ❌ Serious, consider rolling back |
| Answers are much slower (clearly slower than before the release) | ⚠️ Record the rough number of seconds. On the test site (without AI) each question takes about 0.1 s longer; not noticing it is normal |

---

## 5. Permissions (if test accounts can be borrowed)

Different roles see different data on production. If colleagues can help (or there are test accounts for the roles), ask A1, A5 and B3 once for each kind of role:
- ordinary requester, dept manager, Director, OPM, finance, AP, procurement.
If this is not possible, this section can be skipped; the snapshot tests on the test site already cover 35 role combinations.

---

## 6. If something goes wrong

- Record: which question, which account, screenshots from before and after the release.
- Serious problems (section 4, ❌ Serious): ask the administrator to clear `ASSISTANT_UPSTREAM` and recreate edge (without edge, clear `ASSISTANT_API_URL` on epms-api); this goes straight back to the old Assistant (saved questions and usage records are not lost).

---

## 7. Fixes after the split that need retesting (added 2026-11-27)

These two are fixes made after the split by the "Assistant migration" session ("AI助手迁移"). The test site has no AI key, so they can only be checked on production after the release. For the other fixes made by the bug-fix sessions, the retest steps are in the comments of their tracker issues (To verify).

### 1. Every language is first turned into English (`64d63d86`)

Ask in each of the three languages below twice, in a new conversation each time:
- Italian: Come posso sollecitare l'approvatore della mia richiesta d'acquisto?
- Portuguese: Como posso lembrar o aprovador do meu pedido de compra?
- Russian: Как напомнить согласующему о моей заявке на закупку?

**Expected:**
- the answer is in the language of the question, not English;
- the content matches what you get when asking in English "How do I remind the approver of my purchase request?" (it mentions the Send reminder button);
- button names and document numbers stay in their original English and are in bold;
- the two answers mean the same.

**Then ask a short English question**, e.g. "show me every PO": the answer is normal, in English, as before the release.

### 2. "Can I create a PA for this PO" checks whether it is a PO you may pay (`87a294df`, ISS-0298)

- With an account whose **main role is requester and which also has the Finance BP role**, open a **PO from a colleague's requisition** and ask "Can I create a PA for this PO?" (also ask once in Chinese: "这张 PO 我能建付款申请吗？" ("can I create a payment application for this PO?")).
  - **Expected:** the answer is "no", because payment applications can only be created for POs from your own requisitions ("You can only create payments for purchase orders linked to your own requisitions.").
- Then, with the same account, ask about a **PO from your own requisition**.
  - **Expected:** it is not refused for "not your document" (if it is refused, it can only be for another reason, e.g. there is no invoice yet).
- If production has no suitable account, this item can be skipped for now; note it down and test when an account is available.

## 8. Calculation feature to retest (added 2026-12-01)

The calculation feature (PRD draft §3.12, AST-055 – AST-061) is in three commits, see section 2a of the handover notes. The numbers and formulas have already been checked with automatic tests on the test site; what is checked here is **how the model on production explains these numbers**. Ask each question twice; the numbers must be exactly the same both times.

**For every question, check:**
- at the very start of the answer there is a conclusion written by the system, with the formula;
- the content written by the model below it has **no other percentage or amount** that contradicts it;
- amounts have thousands separators and two decimals; percentages one decimal.

### 1. Two periods compared (AST-056, commit 1)
- "10 月比 9 月采购额增长了多少？" ("how much did spend grow in October compared with September?") (the 11-13 question: USD should be +852.8%, the same both times)
- "本月和上月相比，PO 数量变化多少？" ("how much did the number of POs change this month compared with last month?")
- "Q3 vs Q2 spend?"
- **Expected:** the dates of both periods, the two figures and "later − earlier = change (percentage)"; USD and CAD separate; "this month" counts only up to today, and the dates say so.

### 2. Year on year (AST-027 / AST-056, commit 1)
- "本季度采购额同比增长多少？" ("how much did spend this quarter grow year on year?")
- **Expected:** the same as before the release, except that the percentage is rounded half up (.x5 rounds up).

### 3. Shares (AST-057, commit 1)
- "今年各供应商的采购额占比是多少？" ("what share of this year's spend does each vendor have?")
- **Expected:** each vendor's percentage is followed by "amount ÷ total"; at most 10 vendors, and when there are more it says only the first 10 are listed.

### 4. Days overdue (AST-058, commit 1)
- "逾期超过 30 天的发票有哪些？" ("which invoices are more than 30 days overdue?") "INV-xxxx 逾期多少天？" ("how many days overdue is INV-xxxx?")
- **Expected:** the days match the due date on the Invoices page (today − due date); paid invoices are not counted as overdue.

### 5. Budget (AST-059, commit 2)
- "MOH-ENG CRM0090202 还剩多少预算？" ("how much budget is left on MOH-ENG CRM0090202?") (replace with a cost centre and account that have a budget on production)
- "MOH-ENG CRM0090202 预算再加 1 万够不够买一张 1.5 万的 PR？" ("if the MOH-ENG CRM0090202 budget gets another 10,000, is it enough for a PR of 15,000?")
- **Expected:** first "available = annual budget − committed − actual = …" and "share used = …%"; the second question then adds "+ 10,000.00 = …" and compares it with 15,000; the figures are the same as Budget Balance on the PR form.

### 6. Document tax (AST-060, commit 2)
- Open PA-20261111-0004 (Purolator freight) and ask "这张 PA 的税额对吗？" ("is the tax amount on this PA right?")
- **Expected:** it says "the tax recorded on the document applies" and adds the PA tax rule; it **no longer says** "17.32 short" or "at 13% it should be 32.66".

### 7. Conversion to CAD (AST-061, commit 3; only when the new Assistant service is on and Finance's answers switch is on)
- "本月采购额换算成 CAD 一共多少？" ("what is this month's spend in total, converted to CAD?")
- **Expected:** for each currency the original amount, the CAD amount after conversion and the rate used, then the CAD total; the rates match those of the same dates on the Finance → Exchange Rates page.
- With forwarding off (old Assistant), the expected answer is "the exchange rates cannot be read just now, not converted"; it must not estimate a figure itself.

### 8. Amount with tax (AST-062, `383d0197`)
- "1,000 加税是多少？" ("how much is 1,000 with tax?")
- "2,000 在魁北克加税是多少？" ("how much is 2,000 with tax in Quebec?")
- Open a CAD PR and ask "这张 PR 加税是多少？" ("how much is this PR with tax?")
- **Expected:** the first is calculated at HST_ON 13% and says "at the HST of Ontario, where the plant is"; the second lists GST 5% and QST 9.975% separately, then the sum; the third first gives the PR amount and says that a PR does not record tax, then calculates the tax; all three say it is an estimate. For POs, PAs and invoices no estimate is made; the answer follows the recorded document (item 6).

### 9. Language when only a code is sent (ISS-0316, `1e7ac795`)
- First ask a question in Chinese (e.g. "这个物料是什么？" ("what is this material?")), then send only a code, e.g. "S0102".
- **Expected:** the answer is in Chinese and no longer switches to English.

## 9. Added 02/12 (`bffcd192` … `a8bffc17`)

Again ask each question twice; the numbers must be the same; the page is the reference for the numbers.

### 10. PO progress (AST-063)
- Open a PO that has been received, invoiced and paid, and ask "这张 PO 收了多少、开了多少票、付了多少？" ("how much of this PO has been received, invoiced and paid?")
- **Expected:** the three figures match the PO page, Invoices and the PA page; a PA that pays several POs at once is listed separately and not counted in the total.
- With a requester account, ask about a PO of another department: it should say it cannot be seen and give no numbers.

### 11. On-time delivery rate (AST-063)
- "上个季度供应商准时交货率是多少？" ("what was the vendors' on-time delivery rate last quarter?")
- **Expected:** it gives on time / total; says how many POs with no expected delivery date were not counted; for late and partly received POs it lists the expected delivery date, first and last receipt dates, percent received, quantity still missing and days late (at most 10 POs).

### 12. Ageing, payables and due amounts (AST-064)
- "现在应付账款账龄分布是怎样的？" ("what is the current ageing of accounts payable?") "未来四周每周要付多少？" ("how much is due each week for the next four weeks?")
- **Expected:** in bands of 1–30, 31–60, 61–90 and over 90 days; partly paid invoices listed separately, saying they are counted at full amount; the four weeks listed week by week, with overdue listed separately.

### 13. Average and median (AST-066)
- "发票平均多少天付款？" ("on average, how many days does it take to pay an invoice?")
- **Expected:** average and median given together. Asked with a requester account it may take about 5 seconds and occasionally "query timed out" (known; Cassie decided not to fix it; PRD draft AST-OI-24); asking again usually works.

### 14. OA calculations (AST-067)
- "开车来回 120 公里能报多少？" ("how much can I claim for a 120 km round trip by car?") "晚饭 60 块能报吗？" ("can I claim 60 for dinner?") "出差 3 天饭费最多能报多少？" ("what is the most I can claim for meals on a 3-day trip?")
- **Expected:** the rates and caps are the same as OA → Expense Config; the third answer says it is the daily caps added up.

### 15. Custom form workflows (AST-OI-12)
- "有哪些自定义表单？" ("which custom forms are there?"), then about one of them "××× 的审批流程是什么？" ("what is the approval workflow of ×××?")
- **Expected:** the list of forms is the same as what can be seen in OA; the workflow is the same as Portal → Admin → Approval Workflows, and the answer says whether it is the form's own workflow or the default workflow.

### 16. Employees (AST-OI-20)
- With an HR account ask "HR 部门有几个人？" ("how many people are in the HR department?"); ask the same with a requester account.
- **Expected:** HR gets the head count, the same as MDM → Staff; the requester is refused and can only ask how to use Staff. The answer contains no pay type, notes, etc.

### 17. MRP (AST-065, only once the Assistant service is on)
- "××× 的库存还能用几周？" ("how many weeks will the stock of ××× last?") "哪些物料现在要下单？" ("which materials need to be ordered now?")
- **Expected:** the available quantity is the same as on the Inventory page; it says "calculated from the MRP plan". The old Assistant (forwarding off) does not give these answers; this is expected (AST-OI-25).

### 18. Change Password page (ISS-0320) and usage (ISS-0318)
- Log in with an account that must change its password: the Change Password page has no Assistant button; it appears only after the password is changed.
- Ask a question in Chinese, then look at the usage records: there are translation/recognition and reply calls for this question.
