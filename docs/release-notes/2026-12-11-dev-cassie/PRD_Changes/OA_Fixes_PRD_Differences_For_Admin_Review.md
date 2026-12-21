# OA fixes: places that differ from the PRD or that the PRD does not cover, for the administrator to confirm

Last updated: 2026-12-07.

This file lists only the places found while fixing tracker issues this time where the system's behaviour differs from the PRD, or where the PRD says nothing. The PRD text itself has not been changed; whether and how to change it is for you to decide.

- Compared against: OA.md v3.5 (2026-11-11).
- The code is on the server in `/srv/uniops/uniops-cassie`, branch dev/cassie. Committed only, not pushed.
- ISS-0328 in the same batch (expense claim numbers are not reused after a claim is deleted, commit `e01b56df`) matches OA.md line 397 ("numbers are not reused"), so no PRD change is needed and it is not listed here. On release, expense-api database migration 0015 must be run.

---

## 1. ISS-0327 / ISS-0329: expense claims can be Withdrawn (voided); status tabs added to the claim list

**Decided by Cassie (2026-12-07)**:
- An expense claim (EXP / MIL / TRV / custom form) in draft or returned status can be **Withdrawn** (voided) by its creator or a System Admin.
- The button is named Withdraw, the same as for EPMS PR / PO / PA. After withdrawal the status is Cancelled (a final status). The claim, its approval records and attachments are all kept, and the number is not used again.
- There is no "Delete". Delete is still limited to travel applications (TRA); TRA-005 / TRA-006 are unchanged.
- Withdraw is available both on the list row and on the detail page, and asks for confirmation. The list gets an Actions column, the same as the TRA list.
- The claim list gets three status tabs: Returned, Rejected, Cancelled.

The approval engine already supported cancel (draft / returned; by the document owner, the current approver or an admin), and on cancel it closes the open tasks of that document (verified on the test site: after a return, the applicant's "to be revised" task is closed when the claim is withdrawn). So only the button was added; the approval rules were not changed.

**6 places in OA.md to change** (suggested wording for reference):

1. **§7.3 action table, Cancel row** (line 380)
   - Current text: `| Cancel | draft, returned | Creator, System Admin, or current step holder | **Not exposed** (OI-08) |`
   - Suggested: change the "OA UI" column to: `Withdraw (list row and detail; confirmation). Claims only — a TRA is deleted instead.`

2. **§7.2 status table, cancelled row** (line 369)
   - Current text: `` | `cancelled` | Withdrawn; final (engine supports it; no OA button — OI-08) | ``
   - Suggested: `` | `cancelled` | Withdrawn by the claimant or System Admin from draft or returned; final. The claim, its approval history and attachments are kept. | ``

3. **OI-08** (line 676)
   - Current text: `| OI-08 | Recall and Cancel are supported by the engine but have no OA buttons; drafts of EXP / MIL / TRV / CFM cannot be discarded | Open |`
   - Suggested: `| OI-08 | Recall is supported by the engine but has no OA button (Cancel is exposed as Withdraw since 2026-12) | Open |`

4. **Claim list** (line 505)
   - Current text: `Status tabs All / Draft / Submitted / In Review / Approved / Paid; columns Claim #, Type, Employee, Net Amount, Status, Date;`
   - Suggested: `Status tabs All / Draft / Submitted / In Review / Returned / Approved / Rejected / Paid / Cancelled; columns Claim #, Type, Employee, Net Amount, Status, Date, Actions (Withdraw when permitted);`

5. **Role table, "Any employee"** (line 77)
   - Current text: `Raise and submit their own claims and travel applications; edit and resubmit when returned; delete their own unapproved travel applications; send reminders`
   - Suggested: after "delete their own unapproved travel applications" add `; withdraw their own draft or returned claims`

6. **Approval status card after withdrawal** (not in the PRD; display newly decided this time): on a withdrawn claim, the approval status card does not show a "pending approval" step (before, it showed step 1 as Pending with "Send reminder"). Steps already approved before the return still show Approved; the others show Waiting. The approval timeline shows a "Cancelled" entry. If this should go into the PRD, it could be placed in the §7.4 detail page description.

**One more point (no PRD change needed, for reference)**: the button for voiding a document has different names in different modules. EPMS PR / PO / PA and now the OA expense claim use Withdraw; EPMS agreements use Cancel, goods receipts use Cancel GR, Finance payment batch drafts use Cancel Draft, VMS uses Cancel visit, room bookings use Cancel. The button style (with or without an icon) is not consistent either; another session is unifying the button style.

- Status: committed `b63bd1be` (dev/cassie), 2026-12-07; ISS-0327, ISS-0329.
