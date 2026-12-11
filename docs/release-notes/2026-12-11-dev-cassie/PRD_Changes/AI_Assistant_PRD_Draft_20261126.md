# AI Assistant — Product Requirements Document

**Version:** 0.3 (draft for review; 0.3 adds §3.12 Calculations, 2026-12-01)
**Date:** 2026-11-26
**Status:** Draft — proposed, not in `docs/prd`. It describes the system on branch `dev/cassie` (the Assistant split and the fix round of 2026-11-25/26), which is **not merged into main and not released**. Requirements marked *Service only* hold once the Assistant service is switched on (§4.3); until then the Assistant built into EPMS answers, as in production today.
**Scope:** The UniOps AI Assistant: the Assistant panel, the questions it answers (data, documents, tasks, processes, rules), how a reply's language, wording and layout are decided, the permissions it applies, the Assistant service and the `/assistant-data` interface the modules provide for it. **Not in scope:** AI Financial Analysis (AI-FINANCIAL-ANALYSIS.md), a Finance feature that is not part of the Assistant chat.

> **About this draft**
> - Written so the administrator can decide whether the Assistant gets its own PRD. Nothing in the repository was changed.
> - Brought together from EPMS.md §3.19 (AST-001 – AST-017), PORTAL.md §3.5 (AST-P-001 – AST-P-005) and the Assistant lines in OA, BUDGET, FINANCE, MRP, INVENTORY and EMPLOYEES.md, and brought in line with the code on `dev/cassie`. AST-001 – AST-017 and AST-P-004 keep their IDs; AST-P-001, AST-P-002, AST-P-003 and AST-P-005 are merged into AST-001, AST-API-002, AST-006 / AST-007 and AST-008 (their Source column says so). New requirements continue from AST-018. Requirements are grouped by subject, so the IDs are not in numeric order.
> - The **Source** column gives where each requirement comes from: an existing PRD requirement, a tracker issue, or a decision with its date. Commit numbers are only in Appendix A, because PRDs keep commit SHAs out of the body (README, Maintenance rule 3). The Source column and Appendix A can be dropped when the document is committed.
> - Rules decided during testing but not yet confirmed by the administrator are written as requirements (they are built) and listed in §8 for confirmation. Points that are not decided at all are in §9 and are not written as requirements.
> - v0.2 (2026-11-26): corrected after an independent check of every requirement against the code (32 points).

---

## 1. Overview

### 1.1 Positioning

The Assistant is a chat panel inside the UniOps apps. It answers questions about the user's own data ("which POs are waiting for my approval?"), about one document ("why can't I submit this PR?"), about the user's work ("what do I have to do?"), about how a process runs ("how does PA approval work?") and about the rules the system applies ("can an invoice be matched before the goods arrive?").

It only reads. It never creates, changes or approves anything, and it never answers from a PRD or a guess: data answers come from a query of the live data, process answers from the live approval configuration, and rule answers from fixed rule texts each tied to the code that enforces it.

### 1.2 In scope / out of scope

| In scope | Out of scope |
|---|---|
| The panel in EPMS, Portal, OA, Finance and MRP | AI Financial Analysis (Finance) |
| Data questions over EPMS, Budget, Finance, MRP, master data and system settings | Inventory: not covered yet, deferred by the business (INVENTORY.md INV-O08) |
| Document, task, process and rule questions | Staff (employees): required by EMPLOYEES.md, not built (§9) |
| Export of an answer to Excel; marked questions | VMS and Booking: no panel (§9); writing or approving anything |

### 1.3 Architecture (summary)

- **The Assistant service** holds the conversation logic, calls the language model and keeps only two tables of its own: marked questions and model usage. It holds no business data and no permission rule. It reads the modules' data only through their `/assistant-data` interface; the one setting it reads directly is the plant time zone (Company Settings).
- **Each module answers for its own data** through its `/assistant-data` interface (EPMS, Budget, Finance, MRP, master data, OA), under the asking user's own sign-in. The module applies its own permissions and row scope, so the Assistant can never show what the user's own pages would not.
- Users, departments, cost centres, role permissions and "who is asking" are served by EPMS (decided 2026-11-25: unchanged for now; see §9).
- **Switch-over:** the new service is used only when it is switched on (§4.3). Until then, and after switching back, the Assistant built into EPMS answers, as in production today, from its own copies of the data descriptions and rule cards. The replies are the same in both modes; the requirements that differ are marked *Service only*. Marked questions and usage are kept in the same tables either way.

### 1.4 Where the panel is

| App | Panel | Notes |
|---|---|---|
| EPMS | Every page | Passes the document open on screen (AST-001) |
| Portal | Every page (also the Change Password page: PORTAL.md PWD-006, Defect) | No document context (AST-P-001) |
| OA | Every page | OA.md OA-SH-005 |
| Finance | Every page | FINANCE.md |
| MRP | Every page | MRP.md |
| Inventory | None | Deferred (INV-O08) |
| VMS, Booking | None | Not specified anywhere (§9) |

---

## 2. Glossary

