# EPMS / Portal fixes: points that differ from the PRD or that the PRD does not cover, for admin review

Last updated: 2026-12-07.

This file lists only the places where, while fixing tracker issues, the system behaviour differs from the PRD or the PRD says nothing, including places that go beyond the development design rules (such as THEMING.md). The original meaning of the PRD and the rule documents has not been changed silently. Please decide whether and how to add to them.

- Compared against: EPMS.md v2.62, PORTAL.md v2.12 (same as GitHub main).
- Code is on the dev/cassie branch in `/srv/uniops/uniops-cassie` on the server, committed only, not pushed.
- Commit hashes are added after each commit.

---

## 1. ISS-0293: a post held by a deactivated user is "released automatically" (PORTAL.md ROLE-002)

**PRD text** (PORTAL.md line 358, ROLE-002):

> Posts (GM, OPM, Procurement Manager, Finance Manager, Finance Director, Vendor Manager) can each be held by only one active user, counting primary and additional roles together. Assigning a post that someone else holds is refused with a message naming the holder.

**Original problem**: the post check did not look at whether the user is active. Deleting a user (USR-003, line 459) only deactivates the user and the roles stay, so a deactivated user kept holding the post forever and a new person could not take it, unless someone first removed the old user's role by hand.

**What was done (the PRD does not say how to handle this; this is a new decision)**:

- When an admin assigns a post to someone and the only holder is **deactivated**, the post is released from that user:
  - additional role: removed;
  - primary role: changed to Requester.
- The release and the new assignment happen together and are written to the audit log.
- If the holder is an **active** user, the assignment is still refused, with a message naming that user.
- If no admin assigns the post, nothing changes.
- Every place that assigns posts follows this rule: Add User, Edit User, CSV import, From ERP import, Access Control → User Roles.
- No database schema change.

**Please confirm**: whether to add a sentence after ROLE-002, for example:

> Assigning a post held only by a deactivated user releases it from that user (an additional role is removed; a primary role becomes Requester) and is recorded in the audit log.

- Status: committed `ff7ae424` (proc-batch26), 2026-11-27.

---

## 2. ISS-0278: Fresh theme buttons changed to "light background, dark text", extending the theme rules in THEMING.md

**Rule text** (`packages/shell/THEMING.md`):

- §2.1 primary colour scale 600 = `accent` (primary button background, checkboxes, focus ring), required "white text on it ≥ 4.5:1".
- Opening: "A theme = one set of token values in `themes/<id>.css` + one registration line in `theme.ts`; not a single line in the 8 modules needs to change."

**Original situation**:

- Fresh was made on 2026-11-19 from the user-given mist teal `#75C1C4` and cool grey `#B2BBBE` (commit 70b520cc).
- Because the primary button must carry white text, the button could only use the darkened `#2F7C80` (white text 4.87:1; `#33878B` is only 4.22:1, not enough).
- As a result the buttons, the current page number and the AI Assistant button looked almost the same as the dark teal `#0A7C7C` of the default UniOps theme, and did not match the light sidebar. This is the problem reported in ISS-0278.
- Any colour lighter than mist teal fails 4.5:1 with white text, so under the original rule the buttons could not be made lighter.

**What was done** (chosen by Cassie after seeing a preview):

- **4 new colour settings added** (`tokens.css`): `accent-fill`, `accent-fill-hover`, `accent-fill-active`, `fg-on-accent-fill`, used only for "solid accent colour".
  - The default values equal the original `accent` with white text, so UniOps and CRM look exactly the same as before.
- **Fresh values**:
  - Solid accent uses the sidebar colour `#A6D6D8` with dark teal text `#1C484A` (6.4:1); hover `#8ED0D2` (5.8:1).
  - Sidebar text changed to dark teal `#22585B` (5.1:1).
  - Cards, inputs and the top bar changed to pale mist teal `#F8FBFB`, page background `#F1F7F7`; icons and placeholder text one step darker, `#848F94` (3.2:1).
- **Focus ring, switches, checkboxes, outline buttons**: still use `accent` (600 `#2F7C80`), ≥ 3:1 on white, in line with §2.1.
- **Places changed to use the new settings**:
  - Shared Shell: primary button, solid badge, current page in pagination, AI Assistant round button, send button, question bubble;
  - Two module pages: the count dot on the OA task list (`oa/src/pages/tasks/TaskListPage.tsx`) and the selected button on the Finance chart-of-accounts config page (`finance/src/pages/finance/CoaConfigPage.tsx`). These two places had "primary colour background + white text" hard-coded; left unchanged they would look different from the other buttons under Fresh.
- **Files updated together**: `THEMING.md` (description and requirements for the new settings added), `themes/_template.css`, the contrast check script (two "solid accent" checks added).

**Acceptance results** (THEMING.md §3 step 4):

- Contrast check: UniOps, CRM and Fresh all pass WCAG AA.
- Shared Shell tests: no new failures.
- `node scripts/ui-guard.mjs`: OK before and after the change; no file got worse.
- Visual check on each module's pages (login page, dashboard, list, detail, form, dialog, sidebar, print preview): to be done after the code is on the test site.

**Differences from the original rules**:

1. The primary button is no longer always "600 with white text"; a theme can change it to "light background, dark text" through `accent-fill`.
2. Besides the Fresh colour file, this change also touched shared Shell components and two module pages (only switching to the new colour setting names; no colour was defined for a single module, and module code does not check the current theme, in line with §4).

**Please confirm**:

- whether to accept extending the theme rules with `accent-fill`;
- if not, the fallback is: Fresh changes only the sidebar text colour and card background, and buttons keep the current `#2F7C80` with white text, fully within the original rules.

- Status: committed `f2ad8d3f` (proc-batch23, committed separately as THEMING.md step 5 requires, title `feat(shell): theme fresh …`); on 2026-11-27 updated on the 8 front ends of the test site.

---

## 3. ISS-0294: shipment matching on courier invoices (EPMS.md §3.21 Freight)

The ISS-0294 problem: the same shipment could be linked by hand to two shipment lines of the same courier invoice; the tracking number of the second line was lost and the freight was charged to the wrong department. During the fix there were 5 points the PRD does not cover; they were handled as below. Point 1 is not fixed in the PRD, but the developer's Freight design document covers it: `docs/superpowers/specs/2026-10-19-freight-payment-design.md`, 2026-10-19; PRD §3.21 was written from it.

### 3.1 One shipment can match only one shipment line per invoice

- **PRD text**: FRT-006 (line 2606) only says that adjustment lines ("An adjustment follows its shipment wherever it was billed") and pickup fees can follow a shipment; it does not say whether shipment lines can share one shipment. Design document §6.2 says "one shipment can match only one line", and Auto-match has always worked that way.
- **What was done**: manual linking, Auto-match and Finalize all apply "one shipment matches only one shipment line"; adjustment lines and pickup fees can still follow it.
- **Suggested sentence at the end of FRT-006**:
  > A shipment is billed by one shipment line per invoice; adjustments and pickups may follow it.

### 3.2 One more block on Finalize

