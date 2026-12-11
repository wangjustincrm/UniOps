# Portal fixes: places that differ from the PRD or that the PRD does not cover, for the administrator to confirm

Last updated: 2026-12-08.

This file lists three kinds of cases found while fixing Portal module tracker issues (including ISS-0302 to ISS-0307, the interface and theme issues shared by all modules): the system's behaviour differs from the PRD; the PRD says nothing; the behaviour goes beyond the development design rules (such as packages/shell/THEMING.md). The intent of the PRD and the rule documents has not been quietly changed. Whether and how to add to them is for you to decide.

- Compared against: PORTAL.md v2.12, BUDGET.md v2.2 (same as GitHub main).
- The code is on the server in `/srv/uniops/uniops-cassie`, branch dev/cassie. Committed only, not pushed.
- Commit hashes are given in the "Status" line of each item.
- Items that belong to the EPMS PRD are in `EPMS_Fixes_PRD_Differences_For_Admin_Review.md` and are not repeated here.

---

## 1. ISS-0306: the menu rule and the page rule for Budget Config do not match (BUDGET.md line 74 / line 256)

**PRD text**:

- Line 74 (§2 menu table, column "Menu visibility (Access Control Matrix)"):
  > | Budget Config | Cost centers, opening balances, fiscal years, thresholds, over-budget mode | Finance page | *View Finance* |
- Line 256 (§4.6 Budget Config):
  > **Location:** Finance → Budget → Budget Config. The page opens for users whose primary role is System Admin, Finance Manager or AP Clerk; sections are shown as below.

**Current situation** (test site, 2026-11-27, logged in as TEST Finance BP):

- The menu follows the rule on line 74: anyone with View Finance sees "Budget Config" (code: finance/src/components/layout/AppLayout.tsx line 91).
- The page follows the rule on line 256: only System Admin, Finance Manager and AP Clerk can open it.
- As a result, a user who has View Finance but whose primary role is none of these three (for example Finance BP) sees the menu item, but clicking it gives a blank page with no message; typing the URL directly jumps back to Accounts Payable without any message.

**Please confirm**: which of the two rules is the right one?

- A. Show the menu only to these three primary roles as well: change "*View Finance*" on line 74 to match line 256.
- B. Open the page to everyone with View Finance as well: change line 256 to be based on the permission, not the primary role. Which users see which sections still follows the section table below line 256.

Whichever is chosen, we suggest adding a sentence: a user without permission who opens this page sees a "No access" message, not a blank page. For example:

> A user who cannot open the page sees a "No access" message instead of an empty page.

- On 2026-11-30 Cassie chose **A**: the menu is shown only to System Admin, Finance Manager and AP Clerk, matching line 256; a user who opens the URL directly sees a "No access" message. Reason: this page manages cost centers, opening balances and fiscal years; according to line 256 and the section table below it, only these three roles are responsible for them. A only narrows the menu and gives nobody extra permissions. Please confirm changing "*View Finance*" on line 74 to match line 256.
- Status: changed as per A, committed on 2026-12-01 (commit cb707171). A user without permission who opens the URL directly sees the message "You don't have access to Budget Config."

---

## 2. ISS-0307: amounts are written in different ways; the PRD does not say how to write the currency (EPMS.md line 2695)

**PRD text** (EPMS.md line 2695, Localisation):

> English UI. Currency display: CAD default; multi-currency supported. Dates displayed YYYY-MMM-DD (§3.20); stored in ISO 8601.

The PRD only says the default currency is CAD; it does not say how the currency is written before an amount. Where the PRD gives examples it uses CA$: BUDGET.md BDASH-004a writes "CA$11K" and "CA$11,098.75", and EPMS.md v2.54 writes "CA$492.80".

**Current situation** (test site, 2026-11-27, TEST Requester, TEST Finance BP): the same kind of CAD amount is written in four ways on screen.

- "$80.00": EPMS Dashboard, Task Inbox, PR and PO lists. The PR list header says "Amount (CAD)", but below it shows "$80.00".
- "CA$80.00": PR detail (the same PR-20261116-0027), GR, invoices, PA, Agreements, Agreement Receipts.
- "CAD 553.70": cards on the Requester Dashboard.
- "45.20 CAD": the Finance module, with the currency after the number.
- Styles are also mixed on the same page. For example, on PA-20261029-0002 the Payment Amount shows "$2,583.00", while the same invoice amount under Linked Documents shows "CA$2,583.00", and USD is not mentioned anywhere on the page. The system supports multiple currencies, so a plain "$" is easily read as US dollars.