| Term | Meaning |
|---|---|
| **Data answer** | An answer produced by a query of the live data. It shows the query that produced it. |
| **Rule card** | A fixed text answering one "how does the system behave" question, tied to the code that enforces it. Some cards are filled with live settings (e.g. the reminder cooldown). |
| **Verdict** | A conclusion written by code for a rule question (e.g. "can an invoice be matched before the goods arrive"). The model may explain it but cannot change it. |
| **Guide layer** | What the Assistant knows about modules, document kinds and processes (EPMS.md §2.1). Written prose for what things are for; everything the system can decide is derived from the running code. |
| **Module answer** | A fixed question a module answers for the Assistant (e.g. a PR's submit checks, the Task Inbox counts, a document chain). |
| **Plant time** | The time zone in Portal → Admin → Company Settings → Time Zone (EPMS.md UI-DATE-003). |
| **Cut list** | A list answer that reached the row cap (AST-003). |
| **Service only** | Holds once the Assistant service is switched on (§4.3); the Assistant built into EPMS behaves as described in the requirement's note. |

---

## 3. Functional Requirements

### 3.1 Panel and context

| FR ID | Requirement | Source |
|---|---|---|
| **AST-001** | Every signed-in user has the Assistant panel on every page of the apps in §1.4. It receives the current page context: app, route and, in EPMS, the PR / PO / GR / Invoice / PA / Agreement / agreement receipt open on screen. For the document on screen the server adds its **number**, only if the user may see it, so "who is the vendor on this one?" is answered from the document's data. Portal pages carry no document context. | EPMS AST-001; PORTAL AST-P-001 (merged) |
| **AST-018** | The page and module are passed to the question's planning only when a document is open or the question says "this page". Otherwise the same question gets the same answer on every page. | ISS-0110 |
| **AST-007** | A user can mark up to 10 questions to re-ask with one click. The marked list is the same in every app that has the panel. When the user has marked questions, the default example questions are not shown; if the marked list cannot be loaded, the examples are shown. | EPMS AST-007; PORTAL AST-P-003 (merged); ISS-0103 (decided 2026-11-25, D5) |
| **AST-019** | A question can be up to 2,000 characters; the input box says so when the limit is reached. Only the last six turns are used. A long earlier answer never ends the conversation: an earlier turn longer than 20,000 characters is cut instead of refused. | EPMS (2,000 characters, six turns, already built); ISS-0265 (cut instead of refused) |
| **AST-020** | In EPMS, the launcher button rises above review bars and above form button rows marked for it (e.g. Resolve Exception), so it does not cover a button such as Submit Resolution; when there is no free place left it stays where it is. *Portal, OA, Finance and MRP: not built.* | ISS-0272 (point 1), ISS-0227 |

### 3.2 Data answers and permissions

| FR ID | Requirement | Source |
|---|---|---|
| **AST-002** | Data answers come only from rows the user may see: the entity must pass the user's Access Control Matrix view permission, and the user's row scope is always applied on the server. The model never writes SQL; it picks entities, fields and operators from a whitelisted data description (EPMS documents, budget, finance, master data, MRP and settings), and anything not in it is refused. Queries run read-only and stop after 5 seconds. *Known gap: the totals query of a grouped list runs before the read-only and 5-second settings are applied (§9).* | EPMS AST-002 |
| **AST-021** | **Links.** A query that reaches another entity through a link (in a filter, a column, a grouping or an order) needs the view permission of that entity too, the same rule the data description uses to offer the link. Five links are open to whoever may see the row, because they only name what the row is booked to, as the Budget and Finance pages show it: the cost centre of a budget plan and of a budget ledger entry, and the cost centre, department and budget account of a voucher line. | ISS-0288; AST-002 |
| **AST-P-004** | Answers about users, departments, cost centres and role permissions need `view_system_settings` (System Admin by default), except the code and name of a cost centre, department or budget account reached through one of the open links of AST-021. Password hashes, MFA secrets, signature images and SMTP passwords are never readable; whether MFA is on and when the password was last changed are. | PORTAL AST-P-004 |
| **AST-022** | **Module permissions.** Each module checks its own data with the Access Control Matrix keys its pages use: MRP plan and "how many can we make" answers, and master data (materials, BOMs), need `mrp.report.view`; Finance payment records need `view_finance`; agreements need `epms.agreement.read` with the Agreements page's row scope (AST-011). *Service only: in the built-in mode EPMS answers the plan and "how many can we make" questions itself, under the same keys.* | Split 2026-11 |
| **AST-023** | **Budget scope.** Budget answers follow the Budget Dashboard's visibility rule (BUDGET.md BSCOPE-001 – BSCOPE-003): a director also sees the departments they direct, the OPM the departments routed to the OPM; for department-scoped users, inactive cost centres are not shown. *Service only: the Assistant in production still shows the user's own department only.* | ISS-0279; to be confirmed (§9) |
| **AST-003** | Each data answer shows the query that produced it. Lists are capped at 100 rows (200 for grouped results). | EPMS AST-003 |
| **AST-006** | An answer produced by a query can be exported to Excel (up to 50,000 rows). The export is run again under the downloading user's own permissions; when it is cut, the workbook says so. | EPMS AST-006; PORTAL AST-P-003 (merged) |
| **AST-011** | **Agreements** are queryable (needs `epms.agreement.read`; same row scope as the Agreements page): number, title, kind, vendor, contract number, status, valid from/to, days until expiry, grace days, Not to Exceed, consumed and remaining, currency and budget code. An empty Not to Exceed means *no ceiling*. `expired` means valid-to has passed (set by the daily sweep, AGR-011); `active` means approved and not yet past valid-to as of the last sweep. | EPMS AST-011 |
| **AST-014** | PR answers can include the Service/Project expected completion date, the Service/Project Owner (the owner set on a service or project PR, otherwise the requester) and the requester's name. | EPMS AST-014 |
| **AST-016** | **Invoices and receipt.** An invoice carries the route it is billed against (purchase order, agreement, freight, direct, or none) and, for the PO route only, whether the PO has receipt evidence under the same rule as the PA receipt gate (a live GR, or a received quantity on a PO line). "Matched but not received" therefore never includes agreement invoices; an empty GR number is not read as "not received". | EPMS AST-016; receipt evidence: see §9 (ISS-0040) |
| **AST-024** | Fields and conditions are shown with the names the screens use (and their Chinese names in Chinese replies), and yes / no instead of true / false. Internal descriptions written for the model are never shown. | ISS-0035, ISS-0015 |

### 3.3 Lists

| FR ID | Requirement | Source |
|---|---|---|
| **AST-025** | **A list that is not cut** is shown as one table with every row (up to 100), with no "first N" wording and no pointer to Export. | ISS-0020; AST-015 |
| **AST-015** | **A cut list.** When a list answer reaches the row cap, the server counts how many rows the query really matched. The reply starts with one sentence written by code: "There are N in total; M are listed here — click **Export to Excel** below for the full list." The model is told to list at most 10 rows; when it lists none, code lists the first 10. Any counts, "first N" or Export sentences of the model's own are removed. **Export to Excel** is named so in every language; the evidence line reads "N of TOTAL rows". A question that asks for a top N is not treated as cut. | EPMS AST-015; ISS-0013, ISS-0059, ISS-0072 |

### 3.4 Business definitions used in answers

These are the meanings the Assistant applies when a question does not say otherwise. They are applied by code, whatever the model planned.

| FR ID | Requirement | Source |
|---|---|---|
| **AST-026** | **Spend (采购额, purchase amount).** Spend is the total of purchase orders **including tax**, by PO creation date, excluding cancelled, rejected and draft POs. A spend total planned on PRs, invoices or PAs is rewritten to POs where it can be, and otherwise planned again; a question that names invoices or payments keeps them. A pre-tax figure is given only when asked. | ISS-0020, ISS-0021; decided 2026-11-25 (D1) |
| **AST-027** | **Same period last year (去年同期)** asked alone is the period the conversation already asked about, or this month to date when there is none, moved back one year, once. The reply names the dates. With a comparison word (同比 "year on year", vs, growth) both periods are given. | ISS-0020; decided 2026-11-25 (D2) |
| **AST-028** | **Typed dates.** A date typed with slashes is read day first: "10/11" is 10 November, of the current year in plant time. 11月10日 ("10 November"), 2026年11月10日 ("10 November 2026") and 2026-NOV-10 are read as written. A question that names one day is answered for that day, in the Receiving Report too. | ISS-0048, ISS-0101 |
| **AST-029** | **Periods.** "Today", "this month" and the like are the plant's (UI-DATE-003). The Assistant can say which dates a period covers and which date field was counted by. | ISS-0072, ISS-0019, ISS-0022 |
| **AST-030** | **Due and overdue.** A question about invoices *due* in a period lists the unpaid invoices due in it; only a question that says *overdue* (逾期) keeps only those past due. | ISS-0035 |
| **AST-031** | **Paid PAs.** A PA "processed / paid" on a day or in a period is counted by its payment date (EPMS PAY-005). "Do the invoices of paid PAs all show Paid?" is answered by code: the counts (which add up), by PA type, and the first 10 that do not, in a table. | ISS-0110, ISS-0059 |
| **AST-032** | **Dashboard figures.** Several dashboard figures asked in one question are read at once, under the dashboard's own definitions (EPMS §3.7). Total Committed is explained as the system computes it (EPMS §3.7.2, known limitations); see §9 for its "(FY)" label. | ISS-0037; ISS-0025 |

### 3.5 Document questions

| FR ID | Requirement | Source |
|---|---|---|
| **AST-004** | **"Why can't I …?"** For a PR, "why can't I submit it?" runs the same submit checks the Submit button runs (EPMS §3.3.9) and also the PR form's own checks (an over-budget PR needs a justification, OBG-007); these are only read by the Assistant and do not change what Submit accepts. When a check refuses, the first sentence is written by code and any "nothing is in the way" sentence is removed. For a PO, the question is answered by the checks of the action asked about (create a PA, record a goods receipt, sign off). For a PA these include the check Create PA itself runs on whose PO it is (a Requester pays only POs from requisitions they raised, a Department Admin only its own department's, unless also Procurement Officer or ERP PA Officer; EPMS §1.3, §3.15.2), so the Assistant never says yes to a PA that Create PA refuses. Other documents are answered from the rule cards. | EPMS AST-004; ISS-0269; ISS-0298 |
| **AST-033** | **Sent to the vendor.** "Was the PO sent / did the vendor get it / was it placed?" is answered from the PO's placement record. A PO with no placement record is said to have none, not to be "not sent". | ISS-0013 |
| **AST-034** | **Remittance advice** is answered from Finance's remittance log, or the reply says it cannot be seen here. An advice already sent is never given as the next step. | ISS-0066 |
| **AST-035** | **Vendor credits.** A follow-up such as "are there credits I can use?" takes the PA the user named (or the PA on screen) and lists that vendor's credits, whether the PA is paid or not. The parts of a message with several questions carry the parts before them. | ISS-0056 |
| **AST-036** | **Prepaid POs.** For a PO with a paid prepayment the next step is its settlement (EPMS §3.15.4, PP-008, PP-013, PP-015, PP-016), not "create a PA". Deposits are excluded. | ISS-0030; see §9 for the balance PA |
| **AST-037** | **Document chain.** A chain answer (PR → PO → GR → Invoice → PA) gives the documents and the open tasks on the documents the user may see. What it concludes about sending to the vendor and the remittance advice is written by code (AST-033, AST-034); the next-step block is given only when the question asks about progress. | ISS-0013, ISS-0066, ISS-0037 |