- **PRD text**: FRT-008 (line 2608) lists the Finalise conditions (amounts agree, every line has a cost center, no undecided Billed before, no unconfirmed project lines).
- **What was done**: if two shipment lines would land on the same shipment (for example the same tracking number printed on two lines of the invoice), Finalize is refused, with the reason shown above the Finalize button. Before, both lines were silently linked to the same shipment.
- **Suggested extra condition in FRT-008**:
  > no shipment on two shipment lines (e.g. the same tracking number printed on two lines)

### 3.3 Manual linking may only choose shipments not yet billed and not used by another shipment line

- **PRD text**: FRT-007 (line 2607) lists what can be changed by hand; it does not mention the manual link "Registered under another number…" on shipment lines.
- **What was done**: a shipment line can be linked by hand only to a pending shipment that no other shipment line of this invoice uses, and the drop-down lists only those; adjustment lines can follow any shipment. A shipment already billed on another invoice still goes through the Auto-match "Billed before" confirmation.
- **Suggested sentence at the end of FRT-007**:
  > A shipment line can be linked by hand (Registered under another number…) only to a pending shipment that no other shipment line of the invoice has; an adjustment may follow any shipment.

### 3.4 Billed amount and invoice numbers of a shipment (decided by Cassie)

- **PRD text**: not defined. FRT-004 (line 2604) only gives the pending / billed statuses.
- **Previous behaviour**: only one line amount from the latest finalised invoice was taken, so freight 10 + adjustment 3 showed only one of the two numbers; a later adjustment on another invoice would replace the shown amount with that one.
- **What was done**: billed amount of a shipment = sum of all lines pointing to it on all finalised invoices (not finalised or Reopened invoices do not count), before tax; the Invoice column of the shipment list and the shipment page list all these invoice numbers, from oldest to newest by date. Example: invoice X freight 10 + adjustment 3, then invoice Y adjustment 2 → shows 15.00, invoices X, Y.
- **Only shipment lines and adjustment lines count** (decided by Cassie): pickup fees and miscellaneous charges are not added to the total, even if someone linked them to the shipment by hand. One pickup may collect several parcels at once, so charging the whole pickup fee to one parcel is not reasonable; checking for double billing also looks only at the charges of that parcel itself.
- **Note**: duplicate billing lines kept after the Billed before confirmation are also counted in the total.
- When the same invoice has different currencies, the hint shows a separate total per currency, with currency symbols written as elsewhere on the page (CA$, $, € etc.).
- **Suggested sentence at the end of FRT-004**:
  > A billed shipment shows every finalised invoice that billed it and the total of all their lines for it (shipment lines and adjustments, before tax).

### 3.5 Which cost center an adjustment line uses (for information only, not changed)

- **PRD text**: FRT-006 only says an adjustment line follows its shipment; it does not say which cost center it uses. Design document §6.6 says "follows the cost center of the original shipment".
- **Current behaviour**: as in the design document, an adjustment line uses the cost center the shipment was registered with. If the cost center of that shipment line on the same invoice was changed by hand, the adjustment line does not follow; if needed, the adjustment line can be changed by hand (FRT-007).
- **Please confirm**: whether to add a sentence to FRT-006 (keeping the current behaviour):
  > An adjustment takes its shipment's registered cost center.

- Status: 3.1–3.4 committed `0917b306` (proc-batch25), 2026-11-27; 3.5 no code change.

---

## 4. ISS-0299: the tab bar of every module has Refresh and re-reads data on return (PORTAL.md UI-TAB)

**PRD text**:

- EPMS.md UI-TAB-004 (line 2561):
  > List and detail tabs re-read their data when the user returns to them, and the tab bar has a Refresh button for the open tab. Create, edit and confirm forms are not refreshed, so typed input is kept.
- PORTAL.md UI-TAB-001 to UI-TAB-004 (lines 297–300) are the tab rules for all modules and **do not have this rule**.

**Original situation**: only EPMS and OA had this, and each module had its own copy of the code. Finance, VMS, meeting rooms (Booking), MRP and Inventory use one shared tab bar, but it had no Refresh; tabs kept showing the old data from when they were opened, and the only way was F5 (which closes all other tabs, UI-TAB-003).

**What was done (decided by Cassie)**: "re-read on return + Refresh button" was put into the shared Shell tab bar, the same for every module that uses the tab bar; EPMS and OA now use the shared one, with no change in behaviour. Each module marks only its list, detail and report pages as refreshable; create / edit forms, import, settings pages, and the MRP tables where numbers are edited directly (sales forecast, production plan, capacity rules, supply parameters) are not refreshed, so input being typed is not wiped.

**Please confirm**: whether to add a rule to UI-TAB in PORTAL.md, for example:

> **UI-TAB-005** — In every module, list and detail tabs re-read their data when the user returns to them, and the tab bar has a Refresh button for the open tab. Create, edit and confirm forms are not refreshed, so typed input is kept.

- Status: committed `323b5bab` (proc-batch27); on 2026-11-27 updated on the 8 front ends of the test site.

---

## 5. ISS-0272 point 4: when a problem is marked at collection, GR Issues no longer shows "None" (EPMS.md GR-C-002)

**PRD text** (line 1852, GR-C-002):

> On Collect, the collector's name and the collection notes are recorded on the GR. The per-line conditions entered on the Collection Confirmation page are not stored separately.

**Original situation**:

- The per-line condition chosen at collection (Good / Discrepancy / Damaged) is not stored separately. Since ISS-0185, lines marked with a problem are written into Collection Notes in the format "Line conditions at collection: <item>: Discrepancy — <description>; …".
- Issues in the Value Summary of the GR detail page looked only at the conditions recorded when the GR was created, so when a problem was marked at collection, Issues still showed "None", which looked as if there was no problem.

**What was done** (decided by Cassie, PRD change allowed for this):

- Issues reads from Collection Notes the number of lines marked Discrepancy or Damaged at collection and shows "N line(s) noted at collection" (yellow hint).
- If problems were recorded when the GR was created, it still shows "N line(s)" (red); service GRs still show "Service has issues".
- No database schema change, and no notification or task added (same as ISS-0185: nobody is notified and no task is created).

**Please confirm**: whether to add a sentence at the end of GR-C-002, for example:

> Lines marked other than Good at collection are added to the collection notes, and GR Detail → Issues shows how many were noted at collection.

- Status: committed `602795c8` (proc-batch28), 2026-11-30, on the test site.

---

## 6. ISS-0270 / ISS-0276: approval progress, step names and Audit History of deposit agreements (EPMS.md AGR-090 – AGR-095)

**PRD text**:

- AGR-094 (line 2481): after Finance returns a deposit refund, the refund PA is `rejected` and the reason is written into notes; it does not say how the approval progress is shown.
- AGR-092 / AGR-093 (lines 2479–2480): the flow of the deposit PA, the refund PA and Confirm Deposit Refund; step names are not given.
- AGR-095 (line 2482): the Deposit card of the agreement lists the deposit PA and the refund records.
- AGR-090 (line 2477), AGR-051 (line 2464): the attachments of a deposit agreement are the deposit proof; it does not say whether removing an attachment needs a confirmation or whether it is written to Audit History.