**Cause** (from the code): each module has its own amount format function. In the utils.ts files of EPMS, Finance and OA, some use the browser's Canadian format (en-CA, which writes CAD as just "$"), some use the US format (en-US, which writes CAD as "CA$"), and some build "CAD" by hand.

**Planned approach this time** (decided by Cassie):

- CAD amounts on screen are always written as **CA$** (for example CA$2,583.00), using one format function shared by all modules.
- Other currencies use their own symbols (for example US$, €, £).
- System-generated PDFs keep the "CAD" style and are not changed.
- Data in the database is not changed, and neither are exported Excel / CSV files.

**Please confirm**: should a sentence be added to Localisation on EPMS.md line 2695 (or a rule for all modules added to PORTAL.md), for example:

> Amounts on screen carry their currency as a symbol before the number, the same in every module: CA$ for CAD (CA$2,583.00), US$ for USD, € for EUR, £ for GBP. Server-generated PDFs keep the currency code (CAD).

- Status: changed to CA$, committed on 2026-12-01 (shared format in commit ac65bf62; the modules in other commits of the same batch).

---

## 3. ISS-0307: display name of the Finance BP role is written differently in the EPMS and Portal PRDs

**PRD text**:

- EPMS.md line 116 (§1.1 role table):
  > | Finance Business Partner | `finance_bp` | PA review (only users explicitly assigned the Finance BP role act as approvers) |
- PORTAL.md line 344 (§4.2 Roles):
  > | finance_bp | Finance BP | Many holders. Only users granted it as an **additional** role act as Finance BP approvers. |

**Current situation** (test site, 2026-11-27, TEST Finance BP): for the same user, the Portal top-right corner shows "Finance Bp" and EPMS shows "Finance bp". The EPMS My Profile page and EPMS's internal role name table write "Finance Business Partner".

**Planned approach this time**: the role name in the top-right corner of all 8 modules uses one shared role name table, following the wording of PORTAL.md §4.2, so it shows "Finance BP"; other roles also follow §4.2, for example "AP Clerk", "Procurement Officer".

**Please confirm**: which PRD is right for the Finance BP display name?

- If "Finance BP": change EPMS.md line 116 to "Finance BP".
- If "Finance Business Partner": change PORTAL.md line 344, and the shared role name table with it.

- Status: changed to "Finance BP", committed on 2026-11-30 (commit 6e9453d0).

---

## 4. ISS-0307: the Portal admin panel sidebar heading "More admin pages" changed to capitalise each word

**PRD text**: PORTAL.md line 31 (v2.x change notes) and line 408 (§5.1) both quote these words as they are, for example line 408:

> Further admin pages are separate routes, reached from the Portal sidebar and listed in the panel under "More admin pages":

**Approach this time** (decided by Cassie): titles in all modules capitalise the first letter of each word (ISS-0307), so the heading of this group in the admin panel sidebar becomes "More Admin Pages". Only the displayed text changed; the function is unchanged.

**Please confirm**: change "More admin pages" on PORTAL.md lines 31 and 408 to "More Admin Pages" as well.

- Status: committed on 2026-12-01 (commit d7e7021a).

---

## 5. ISS-0312: the file service (file-api) only accepts module "service tokens"; several services must be released together

**PRD text**: EPMS.md v2.62 §3.4.1 File Server (PORTAL.md has no rules for the file service):

> | Auth | Shared JWT (same secret as EPMS) |

> | **FS-002** | File download must require a valid Bearer JWT at every hop (client→service, service→file-api); unauthenticated requests return 401. |

**Situation before**: file-api only checked "is the user logged in". Any logged-in user with a file ID could directly download, view and also delete any file of any module (ISS-0312).

**Approach this time** (committed on 2026-12-01: fa9deecf, 13a4b346, 6baea4b7, fba4c08d, 95398817):