### 3.6 Tasks and processes

| FR ID | Requirement | Source |
|---|---|---|
| **AST-005** | "What should I do?" lists the user's open Task Inbox items (same rule as EPMS §3.7.1). "How does <document> approval work?" is answered from the chain the approval engine actually runs (its configured definition, else the engine's default) for PR, PO, PO sign-off, Purchase Agreement, Payment Application (incl. Direct PA and Freight PA), Expense / Mileage / Travel Expense claims, Travel Application, Custom Form (its default chain), Budget Plan and Visitor Request. For a PR it also states the current Over-Budget Approval Mode, the steps it adds in front of the normal chain (or that submission is blocked), and that the mode is fixed when a PR is submitted (OBG-010). | EPMS AST-005; PORTAL §6.5; Freight PA already built, only missing from the PRD text; Custom Form added (ISS-0284) |
| **AST-013** | **Task counts.** "What do I have to do?" reports the total, the urgent count, the count per task type under the Task Inbox group labels, and how many tasks reached the user personally vs through a role. All are counted by the server. Only the first 12 tasks (urgent first, then oldest) are named as examples. | EPMS AST-013 |
| **AST-038** | **OA approval chains.** An OA approval question is answered with the chain and one short sentence; OA rule cards are added only when asked. General Expense is named so (一般费用报销单 in Chinese). | ISS-0285; decided 2026-11-25 (D4) |
| **AST-039** | **OA limits.** The Assistant cannot read one particular OA claim; it says so and points to OA. Outside OA, a question counts as an OA question only when it has an OA claim number, or OA words (claim, reimburse, mileage, travel application, 报销 "reimburse", 出差 "business trip" …) and nothing about procurement. | ISS-0213; to be confirmed (§9) |
| **AST-040** | **Approving outside UniOps.** "Can I approve from Teams / email?" is answered by its rule alone (approvals are given only in UniOps; Teams cards and emails only notify), without a PR chain. | ISS-0019; EPMS OI-D |

### 3.7 Rules