**What was done** (step names and confirmation scope decided by Cassie):

1. A deposit refund PA, in any status, shows only its own three steps in the approval progress: PA Created & Submitted → Finance BP Confirmation → Deposit Refund Confirmed (no payment); the normal PA approval chain is no longer drawn. When it is returned, the Finance BP Confirmation step shows "Returned by Finance", who returned it, the time and the reason; the History tab records Refund Returned / Refund Confirmed.
2. Step names: the last step of the refund PA was "Prepayment Reconciled (no payment)" and is now "Deposit Refund Confirmed (no payment)"; the settlement step of the deposit PA was "Prepayment Settlement" and is now "Deposit Settled". Normal prepayments are unchanged.
3. The status on the Deposit card uses the system's standard wording ("Processed"; it was lower-case "processed").
4. Removing an attachment of a deposit agreement first shows a confirmation dialog; Audit History records attachment added, attachment removed and deposit PA created. Other agreement types are unchanged (in EPMS, removing a PR / PO / PA / GR attachment does not ask for confirmation).
5. No database schema change; records are written to the existing approval record table and do not affect any approval status.

**Please confirm**: whether to add to the PRD, for example:

- At the end of AGR-094:
  > A deposit refund PA shows its own steps (PA Created & Submitted → Finance BP Confirmation → Deposit Refund Confirmed (no payment)), never the PA approval chain; a Return and a confirmation are recorded with who, when and why.
- AGR-092 / AGR-093:
  > The deposit PA's settlement step is "Deposit Settled".
- At the end of AGR-090:
  > Removing an attachment of a deposit agreement asks for confirmation; adding and removing attachments and creating the deposit PA are recorded in the agreement's Audit History.

**Existing contradiction in the PRD (not caused by this change)**: §3.15.6 (line 2259) says a PA has no separate rejected status, while AGR-094 says a returned refund PA is rejected. Already listed in section 5, item 3 (ISS-0078 / 0270 point 2).

- Status: committed `602795c8` (proc-batch28), 2026-11-30, on the test site.

---

## 7. ISS-0296 / ISS-0301: partial failure and error messages in user import (PORTAL.md USR-004, USR-005)

**PRD text**:

- USR-004 (line 460): "CSV import … reports created / updated / per-row errors."
- USR-005 (line 461): From ERP import; it does not say what happens to the other items when one fails, nor how errors are worded.

**What was done (the PRD does not cover this; this is a new decision)**:

- Import and From ERP both save each row / each item on its own: a failed one gets its own error, the others are saved as normal; every item returned as "created" really exists; a failed one does not take a post.
- The error reason says in short words which field and which rule, for example "E-mail is longer than 255 characters"; database details go only to the server log, not into the response (ISS-0301).
- An exported file can be imported back as it is: rows that keep the user's current primary role are accepted (including Director / Supervisor). A new assignment of Director / Supervisor is still refused, waiting for the decision in section 6, item 5.

**Please confirm**: whether to add a sentence at the end of USR-005, for example:

> Each person is saved on their own: one that cannot be saved is listed with a short reason, and the others are imported.

- Status: committed `76f5c4ec` (proc-batch29), 2026-11-30, on the test site.

---

## 8. ISS-0272 (task titles) / ISS-0308: one wording and a length limit for EPMS task titles (EPMS.md §3.7.1, INV-3WM-005, FRT-017)

**PRD text**:

- INV-3WM-005 (line 1984): the resolve_exception task is "retitled "Awaiting credit note — INV-…"" (only the first word capitalised).
- FRT-017 (line 2616): when courier invoice matching is assigned, the assignee gets a *Match Invoice* task ("Match courier invoice … to shipments").
- The task table in §3.7.1 (lines 1177–1201) lists the name of each task type, but does not define how titles are written; the PRD also does not say what happens when a title is too long.

**Original situation**: task titles in the task box used mixed capitalisation and separators (the extra point added to ISS-0272). When a document title was close to 255 characters, the task title went over the field length and creating the document failed with a 500 error (ISS-0308; for example New GR failed when the GR title was longer than 220 characters).

**What was done** (option A, decided by Cassie):

- Tasks created only by EPMS now all follow: "label (each word capitalised) — document number"; those that already carried extra content (document title, agreement number, billing period, NC reason) add " — extra". For example "Awaiting Credit Note — INV-2026-0899", "Match Invoice — INV-2026-0802", "Match Courier Invoice — INV-…", "Collect Goods — GR-… — <GR title>".
- For the kinds that the approval service also creates (Create PO, Place Order, Create Prepayment PA, Approve / Revise), when EPMS creates them it keeps the approval service's original wording, so the two wordings are never mixed within one group. The approval service itself was not changed.
- Every task title created by EPMS is at most 255 characters: when too long, the document-title part is shortened and ends with "…", while the label and document number stay complete; the document's own title is not changed.
- Existing tasks keep their old titles; grouping is not affected.

**Please confirm**:

- INV-3WM-005 changed to retitled "Awaiting Credit Note — INV-…";
- FRT-017 changed to ("Match Courier Invoice — INV-…");
- INV-MATCH-009 (line 1948, optional): add "Re-match Invoice — INV-…";
- whether to add a rule to §3.7.1, for example:
  > EPMS-only task types follow one title pattern: the task's label in Title Case, " — ", the document number, then " — " and any extra context (document title, agreement number, billing period, NC sync reason). Task types the approval engine also writes keep the engine's wording. Every title fits the 255-character field: when too long, the document-title part is shortened and ends with "…".
- Should the approval service titles (Approve PR: …, Create PO: …, Process Payment: … etc.) also change to the same wording later? They also have no length limit; when a PR / PO / PA title is longer than about 220 characters, submit or approval can still fail (the remaining part of ISS-0308).

- Status: committed `602795c8` (proc-batch28), 2026-11-30, on the test site.

---

## 9. ISS-0297: when the tracking number on a courier invoice line is changed, the line is matched again by the new number (EPMS.md FRT-006, FRT-007)

**PRD text**:

- FRT-006 (line 2606): a shipment line matches the pending shipment whose number equals any parcel number of the line; Auto-match "never changes a line set by hand".
- FRT-007 (line 2607): "On an unfinalised invoice each line's cost center, amount, tax, tracking numbers and the shipment a pickup follows can be changed; a change marks the line as set by hand."

**Original problem** (found in testing on 2026-11-30, reported under ISS-0297):

- After the tracking number of a line was changed, the line stayed linked to the shipment of the old number, with the old shipment's cost center; Re-run auto-match did not change it (it counted as set by hand).
- After Finalize, the old shipment was marked billed and the freight was charged to the old shipment's department, while the shipment of the new number stayed pending forever, with no hint on the page.
- The PRD does not say what happens to the previously linked shipment after the number is changed.

**What was done** (decided by Cassie, 2026-11-30):

