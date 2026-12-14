# HR Module — Technical Design

**Date**: 2026-11-18
**Scope of this document**: how the HR module is built, starting with Performance Review P1, slice 1 (probation reviews). The behaviour is defined in [PERFORMANCE-REVIEW.md](../prd/PERFORMANCE-REVIEW.md); this document only says how it is implemented.

## 1. Decisions (user, 2026-11-18)

| # | Decision |
|---|---|
| D1 | **HR is a top-level module, at the same level as EPMS and OA**: its own backend service (`hr-api`), its own frontend app (`hr`, at `hr.canadaroyalmilk.com`), its own tile in Portal → Modules. |
| D2 | Performance Review is the HR module's first feature. **Staff and Org Chart move from MDM into the HR module later**; nothing in this design blocks that. |
| D3 | P1 ships HR's **four forms built in** (defined as data, with texts HR can edit, preview and print preview). A full drag-and-drop form builder comes later. |
| D4 | **Probation reviews first**: 4/10/16-week checkpoints, end to end. Semi-annual / annual cycles follow as slice 2. |

## 2. Services and infrastructure

| Piece | Value |
|---|---|
| Backend | `hr-api/` — FastAPI + SQLAlchemy async + Alembic, same skeleton as `inventory-api`. Port **8015**. Alembic version table `alembic_version_hr`. Tables prefixed `hr_`. |
| Frontend | `hr/` — Vite + React + `@uniops/shell`, same skeleton as `inventory/`. Dev port **5183**. Portal SSO handoff (`#__session=`). |
| Database | The shared `epms` database (like every service). hr-api **reads** `employees`, `org_nodes`, `org_units` (mdm-api), `users`, `departments`, and identity's role tables; it **writes** only `hr_*` tables and the shared `tasks` table. |
| Files | Signed paper scans are stored by hr-api itself (`hr_review_files`), **not** in file-api: a file-api download needs only a sign-in, while PR-PRV-09 requires the review's own access. hr-api serves them only to people who may see the review. |
| PDF | reportlab (already used by epms-api, finance-api, expense-api). |
| Prod | `docker-compose.prod.yml` services `hr-api`, `hr-web`; Caddy sites `hr.canadaroyalmilk.com`, `hr-api.canadaroyalmilk.com`; `make-stack-env.sh` gets `HR_URL` / `HR_API_URL`. Ports 8014/5182 are taken by the Sales branch, hence 8015/5183. |

The frontend is structured as a module with a feature menu (Performance today; Staff and Org Chart later), not as a single-feature app.

## 3. Access control

**The shared gate is not enough here.** `uniops_authz.require_permission` admits `system_admin` to everything. PR-ROL-04 says the opposite for review content. hr-api therefore decides access itself:

| Who | How hr-api recognises them |
|---|---|
| HR (full access) | Permission **`hr.performance.admin`**, checked with `effective_permissions()` (role union, **no system_admin shortcut**). Held through a new additional-only role **`hr_performance`** ("HR — Performance"), given to Sana Shah and RJ Noftall in Access Control. Replaces `perf.hr` in the PRD. |
| Reviewer | `review.reviewer_user_id == me` (the reviewer's user, resolved at start from the Org Chart). |
| Department manager | `review.dept_manager_user_id == me`. |
| Employee | `review.employee_user_id == me` (their linked user: `users.erp_person_code = employee_number`, active). |
| Viewer | An active row in `hr_viewer_grants` covering the review (slice 3). |

**`hr.performance.admin` is granted to the `hr_performance` role only, never to `system_admin`** (the usual permission migration grants every new key to system_admin; this one must not). An administrator can still tick it for a role in the Access Control matrix: that is outside what code can prevent, so the grant is visible in the matrix and every HR view of a review is in the activity log.

A user may hold several of these at once; the server computes the set per review and filters fields from it (PR-PRV-01). `system_admin` alone sees nothing. Every view by anyone other than the employee, reviewer or department manager is written to the activity log (PR-PRV-03).

Opening the HR app needs no permission: anyone signed in can see **My reviews** (as employee) and **To do** (as reviewer); the HR pages need `hr.performance.admin`.

## 4. Data model (slice 1)

| Table | Purpose | Main columns |
|---|---|---|
| `hr_forms` | A form version. Built-in forms are seeded by the migration. | `code` (probation, manager, salaried, weighted), `version`, `name`, `definition` JSONB (scale, sections, items, comment boxes, overall rating, signature lines, columns, scoring), `is_current`, `created_by` |
| `hr_settings` | Standard texts and settings (PR-CFG-08). | `key`, `value` JSONB: `no_review_titles` (default `["Lead Hand"]`), acknowledgement text, header/footer, acknowledgement grace days (10); `reminder_days` (3) is seeded but no longer read since reminders went Monday-only (UAT round 1) |
| `hr_reviews` | One review. | `number` (`PRV-2026-0001`), `employee_id`, `type` (probation / semi_annual / annual / ad_hoc), `form_id` (version pinned), `start_date`, `reason` (new hire / transfer / promotion), snapshot of name, number, job title, department at start; `reviewer_employee_id`, `reviewer_user_id`, `reviewer_name`, `dept_manager_employee_id`, `dept_manager_user_id`, `entered_by_hr` (reviewer has no sign-in, PR-PAP-08), `status` (open / closed / withdrawn / closed_incomplete), `outcome` (probation: confirm / extend / not_confirmed) |
| `hr_review_rounds` | One assessment round. A probation review has three (4, 10, 16 weeks); a cycle review has one. | `review_id`, `seq`, `label`, `due_date`, `stage` (not_started / assessment / ready_to_share / acknowledgement / closed), `answers` JSONB (item ratings and comments, comment boxes, goals, overall rating), `submitted_at/by`, `meeting_date`, `shared_at`, `ack_mode` (system / paper), `acknowledged_at/by`, `employee_comments`, `disagree`, `paper_file_ids`, `signed_on`, `refused`, `witness`, `entered_by_hr_user_id` |
| `hr_review_notes` | Progress notes (PR-EXE-04). | `review_id`, `author_user_id`, `shared` (employee sees) / private, `body`, `created_at` |
| `hr_review_events` | Activity and audit log (PR-TRK-10, PR-PRV-03). | `review_id`, `actor_user_id`, `action`, `detail` JSONB, `at` |

Answers are stored as JSON keyed by the form definition's stable item keys, so a form text edit (new version) never breaks an old review: each review keeps the version it started with.

## 5. Probation flow (slice 1)

1. **Start** (HR, PR-PRB-07): pick an employee, a start date and the reason (new hire / transfer / promotion). The system resolves the reviewer and department manager from the Org Chart (§6), creates the review with three rounds due at start + 4, 10 and 16 weeks, pins the current probation form, and shows a warning when the reviewer has no sign-in (HR will enter it).
2. **Rounds open in order.** Round *n* is in Assessment from the moment the previous one closes (round 1 from the start). Each open round gives the reviewer (or HR) a Task Inbox task "Complete probation review for {employee} ({label})", due on its date.
3. **Assess**: ratings per competency on the 3-level scale, an overall rating and, from 10 weeks, the required text sections (PR-PRB-04, PR-RQ-16). Draft saves automatically; Submit validates. Probation has no calibration, so Submit moves the round to Ready to share.
4. **Share**: the reviewer records the meeting date and either **Share** (the employee has a sign-in; they get an "Acknowledge your review" task) or **Print for signature** (PDF; an "Upload signed review" task).
5. **Acknowledge**: in the system (comments, optional disagreement with a required comment) or by uploading the signed scan with the date signed, or recording a refusal (PR-PAP-03/04). The round closes; the next round opens.
6. **After round 3**: the outcome (Confirm / Extend / Do not confirm) is recorded; Extend and Do not confirm need HR (PR-PRB-06). The review closes.
7. **Leaving**: an employee marked Left in Staff has open rounds withdrawn on the next read (PR-ORG-05); hr-api checks on every list and on a background sweep.

Rounds overlap: once a round is shared or printed, the next one opens, so a signed paper copy that takes days to come back never holds up the next checkpoint.

Every task closes itself when its reason goes away; hr-api owns these task types and closes them in the same transaction as the state change, plus a periodic sweep (the epms task declaration table lists them under "closed by another service").

**One checkpoint, two editors.** HR and the reviewer can both edit a checkpoint's draft (HR enters for reviewers without a sign-in, PR-PAP-08). The last save wins; in practice only one of them works on a given review, so there is no locking of drafts. Submit, Share and the other steps lock the review row, so a step cannot run twice.

**Tasks carry no names.** A task title names the review number and the checkpoint only ("Complete a probation review (PRV-2026-0001, 4 weeks)"), because approval delegates can see a delegator's task titles. Personal tasks always carry the user; only HR tasks are broadcast, and only to the `hr_performance` role.

**E-mail.** The new task types are e-mailed immediately by default (the platform outbox; Admin can change it per type). E-mails carry the title and the link only (PR-PRV-08). The Task Inbox and e-mail links open the review in the HR app.

## 6. Reviewer resolution (PR-ORG-02)

From the employee's `org_nodes` row, walk `parent_id` upwards. Skip a node whose title (the chart title, else the employee's job title) contains any entry of `no_review_titles` (case-insensitive). The first remaining node is the reviewer:

- with an employee who has an active linked user → reviewer user;
- with an employee but no active user, or a free box with no employee → `entered_by_hr = true`, the reviewer's name is kept for the record and the print.

No node above, or the employee is not on the chart → the review cannot start (HR picks a reviewer by hand). The department manager is the `head_employee_id` of the `org_units` row for the employee's department.

## 7. Built-in forms (D3)

The four forms of PRD §13.1 are seeded as `hr_forms` version 1 from a Python definition in `hr-api/app/forms/builtin.py`, which is also what the tests read. HR can edit the texts (titles, descriptions, level descriptions, acknowledgement wording); saving creates a new version, used by reviews started afterwards. The weighted form's scoring (60/40, KPI-weighted results, bands) is implemented and tested in slice 1 but used from P2.

## 8. Frontend (slice 1)

| Page | Who |
|---|---|
| **Performance → To do** | Anyone: reviews waiting on me (as reviewer or HR), with stage and due date. |
| **Performance → My reviews** | Anyone with a sign-in: my own reviews, employee-visible parts only, acknowledge. |
| **Performance → Probation** | HR: tracker of every probation review with the three checkpoints and their states (PR-TRK-07); Start probation review. |
| **Review page** | The form for the current round, earlier rounds read-only, notes, activity, Share / Print / Upload / Acknowledge as the viewer's role allows. |
| **Settings → Forms** | HR: the four forms, edit texts, preview, print preview; the "does not review" titles. |

## 9. Slices

| Slice | Content |
|---|---|
| **1 (now)** | Module skeleton (service, app, Portal tile, permission and role, compose/Caddy), built-in forms, probation reviews end to end, tasks, PDF, paper flow, notes, activity log. |
| **2 (built)** | Semi-annual / annual / ad hoc cycles (`hr_cycles`, migration 0002): population rules from Staff with include / exclude and a form per employee by hand; the eligibility check (blocks and warnings, PR-CYC-03); launch (one single-round review per employee; the reviewer steps are one `hr_cycle` task per reviewer and step, counting the employees, recomputed from one query; the employee's acknowledgement stays an `hr_review` task); add employee, change due dates (open reviews follow their stage's date), close or force-close (Closed — incomplete), cancel, copy to the next period (month ends kept); cycle dashboard and HR review list with filters and an Excel export (formula-like text kept as text, export logged); close as not acknowledged (PR-RES-09); the annual review shows the same year's semi-annual one (PR-CYC-07). |
| **3 (built)** | Viewer grants (`hr_viewer_grants`, migration 0003; closed results only, read-only, logged); reminders by setting a task's `notified_at` back to NULL so epms's outbox e-mails it again (UAT round 1: Mondays only, at the first sweep at or after 07:00 Toronto (`reminders.SEND_TIME`), every open step overdue or due within 7 days, once per Monday as `monday:<date>` in `hr_reminders`; a reminder recorded earlier that day counts; HR's `hr_overdue` counting task; one `hr_deptdue` task per department manager with an active sign-in, counting the department's overdue reviews, created without an e-mail on other days, e-mailed on Mondays, linking to `/performance/team/overdue`); the Overdue view with Remind; employee history; My team split into I review / My department / Overdue in my department. |
| P2 / P3 | As in the PRD (KPIs, weighted form in use, calibration; PIP, check-ins). Staff and Org Chart move in when scheduled. |

## 10. Release notes (first release of the HR module)

- **Migrations, in this order, before the new containers start** (an identity migration missing at start-up locks everyone out): identity `0026_hr_performance`, then hr-api `0001_performance_probation` (`migrate-prod.sh` includes hr-api).
- **identity has several 0026 revisions on different branches** (this one, the Safety branch's `0026_merge_main_and_ehs`, the Sales branch's `0026_merge_sales_hr`), all children of `0025_hr_role`. Whichever is merged second needs an identity **merge revision**, or `alembic upgrade head` fails with multiple heads.
- **Server `.env`**: add `HR_URL`, `HR_API_URL`, and `https://hr.canadaroyalmilk.com` to `ALLOWED_ORIGINS` (see `.env.prod.example`). Build images `hr-api` and `hr-web`; `epms-api` and `portal-web` must be rebuilt (new HR_URL, Portal tile).
- **After release**: in Access Control give the role **HR — Performance** to Sana Shah and RJ Noftall. Nobody holds it until then.