| FR ID | Requirement | Source |
|---|---|---|
| **AST-012** | **Rules.** Questions about how the system behaves are answered from fixed rule cards, each tied to the code that enforces it, never from a data query or a guess. They cover: a rejected PA gets status Cancelled (PRs and POs get Rejected); Type 1 cannot be chosen when creating a PR; the number formats (PR/PA/GR-YYYYMMDD-NNNN, PO-<vendor code>-YYMM-NN, AGR-YYYYMM-NNNN, invoice reference INV-YYYY-NNNN; the date is the plant's date); invoice matching compares amounts per PO line and never received quantities, so an invoice can be Matched with nothing received (INV-3WM-006), and receipt evidence is checked only when a PA is created (PA-013), for existence only; an Active agreement is not necessarily in force; approvals are given only in UniOps. Rule texts say plant time, never UTC. | EPMS AST-012; ISS-0019, ISS-0022 |
| **AST-041** | **Verdicts.** For the rule questions that have one, the conclusion is written by code and placed first. Any sentence of the model's that contradicts it is removed by code. Where the rule alone answers the question (e.g. changing the over-budget mode), only the rule is given. | ISS-0249, ISS-0025, ISS-0262 |
| **AST-042** | **Yes / No openings.** No OA rule card starts with "Yes" or "No". An opening yes / no is given only to a question that asks yes or no, and only the one the rule gives; it is never added when a card is joined to another answer. | ISS-0262, ISS-0213, ISS-0249 |
| **AST-043** | **OA rule cards** carry hand-written Chinese; the Chinese is shown as written, not translated by the model. Cards that name EPMS settings (the reminder cooldown, OA email settings) read them from EPMS; when EPMS cannot be read, the card is given without those figures. *Service only: the cards are served by OA; in the built-in mode EPMS answers from its own identical copy.* | ISS-0213, ISS-0285; split 2026-11 |
| **AST-044** | **Guide layer.** Every change to a module's behaviour updates its guide-layer knowledge in the same change (EPMS.md §2.1, OA.md OA-SH-005). Exception: Inventory (INV-O08). | EPMS §2.1; OA-SH-005 |
| **AST-045** | **Figure lineage.** To explain a Budget Dashboard figure, the Assistant uses Budget's and Finance's plain-language descriptions of how their figures are made (BUDGET.md BLIN-001). | BUDGET BLIN-001 |

### 3.8 Language

| FR ID | Requirement | Source |
|---|---|---|
| **AST-009** | **Reply language.** Every reply is in the language of the user's *current* question, whatever earlier turns used. Code decides the language: an explicit "answer in …" wins; Chinese, Japanese and Korean by script; English, French, Spanish and German by their words. A question code cannot place (another script, or three or more words that look like none of these) is restated in English with the model naming its language (AST-046). Only a question too short to tell (e.g. "PO-576-2610-01 status?") is left to the model, told to use the question's language. A message with no words at all — only codes, numbers or document numbers (e.g. "S0102") — is answered in the language of the conversation's latest question that had one (ISS-0316). System-written replies (refusals, "which document do you mean?", "could not be read") are in the user's language too. | EPMS AST-009; ISS-0264, ISS-0263 (changed: was decided by the model for Latin-script questions; §9) |
| **AST-046** | **One set of rules, in English.** A question in any language other than English or Chinese is first restated in English, answered by the same rules, routes and queries as the English question, and the English reply is rendered back into the question's language paragraph by paragraph, with names, figures, dates and document numbers kept and the conclusion checked against code's. French, Spanish, German, Japanese and Korean are recognised by code; for any other language the same model call that restates the question names its language, and a question it names English is answered as asked. Left as they are: questions too short to tell, and plain English requests ("show me every PO", "List five PRs"), so English questions take no extra call. A restatement that lost a document number, or is longer than 2,000 characters, is not used; the question is then answered as asked. | ISS-0263, ISS-0249, ISS-0262; decided 2026-11-25 (plan §8), every language decided 2026-11-26 |
| **AST-047** | **Changing language.** A message that only asks for another language ("Answer in English", "用中文回答" ("Answer in Chinese"), "Réponds en français", and the same in Spanish, German, Japanese, Korean) repeats the previous answer in that language; it is not answered again. | EPMS AST-009; ISS-0264 |
| **AST-010** | **Fixed Chinese terms.** In Chinese replies, role, approval-level and document names use one fixed translation each, followed by the English name the first time (e.g. 总监 (Director), 主管 (Supervisor), 应付审核 (AP Review), 采购员 (Procurement Officer), 里程报销单 (MIL)). Names without a fixed translation stay in English. System names (NC, EPMS, OA, MRP, MDM …) are never translated. | EPMS AST-010; ISS-0037 |
| **AST-048** | **Screen names in other languages.** In a reply rendered into a language other than English or Chinese (AST-046, and replies written by code), buttons, statuses, page names, column headers, document numbers, figures and dates are kept as the screens show them and set in bold. In Chinese they follow AST-010. | ISS-0263; decided 2026-11-25 |

### 3.9 Reply form

| FR ID | Requirement | Source |
|---|---|---|
| **AST-017** | **Formatting.** Replies are rendered as formatted text — bold, italics, inline code, headings, lists and tables — by a renderer that never interprets HTML in the reply, so quoted text cannot inject markup. Error messages stay plain text. Replies never show internal tool markup. | EPMS AST-017, AST-014 |
| **AST-049** | **Dates** in a reply, including dates the model wrote itself, are shown as YYYY-MMM-DD (e.g. 2026-NOV-12), date-times as YYYY-MMM-DD HH:mm in plant time (UI-DATE-002, UI-DATE-003). Document numbers are not changed. | ISS-0266, ISS-0019, ISS-0022 |
| **AST-050** | **Conclusion first; details folded.** The answer to each thing asked comes first. Reasons, background, rule numbers and examples go in paragraphs starting "Background:" (or a similar word: Reasons, Why, For example, 背景 "background", 原因 "reason", 依据 "basis", 举例 "example" …), which the panel folds under **More details**. Never folded: answers under 400 characters (a Chinese character counts as two), the first paragraph, tables, lists of steps, and paragraphs naming a document. *Applied to rule and process answers only, for now.* | Decided 2026-11-25 (plan §8), approved 2026-11-26 |
| **AST-051** | **No repetition.** A sentence that only repeats a conclusion written by code is removed. | ISS-0066 |

### 3.10 Model and usage

| FR ID | Requirement | Source |
|---|---|---|
| **AST-008** | The Assistant uses the Claude Haiku model only (company rule). Usage (tokens) is logged per call. | EPMS AST-008; PORTAL AST-P-005 (merged); see §9 (translation calls) |

### 3.11 When a module cannot be read

| FR ID | Requirement | Source |
|---|---|---|
| **AST-052** | When a module's data cannot be read (the service is down or does not answer in time), only the questions that need it are affected. The reply names it in the question's language, e.g. "Procurement (EPMS) data could not be read just now, so a question about it cannot be answered at the moment — please try again later." / "采购（EPMS）数据现在读不到，相关的问题暂时答不了，请稍后再试。" The other parts of the same message keep their answers. | Split 2026-11 |
| **AST-053** | With EPMS down, Finance, Budget, MRP, master-data and OA questions are still answered (where traffic goes through the edge proxy, §4.3). *Service only.* | Split 2026-11 |
| **AST-054** | A question the module refuses as asked (no such kind of document, rule, value or date) gets a reply that it cannot be answered; a fault inside a module is not passed off as such and is logged by that module. | Independent review 2026-11-25 |

### 3.12 Calculations

Production, 2026-11-13: totals, counts and averages from a query were right every time, but figures the model worked out itself were not (USD October against September, 852.8 %, came back as 852.9 % and 852.7 %; a freight PA's tax "17.32 short"; "is 10,000 more enough" answered without reading the budget). So the arithmetic is done by the server.

| FR ID | Requirement | Source |
|---|---|---|
| **AST-055** | **Calculations by the server.** Differences, changes in percent, shares, budget sums, day counts and currency conversions in an answer are computed by the server from the data, never by the model. The answer gives the figures used, the data they cover and the formula (e.g. "CAD 9,528.00 − CAD 1,000.00 = +CAD 8,528.00 (+852.8%)"). A sentence of the model's that gives another percentage, recomputes a document's tax or converts a currency itself is removed. A calculation that is not supported is said to be not available, not estimated. **Display, in Assistant answers:** amounts with thousands separators and two decimal places; percentages rounded half up to one decimal place; no percentage of a zero base (as on the Budget pages, BUDGET BBVA-002); unit prices keep their stored precision. Amounts in different currencies are never added together unless converted under AST-061. | Meeting 2026-11-13; decided 2026-11-30 |
| **AST-056** | **Two periods compared.** "October against September", "this month against last month", "Q3 vs Q2" (named months, quarters or calendar words, in Chinese or English) run the same query over both periods, under the same permissions, and give both figures and the change from the earlier to the later one, per currency. A month without a year is the latest such month by today. Totals only; "which vendor grew most" is not a comparison of totals and is planned as usual. The same period last year (AST-027) works the same way. | Production test 2026-11-13; decided 2026-11-30 |
| **AST-057** | **Shares of a total.** Asked for a share or percentage (占比 "share", 比例 "proportion", share, percentage) of a grouped total, each group's share of the query's own total is given with its formula, per currency, for the first 10 groups. | Decided 2026-11-30 |
| **AST-058** | **Days overdue.** An invoice's days overdue are counted by the database in plant time (UI-DATE-003), for overdue invoices only (due date before today and not paid, the Invoices page's Overdue filter); empty otherwise. Agreements keep their days until expiry (AST-011). | Decided 2026-11-30 |
| **AST-059** | **Budget of one cost centre × account.** Next to the budget service's own figures (AST-API-002), the server gives available = annual budget − committed − actual, and the share used = (committed + actual) ÷ annual budget; with an annual budget of 0 it says no share can be given. An extra amount the question adds ("再加 1 万" ("another 10,000"), "another 5k") is added to what is available. Whether that is enough is judged only against an amount the question or the data gives. Budget percentages other than the budget service's own are removed from the reply. | Production test 2026-11-13; decided 2026-11-30 |
| **AST-060** | **Tax of a document.** Asked about a document's tax, the answer gives the tax the document records and does not recompute it; on a PA it adds the rule that tax is on the lines only, freight and other charges are never taxed, and with invoices linked the tax is the invoices' own (rule card pa_tax). A sentence that recomputes the tax or calls the recorded tax wrong is removed. "What would X be with tax" is AST-062. | Production test 2026-11-13 (PA-20261111-0004); decided 2026-11-30 |
| **AST-061** | **Totals in CAD.** Asked for a total in CAD, each amount is converted at the rate of its own document date as Finance converts (Finance → Exchange Rates, FIN-FX-04: Bank of Canada; a weekend or holiday takes the business day before; no rate is no rate, never 1). The answer gives each currency's amount, its CAD value and the rates used, and the CAD total. A missing rate is named and nothing is converted. Anyone who may see the documents may see the converted total (the rates are public). Totals only; the amounts in other currencies may fall on at most 200 different days. *Service only:* the built-in Assistant says the rates cannot be read. | Decided 2026-11-30 |
| **AST-062** | **An amount with tax.** "1,000 加税是多少" ("how much is 1,000 with tax"), "PR-… plus tax": an amount typed in the question, or a PR's amount (a PR records no tax; read under the asker's own permissions), is given with tax at the rate master data holds (Finance → Tax Settings; every signed-in user may read the tax codes, as the PR and PO forms do). The rate is the tax code or province the question names; a province without HST also gets the federal GST, each tax shown with its formula and their sum. With neither, Ontario HST is used, as the plant is in Ontario, and the answer says so. No rate is written in the Assistant: with no such code in master data no estimate is given. In another currency than CAD no estimate is given (rule card pa_tax). The answer says it is an estimate, not a tax recorded on a document; a PO, PA or invoice keeps its recorded tax (AST-060). | Decided 2026-12-01 (Ontario default) |
| **AST-063** | **Purchasing.** (1) *PO progress:* for one PO, the value received (from its lines), invoiced (as the PO's invoice match counts it) and paid (processed / paid PAs); each part only as far as the asker may see it (invoices need View Invoices, payments the PAs they may see); a PA that also pays other POs is listed apart and not added in, as nothing records which part is for this PO. (2) *On-time delivery:* a PO is on time when the date it was fully received is on or before its expected delivery date; overdue and not yet received counts as late; POs with no expected date are left out but counted; physical POs only (not type 4 Service). Late and partly received POs are listed (at most 10) with expected date, first and last receipt, % received, what is still missing and days late. (3) Outstanding value per PO line; days past delivery; expected delivery against the PR's required date; an agreement's used % of its Not to Exceed; an agreement schedule period's invoiced amount and difference. | Decided 2026-12-02 |
| **AST-064** | **Finance and budget.** (1) An invoice's paid date (payment date of the processed PA that holds it), days to pay and days paid after the due date; a PO fee invoice's type. (2) *Aging* of EPMS invoices not yet paid: 1–30, 31–60, 61–90, over 90 days past due. (3) *Owed and falling due:* from EPMS invoices (Finance's AP invoice is a copy that can lag); not paid = not paid or cancelled; a partly paid invoice is counted at its full total and listed apart (EPMS records no paid part); what falls due in each of the next 4 weeks, plus what is overdue. (4) *Freight totals:* courier freight and PO freight invoices listed apart, customs apart; no freight ratio. (5) *Budget execution:* actual against the annual plan, the plan to date and the share of the year gone; a ranking of the largest variances (top 5). (6) A vendor credit's share of a payment record (Finance). | Decided 2026-12-02 |
| **AST-065** | **MRP and stock.** Counted by mrp-api: available quantity exactly as the Inventory page counts it (on hand minus on hold for a lot whose status is available, else 0; allocated not subtracted), days to expiry, days in stock, extra ordered over the net need (the MOQ part alone is the stored raised_to_moq), days to the order date, plan against forecast. Answers: how long stock lasts by the current MRP plan (the first week with a net shortage; "by the MRP plan", it changes when the plan does); what has to be ordered within 7 days or is past its order date; stock by days in stock (0–30, 31–90, 91–180, over 180). When these fields cannot be read (refused, or not the asker's to see) nothing is said, never "nothing short". *Service only:* the built-in Assistant's copy of the MRP data has no such fields (AST-OI-25). | Decided 2026-12-02 |
| **AST-066** | **Trends and statistics.** Month over month for a total; cumulative shares ("these N together"); price changes of a part across its PO lines; receipt discrepancies (discrepancy or damaged GR lines) as a share of received lines; days from PR approval to PO. **Median:** every average is given with the median of the same field beside it (the middle value, exact), as a few very slow or very large documents pull an average up. Company-wide average approval days per step: not done. | Decided 2026-12-02 |
| **AST-067** | **OA.** Mileage = km × the policy rate per km (Expense Config), round trip × 2; more than the policy's most km per claim is warned, not blocked. Meal and incidental caps from Expense Config; an amount over its cap gives the difference; several days give the caps added up, said to be a sum of daily caps (there is no daily total cap). Spending more on an expense budget account ("再报 500", "claim another 500") is taken off what is available and said to be within or over the budget. Rates and caps are read from OA each time, never remembered. No currency conversion of receipts; claims themselves are not read. | Decided 2026-12-02 |

---

## 4. Service interfaces

### 4.1 The Assistant service

Serves the panel's requests: chat, the data description (schema), query, export, and marked questions. It reads the modules' data only through their `/assistant-data` interface, under the user's sign-in; the plant time zone is the one setting it reads from Company Settings directly.

### 4.2 Module interface `/assistant-data`

| FR ID | Requirement | Source |
|---|---|---|
| **AST-API-001** | EPMS, Budget, Finance, MRP and master data each publish their data description (schema, definitions) and run queries and exports over their own entities, with their own permissions and row scope (AST-002). | Split 2026-11 |
| **AST-API-002** | Fixed questions (module answers) are served by the module that owns the data: EPMS (document gate, workflow, PO checks, chain, summary, inbox, receiving, dashboard, guides, processes, rules, payments and others), Budget (variance, account balance, figure lineage), MRP (plan, how many can be made from stock), Finance (payment records), OA (OA rule book and cards, OA approval processes). Master data has none. | Split 2026-11; PORTAL AST-P-002 (merged: data answers, submit checks, tasks, processes, "how many can we make", module and document-type explanations) |
| **AST-API-003** | Module answers are off unless switched on (§4.3); queries and the data description are always available to signed-in users with the same permissions as the Assistant's own query and export. | Split 2026-11 |

### 4.3 Switches

| Switch | Default | Effect |
|---|---|---|
| Assistant service started (production compose profile "assistant") | not started | The service runs |
| Module answers on (EPMS, Finance, OA, Budget, MRP; master data has none) | off | Modules answer the Assistant service's fixed questions |
| Assistant service address on EPMS | empty | EPMS passes the panel's requests to the Assistant service (installs without the edge proxy) |
| Assistant route on the edge proxy | EPMS | The proxy sends the panel's requests to the Assistant service |

Switching on needs the service started, module answers on, and one of the two routes. Going back is one setting (the route): the Assistant built into EPMS answers again, with the same marked questions and usage records.

---

## 5. Non-Functional Requirements

| FR ID | Requirement | Source |
|---|---|---|
| **AST-NFR-001** | *Service only.* No database connection is held while the model is answering. *Known exception: for "show my marked questions" in a language other than English or Chinese, the reply is translated while the marked list's database session is still open.* | Split 2026-11 (measured on the test site during the split: 10 questions at once held 10 connections in the built-in mode, 0 in the service) |
| **AST-NFR-002** | *Service only.* A module that does not answer its quick reads (who is asking, rule book, definitions, schema) within 3 seconds, or does not connect within 2, is treated as unreadable for 15 seconds (5 seconds after a refused connection), so one hung module does not slow every question. *Known: the 15 seconds apply to every user at once, even after one slow read; with EPMS hung, the two OA cards that name EPMS settings wait up to 3 seconds each.* | Independent review 2026-11-25 |
| **AST-NFR-003** | Queries, including the query of an export, are read-only and stop after 5 seconds (AST-002). The Assistant service waits up to 60 seconds for a module's export. | AST-002 |

---

## 6. Interfaces with Other Modules

| Module | Integration | Direction |
|---|---|---|
| EPMS (EPMS.md) | Procurement data incl. vendors, document gates, Task Inbox, guides, rule cards; users, departments, cost centres, roles and "who is asking" | EPMS → Assistant |
| Approval engine (PORTAL.md §6.5) | Workflow read-out for process answers; submit preflight | Engine → Assistant |
| Budget (BUDGET.md) | Budget data under the dashboard scope; variance and account balance; figure lineage (BLIN-001) | Budget → Assistant |
| Finance (FINANCE.md) | NC vouchers and actuals, business partners; payment records and remittance log | Finance → Assistant |
| MRP (MRP.md) | Plan in force, forecast, suggestions, WMS stock lots; how many can be made from stock | MRP → Assistant |
| Master data (MDM) | Materials and BOMs (recipes) | MDM → Assistant |
| OA (OA.md) | OA rule cards; OA approval processes incl. Custom Form | OA → Assistant |
| Company Settings | Plant time zone | Settings → Assistant |

---

## 7. Changes to other PRDs if this document is adopted

Each topic is specified once (README). If the Assistant gets its own PRD, these places would point to it instead of EPMS.md §3.19:

| Document | Place | Change |
|---|---|---|
| README.md | Built modules table | New row: AI Assistant, ASSISTANT.md, assistant-api, once merged into main (Maintenance rule 5) |
| README.md | "Where shared behaviour is specified", row "AI Assistant and UI conventions" | AI Assistant → ASSISTANT.md; UI conventions stay EPMS.md §3.20 |
| EPMS.md | §3.19 | Replace AST-001 – AST-017 by a pointer to ASSISTANT.md (§2.1 guide layer stays in EPMS) |
| EPMS.md | v2.25 note, §2 table note, §2.1, §3.3.9, §6 header layout ("Assistant (floating button, all pages)"), §7 Module Status row | "§3.19" → ASSISTANT.md |
| PORTAL.md | Scope line; version note ("The AI Assistant is on every Portal page"); §1 overview; services table ("EPMS API (platform role) … AI Assistant"); §3.5 AST-P-001 – AST-P-005; §4 permission table (`view_system_settings`); §11 shared shell ("Assistant panel") | §3.5 to a pointer; "served by the EPMS API" is no longer true once the service is switched on |
| PORTAL.md | PWD-006 and §14 PO-06 (Assistant reachable on the Change Password page) | Keep as Defect; cross-reference AST-OI-19 |
| PORTAL.md | §6.5 and §14 PO-37 (Custom Form not covered) | The default Custom Form chain is now read out (ISS-0284) |
| OA.md | §1 table "AI Assistant"; OA-SH-005 | Reference |
| BUDGET.md | BLIN-001; §7 interfaces row | Reference |
| FINANCE.md | §3.1 Navigation, the Assistant line | Reference |
| MRP.md | §2.2 System boundaries table, "AI assistant" row | Reference |
| INVENTORY.md | AI assistant row; INV-O08 | Reference |
| EMPLOYEES.md | The requirement that the Assistant's guide layer describes the Staff module and shows employee data only to `employee.view` | Reference; see AST-OI-20 |
| AI-FINANCIAL-ANALYSIS.md | The two "see the AI assistant in PORTAL.md" references | Reference |

---

## 8. Decisions taken during testing (to be confirmed)

These were decided by the tester (Cassie) while the Assistant was being tested and fixed, and are built that way. They are business rules the PRD did not have, so they are listed here for the administrator to confirm (see also Admin_Report_List.md, part 2, item 9). Once confirmed, this section becomes "Confirmed Decisions".

| Date | Decision | Source |
|---|---|---|
| 2026-11-25 | Spend = purchase orders including tax, by PO creation date, without cancelled / rejected / draft (AST-026) | D1; ISS-0020, ISS-0021 |
| 2026-11-25 | Same period last year asked alone (AST-027) | D2; ISS-0020 |
| 2026-11-25 | OA approval answers: chain and one sentence; "General Expense" / 一般费用报销单 (AST-038) | D4; ISS-0285 |
| 2026-11-25 | Marked questions replace the default examples (AST-007) | D5; ISS-0103 |
| 2026-11-25, 2026-11-26 | Rules kept once, in English; every language other than English and Chinese restated in English and rendered back (AST-046; every language, not only the five code knows, decided 2026-11-26); no prepared translations per language | Plan §8 |
| 2026-11-25 | Screen names kept and bold in other languages, fixed terms in Chinese (AST-048) | ISS-0263 |
| 2026-11-25, 2026-11-26 | Conclusion first, details under More details, rule and process answers first (AST-050); screenshots approved 2026-11-26 | Plan §8 |
| 2026-11-25 | Users, departments, cost centres, roles and "who is asking" stay with EPMS for now | Split |
| 2026-11-24 | The test sites get no model key; the model's wording is checked on production after release | Split |
| 2026-11-30 | Calculations are done by the server, the model only explains them (AST-055); first: comparisons, shares, budget used, document tax as recorded, days overdue (AST-056 – AST-060); budget forecasts not done | Calculation development plan (`迁移\AI助手计算开发方案.md`) §6 |
| 2026-11-30 | Number display (thousands separators, two decimals, percentages half up to one decimal) for the Assistant only; making it the rule for every UniOps page is the administrator's to decide | Calculation plan §6 item 5 |
| 2026-11-30 | Different currencies are kept apart; converted to CAD only when asked, at Finance's rate of each document's own date, and anyone who may see the documents may see the CAD total (AST-061) | Calculation plan §6 item 3 |
| 2026-11-30 | Weeks start on Monday (unchanged); OA expense claims are not connected to the Assistant for now | Calculation plan §6 items 4, 6 |
| 2026-12-01 | "An amount with tax": the tax code or province asked, else Ontario HST because the plant is in Ontario, said in the answer (AST-062); tax rates may be read by anyone through the Assistant (they already are, through master data) | Decided 2026-12-01 |
| 2026-12-01 | A message of only codes or numbers keeps the conversation's language (AST-009, ISS-0316) | Calculation plan §5 item 2 |
| 2026-12-02 | Calculation batches 1–7 (AST-063 – AST-067, AST-OI-12, AST-OI-20): on-time = date fully received against expected delivery, overdue counts late, no-date POs left out but counted, physical POs only, late / partial POs listed with details; aging, owed and falling due on EPMS invoices; freight totals by kind, no ratio; stock cover read down the MRP plan week by week; available stock as the Inventory page counts it; extra for the MOQ = stored raised_to_moq; median beside every average; OA mileage / meal caps / spending against budget yes, receipt FX conversion no, claims not read; company-wide per-step approval days not done | Cassie, 2026-12-02 |
| 2026-12-02 | Staff through the Assistant: how Staff works is open to everyone; employee data only with employee.view (System Admin, HR), fields: employee number, name, work email, job title, department, status, manager, hire date, left date — not pay type, notes, history, ADP import internals or NC person code | Cassie, 2026-12-02 |
| 2026-12-02 | "Days to pay" taking about 5 seconds for users with a narrow scope (AST-OI-24) is accepted as is, not fixed | Cassie, 2026-12-02 |

---

## 9. Open Items

Status values as in EPMS.md §11: **Open** (decision or data needed), **Not implemented**, **Defect**, **Resolved**. None of these is decided here.

| ID | Item | Area | Status |
|----|------|------|--------|
| AST-OI-01 | **AST-009 changed.** The PRD says the model decides the language of Latin-script questions; code now decides it, and every language other than English and Chinese goes through English (AST-009, AST-046). Adopt? | Language | Open |
| AST-OI-02 | **Screen names (AST-048)** and **Custom Form in AST-005**: written here as built; adopt into the PRD? | Language / processes | Open |
| AST-OI-03 | **Receipt evidence (ISS-0040).** Does a received quantity on a PO line count as receipt evidence, or only a linked GR (INV-3WM-006)? The Assistant counts both. | Invoices (AST-016) | Open |
| AST-OI-04 | **"Total Committed (FY)" label (ISS-0025).** EPMS §3.7.2 (known limitations) describes the figure as the system computes it: the total of open POs (not cancelled, closed or draft), no fiscal-year filter, currencies added together, department-scoped for Dept Manager / Dept Admin, and 0 on the CFO dashboard. The Assistant explains it that way. Open point: the card says "(FY)" but no fiscal-year filter is applied. Fix the label or the figure? | Dashboard (AST-032) | Open |
| AST-OI-05 | **Prepayment balance (EPMS §3.15.4).** The flow chart and case table say a Balance PA pays the difference; PP-016 and the system say the Settlement PA does. The Assistant follows the system. | Prepayments (AST-036) | Open |
| AST-OI-06 | **Which BOM (ISS-0287).** "What is X made of" and "how many can we make" use NC's default BOM; BOM Explorer and purchase planning use the approved, highest version effective on the day (MRP.md §2.2, BOM / recipe row). Measured on the test site, 2026-11-25: of 168 products with an NC default, 49 differ. | MRP | Open |
| AST-OI-07 | **Milk / NC POs (ISS-0058).** Should POs booked in NC (EPMS §3.12) be left out of, or listed apart in, "received over 30 days ago with no invoice"? Listed today. | Invoices | Open |
| AST-OI-08 | **OA limits (ISS-0213, AST-039)** acceptable? | OA | Open |
| AST-OI-09 | **Budget scope (ISS-0279, AST-023)**: built to match the Budget Dashboard, effective when the service is switched on. Confirm. | Budget | Open |
| AST-OI-10 | **Finance, MRP and master-data keys.** These modules' Assistant answers use `view_finance` and `mrp.report.view`, the same keys as their Payments and MRP / BOM pages. Some other Finance read endpoints accept any signed-in user (FINANCE.md FIN-OI-04), so the Assistant is stricter there. Keep as is? | Access (AST-022) | Open |
| AST-OI-11 | **Translation calls not counted (ISS-0318).** The model calls that restate a question in English (also the one that names an unplaced question's language) and render a reply in another language are written to the log but not to the usage records (found by reading the code, not tested). AST-008 says every call is logged. | Usage (AST-008) | Resolved (2026-12-02, commit bffcd192: the calls are recorded with the asker; ISS-0318 To verify) |
| AST-OI-12 | **Custom Form.** Only the default Custom Form chain is read out, not a form's own chain (OA CFM-003); the list of processes offered when a question names none leaves Custom Form out (found by reading the code). | Processes (AST-005) | Resolved (2026-12-02, commit 4aa8da36: the engine says whether a form has its own chain; a named form gets its own chain or "runs the default"; the default chain names the forms with their own; "which custom forms are there" lists the active forms) |
| AST-OI-13 | **VMS and Booking** have no panel; no PRD says whether they should. | Panel (§1.4) | Open |
| AST-OI-14 | **Data still served by EPMS.** Users, departments, cost centres, role permissions and "who is asking" belong to Portal (identity service) but are served by EPMS; moving them was left out on purpose. | Architecture | Open |
| AST-OI-15 | **Old Assistant in EPMS.** Kept as the way back until the service has run well; until it is removed, the Assistant's files and several data descriptions and rule cards exist twice and every change must be made in both. | Architecture | Open |
| AST-OI-16 | **Calculation feature:** built as §3.12 (AST-055 – AST-067). Not built: budget forecasts, OA expense claims, receipt FX conversion in OA, company-wide average approval days per step. An Assistant developer guide is not written. | Calculations | Not implemented (part) |
| AST-OI-17 | **Invoices of paid PAs (ISS-0059).** Observed on the test site, 2026-11-25: 207 invoices of processed PAs are not Paid (e.g. INV-2026-0075). A data question for the system, not the Assistant; the Assistant lists them. | Data | Open |
| AST-OI-18 | **Inventory** is not covered (INV-O08). | Inventory | Not implemented |
| AST-OI-19 | **Change Password page (ISS-0320).** The Assistant launcher is reachable on Portal's Change Password page (PORTAL.md PWD-006, PO-06). | Panel | Resolved (2026-12-02, commit a9d821e5: no launcher until the password is changed; ISS-0320 To verify) |
| AST-OI-20 | **Staff module.** EMPLOYEES.md requires the Assistant's guide layer to describe the Staff module and to show employee data only to users who hold `employee.view`; not built. | Staff | Resolved (2026-12-02, commit 4aa8da36: employee data gated on employee.view, nine fields; the guide layer already described Staff; role check with System Admin, HR, Requester, Dept Manager, AP) |
| AST-OI-21 | **Totals query outside the limits (ISS-0319).** The totals query of a grouped list runs before the read-only and 5-second settings are applied, so it has no time limit (it only reads). Found by reading the code. | Queries (AST-002) | Resolved (2026-12-02, commit 29bc96f4: read-only and 5 seconds from the first statement; ISS-0319 To verify) |
| AST-OI-22 | **Budget used with a budget of 0 (ISS-0314).** The Budget service's own "% used" (budget-api balance) is 0 % when the annual budget is 0, while its variance % and the Budget pages leave it blank (BUDGET BBVA-002). The Assistant says no share can be given (AST-059). Found by reading the code, 2026-12-01. | Budget | Open |
| AST-OI-23 | **Remaining budget of an account alone (ISS-0317).** "How much budget is left on CRM01001" with no cost centre (or a cost centre with no account) is answered from the variance of every visible cost centre, not one cost centre × account; the two ways of asking give different figures (production test 2026-11-13). Found by reading the code, not changed. | Budget | Resolved (2026-12-01: the Assistant asks for the cost centre or account it lacks) |
| AST-OI-24 | **"Days to pay" slow for a narrow scope.** For a Requester, an invoice's days to pay (average or median, AST-064) takes about 5 seconds and sometimes reaches the 5-second limit ("query timed out"); for System Admin and for every other median it takes under 0.3 seconds. Cause: PostgreSQL compiles the query with JIT (estimated cost above jit_above_cost); the long row-scope filter makes compiling take most of the time. With JIT off the same queries took 0.09–0.27 seconds (test site, 2026-12-02, throwaway copy). Accepted as is by Cassie, not reported. | Queries | Open (accepted) |
| AST-OI-25 | **MRP calculations only in the Assistant service.** The computed MRP fields (AST-065) are mrp-api's; the built-in Assistant in EPMS reads its own copy of the MRP data description, which has none, so it says nothing of stock cover, order dates or stock age (it does not guess). They work once the Assistant service is switched on. | MRP | Open |
| AST-OI-26 | **Department names of employees not listed to the planner (ISS-0321).** A computed field marked enumerate fails in the shared schema code (no FROM), so employee.department is not enumerated and a department named in another language may not match. | Staff / shared engine | Defect (not fixed: decided 2026-12-02, ISS-0321 closed; reopen if seen on production) |

---

## Appendix A — Commits behind this draft (for review only)

All on `dev/cassie` in `/srv/uniops/uniops-cassie`; not pushed, not merged. Checked at `18afa674`; `64d63d86` and `87a294df` added after (other sessions' commits in between are not listed here).

| Commit | Content | Requirements |
|---|---|---|
| `a1c01755` … `2f88ad9f` (37) | Assistant split: Assistant service, `/assistant-data` in each module, switches, module-down replies, OA cards and chains in OA (details: Assistant_Split_Handover_Notes.md) | §1.3, §4, AST-022, AST-023, AST-043, AST-052 – AST-054, AST-NFR-001 – 003 |
| `14f4f546` | A plan in another shape, a long answer and a week no longer end in an error | AST-019, AST-028 (ISS-0101, 0048, 0265); ISS-0286 (a production-plan week, a bug fix with no requirement of its own) |
| `efda90c5` | A link leads only to what the caller may see | AST-021 (ISS-0288) |
| `c708773a` | Submit checks with the over-budget justification; marked questions replace the examples; chat button above form buttons | AST-004, AST-007, AST-020 (ISS-0269, 0103, 0272) |
| `17486174` | Document answers by code: sent to vendor, remittance, credits, prepayment settlement, dashboard figures, role names, plant dates | AST-010, AST-032 – AST-037, AST-051 (ISS-0013, 0066, 0056, 0030, 0037, 0022) |
| `c0f17775` | Periods, spend, lists, screen names of fields | AST-015, AST-018, AST-024 – AST-027, AST-029 – AST-031 (ISS-0020, 0021, 0035, 0015, 0059, 0072, 0110, 0013) |
| `2dbba731` | Rule conclusions and OA answers by code, custom forms, Teams approvals, plant time, French "pas" | AST-005, AST-012, AST-038 – AST-043, AST-051 (ISS-0249, 0025, 0213, 0262, 0285, 0284, 0019, 0263, 0066, 0022) |
| `4ab2a415` | Reply language, one date format, answers in layers | AST-009, AST-046 – AST-050 (ISS-0264, 0263, 0249, 0262, 0266) |
| `fbe47786`, `18afa674` | Tests only (recorded conversations re-recorded after review; rule registry test) | – |
| `64d63d86` | A question in any language goes by its English, not only the five code knows | AST-009, AST-046 |
| `87a294df` | "Can I create a PA for this PO" checks whose PO it is | AST-004 (ISS-0298) |
| `0349d350` | Calculations by the server: two periods compared, shares, year on year rounded half up, invoice days overdue | AST-055 – AST-058 |
| `debf454d` | Budget sums and a document's tax by the server | AST-059, AST-060 |
| `c5ca6c8f` | Totals in CAD at Finance's rates (finance-api answer `fx_rates`); role retest 2026-12-01 | AST-061 |
| `8f787c77` | Tests only: recorded conversations re-recorded after the calculation feature | – |
| `1e7ac795` | A message of only codes or numbers keeps the conversation's language | AST-009 (ISS-0316) |
| `383d0197` | An amount with tax at the master-data rate (EPMS answer `tax_codes`) | AST-062 |
| `d2998dd5` | GR numbers only with GR visibility; OA Direct PAs left out of one-PA answers; "budget left" asks for both cost centre and account | AST-002 (ISS-0289, ISS-0290), AST-OI-23 (ISS-0317) |
| `bffcd192` | Translation and wording model calls recorded in usage | AST-008, AST-OI-11 (ISS-0318) |
| `29bc96f4` | Shared query engine: read-only and 5 seconds from the first statement | AST-002, AST-OI-21 (ISS-0319) |
| `a9d821e5` | Portal: no Assistant launcher on the forced Change Password page | AST-OI-19 (ISS-0320) |
| `4aa8da36` | Calculation batches 1–7 and median; custom form chains; Staff employee data; MRP computed fields | AST-063 – AST-067, AST-OI-12, AST-OI-20 |
| `a8bffc17` | Tests only: recorded conversations re-recorded after the calculation batches | – |

ISS-0287 (which BOM) is a question on the tracker with no code change; it is the source of AST-OI-06 only.

Related documents (local): the Assistant issue fix plan (`AI助手问题修复计划_20261125.md`, §3, §8), Assistant_Fixes_PRD_Differences_For_Admin_Review.md, Admin_Report_List.md (part 2), Assistant_Split_Handover_Notes.md.