- When the tracking number of a shipment line or adjustment line changes (the set of parcel numbers changes), the line is matched once again by the new number, with exactly the same rules as Auto-match (the same code): matches a pending shipment → linked to it, using its cost center; already billed on another invoice → Billed before, needs confirmation; project shipment → project freight cost center, needs confirmation; adjustment lines follow the shipment; no match → Not registered, a cost center must be chosen. The original shipment stays pending.
- If the shipment of the new number is already taken by another line of the same invoice → saving is refused, with a message naming the line number (same rule as ISS-0294).
- If in the same request a shipment was linked by hand (Registered under another number…) or a cost center was chosen, the person's choice wins.
- If only upper/lower case or spaces change and the number is really the same → nothing changes.
- When the shipment or cost center changes, the page shows a hint on that line (for example "Cost center changed from QA Lab to Sales. Choose another one if needed."); a cost center chosen by hand is never replaced silently.
- Difference from FRT-007: after the number is changed, the line's status is the result of the new match (Matched / Billed before / Not registered etc.), not "set by hand". This way the Billed before and project shipment confirmations are not skipped.
- A number that belongs to a voided shipment (ISS-0297 point 1) is still treated as Not registered, waiting for the decision in section 6, item 9.

**Please confirm**: whether to add a sentence at the end of FRT-007, for example:

> Changing the tracking numbers of a shipment or adjustment line matches it again by its new numbers (as Auto-match, FRT-006); the page says when that changes the line's shipment or cost center.

- Status: committed `0d235b67` (proc-batch30), 2026-11-30, on the test site.

---

## 10. ISS-0273: first step of the PO timeline and Finance BP Confirmation of settlement PAs show names (EPMS.md line 491)

**PRD text**: only the PR approval timeline says "completed steps show the approver's name, the current step shows who it is waiting for" (line 491). The PRD says nothing about the PO and PA timelines.

**Original situation**:

- The first step of the PO timeline only showed "Procurement Officer", not who created it. This was changed on 2026-07-21 following a product decision at that time (commit 886a002a, reason: "imported POs have no reliable creator").
- The waiting "Finance BP Confirmation" step of zero-cash settlement PAs and deposit refund PAs did not show a name, while all other waiting steps show the people in that post (ISS-0085).

**What was done** (product owner decided on 2026-11-18 to do it, ISS-0273):

- First step of the PO timeline: a PO created in EPMS shows "Procurement Officer — <creator>"; a PO synced from NC shows "NC import"; historical POs imported from the old PMS system still show only the role, because their creator was inferred at import time and is not reliable (test site: 624 created in EPMS, 450 synced from NC, 6147 imported from PMS).
- Waiting "Finance BP Confirmation" of zero-cash settlement PAs and deposit refund PAs: shows the Finance BP names, written the same way as other waiting steps (one person: the name; several: the first three plus "+N"; during delegation: "(delegated: …)").
- No database schema change.

**Please confirm**:

- The July rule "PO first step shows only the role" is replaced by the 2026-11-18 decision; whether to add a sentence to the PRD, for example in the PO detail / timeline part:
  > The PO timeline's first step names who created the PO ("Procurement Officer — <name>"); a PO mirrored from NC reads "NC import"; a PO from the PMS history import shows the role only.
- And add: a waiting Finance BP Confirmation (settlement / deposit refund) shows who it is waiting for, like other waiting steps.

- Status: committed `0d235b67` (proc-batch30), 2026-11-30, on the test site.

---

## 11. ISS-0121: a service GR can also be rejected in Pending Acknowledgement (EPMS.md GR-S-005)

**PRD text**:

- GR-S-005: a service GR can be rejected with a reason only in `collection_pending` (after acknowledge); after rejection the status is rejected, the GR's tasks are closed, and the Procurement Officer is not notified.
- GR-S-009: a service GR is acknowledged and confirmed in one step.

**Original problem**: a service GR is confirmed in one step from Pending Acknowledgement and never reaches `collection_pending`, so Reject Service could never be used. The page had no way to record "the service was not done": Has Issues still confirms it and counts it on the PO quantity, and the invoice can still be matched and paid; Cancel GR voids the record, and it is not visible that the owner rejected it. This conflict was already listed in section 5, item 3 (2).

**What was done** (product owner decided on 2026-11-18, Cassie agreed on 2026-11-30 to change it):

- A service GR can be rejected with Reject Service in `pending_ack` or `collection_pending`, no matter who created the GR; a reason is required.
- After rejection the status is rejected and the tasks are closed; the PO received quantity does not increase (a service GR in these two statuses is not counted yet anyway); a rejected GR does not count as receipt proof for three-way matching, so an invoice cannot be matched and paid against it (the system already treated rejected GRs this way).
- If the vendor redoes the work, a new service GR is created.
- Goods GRs and confirmed service GRs cannot be rejected, as before.
- No database schema change.

**Please confirm**:

- whether to change GR-S-005 to, for example:
  > A service GR can be rejected with notes (required) while it awaits confirmation (`pending_ack` or `collection_pending`), whoever created it. Reject sets status rejected, closes the GR's tasks and counts nothing on the PO; the vendor's redo is recorded as a new service GR. No notification is sent to the Procurement Officer.
- and add a sentence to INV-3WM-006: a rejected (or cancelled) GR does not count as receipt proof.
- The PRD is inconsistent about whether a service GR goes through acknowledge (section 5, item 3 (2)); this can be sorted out at the same time.

- Status: committed `c9dda652` (proc-batch31), 2026-11-30, on the test site.

---

## 12. ISS-0322: Evidence in the Agreement Receipts list moved under Status, no longer sortable on its own (EPMS.md AGR-052)

**PRD text**:

- AGR-052: The Agreements and Agreement Receipts lists sort by any column on the server (UI-SORT-004).

**Original problem**: the Agreement Receipts list has 11 columns; on the common desktop screen (1920, 125% scaling) it was wider than the card, and Approve / Reject / Remove / Open on the right were cut off and could not be clicked (ISS-0322).

**What was done** (decided by Cassie, 2026-12-03):

- List tables follow a common layout rule: no sideways scrolling on a 1920 (125%) desktop screen; one-line headers; 12px left/right cell padding (was 16px); long text (such as the vendor name on a receipt) at most two lines, with the full text shown on mouse hover; in a narrower window the table scrolls sideways inside the card and the action column stays pinned on the right. This rule lives in the shared table component (Table fit), and the PR and PO lists use it too.
- Even so, Receipts was still slightly too wide, so Evidence ("No photo" or the number of attachments) was moved to a line under the Status badge and no longer has its own column.
- Result: Evidence no longer has its own sort button (the back end still supports sorting by attachment_count, it is just no longer offered on the page). All other columns can still be sorted.

**Please confirm**:

- whether to accept that the Agreement Receipts list does not sort by Evidence. If yes, a sentence can be added after AGR-052, for example:
  > The receipt's photo / proof indicator is shown under its status and is not a separate sortable column.
- If not, another way is needed (for example restoring Evidence as its own column, and the table would scroll sideways slightly on the common screen).

- Status: committed `f2726f1d` (proc-batch32), 2026-12-03; ISS-0322 set to To verify.

---

## 13. ISS-0322: a common layout rule for list tables, please add it to §3.20 UI Conventions (new rule, not in the PRD)