- Download, file metadata and delete: file-api only accepts short-lived "service tokens" generated by each module's own backend (valid for 5 minutes, signed with the same JWT secret). Direct access with a user's login token is refused (403).
- Delete also requires that the request comes from the module that stored the file.
- Users always download through their own module: the module first checks its own permission rules, then fetches the file from file-api with its service token. This matches the PRD's Download flow (client → service → file-api); only the service→file-api hop changes from "forward the user's token" to "the module's own token".
- Upload is unchanged (still goes through the module).
- Finance bank document downloads require the View Finance permission, and only files that belong to bank statements, payment advices or reconciliation reports can be downloaded.
- Meeting room images are now loaded through a Booking backend endpoint; the browser no longer accesses file-api directly.

**Please note for release**:

- file-api, epms-api, expense-api, vms-api, finance-api, booking-api, plus the Booking frontend, must be released together. If only some of them are released, downloading or deleting attachments will fail in the modules not yet updated.
- In production, file-api runs on a separate server. Its JWT secret must be the same as that of the other services, otherwise no attachment can be downloaded.

**Please confirm**: should this rule be written into the PRD? For example, add an item after FS-002 in EPMS.md §3.4.1 (or add a rule for all modules to PORTAL.md):

> **FS-009** Download, metadata and delete on file-api accept only a module service token; users always go through their module, which checks its own permissions first. A module may delete only files it stored.

- Status: committed on 2026-12-01; retest on the test site passed. Not yet in production.

---

## 6. ISS-0338: interface rules and automatic checks shared by all modules, please add them to §3.20 (new rules, not in the PRD)

**PRD text**: EPMS.md §3.20 UI Conventions covers tabs (UI-TAB), dates (UI-DATE), header sorting (UI-SORT) and "a button cannot be clicked again while its request is running" (UI-BTN-001). None of the points below are covered. The table layout rules UI-TBL-001/002 are item 13 in `EPMS_Fixes_PRD_Differences_For_Admin_Review.md` and are still waiting for your confirmation.

**Problem before**: the same kind of problem kept being fixed one module at a time, and new modules made the same mistakes again:

- Buttons in forms without a type: clicking them, or pressing Enter in an input field, submitted, saved or cancelled by mistake (ISS-0325, 0326, 0331, 0335, 0336).
- After a document was deleted its number was issued again (ISS-0328, 0332, 0333, 0334).
- Some pages used the browser's own confirm / alert pop-ups (ISS-0339).
- Pages gave the table header row their own background colour (ISS-0337).
- Every detail page wrote its own title bar and buttons (ISS-0340).

**Approach this time** (2026-12-08, work order decided by Cassie):

- Common behaviour is put into the shared Shell and shared packages: Enter in a form does not submit (ISS-0336, `4066edb5`), a shared document numbering package (`9408bd6f`), the header line (`76c59f5b`), in-page confirmation dialogs (`4313cdad`), a unified detail page header (`096fa6ef`). New modules use these directly and do not write their own.
- Automatic checks added (`ab41d67b`):
  - New script `scripts/rules-guard.mjs` (`npm run rules:guard`), included in the Shell tests; any rule violation makes the test fail. All current code passes.
  - The four checks: browser pop-ups, buttons in forms without a type, detail pages writing their own h1 title, backend services issuing numbers by themselves.
  - Header row background was added to the existing `scripts/ui-guard.mjs` as a "may only decrease" check: the existing 43 files (63 places) are kept for now, new ones fail. Reason: these pages use the same colour as the Shell header and look no different; changing them all at once carries more risk than benefit.
  - The check found 3 Cancel buttons without a type in the EPMS new / edit PR form; type="button" was added. Clicked on the test site: they only go back to the previous page and do not submit.
