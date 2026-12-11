# AI Assistant fixes: where they differ from the PRD, or the PRD says nothing (for the administrator to confirm)

Last updated: 2026-12-01 (calculation feature, see the additions to section 2); before that 2026-11-26. The PRD compared against is main `70b520cc` (2026-11-19). The PRD itself has not been changed. The points are only listed here; please decide which one is authoritative and whether the PRD should be extended.
If the same kind of case comes up in later bug fixes, add it at the end in the same format, with the date.

Format: PRD text (rule) → what the system / the Assistant does now → related commits and issues → what to confirm.

---

## 1. Conflicts with the PRD wording (decide which one is authoritative)

### 1. Who decides the language (AST-009)
- **PRD**: AST-009 "for other Latin-script questions the model is told to use the question's language" (for Latin-script questions, the model answers in the question's language).
- **Now**: for Latin-script questions, the code decides from the words used whether the question is English, French, Spanish or German. For languages other than Chinese and English, the question is first restated in English, rules and queries run as for English, then the answer is translated back into the language of the question, and names, numbers and conclusions are checked.
- **Why it was changed**: when the model decided, an English question was once answered in German (ISS-0264); a French question matched no rule (ISS-0263).
- **commit**: `4ab2a415` (batch5). Issues: 0264, 0263, 0249, 0262.
- **Please confirm**: should AST-009 be changed to the current behaviour?

### 2. Does proof of receipt include the received quantity on the PO line (INV-3WM-006)
- **PRD**: INV-3WM-006 "three-way matched" = the invoice is matched to the PO **and a goods receipt (GR) linked to this PO exists**.
- **Now**: when the Assistant explains whether a PA can be created, it accepts either "a GR or the received quantity on the PO line" as proof of receipt.
- **Issue**: ISS-0040 (the 10/11 fix already noted "waiting for the administrator to decide"; not changed this time).
- **Please confirm**: does the received quantity on the PO line count? If not, the Assistant's wording must be changed to accept GRs only.

### 3. "(FY)" in the Total Committed card title (§3.7 Dashboard)
- **PRD**: the "Known limitations" of §3.7.2 already describe the system's current calculation: on the Approver and Procurement Dashboards, "Total Committed (FY)" is the total of all POs that are not cancelled, not closed and not draft, **not filtered by fiscal year**, with no currency conversion; Dept Manager / Dept Admin count only the POs their department can see; the CFO Dashboard does not calculate it yet (0). The Committed "from the budget ledger" is a different figure, shown on the budget dashboard and the PR form (§9 Glossary, BUDGET.md BACT-003, currently always 0); it is not this card.
- **Now (system)**: matches what the PRD says above. The Assistant explains it by this calculation, and the rule card also explains these figures separately.
- **Correction 26/11**: this item originally said "the PRD says it comes from the budget ledger, which conflicts with the system". That was wrong: an independent check of the PRD and the code found that the PRD already records the system's calculation as a known limitation, so the two do not conflict.
- **Issue**: ISS-0025 (point 5).
- **Please confirm**: the card title says "(FY)" but the figure is not filtered by fiscal year. Should the title be changed (drop FY), or the calculation (count this fiscal year only)?

### 4. How the difference is paid when the final amount of a prepayment is higher (§3.15.4, the PRD contradicts itself)
- **PRD**: the flow chart of §3.15.4 (around line 2204) and the case table (line 2213: "Settlement PA for prepayment + Balance PA for difference") say a **separate Balance PA** pays the difference; PP-016 and the v2.43 note say one Settlement PA settles the whole prepayment.
- **Now**: the new PA page says Settlement "pays only the remaining balance"; the backend also keeps the balance type. The Assistant follows the system and says "the difference is paid by the Settlement PA, approved and paid as usual".
- **commit**: `17486174` (batch3). Issue: ISS-0030.
- **Please confirm**: is the difference paid by the Settlement PA or by a separate Balance PA? The two places in the PRD should be made to say the same thing.

### 5. Which BOM the Assistant uses for a "recipe" (MRP FR-BOM-01)
- **PRD**: MRP FR-BOM-01 "effective BOM on a chosen date"; BOM Explorer and purchase suggestions use the BOM that is "approved, highest version, with lines in effect on that day".
- **Now**: when the Assistant answers "what is X made of" or "how much can we make", it uses NC's default flag (hbdefault = Y) and ignores status and effective date. On the test site, 49 of the 168 products that have a default differ from BOM Explorer.
- **Issue**: ISS-0287 (question type, not changed).
- **Please confirm**: should the Assistant be changed to match BOM Explorer?

---

## 2. Not in the PRD, already built as decided (suggest adding to the PRD)

| # | Topic | What it does now | Basis / commit | Suggested place |
|---|---|---|---|---|
| 1 | Definition of spend | Total of purchase orders including tax, by PO creation date, excluding cancelled, rejected and draft; a plan written on PRs, invoices or PAs is rewritten by the code to POs | Decided by Cassie 25/11 (D1); `c0f17775`; ISS-0020, 0021 | AST-012 or a new rule |
| 2 | "Same period last year" asked alone | The period already asked about in the conversation, or else this month to date, moved back one year, only once | Decided by Cassie 25/11 (D2); `c0f17775`; ISS-0020 | Same as above |
| 3 | Typed date without a year (10/11) | Read day first, as 10 November of the current year | Keeps the Assistant's existing rule; `14f4f546`; ISS-0048 | UI-DATE or AST |
| 4 | Conclusion of rule questions | The conclusion is written by the code; the leading "Yes / No" only for yes/no questions; sentences that contradict the conclusion are removed by the code | `2dbba731`; ISS-0249, 0025, 0262 | AST-012 |
| 5 | How on-screen names are written in each language | Chinese uses the fixed translations of AST-010; other languages keep the English UI name, in bold | Decided by Cassie 25/11; `4ab2a415`; ISS-0263 | AST-010 |
| 6 | Answer length and folding | Conclusion first; reasons, background, rule numbers and examples go in a last paragraph "Background:", which the panel folds under "More details"; short answers, tables, steps and document numbers are not folded. Used only for rule and process questions for now | Decided by Cassie 25/11 (plan section 8), approved by her 26/11 after seeing screenshots; `4ab2a415` | New AST rule |
| 7 | Lists that are not truncated | All rows in one table, no "first N rows", no mention of Export (AST-015 only covers the truncated case) | `c0f17775`; ISS-0020 | AST-015 |
| 8 | Approval workflow of custom forms | Can be answered (OA.md 7.1 default Department Manager; the form's own workflow under CFM-003 takes precedence); Custom Form is not in AST-005's list of documents whose approval workflow can be asked about | `2dbba731`; ISS-0284 | AST-005 |
| 9 | Only "change the language" | AST-009 already says "repeat the previous answer". Now the code translates the previous answer into that language directly; the question is not answered again | `4ab2a415`; ISS-0264 | AST-009 (change together with 1.1) |

### 2026-12-01 addition: calculation feature (done in the "Assistant migration" session ("AI助手迁移"))

Basis: the calculation development plan (`迁移\AI助手计算开发方案.md`, written after the 11-13 meeting); its section 6 had 7 questions, decided by Cassie on 30/11. The PRD has no rule about "calculation" at all; everything below is new and is written in the AI Assistant PRD draft (AI_Assistant_PRD_Draft_20261126.md) §3.12 (AST-055 – AST-061).

| # | Topic | What it does now | Basis / commit | Suggested place |
|---|---|---|---|---|
| 10 | Who calculates | Differences, rates of change, shares, budget available and share used, days overdue, and conversion to CAD are all calculated by the backend; the answer writes out the numbers and formula used; percentages the model worked out itself, tax amounts it inferred itself and amounts it converted itself are removed from the answer; what cannot be calculated is answered "cannot be provided", with no estimate | Decided by Cassie 30/11; `0349d350`, `debf454d`, `c5ca6c8f` | AST-055 |
| 11 | Number format | In Assistant answers only: amounts with thousands separators and two decimals, percentages rounded half up to one decimal, no percentage when the base is 0 (same as BBVA-002). Year-on-year percentages used "banker's rounding" before (.x5 sometimes rounded down); now rounded half up | Decided by Cassie 30/11 (Assistant only); `0349d350` | AST-055; whether to make it uniform across the whole system is for the administrator to decide |
| 12 | Any two periods compared | "10 月比 9 月" ("October vs September"), "本月和上月" ("this month vs last month"), "Q3 vs Q2": each period is queried once, and the change from earlier to later is calculated; a month without a year is "the most recent one up to today" | `0349d350` | AST-056 |
| 13 | Shares | In a grouped total, each group's share of the total, with the formula, at most 10 groups listed | `0349d350` | AST-057 |
| 14 | Invoice days overdue | A new query field: only overdue invoices (unpaid and past the due date) have a number of days, calculated by the database in plant time | `0349d350` | AST-058 |
| 15 | Budget | For one cost centre × account: available = annual budget − committed − actual; share used = (committed + actual) ÷ annual budget; with a budget of 0 it says "the share used cannot be calculated"; for "再加 1 万" ("another 10,000") the amount is added to what is available; "is it enough" is judged only when there is an amount to compare with | `debf454d` | AST-059 |
| 16 | Document tax | When asked about a document's tax, only the tax recorded on the document is given, not recalculated; for a PA the tax rule (rule card pa_tax) is added. For "what is X with tax", see item 18 | `debf454d` | AST-060 |
| 17 | Conversion to CAD | Converted only when CAD is asked for; each document at the rate of its own document date (Finance → Exchange Rates, FIN-FX-04); when a rate is missing it says which day is missing and does not convert; whoever can see the documents can see the converted result; only in the new Assistant service (with forwarding off it says the rate cannot be read) | Visibility decided by Cassie 30/11; `c5ca6c8f` (retest with three roles passed 01/12) | AST-061 |
| 18 | Amount with tax | "1,000 加税是多少" ("how much is 1,000 with tax"), "PR-… 加税是多少" ("how much is PR-… with tax"): estimated at the master-data tax rate (the tax code or province named in the question if any; for a province without HST, the federal GST is listed as well, each calculated separately and then added; if neither is named, Ontario HST, because the plant is in Ontario, and the answer says so); no estimate for non-CAD amounts; marked as an estimate. Tax codes were already readable by every signed-in user (the drop-downs on the PR and PO forms); the Assistant did not widen any permission | Decided by Cassie 01/12 (Ontario by default); `383d0197` | AST-062 |
| 19 | Language when only a code is sent | When a message contains only a code, a number or a document number (e.g. "S0102"), the language of the last question in the conversation that had a language is kept; before, the model decided and answered in English | ISS-0316; `1e7ac795` | AST-009 (change together with 1.1) |

### 2026-12-02 addition: calculation feature batches 1–7 (done in the "Assistant migration" session ("AI助手迁移"), commit `4aa8da36`)

| # | Topic | What it does now | Decided by / commit | PRD draft |
|---|---|---|---|---|
| 20 | PO progress | How much of a PO has been received, invoiced and paid; each part only as far as the asker may see it (invoices need the permission to view invoices; payments count only the PAs the asker can see); a PA that pays several POs at once is listed separately and not counted in the total (the system does not record which part belongs to this PO) | Decided by Cassie 02/12 | AST-063 |
| 21 | On-time delivery rate | The "date fully received" is compared with the PO's expected delivery date; past due and not fully received counts as late; POs with no expected delivery date are not counted, but the answer says how many there are; physical POs only (not Type 4 services); for late and partly received POs it lists the expected delivery date, first and last receipt dates, percent received, quantity still missing and days late (at most 10 POs) | Decided by Cassie 02/12 | AST-063 |
| 22 | Payables and due amounts | Calculated from EPMS invoices (Finance's AP invoices are a copy and may lag); partly paid invoices are counted at their full amount and listed separately (EPMS does not record the paid part); aged in 1–30, 31–60, 61–90 and over 90 days; the amount due in each of the next 4 weeks, with overdue listed separately | Decided by Cassie 02/12 (chose EPMS invoices) | AST-064 |
| 23 | Freight total | Courier freight and PO freight invoices listed separately, customs clearance fees on their own line; no freight share calculated | Decided by Cassie 02/12 | AST-064 |
| 24 | How many weeks stock lasts | Available stock by the Inventory page's calculation (on-hand of batches in an available status minus frozen; allocated is not subtracted); deducted week by week against the current MRP plan, saying from which week it runs short and by how much, and noting "calculated from the MRP plan"; "bought extra because of the minimum order quantity" uses raised_to_moq as stored by the system | Decided by Cassie 02/12 | AST-065 |
| 25 | Median | Every average is given together with the median (a few very large or very slow documents pull the average up) | Decided by Cassie 02/12 | AST-066 |
| 26 | OA calculations | Mileage = km × policy rate (round trip × 2); more than the maximum km per claim only gives a warning; meal caps and how much is over; several days = the daily caps added up (there is no total daily cap); whether spending more on an expense account would exceed the budget. Rates and caps are read from OA's Expense Config each time. No currency conversion of receipts; claims are not read | Decided by Cassie 02/12 | AST-067 |
| 27 | Custom forms' own approval workflows | The approval engine says whether a form has its own workflow; asked about a form, its own workflow is given, or else the answer says it follows the default workflow; asked about the default workflow, it lists which forms have their own; "which custom forms are there" can be asked | Cassie agreed to build it 02/12 | AST-OI-12 |
| 28 | Staff employee data | Only users with the employee.view permission (System Admin, HR) can look up employees through the Assistant; only 9 fields are given: employee number, name, work email, job title, department, status, whether manager, hire date, termination date; pay type, notes, change history, internal ADP import fields and the NC staff code are not given. How to use Staff is explained to everyone | Decided by Cassie 02/12; retest with five roles passed 02/12 | AST-OI-20 |

### 2026-12-02 addition: what was seen while building the calculations (not changed)

- **"Days to pay" is slow for accounts with a narrow permission scope**: when a requester asks for invoice days to pay (average or median), it takes about 5 seconds, sometimes over the 5-second limit, showing "query timed out"; for the System Admin it is fast. The cause is that the database has JIT compilation turned on for this kind of query, and with long permission filter conditions compilation is very slow; with JIT off it takes only 0.1–0.3 seconds (tried in a temporary copy on the test site). Decided by Cassie 02/12: do not fix or report for now. (PRD draft AST-OI-24)
- **MRP calculations only in the new Assistant service**: weeks of stock, what to order now and stock age use fields newly added in mrp-api; the old Assistant in EPMS reads its own copy of the MRP data description, which does not have these fields, so the old Assistant will not give these answers (it will not make them up). Available only once the Assistant service is on. (PRD draft AST-OI-25)
- **Employees' department names cannot be listed** (reported as ISS-0321, decided 02/12 not to fix for now, already Closed): the shared query code fails when listing the values of a "computed field", so the list of employee department names was not given to the Assistant, and a department name said in another language may not be matched. (PRD draft AST-OI-26)

### 2026-12-01 addition: existing system behaviour seen while building the calculations (not changed)

- **Share used when the budget is 0** (reported as ISS-0314): budget-api's own "% used" gives 0% when the annual budget is 0, while its variance percentage and the budget page (BUDGET BBVA-002) are blank. The two are inconsistent. The Assistant treats it as "blank / cannot be calculated". (PRD draft AST-OI-22)
- **Remaining budget asked with only an account and no cost centre** (reported as ISS-0317, fixed 01/12 in `d2998dd5`: the Assistant first asks for the missing one): "CRM01001 还剩多少预算" ("how much budget is left on CRM01001") calculated the variance over all cost centres the asker can see, not one cost centre × account, so a differently worded question gave a different number (seen in the 11-13 production test). Not changed this time. (PRD draft AST-OI-23)

---

## 3. Not in scope here, for reference

- **PORTAL.md §3.5** still says the Assistant is "provided by the EPMS API". Since the split it is a separate assistant-api, and each module provides its data through /assistant-data. This is handled in the AI Assistant PRD draft being written in the "Assistant migration" session ("AI助手迁移").