**PRD text**: §3.20 UI Conventions defines tabs, date format, buttons (UI-BTN-001) and header sorting (UI-SORT-001…007); it does not say what happens when a list table does not fit.

**Original problem**: lists with many columns were wider than the card on the common screen. Some cards simply cut off the part that did not fit, and the action buttons on the right could not be clicked (Agreement Receipts, ISS-0322); in a narrower window the PA, GR, Invoices and other lists were cut off the same way and could not be scrolled.

**What was done** (decided by Cassie, 2026-12-03): a common rule built into the shared table component (Table fit); every list is laid out by it:

- On a desktop screen 1920 wide at 125% scaling, all columns of a list are fully visible without sideways scrolling.
- Headers take one line only; cells have 12px left/right padding; font size unchanged.
- Long text (vendor names, titles etc.) shows at most two lines, the rest as "…", with the full text on mouse hover; it is no longer cut to one line.
- In a narrower window the table scrolls sideways inside the card instead of being cut off; the column with action buttons (View, Open, Approve etc.) is pinned on the right with a vertical separator line on its left, so the buttons are always reachable while scrolling. When the whole table fits, the column is not pinned and has no line (decided by Cassie: otherwise at full screen there would be a large empty gap before the line).
- When things do not fit, closely related information can share one cell (for example Receipts puts the photo indicator under the status, see item 12).

**Please confirm**: whether to add a group of rules to §3.20, for example:

> **UI-TBL-001** — A list shows every column without sideways scrolling at the standard desktop width (1920 px at 125 % zoom): headers on one line, cells 12 px apart on each side, unchanged font sizes. Long values (vendor names, titles) wrap to at most two lines and show the full text on hover; they are not cut to one line.
> **UI-TBL-002** — On a narrower window the table scrolls sideways inside its card instead of being cut off. The action column (View, Open, Approve and similar) stays pinned on the right, separated by a thin line, so its buttons are always reachable. While the whole table fits, the action column is not pinned and shows no line. When the action column holds two or more buttons, they sit side by side while the table fits and stack one above the other while it scrolls, so the pinned column takes as little of a narrow window as it can.

- Addition (2026-12-03, committed `337b5b2e`, on the test site): when the action column has two or more buttons, they sit side by side when everything fits at full screen; when the table has to scroll sideways (the line appears) they automatically stack vertically, so the pinned column gets narrower and more content is visible on the left (for example the Unmatched Queue of Invoices: action column shrinks from 441px to 169px). Built into the shared table component (TableActions); Unmatched Queue, Freight Shipments and Vendor Credits use it. A matching English sentence was added at the end of UI-TBL-002.

- Status: committed (proc-batch32), 2026-12-03, ISS-0322 set to To verify:
  - `f2726f1d`: shared table component (including "the line appears only when sideways scrolling is needed"); Agreement Receipts, PR, PO, PA, GR, Invoices (4 tabs), Budget Plans, Agreements lists.
  - `aeb1cb48`: Freight (Shipments and Carriers tabs), Vendors, Parts Catalog lists.
  - `b621c51a`: Projects and Vendor Credits lists; the invoice tables on the Direct PA and Freight PA create pages (in a narrow window Tax / Total used to be cut off; now they scroll sideways inside the card).
  - `337b5b2e` (2026-12-03): TableActions added to the shared table component; used by Unmatched Queue, Freight Shipments, Vendor Credits; the tables on the 9 role home pages changed to the same template.
  - All the lists above were measured at 1536 wide (1920 at 125% scaling): all fit with no sideways scrolling; in a narrow window they scroll sideways with the action column pinned on the right.
  - Tables on each role's home page (Dashboard): changed to the same template on 2026-12-03, committed `337b5b2e`, on the test site. The Portal Staff list is left to the Portal session; Portal Access Control is not changed (decided by Cassie).

---

## 14. ISS-0177: Return / Reject on the Dashboard first open a confirmation dialog, reason required (EPMS.md DSH-006, not in the PRD)

**PRD text**:

- DSH-006 (line 1211): Dashboard Pending Approvals "Approve / Return / Reject" inline action buttons must work for all document types (PR, PO, PA). Clicking a button dispatches the action to the correct API endpoint based on `doc_type`; the dashboard refreshes on success.

**Original problem**: clicking Return or Reject on the home page "Pending Approvals" card returned / rejected the document at once, with no confirmation and nowhere to write a reason; the comment in the approval history was empty, and the requester could not see why it was returned (ISS-0177). The same action on the PR / PO / PA detail page opens a dialog with a required reason.

**What was done** (decided by Cassie, 2026-12-03): Return / Reject on the home page work the same as on the detail page: a dialog opens first, a reason is required (Return asks for "Revision instructions", Reject for "Reason for rejection"), the action is submitted only after confirming, and the reason is written to the approval history. Approve is unchanged and still approves with one click.

**Please confirm**: whether to add a sentence after DSH-006, for example:

> Return and Reject on the dashboard open the same dialog as on the document's detail page: nothing happens on the first click, and a reason is required and saved to the approval history. Approve acts at once.

- Status: committed `c6f25ba4`, 2026-12-03, on the test site.

---

## 15. ISS-0236: PO Date on the PO PDF is fixed and does not change when the PDF is generated (EPMS.md §3.12 PDF content; the PRD does not say which date)

**PRD text**:

- §3.12 PO PDF (line 792): Content: meta grid (vendor, PO number, **PO date**, delivery date, delivery address, currency), …

**Original problem**: the PO Date on the PDF was the day the PDF was generated (`pdf_po.py` took "today"), so every time sign-off completed or Regenerate PDF was clicked the date changed, and it did not match Created in the PO list (ISS-0236: PO-055-2610-01 was created on 2026-10-29, the PDF said 2026-11-06).

**What was done** (decided by Cassie, 2026-12-04): PO Date is fixed to the date the PO was approved; if there is no approval date (for example an NC-mirrored PO), NC's order date is used; failing that, the creation date. Regenerating the PDF does not change the PO Date; the generation time appears only in the footer "Generated …".

**Please confirm**: whether to add a sentence after line 792, for example:

> PO date is the date the PO was approved (for an NC-mirrored PO, NC's order date; failing both, the creation date), in plant time. It does not change when the PDF is regenerated; the generation time is shown only in the footer.

- Status: committed `c19a34db`, 2026-12-04, on the test site.

---

## 16. ISS-0235: the approval timeline of an NC PO shows the Sign-off steps, and Sign-off actions go into History (EPMS.md NC-001, §3.12.8, not in the PRD)

**PRD text**:

- NC-001 (line 1662): A mirrored PO cannot be edited through the normal PO edit, **submitted to the PO approval workflow** or placed with a vendor. …
- §3.12.8 (line 1693): NC's own PO approval chain is off. … Sign-off is a separate workflow (action key `posign`) on the same PO. It has its own status … and never changes the PO's own status.
- The PRD does not say what the Approval Timeline on the NC PO detail page shows, nor whether Sign-off actions go into the PO's History.

**Original problem**: an NC PO does not go through the PO approval chain, but the Approval Timeline on the right of the detail page still showed two grey "not reached" steps, Procurement Manager and GM/OPM, even after sign-off was completed, so it looked as if it was still waiting for approval; the History tab showed "No history yet", and Sign-off submit, return and sign could only be seen in the Sign-off area (ISS-0235, PO-055-2610-01, PO-057-2610-01).

**What was done** (decided by Cassie, 2026-12-04): the Approval Timeline of an NC PO no longer shows the PO approval chain steps; it shows the two Sign-off steps (Purchasing Manager initials, Operations Manager signs) and their status; every Sign-off action (submit, sign, return, cancel) is also written to the PO's History.

**Please confirm**: whether to add a sentence to §3.12.8, for example:

> On an NC-mirrored PO the Approval Timeline shows the sign-off steps (Purchasing Manager initials, Operations Manager signs) instead of the PO approval chain, and every sign-off action (submit, sign, return, cancel) is also listed in the PO's History.

- Status: committed `c30d64ee`, 2026-12-04, on the test site.

---

## 17. ISS-0231: Save Draft and attachments added to New PA; Notes used instead of "Payment reference / memo" (EPMS.md §3.15.2)

**PRD text**:

- §3.15.2 Charge breakdown (lines 2107–2108) lists "Payment reference / memo" and "Attachments".
- Line 2090: a draft may be saved without one (an invoice); line 2150: "Save Draft" — PATCH the PA and navigate back to the detail page.

**Original problem**: the New PA page had only Notes and Submit Payment Application; no Payment reference / memo, no attachments, and no way to save a draft. The edit page after Recall, on the other hand, had attachments, Save Draft and Save & Resubmit (ISS-0231, PA-20261105-0001).

**What was done** (decided by Cassie, 2026-12-04):

- As in the PRD: New PA gets **Save as Draft** and **attachment upload**, the same as the edit page (these two points need no PRD change).
- One difference from the PRD: **no separate "Payment reference / memo" field is added**; the existing Notes is used instead (the edit page also has only Notes).

**Please confirm**: whether to change "Payment reference / memo" on line 2107 to, for example:

> Notes (payment reference / memo)

- Status: committed `62336d6e`, 2026-12-04, on the test site.

---

## 18. ISS-0239: the person who records a vendor credit cannot approve their own credit (EPMS.md VC-004, not in the PRD)

**PRD text**:

- VC-004 (line 2508): New credits are `pending_review`. Holders of *Manage Vendor Credits* (`epms.vendor_credit.manage`) approve (→ `available`) or reject with a reason (→ `void`); …
- For comparison: PAY-003 already does not allow the creator of a PA to execute the payment of that PA.

**Original problem**: the same person could record a credit and then approve it. VC-20261106-0001 (ULINE, CA$33.90) was recorded by TEST AP and approved by TEST AP on the same day, and was then deducted from PA-20261106-0001 at payment (ISS-0239). A credit directly reduces the amount actually paid.

**What was done** (decided by Cassie, 2026-12-04): the person who recorded a credit cannot Approve it; another person with the Manage Vendor Credits permission must approve it; System Admin is not limited by this. Reject is not limited.

**Please confirm**: whether to add a sentence to VC-004, for example:

> The person who recorded a credit cannot approve it (System Admin excepted); another holder of Manage Vendor Credits must review it, as PAY-003 does for payments.

- Status: committed `65192c93`, 2026-12-07, on the test site. The recorder does not see Approve on the detail page (it shows "You recorded this credit — another person approves it."), and the server also refuses (403); another holder (such as Finance BP) can approve. Credits created by uploading a credit note follow the same rule; credits imported from QBO are available at once and are not affected.

---

## 19. ISS-0228 / ISS-0245: only the creator can submit a draft, System Admin excepted (EPMS.md §3.3.3 line 666)

**PRD text**:

- §3.3.3 line 666: `submit` — Who: **Creator** — draft, returned → submitted.
- In the same table, `recall` (line 670) is "Creator, System Admin", and `cancel` (line 671) is "Creator, System Admin, or current approver".

**Original problem**:

- ISS-0228: the Owner of an agreement could edit and submit an agreement draft created by someone else (AGR-202611-0006, AGR-202611-0002, created by TEST Procurement, submitted by TEST Requester).
- ISS-0245: a department manager could submit a PA draft created by a requester, and after submission the first approval step fell to the manager himself; on the page, History said the department manager submitted it, while Approval Progress said the requester submitted it at the time the draft was created (PA-20261110-0001 / 0003 / 0004).

**What was done** (decided by Cassie, 2026-12-04): drafts and returned documents can be submitted only by their creator, **System Admin excepted** (as for recall and cancel: System Admin is the highest permission and many rules make an exception for it). Other people do not see the submit button, and the server also refuses. The only difference from the PRD is "System Admin can also submit"; the "creator only" part was changed to follow the PRD.

**Please confirm**: whether to change Who for `submit` on line 666 to:

> Creator, System Admin

- Status: committed `65192c93`, 2026-12-07, on the test site. Only agreements and PAs were changed. PR and PO are not changed (decided by Cassie, 2026-12-07: the test site has no records of anyone submitting a PR/PO on someone else's behalf, so it is not needed); if PRD line 666 is changed to "Creator, System Admin", note that PR/PO currently still allow other people who can edit them to submit. Also, in the PA Approval Progress: when the submitter is not the creator (data left from before), it is split into two rows, "PA Created — <creator>" and "Submitted — <submitter>"; if it was resubmitted after a return, the second row says "Resubmitted" (decided by Cassie). The PRD does not cover this; for reference.

---

## 20. ISS-0092: when a GR is marked Discrepancy, the Report Goods Damage task is not closed (EPMS.md GR-C-003 and GR-P-004 disagree)

**PRD text**:

- GR-C-003 (line 1853): A `collected` GR can be flagged `discrepancy`. This closes the GR's open tasks but creates no new task.
- GR-P-004 (line 1750): the `gr_damage_report` task … closes when someone … records the outcome on the GR with **Record Vendor Resolution** … or when the GR is cancelled.

**Original problem**: the two rules contradict each other. The system follows GR-P-004 (after marking Discrepancy the damage task stays open), but the confirmation dialog said "all tasks will be closed".

**What was done** (decided by Cassie, 2026-12-07): keep the current system behaviour: the damage task stays open until the vendor's return or credit is recorded; only the confirmation dialog text is changed: "Its other open tasks will be closed. An open Report Goods Damage task stays open until the vendor's return or credit is recorded."

**Please confirm**: whether to add a sentence to GR-C-003, for example:

> … closes the GR's open tasks except an open `gr_damage_report` task, which stays until the vendor resolution is recorded (GR-P-004).

- Status: committed `af1a8ed5`, 2026-12-07, on the test site.

---

## 21. ISS-0258: in the document chain, a settlement / balance PA shows which prepayment it belongs to (EPMS.md §3.12.4, PA-017, not in the PRD)

**PRD text**:

- PA-017 (line 2140): In the document chain the PA is nested under its source invoice.
- §3.12.4 (from line 1557): only covers the Invoice → PA relation; it does not say how the link between a prepayment PA and a settlement PA is shown.

**Original problem**: in a PO's document chain, it was not possible to see which settlement PA belongs to which prepayment PA.

**What was done** (decided by Cassie, 2026-12-07): the page structure is unchanged; the description of a settlement / balance PA row reads "<amount> · Settlement of PA-xxxx" (or "Balance of PA-xxxx"), and a prepayment PA reads "<amount> · Prepayment". The description is at most two lines, and the PA number is never split across lines.

**Please confirm**: whether to add a sentence to §3.12.4 or PA-017, for example:

> A settlement or balance PA shows in its chain row which prepayment PA it settles.

- Status: committed `af1a8ed5`, 2026-12-07, on the test site.

---

## 22. ISS-0190 point 4: on re-matching, GR links are cleared together with the PO (EPMS.md INV-EDIT-004)

**PRD text**:

- INV-EDIT-004 (line 2037): … If the existing allocations no longer sum to the edited pre-tax amount, they are cleared and the invoice returns to `unmatched` … (it only says the allocations are cleared, not what happens to the GR links)

**Original problem**: after the invoice returned to Unmatched, the PO allocations were cleared but the GR links (GR number, GR amount) stayed, so the page showed a GR that was no longer related.

**What was done** (decided by Cassie, 2026-12-07): as with Unmatch PO, the GR links are cleared together with the PO.

**Please confirm**: whether to add "and the GR links are cleared with them" after this sentence in INV-EDIT-004.

- Status: committed `af1a8ed5`, 2026-12-07, on the test site (covered by an automated test; not tested by hand on the page, decided by Cassie).

---

## 23. ISS-0174: New / Edit PA warns when an unmatched invoice is selected (EPMS.md §3.15.2, not in the PRD)

**PRD text**:

- The Receipt condition in §3.15.2 (from line 2081): Each PO has a three-way matched invoice, or an authorised override.
- The PRD does not say whether the PA form should warn when an invoice in Unmatched or Exception status is selected.

**Original problem**: an invoice that was not matched yet (or in Exception, possibly waiting for a vendor credit) could be put into a PA with no hint at all on the form.

**What was done** (decided by Cassie, 2026-12-07): warn only, do not block. When such an invoice is ticked, a yellow hint appears on the form: "This invoice is not matched yet: INV-x (Exception). An Exception invoice may be waiting for a vendor credit note. Check with AP before paying it." The hint disappears when it is unticked.

**Please confirm**: whether to add a sentence to §3.15.2, for example:

> When a selected invoice is `unmatched` or `exception`, the form shows a warning (not a block) asking the user to check with AP.

- Status: committed `af1a8ed5`, 2026-12-07, on the test site.

---

## 24. ISS-0173: users without AP rights can only choose their own POs and their department's POs when matching invoices (EPMS.md INV-MATCH-002)

**PRD text**:

- INV-MATCH-002 (line 1941): … allocated to a PO line (or PO header) on one or more POs of the **same vendor** in status `issued`, `approved`, `partially_received`, `fully_received` or `nc_milk` … (limited only to the same vendor, not to whose PO it is)

**Original problem**: a person assigned to match an invoice (for example a requester) could see and match all POs of the same vendor, including those of other departments. Test site data: of 201 assigned matchings, 74% were the person's own PR/PO, 20% were requesters of the same department, 6% were other departments.

**What was done** (decided by Cassie, 2026-12-07, option C): AP is unchanged; for everyone else, matching lists only their own POs and their department's POs (their department = the PR's cost center belongs to the department, or the PR creator is a member of the department), and the server applies the same check when the match is submitted. The person who uploads the invoice follows the same rule. Agreement candidates are unchanged.

**Please confirm**: whether to add a sentence to INV-MATCH-002, for example:

> A user without AP rights sees and may allocate to only their own POs and their department's POs; AP sees all.

- Status: committed `992b69f9`, 2026-12-07, on the test site. Role retest passed: on INV-2026-0901 (ULINE) TEST Requester sees only 28 POs (their own and E-COM's), TEST AP sees all 103. Only people whose roles are all of the "see only own or own department's documents" kind (Requester / Dept Manager / Dept Admin) are limited; people with a role that can see all POs (procurement, warehouse, finance, HR etc.) are unchanged. POs already linked to this invoice always stay in the list.

---

## 25. Document numbers are never re-used: PR / GR / PA / AGR the same as PO and invoices (EPMS.md PR-006, GR-P-005, line 2245, AGR-001; related ISS-0332, OA's ISS-0328)

**PRD text**:

- PO (line 1604): … highest existing sequence … plus one … **Numbers freed by deletion are not re-used.**
- Invoice INV-005 (line 1925): A number is never issued twice — not even after its invoice is deleted …
- PR (line 508), GR-P-005 (line 1751), PA (line 2245): only say "highest number of the day + 1", not whether a number can be used again after deletion.
- AGR-001 (line 2413): only gives the format.

**Current situation** (read-only check of the code and the test database on 2026-12-07; no documents created or deleted):

- Invoices use `next_number_never_reused` (document_counters remembers the highest number issued), so numbers are not re-used.
- PR, PO, GR, PA and AGR all use `next_number` (current highest number + 1). As long as the one permanently deleted in Portal → Data Maintenance is the latest of the day (for PO: the latest of the month for the same vendor), the next new document gets the same number. Cancelled documents stay in the system, so their numbers are not used again; normal pages have no delete button either, so this happens only when an admin deletes data.
- The test database deletion log shows it really happened: PO once (PO-400-2609-11, 2026-09-21, reported as ISS-0332), GR once, PA 3 times.

**Decided by Cassie** (2026-12-07): no document number may ever be re-used. Reason: an old number may already appear in e-mails, PDFs, NC, approval records and other people's notes; if it is re-used, the same number points to a different document, which easily leads to looking up or paying the wrong one. Invoices already had problems because of this before (the origin of INV-005).

**Please confirm**: whether to make this a general rule, for example by adding a sentence to §3.20 UI Conventions or to the numbering description:

> A document number, once issued, is never issued again — not even after the document is permanently deleted in Data Maintenance. Cancelled documents keep their numbers.

and change PR-006, GR-P-005, line 2245 (PA) and AGR-001 to refer to it. In code, all these document types can switch to `next_number_never_reused` (already used by invoices).

- Status (updated 2026-12-08): **code changed according to the rule decided by Cassie**, dev/cassie commit `9408bd6f` (committed only, not pushed, not released). New shared package `packages/numbering`: EPMS (PR, PO, PO renumbering on vendor change, GR, PA, freight PA, AGR, INV), Finance (AP, AR, RCP, BP, VC, JV) and OA (expense claims, the retired direct PA) all use the same numbering function; the separate `_numbering.py` copies in the three services were deleted. Finance gets a new empty table `finance_number_counters` (migration 0045), not back-filled (decided by Cassie: numbers deleted before the fix are not traced back). For release: rebuild the images of the three services with the new Dockerfiles, and run Finance migration 0045 on the production database. All three test suites were compared with the pre-change baseline, no new failures; on the test site, "create → permanently delete → create again" for a PR and an OA expense claim both got the next number, with no re-use. The PRD wording still needs your confirmation ("Please confirm" above).
- Earlier status (2026-12-07): recorded only, no code change. PO reported as ISS-0332; PR, GR, PA, AGR reported as ISS-0333 (requirement, 2026-12-07). Any later fix only covers numbers after the fix; numbers deleted before the fix are not traced back (decided by Cassie). OA reported as ISS-0328 (OA.md already says numbers are not re-used). Finance reported as ISS-0334 (requirement, 2026-12-07): BP-, AP-, AR-, RCP-, VC- and UniOps-generated JV numbers are also "highest number + 1", and FIN-PER-02 likewise only says "highest number + 1"; once the rule is confirmed, FINANCE.md needs changing too. Also: FIN-JV-05 states that UniOps vouchers share JV numbers with NC, so NC may later use the same number for a different voucher; please consider this point separately. Other modules (VMS, Booking, Inventory, Budget, Portal) have no such running numbers; MRP run numbers are built from "month-day-hour", so the risk is very small.

---

## 26. ISS-0346: Confirm Settlement and receipt Approve take effect on click, with no confirmation dialog (EPMS.md PP-013, AGR-093, AGR-031, not in the PRD)

**PRD text**:

- PP-013 (line 2232): … a *confirm_settlement* task goes to the Finance BP pool and the reconciliation completes on confirmation … It does not say whether the button asks for confirmation first, nor whether it can be undone after confirming.
- AGR-093 (line 2480): Record Refund creates a zero-amount settlement PA and a *Confirm Deposit Refund* task (also confirm_settlement).
- AGR-031 (line 2447): AP approves (→ `open`) or rejects. It does not say whether confirmation is needed.
- §3.20 UI-BTN-001 only says a button cannot be clicked again while its request is in progress.

**Current situation** (read-only check of the code on 2026-12-08; no buttons clicked):

- **Confirm Settlement** on the PA detail page (zero-amount settlement PA): submits at once on click, with no confirmation dialog; the code also gives no reason for not confirming.
- **Approve** on receipts (detail page and list): takes effect at once on click. A code comment says this is on purpose: it is a frequent action, and after approval the receipt returns to open and can still be edited or voided. **Reject** cannot be undone, so it asks for confirmation first (ISS-0115).

**Please confirm 1**: should Confirm Settlement ask for confirmation first? If yes, suggested sentence for PP-013:

> Confirm Settlement asks for confirmation first, showing the PA number and the variance being settled.

**Please confirm 2**: is receipt Approve without confirmation the intended design? If yes, suggest writing it into AGR-031 so it is not reported as a problem again:

> Approve takes effect at once (the receipt returns to `open` and can still be edited or voided); Reject asks for confirmation first.

- Earlier status: reported as ISS-0346 (question) on 2026-12-08. Recorded only, no code change.

- Status (updated 2026-12-09): **decided by Cassie**: Confirm Settlement asks for confirmation first; receipt Approve does not. Code changed, dev/cassie commit `f7735f60` (committed only, not pushed, not released): Confirm Settlement on the PA detail page and Confirm Refund Received for deposit refunds (the same confirm_settlement action) now first open the Shell confirmation dialog, which gives the PA number and explains that no payment is made, and that on confirmation the reconciliation completes, the invoice is marked paid and the prepayment is settled; Cancel or Esc does nothing, and if confirmation fails the error message is shown in the dialog. Receipt Approve is unchanged. Please add the English sentence of "Please confirm 1" to PP-013 (it also applies to Confirm Deposit Refund in AGR-093), and the sentence of "Please confirm 2" to AGR-031.

---

## 27. ISS-0357: when one invoice is split across two POs, how the tax is split and whether it can be paid in two payments (EPMS.md §3.15.2, PA-012)

**PRD text**:

- §3.15.2 Pre-tax subtotal: … for an invoice split across POs that is this PA's share only …
- §3.15.2 Tax: auto-filled from the selected invoices' tax amounts … It does not say how the tax is split when an invoice is split across several POs.
- PA-012: an invoice can be on only one active PA (settlement PAs of prepayments excepted).

**Current situation** (seen on 2026-12-10 in an isolated test environment, 2 invoices): invoice 565.00 = PO 1's 300.00 + PO 2's 200.00 + tax 65.00. The PA for PO 1 takes all the tax; after paying 365.00, both the invoice and AP show 565.00 paid; a new PA for the remaining 200.00 is refused, so it cannot be paid.

**Proposed rules** (Cassie agrees; the tax split still needs confirmation from Finance):

1. Tax is split in proportion to each PO's pre-tax amount (in the example above, 339.00 and 226.00); when only some lines are taxed, it follows the tax of those lines.
2. The last PA pays the remaining amount, to avoid a one-cent rounding difference.
3. For a split invoice, each PO's share can have its own PA; the same share cannot be paid twice.
4. Until everything is paid, the invoice and AP show Partially Paid.

**Please confirm**: if the rules are agreed, the Tax part of §3.15.2 and PA-012 need to change together. INV-009 also needs changing; today it only says a prepayment becomes partially_paid.

- Status (2026-12-10): reported as ISS-0357 (bug, High). Recorded only, no code change.

---

## 28. ISS-0360: when a requester is the Service/Project Owner of someone else's PR, the PR must show in their PR list (EPMS.md §3.2.3 is inconsistent)

**PRD text**:

- The notes in §1.3 and §3.2.3, and PL-008: the Service/Project Owner of a PR can always see that PR.
- §3.2.3 Filters: a user whose only role is Requester sees neither (their list is always their own PRs).

**Current situation** (seen on 2026-12-10 in an isolated test environment, 2 PRs): the Owner can open the PR from a link, but it is not in the PR list.

**Rule** (decided by Cassie): it must also show in the list.

**Please confirm**: change the Filters sentence in §3.2.3 to agree with PL-008; "Requester (omitted for pure requesters)" in Columns also needs changing, because the list will contain other people's PRs.

- Status (2026-12-10): reported as ISS-0360 (bug, Medium). Recorded only, no code change.

---

## 29. ISS-0370: the Create GR and Receive Goods permissions overlap; keep only Receive Goods (EPMS.md permission table, GR-P-001, PORTAL.md permission table)

**PRD text**:

- EPMS.md permission table: Create GR (`create_gr`), Can create Goods Receipt records.
- GR-P-001: A physical GR can be created against a PO in `issued` or `partially_received` status by a holder of `epms.gr.receive`.
- The EPMS permission list in PORTAL.md has both `create_gr` and `epms.gr.receive` (Receive Goods).

**Current situation** (seen on 2026-12-10 in an isolated test environment, each case tried twice): with Create GR turned off, the user still sees New GR and can create a GR; with Receive Goods turned off, creating a GR is refused (403), but the New GR button is still there.

**Rule** (decided by Cassie): keep only Receive Goods and remove Create GR from the permission table.

**Please confirm**: remove `create_gr` from the EPMS.md permission table and from the PORTAL.md list. Requesters and owners of service / project PRs can still receive against their own POs without Receive Goods (§3.13.3); this does not change.

- Status (2026-12-10): reported as ISS-0370 (bug, Medium). Recorded only, no code change.