- The checks only read source code and have two limits: buttons drawn inside child components are not seen (the Shell's Enter protection still works); numbering functions whose names do not look like "next number" are not seen.

**Please confirm 1**: should the following items be added to §3.20 (the IDs are suggestions; UI-BTN-001 is already taken, so the button rule uses UI-BTN-002):

> **UI-DLG-001** — Confirmations and messages are shown inside the page with the shared dialog (ConfirmDialog / ActionMessage). The browser's own confirm(), alert() and prompt() pop-ups are not used.
> **UI-BTN-002** — Every button inside a form states its type. Only the button that saves or submits the form is type="submit"; every other button (Cancel, Add line, Remove, Back) is type="button". Pressing Enter in a one-line field does not submit the form, except in search and sign-in forms.
> **UI-HDR-001** — Every document detail page uses the shared detail header: back link, document number and status, subtitle, action buttons and error message. Each action button carries the icon and colour of its action (withdraw, cancel, delete, reverse, reject and deactivate are always red).
> **UI-TBL-003** — A list's header row takes its background and bottom line from the shared table; a page does not colour the header row itself.

**Please confirm 2**: when "document numbers are not reused" (Admin_Report_List.md, section 5, item 7) is written into the PRD, should it also state that "all backend services issue numbers only through the shared numbering package and never write their own", for example:

> **NUM-001** — Every service issues document numbers only through the shared numbering package (packages/numbering). A number, once issued, is never issued again, even after its document is deleted.

**Please confirm 3**: MRP forecast version numbers and MPS run numbers (FCV- / MPS-YYYYMM-MMDDHH, with -2, -3 added when repeated in the same hour) are timestamp numbers made at the MRP business owner's request, not counters, so they were not changed this time and are listed as a "known exception" in the checks. With the current logic, if the highest -N in an hour is deleted, that -N will be issued again. Whether this should also follow "numbers are not reused" is for you and the MRP owner to decide.

**Note for developers**: the uniops-cassie copy of the code on the server is checked out with Windows line endings (CRLF). In this copy, the 10 ui-guard tests and the new rules-guard test fail as soon as they run with "Invalid or unexpected token", because the first line of the script, `#!/usr/bin/env node`, has an extra `\r` at the end. Git stores LF, and with a normal (LF) checkout everything passes: we ran it on an LF copy and all 234 Shell tests passed.

- Status: committed on 2026-12-08 (commit `ab41d67b`). Not pushed, not released.
- Addition (2026-12-08): two more commits under the same set of rules. ① `fb8952ec` (the "all-module button check" session ("全模块按钮检查")): the delete × for receipt attachments and the Booking "Nearest available slots" button got type="button" and no longer submit the form by mistake (ISS-0331, ISS-0335). ② `c67df43f` (ISS-0342): after `4066edb5` fixed the accidental submit on Enter, a new problem appeared: pressing Enter in an empty Vendor / Owner / Received by box without typing automatically picked the first row of the list (the PR owner could be silently replaced). Now, when nothing has been typed in the box, Enter picks nothing; Enter picks only after the user has typed, or selected a row with the up/down arrow keys. So we suggest adding one English sentence to UI-BTN-002:

> In a search picker, Enter picks a row only after the user has typed a search or moved the highlight with the arrow keys; Enter in an empty picker picks nothing.

- Addition 2 (2026-12-08, commit `366e973f`, ISS-0343): the 7 small problems found in the regression check were all fixed. Rule decided by Cassie: **what the Shell already defines must not be defined again by a module**; it is changed once in the Shell, and an automatic check is added. Differences from what is written above:
  - Header row background (UI-TBL-003): all 63 places in the 43 files have been removed and the ui-guard baseline is down to 0, so it is now effectively a hard rule and nothing old is kept. The "kept for now" wording above no longer applies.
  - Most of the two check limits have been closed: if a child component used in a form draws its own button without a type, the check fails; a component like IconButton that passes its props to a button must state the type when used in a form. Building a document number by hand (for example `pr_number = f"PR-…"`) also fails the check. 3 places have been reviewed and listed as exceptions: Finance voucher numbers imported from NC (the number comes from NC), and the opening OPEN- and year-end CLOSE- labels (one per date or per year, not counters). The only remaining limit is "components are matched by name, and only one level down is checked".
  - Detail page buttons: the Shell button table got two new kinds, History and Revise. The EPMS budget plan page (file name is not Detail, so it was not checked before) and the VMS visitor compliance page now use the unified header.
  - Pickers: we suggest adding one more sentence to the English suggestion for UI-BTN-002:

> Escape closes a picker's list and keeps what was typed; a click in the field (or the Down arrow) opens the list again, with nothing highlighted from before. The arrow keys scroll the list so the highlighted row stays in view.

- Addition 3 (2026-12-08, commit `5ffe3472`, ISS-0344): decided by Cassie, the look of table headers is decided only by the Shell. Another 31 header rows and 13 class names on headers that duplicated the Shell were removed (these class names had no effect, so the pages look the same). The header style constants defined in Inventory and Finance were removed. The extra top and bottom lines that the Finance budget summary header added by itself were also removed (decided by Cassie). UI-TBL-003 is now a hard rule in the check script, so the English suggestion in item 6 above changes to the sentence below (replacing the original one):

> **UI-TBL-003** — A table header takes its whole look (background, sticky position, bottom line, text size and colour) from the shared table. A page sets no classes on header rows and repeats none of the shared ones on the header.

  The only exception is the totals row fixed in the header of the Finance budget breakdown (BudgetActualBreakdown): white background, bold, by design; it is listed as a reviewed exception in the check script. Please confirm whether to keep this exception.

- Addition 4 (2026-12-08, ISS-0345, recorded only, no code change): after the regression, more places were found where modules still get around Shell rules. Point 1 is not in the PRD and needs a rule; point 2 is a question of the scope of UI-HDR-001; points 3 and 4 do not involve the PRD.
  1. **Close on Esc (not in the PRD)**: Shell dialogs and drawers close on Esc by default, but 8 modules (EPMS, Finance, Portal, VMS, OA, MRP, Booking, Inventory) switch this off themselves with `closeOnEscape={false}` in 83 places in total. For example, the "History" drawer on the EPMS budget plan page cannot be closed with Esc; the code comment says "it could not be closed before, keep it". Some may be deliberate (a form already holds input, and Esc would lose it). Neither the PRD nor §3.20 has a rule about Esc, so each page currently decides for itself. We suggest adding a rule (the ID is a suggestion); once decided, implement it once in the Shell, remove the switches on each page, and add an automatic check:

> **UI-DLG-002** — Escape closes any dialog or drawer, the same as its close button. A window holding input that is not yet saved asks before it closes; a window whose action is still running does not close. Pages do not switch Escape off.

  **Please confirm 4**: adopt this rule? If some windows must be exceptions (for example a multi-step action that cannot be closed halfway), please name them, and they will be listed as reviewed exceptions in the check script.
  2. **Scope of UI-HDR-001**: the courier invoice step in the EPMS Upload Invoice window (`CourierInvoiceReview`, FRT-016: "the PDF preview stays on the left and only the form on the right becomes the courier one") still draws its own header. It is not a separate detail page but a step inside the upload window, so by the wording of UI-HDR-001 above ("Every document detail page") it is not a violation. **Please confirm 5**: does UI-HDR-001 cover only detail pages, and not steps embedded in a window? If it should cover them too, we suggest adding a sentence after UI-HDR-001:

> The same header is used by a document shown inside a window step (for example the courier invoice step of Upload Invoice).

  3. The check limit "components are matched by name, and only one level down is checked" has not been closed yet; follow-up in ISS-0345 point 3. Does not involve the PRD.
  4. The dialog change in ISS-0343 (when two dialogs are open at the same time, a button closes only the dialog it belongs to) could not be reproduced in automatic tests. On 2026-12-08 we checked all 37 pages that use this dialog: only the edit window of Portal data maintenance has both a "confirm first" and a "message after save": the confirmation appears only when the PO vendor is changed, the message only when an agreement owner or an invoice is changed; one save never shows both, and a real save happens in between. No other page opens two in a row. So no page can currently trigger the original problem; this change only protects future pages. Does not involve the PRD.

- Addition 5 (2026-12-09, commit `f7735f60`, ISS-0345, ISS-0347 point 1): Cassie decided all the points of Addition 4 as suggested, and the code has been changed (committed only, not pushed, not released):
  1. **Close on Esc (decided by Cassie)**: read-only windows and confirmation dialogs close on Esc (in a confirmation dialog, Esc is the same as clicking "Cancel"); forms with input and multi-step actions keep Esc switched off, so that what was typed is not lost. 19 read-only windows and confirmation dialogs were changed (for example the EPMS budget plan "History" drawer, GR Acknowledge Receipt, Finance voucher detail and payment batch, Booking cancel booking, the Portal data maintenance delete confirmation). The other 62 places are forms, multi-step actions, or the generic windows wrapped by 6 modules themselves (ISS-0347 point 2, to be changed in the next round); they are all listed in the check script, and if any other window switches off Esc in future, the test fails. The "ask before closing when there is unsaved input" feature was not built this time, so the English suggestion in Addition 4 changes to the sentence below (replacing the original one):

> **UI-DLG-002** — Escape closes a dialog or drawer, the same as its close button (in a confirmation, the same as Cancel). Only a window holding input the user has typed (a form) or a step in progress may turn this off, so Escape never throws away what was typed. A window whose action is still running does not close.

  2. **UI-HDR-001 covers only detail pages (decided by Cassie)**: the courier invoice step in the EPMS Upload Invoice window does not use the unified header; the English sentence in Addition 4 point 2 does not need to be added.
  3. The automatic check limit has been closed: components are now found by the file they are imported from, and checked down any number of levels, so components with the same name are no longer confused.
  4. The totals row in the header of the budget breakdown (BudgetActualBreakdown), decided by Cassie: keep this exception (the question in Addition 3).
  5. The confirmation dialogs that Inventory, MRP and OA kept for themselves (copies of ConfirmDialog) were removed, and they now use the Shell confirmation dialog (ISS-0347 point 1). When the action fails, the error message is shown inside the confirmation dialog and the dialog stays open; before, a message popped up outside it. MRP's "Paste supply parameters" window contains a text box and is really a form, so it now uses the normal Shell window and still does not close on Esc.
  6. Correction (2026-12-09, commit `a21cde14`, decided by Cassie): the Finance payment batch detail window is not read-only. It contains credit selection checkboxes, bank account selection and a remittance advice area (payment date, recipients, Preview & Send), so it is a form. It was changed back to not closing on Esc and was also listed in the check script. "19 changed" in point 1 is actually 18; "payment batch" in the examples does not count.

- Addition 6 (2026-12-09, commit `1101e32a`, ISS-0348, decided by Cassie): form windows also do not close on a click outside the window.
  - Problem: 21 windows with input (EPMS new / edit budget plan, budget breakdown, budget account catalogue forms; Finance payment batch detail, send remittance advice, new / edit bank account, import bank transactions, match transactions, new AR invoice, record receipt, opening balances, year-end close, NC voucher sync, etc.) had "close on a click outside" switched on by the module itself, while Shell windows do not close that way by default; one click outside and the input was lost. In addition, the two EPMS agreement deposit forms closed on Esc; the payment batch Reverse requires a reason typed in a confirmation dialog, and it closed on Esc; bills ticked in the AP ledger vendor detail were lost on Esc (caused by `f7735f60`).
  - Changed: these form windows can only be closed with the buttons in the window or the × in the top-right corner; a click outside does not close them, and neither does Esc. Reverse became a normal form window, with the same text and buttons. The check script got a hard rule UI-DLG-003: a form window that does not close on Esc may not set "close on click outside".
  - The PRD has no such rule; we suggest adding after UI-DLG-002:

> **UI-DLG-003** — A window that holds input the user has typed (a form) closes only by its own buttons or its close button: neither Escape nor a click outside it closes it, so nothing typed is lost. Read-only windows may close on a click outside.

- Addition 7 (2026-12-09, commit `9382968c`, ISS-0347 point 2, ISS-0350 points 6–8, decided by Cassie: what the Shell already defines is no longer defined by a module):
  - Problem: 6 pages in total (Finance general ledger, bank transaction import, AR, and EPMS budget account catalogue, budget breakdown, freight) wrapped the Shell window in a window component of their own that always switched off Esc, so even read-only windows could not be closed with it; the buttons were drawn in the window body, with position and spacing different from other windows. EPMS had its own role name table: the same role showed "Finance Business Partner" while other modules showed "Finance BP", and roles such as Director showed blank. The freight page defined its own styles for dropdowns, input boxes and table headers.
  - Changed: the 6 wrapper components were removed; 14 windows use the Shell window directly, with buttons in the Shell window footer. Forms still do not close on a click outside or on Esc; the read-only general Ledger and transaction matching list close on Esc. EPMS role names now come from the Shell (the roles selectable in user editing are unchanged). The freight page uses the Shell dropdown, input box and table header. The check script got a hard rule UI-SHL-001: a module may not write a component that wraps a Shell window, and may not define a component or function with the same name as one in the Shell (reviewed exceptions: each module's menu bar, small amount helpers; the same-name components in ISS-0350 point 5 that are not yet changed are listed in the exception table for now and will be removed once changed).
  - The budget breakdown (Breakdown) window handling Esc by itself and closing on Esc even while editing was recorded in ISS-0350 and fixed in Addition 8 (commit `a0dcd50b`).
  - The PRD has no such rule; we suggest adding:

> **UI-SHL-001** — A module uses the shared Shell components and helpers as they are. It does not wrap a Shell window in its own window component, and it does not define its own component or helper under the name of one the Shell already provides. Where a module needs more, the Shell is extended once for every module.

- Addition 8 (2026-12-09, commit `a0dcd50b`, ISS-0350 points 1–2, decided by Cassie: what the Shell already defines is no longer defined by a module):
  - Problem: about 40 windows and drawers drew their bottom buttons in the window body instead of using the Shell window footer; their position and spacing differed from other windows, and when the content was long the buttons scrolled away with it. About 140 buttons drew their own spinner icon, in varying sizes and positions. The budget breakdown (Breakdown) window handled Esc by itself and closed on Esc even while editing, losing the numbers typed.
  - Changed: these buttons were moved into the Shell window / drawer footer; spinners now use the Shell button's loading state (the Shell button got a new icon behaviour: while loading, the icon is replaced by the spinner). The budget breakdown closes on Esc when read-only and does not close on Esc while editing. The check script got two hard rules, UI-BTN-003 and UI-DLG-004.
  - The PRD has neither rule; we suggest adding:

> **UI-BTN-003** — A button that is busy shows it through the Shell button's loading state. A module does not draw its own spinner inside a button; a button with an icon shows the spinner in the icon's place.

> **UI-DLG-004** — The action buttons of a window or drawer sit in the Shell window's footer, not in a row at the end of the window body. A warning box inside the body may carry its own button.

- Addition 9 (2026-12-09, commit `8b279265`, ISS-0350 point 10, decided by Cassie):
  - Problem: action results were shown in two ways. MRP, Inventory, Portal (about 26 places) and Finance (about 8 places) used a pop-up message in the bottom-right corner (toast) that disappeared by itself after about 6 seconds; MRP and Inventory each had their own copy of the pop-up code. The other modules used the Shell approach: the result is written next to the action button (ActionMessage) and closes only when × is clicked.
  - Decision: use the Shell approach everywhere; the result is written on the page and does not disappear by itself. Reason (Cassie): someone who steps away after submitting finds the pop-up gone on return and does not know whether it worked.
  - This differs from the design documents (the PRD itself does not mention pop-up messages). Please check whether the design documents should be changed:
    - MRP overall design (2026-08-03) line 329 "成功给 toast" ("show a toast on success"), line 452 BOM sync "以 toast + 可展开明细呈现" ("presented as a toast + expandable details");
    - MRP weekly plan design (2026-08-12) line 226 "保存后 toast 里带一个 Recalculate now 按钮（用户选定方案 1）" ("after saving, the toast carries a Recalculate now button (option 1, chosen by the user)"): after the change, the Recalculate now button is placed in the message box on the page and still recalculates with one click;
    - ERP MDM design (2026-05-26) line 247: sync results use a toast;
    - PA attachment chain design (2026-07-24) lines 152, 174, 189: the number of skipped files uses a toast.
  - After the change all this information is still shown (success / failure, counts, details, number of skipped files); only the position moves from the bottom-right corner to next to the button.
  - Changed (`8b279265`): the MRP and Inventory pop-ups were removed and results are shown next to their buttons; the result bars in the Portal admin, Finance budget settings and 7 Finance pages no longer disappear by themselves and got a close button. The check script got UI-MSG-001.
  - Not yet changed, waiting for Cassie's decision: besides point 10, there are 13 more "Saved" / import result messages that disappear after a few seconds (EPMS admin, profile, parts import, PO list, budget plan; OA admin; Portal approval flow settings; Booking settings). They are listed for now in the check script's exception table AUTO_CLOSE_WAIT. Reported as ISS-0354 (2026-12-09); the same issue also covers MRP maintenance week, where an old and a new message are stacked on top of each other.
  - The PRD has no such rule; we suggest adding:

> **UI-MSG-001** — The result of an action (done, done in part, failed) is shown on the page next to the action, through the Shell action message, and stays until the user closes it. A module does not show pop-up messages that close by themselves, so a user who steps away can still see whether the action worked.

- Addition 10 (2026-12-09, commit `edb56531`, ISS-0350 points 3, 4, 5, 9, 11, 12 and ISS-0351, decided by Cassie: what the Shell already defines is no longer defined by a module):
  - Problem: modules drew their own loading spinners (about 110 places, icon only, no text), wrote their own paging (Finance and Inventory each had a pager component, and a dozen or so other places had hand-written Prev / Next, some showing "Page 2 / 9", some only the total), defined their own components with the same names as Shell ones (Section, EmptyState, Field, etc.), and wrote their own functions for turning errors into text; Booking wrote its own set of time zone functions. MRP, following NFR-09, stretched buttons and select boxes to 44px, a step taller than in other modules; in the Adjust Line drawer the two merge buttons did not fit side by side, the drawer scrolled sideways and the "Next week" button was cut off (ISS-0351).
  - Changed: loading, paging, form labels, error text and time zones all use the Shell's; the Shell FormField, when htmlFor is not given, automatically links to the single input inside it; MRP uses the Shell sizes; the two Adjust Line buttons are stacked vertically. The check script got four hard rules: UI-LDG-001, UI-PAG-001, UI-ERR-001, UI-BTN-004.
  - Differs from the PRD; please change the PRD: MRP.md line 445 NFR-09 says "Touch targets are at least 44 px." Decided by Cassie: MRP is not an exception; buttons and input fields use the Shell sizes. Suggested new wording: "UI language is English. Dates are shown without time-zone shift. Buttons and fields use the Shell sizes, as in every module."
  - Same-name components not yet changed and kept as exceptions (the Shell first needs Stat / Card variants; waiting for a decision): the module's own Stat / Card in the EPMS receiving report, Finance bank reconciliation, Finance COA sync window, MRP BOM sync area and VMS home page; the Section in Portal staff NC to-dos; the Card in VMS visit detail. The Section in the EPMS budget breakdown is left alone for now (the budget breakdown is not being done this time).
  - The PRD has none of these four rules; we suggest adding:

> **UI-LDG-001** — While a page, a table or a panel is loading it shows the Shell loading state (a spinner with the word Loading, or skeleton rows in a table). A module does not draw its own spinner.

> **UI-PAG-001** — A paged list uses the Shell pager, which shows which rows are on screen ("1–50 of 483"), the page numbers and the first / previous / next / last buttons. A module does not write its own pager.

> **UI-ERR-001** — An error is turned into text by the Shell helper (the server's message when there is one, otherwise a fallback the page gives). A module does not write its own helper for this.

> **UI-BTN-004** — Buttons and one-line fields take their height from the Shell size (small, medium …). A module does not set its own height on them; this applies to MRP too.

- For all commits and release notes, see Admin_Report_List.md, section 7.

## 7. Emails sent by the modules have different styles (suggestion for the administrator to decide; no code change)

- Finding (2026-12-09, emails seen in MailHog on the test site): there are currently three looks.
  - Approval task emails (EPMS, OA, Finance, VMS approvals, etc.): one shared HTML template with a green header, generated by the EPMS backend `epms-api/app/services/notification.py`.
  - Booking meeting room emails: plain text.
  - VMS emails to visitors / hosts: plain text.
- PRD rules: plain text for Booking and VMS is stated in the PRD; it is not a bug.
  - BOOKING.md: BK-NOTIF-03, BK-CAL-01;
  - VMS.md: line 667, line 796.
- Suggestion: to unify them into one style, a shared email template is needed in the backend, used by all three backends (EPMS, Booking, VMS), in the same way the frontends use one Shell; the PRD items above would change at the same time. This is a new feature; Cassie did not change it, and it waits for the administrator to decide whether to do it.
- Related problems already fixed on the test site: the VMS approval task email header said "EPMS" (ISS-0352, commit 133ed3d3); approval task titles and email subjects showed internal codes such as BUDGET_PLAN, "TRA Claim" (ISS-0353, commit 2852e928). Unifying the style still waits for the administrator's decision.

## 8. ISS-0350: page titles changed to match the sidebar menu (VMS.md line 416)

- What changed (2026-12-09, commit 30238be1):
  - VMS reports page title "Compliance Reports" → "Reports" (the menu says "Reports");
  - Booking meeting room list page title "Meeting Rooms" → "Rooms" (the menu says "Rooms"; the module name "Meeting Rooms" is unchanged).
- PRD rule: the section name on VMS.md line 416 is "Compliance Reports". In BOOKING.md, "Meeting Rooms" refers to the module name and the Portal card; the list page title is not specified.
- Decided by Cassie: page titles match the menu. Please change VMS.md line 416 to "Reports", or state in the PRD that page title = menu name.
