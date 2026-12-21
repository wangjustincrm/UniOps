# Performance Review (HR) — Product Requirements Document

**Version**: 0.10
**Date**: 2026-12-14
**Status**: In user acceptance testing. P1 (probation reviews, review cycles, viewer access, reminders and oversight) is built in the HR module (hr-api and the HR app) on branch `hr/performance-p1`, which HR is testing through the Portal; it is not merged or released yet. All four HR review rounds and UAT rounds 1 and 2 (§16.4, §16.5) are answered and built in, and HR's four current forms have been received and analysed (§13.1). No HR questions are open; the remaining items are in §19. Technical design: [HR-MODULE-DESIGN.md](../design/HR-MODULE-DESIGN.md).
**Scope**: Plan, run and close employee performance reviews in UniOps for every employee on the Staff list, including plant employees who have no UniOps sign-in. Covers:

- review cycles (probation at 4, 10 and 16 weeks; semi-annual; annual) on HR's own forms, each with its own rating scale;
- department KPIs set by department managers and reviewed by HR, and their tracking during the period;
- the supervisor's assessment, calibration, the review conversation, and employee acknowledgement (in the system or on signed paper);
- development goals and performance improvement plans (PIPs);
- the dashboards HR uses to see where every employee's review stands.

**What changed in this version**

- 0.10 (2026-12-21): HR's UAT round 2 answers recorded (§16.5). HR's weekly overdue task and the *Overdue* page now name the departments with late reviews and no manager to receive the weekly summary.
- 0.9 (2026-12-14): HR's UAT round 1 answers recorded (§16.4); two of them built:
  - **Reminders on Mondays only**: each Monday every open step that is overdue or due within the next 7 days is reminded once. Nothing is sent "N days before" or on the first overdue day any more.
  - **A weekly summary for each department manager**: one task, "Overdue performance reviews in your department: n", e-mailed on Mondays while n is above 0, closed when it reaches 0. It opens *My team* on the new *Overdue in my department* view.
- 0.8 (2026-11-19): Slice 3 built. Decisions taken while building:
  - **Viewer grants** (PR-ROL-03) open only **closed** results, read-only: the ratings, comments and outcome, never private notes, signed copies or the activity log; every view is logged. The grantee sees them under *Shared with me*.
  - **Reminders** (§12) re-send the task's own e-mail through the platform outbox: N days before the due date (default 3), on the first overdue day, and every Monday while overdue, each once; not for a task created in the last 12 hours. HR has one task counting the overdue reviews, re-sent on Mondays, and an **Overdue** view (PR-TRK-03) grouped by the person each review waits on, to remind chosen reviews now. The weekly summary for department managers is not built: their *My team* page shows their department's reviews instead.
  - **Employee history** (PR-TRK-08) is open to HR, the reviewer and department manager of the employee's latest review, and viewers whose grant covers the employee; it shows each review's result.
- 0.7 (2026-11-18): Review cycles built (slice 2). Decisions taken while building:
  - **Tasks as PR-CYC-12 says (confirmed by the user, 2026-11-19)**: a reviewer gets **one** task per cycle and step, counting their employees ("Complete performance reviews: 2027 Semi-annual (12)"; likewise for sharing and for uploading signed copies). It opens their To do list, its count goes down as reviews move on, and it closes with the last one. Only the employee's own acknowledgement is a task per review. Probation reviews stay one task per review.
  - Until calibration and the weighted form arrive (P2), a cycle review goes from Assessment straight to Ready to share, and the weighted form cannot be launched (no position has an approved KPI set yet).
  - A cycle review's due date follows the cycle's date for the stage it is in (assessment, sharing, acknowledgement).
  - A cycle with no range set takes everyone active or on leave in Staff; the draft says so prominently, and launching 25 people or more needs an extra confirmation, since every reviewer gets a task and an e-mail.
  - The review list export keeps text that looks like a formula (e.g. a job title starting with "=") as text.
- 0.6 (2026-11-18): Implementation started.
  - Performance Review is the first feature of a new **HR module**, a top-level module beside EPMS and OA with its own app. Staff and Org Chart move into the HR module later.
  - The HR permission is named `hr.performance.admin` (was `perf.hr`), held through a new additional role, HR — Performance.
  - P1 ships HR's four forms built in, with editable texts; the full form builder comes later. Probation reviews are built first.
- 0.5 (2026-11-18): HR round 4 (Sana, 3 comments). All HR questions are now answered.
  - **KPIs for one employee**: only the department manager may adjust them, with a reason; HR sees every change (PR-GOAL-04).
  - **Who is a manager**: HR ticks **Manager** on the employee in Staff, loaded once from HR's list; the manager form follows the tick (PR-CFG-06, §11.3).
  - **Probation text sections** (strengths, areas for improvement, development goals): optional at 4 weeks, required at 10 and 16 weeks (PR-PRB-04).
- 0.4 (2026-11-17): HR round 3 (Sana, 7 comments).
  - **Weighted form maths as printed**: Results / Job Performance **60%**, Core Competencies **40%** (replaces the 70 / 30 of round 1). The Results score is **weighted by the KPI weights** (the form's example gives 3.85) (PR-RES-04, PR-CFG-04).
  - **Each form keeps its own scale** until HR changes the form (PR-RQ-10).
  - **Probation**: an overall rating and signatures at **every** checkpoint (4, 10 and 16 weeks) (PR-PRB-04).
  - **Visibility**: the department manager sees the whole department; a supervisor sees only the employees they review (PR-ROL-02).
  - **Hourly employees** get the salaried form at semi-annual and annual reviews until the weighted form replaces it. **Managers** are the people on a list HR will send; the Org Chart will reflect it (PR-CFG-06).
  - Round 4 (§16.3): KPI changes for one employee (carried over, not answered), how the system knows who is a manager, and the text sections at 4 and 10 weeks.
- 0.3 (2026-11-17): HR round 2 (Sana, 10 comments) and HR's four forms.
  - **Forms as they are today** (§13.1): a probation progress review rated at 4, 10 and 16 weeks; a manager review; a salaried staff review; and the new weighted KPI review, which will later replace the others for all positions. **Each form has its own rating scale** (3, 4 and 5 levels), so the scale belongs to the form, not to the system (PR-CFG-01).
  - **Probation** is one review with three checkpoints, also used after a transfer or promotion (§9).
  - **Who reviews**: the supervisor, never a lead hand. If the person directly above is a lead hand, the next person up reviews. If that person has no UniOps sign-in, HR completes the review on their behalf from the paper form (PR-ORG-02, §5.6).
  - **Department managers** set KPIs for their department, HR reviews them, and department managers see every review in their department (§2, §5.2).
  - **Calibration**: used. **Second-level review**: not used.
  - **Semi-annual and annual** use the same form; the annual review shows the semi-annual result.
  - **HR access**: HR Generalist (Sana Shah) and HR Manager (RJ Noftall), both with full access.
  - **Hire date and pay type**: HR can add them to the ADP export, so probation reviews and form assignment can be automatic (§11.3).
  - **Three conflicts** between the answers and the forms are raised as round 3 questions (§16.2): the weighted form's section weights (60/40 on the form, 70/30 in round 1), how its results score is averaged, and the 5-level scale.

---

## 1. Context

### 1.1 Background

Performance reviews are run today outside any system: HR's Word and PDF forms are filled in, printed and signed. HR has no single place to see which reviews have started, which are stuck and with whom, and which are finished and signed. The past results of an employee are hard to find when they change supervisor, are considered for promotion, or are subject to discipline.

Employees do not assess themselves; the review is written by the supervisor on HR's form.

HR is introducing a **weighted, KPI-based review** that will in time be used for all positions, once each department has defined its KPIs. HR also wants to use the system to track those KPIs during the year.

This module gives HR, department managers and supervisors one workflow and one record:

1. **Plan**: HR sets up a review cycle (who, when, which form). Department managers set the KPIs for their department, and HR reviews them.
2. **Execute**: during the period, progress against KPIs and notes on performance are recorded.
3. **Result**: at the review date, the supervisor rates the employee on HR's form. Ratings are calibrated, the result is discussed with the employee, and the employee acknowledges it, in the system or on signed paper. Follow-up actions are then recorded: development goals, a PIP or a promotion recommendation.

At every point HR can see how far each employee's review has progressed, and who it is waiting on.

### 1.2 How comparable systems work (market review)

The products below were reviewed to find the common pattern and the options that vary. Most information comes from vendor documentation and comparison articles; it describes what the products advertise, not a hands-on evaluation.

| Product | Approach | What we take from it |
|---|---|---|
| **Lattice** | Built around formal review cycles: HR sets timing, participants and calibration; strong goal (OKR) tracking and 360 feedback. Calibration is reported as largely manual (export and spreadsheet). | Cycle set-up model; KPIs visible inside the review form; a paper trail per cycle. Calibration must be in-system, not by export. |
| **Culture Amp** | Cycle is created (name, period, participants, competencies), tracked with completion reminders, then closed. Calibration views pull in reviews, goals and feedback, can compare up to three past cycles, and only publish rating changes to the manager review when the calibration is published; managers can be notified of changes. Common practice: managers hold back results until calibration is done, then share; the employee ticks a "review acknowledgement" to close. | Calibration that changes ratings only on publish, with notes and history; "share after calibration"; acknowledgement closes the review. |
| **15Five** | Continuous model: weekly check-ins and coaching replace the single annual event; "Best-Self Review" with 360 feedback. | In-period notes as part of the record, so the year-end review is not written from memory. Lightweight, not weekly by default. |
| **BambooHR** | Admin creates a cycle, chooses review type, employee groups, reviewers and schedule, monitors active cycles, and exports timestamped records for audit. | Population rules by employee group; time-stamped, exportable record of each step. |
| **SAP SuccessFactors** | A "route map" moves each review form through steps, grouped into three stages: **Modify** (people edit ratings, goals, comments, in a set order), **Signature** (form becomes read-only except signature comments; each party e-signs) and **Completion** (after all signatures; copies go to configured roles). Signature is always the last step before completion. Calibration has its own route map. | The per-review state machine (§5) follows this model: editing steps in a fixed order, then a locked signature stage, then completion. |
| **PerformYard, Workday and others** | Configurable review templates (goal-based, competency-based or simple rating), 360 feedback, reporting used for calibration analysis. | Forms must be configurable by HR, not hard-coded. HR's four forms are loaded as they are (§13.1). |
| **PIP modules (various HR suites)** | Manager initiates a PIP, HR or the line manager approves, 30–90-day targets with scheduled checkpoints; access limited to the employee, their manager and HR. | PIP as a separate, more restricted record linked to the review (§8). |

**Common pattern across all of them**: cycle set-up → goal / KPI setting → (in-period check-ins) → (self-assessment) → manager assessment → (peer / 360 feedback) → (calibration) → results shared and discussed → acknowledgement / signature → closed and archived → follow-up (development plan, PIP, promotion, pay). The steps in brackets vary between companies. In this module each one is switched on or off per form. Self-assessment, peer feedback and second-level review are off. Calibration is on.

**What these products also do that is out of scope here** (see §15): compensation planning and merit budgets, engagement surveys, learning management, recruiting.

### 1.3 Design principles

1. **Progress tracking is the core.** Every review has one current stage and one current owner ("waiting on"). Every stage has a due date. HR's dashboard is built on these two facts.
2. **Plan, Execute, Result are one record.** The KPIs set at planning are the same KPIs whose progress is recorded during the period and that are rated at the end. Nothing is re-typed.
3. **Confidential by default.** Only HR (Generalist and Manager), the employee's supervisor and their department manager can see a review. Anyone else needs access granted by HR (§2, §10). System administrators get no access to review content by holding the admin role.
4. **Every employee, not only system users.** Reviews belong to employees on the Staff list. An employee does not need a UniOps sign-in to be reviewed, and a supervisor without one is covered by HR (§5.6).
5. **HR's forms, not ours.** Forms, rating scales, weights, competencies and score bands are HR configuration (§13). The system reproduces HR's forms, including the printed layout.
6. **Reuse the platform.** Employees and hire dates come from Staff, reporting lines from the Org Chart, departments from MDM. To-dos go to the Task Inbox and e-mail goes through the notification outbox (§11, §12).
7. **The system records decisions, it does not make them.** A calculated score is shown as defined by the form, but the final rating is the supervisor's (and calibration's). Promotion and pay recommendations are recorded, not calculated or paid.

---

## 2. Users and Roles

| Role | Who | What they do |
|---|---|---|
| **Employee (reviewee)** | Any employee on the Staff list who is included in a cycle. With or without a UniOps sign-in. | **With a sign-in**: sees their KPIs and, once shared, their result; adds employee comments; acknowledges in the system. **Without a sign-in**: nothing in the system; writes comments on and signs the printed review, and the signed copy is uploaded (§5.6). No self-assessment for now. |
| **Supervisor (reviewer)** | The nearest person above the employee on the Org Chart who is not a lead hand (PR-ORG-02) | Records progress, writes the assessment, holds the review conversation, collects the signature on paper reviews, starts a PIP. |
| **Department manager** | The head of the employee's department on the Org Chart | Sets and maintains the KPIs for the positions in their department (HR reviews them, §5.2). Sees every review in their department (PR-ROL-02). May also be the supervisor of some employees. |
| **HR (full access)** | HR Generalist **Sana Shah** and HR Manager **RJ Noftall** (permission `hr.performance.admin`) | Configures forms, scales, competencies and score bands. Reviews department KPIs. Creates, launches and closes cycles, and sees and manages all reviews. Runs calibration, reassigns reviewers, reopens reviews, grants viewer access and exports. Completes reviews on behalf of supervisors who have no sign-in (§5.6). |
| **Viewer (granted by HR)** | Anyone HR chooses, e.g. an executive | Read-only access to the closed results of the departments or employees HR granted, until HR removes the access or it expires. |
| **Calibration participant** | Supervisors and department managers invited by HR to a calibration session | See and discuss the employees in that session only, while it is open. |
| *Second-level manager* | Not used | The form option exists but is off (PR-RQ-02). |
| *Peer reviewer* | Not used; a later option | If ever used, the employee **never** sees peer feedback. |

Rules:

- PR-ROL-01: An employee never sees another employee's review, and nobody sees their own review except through the employee view.
- PR-ROL-02: **Department scope** (PR-RQ-01 answer C, PR-RQ-12): a department manager sees all reviews of employees in their department, past and present, except their own. A supervisor sees only the reviews they write or wrote, not their peers' teams.
- PR-ROL-03: Nobody else (executives, other managers, IT) sees review content unless HR grants it. Every grant is recorded: who granted, to whom, the scope (departments or named employees), whether PIPs are included, and an optional end date.
- PR-ROL-04: Holding the platform `system_admin` role does **not** grant access to review content. `hr.performance.admin` is granted separately in the Access Control matrix.
- PR-ROL-05: Permissions follow the platform Access Control matrix and data-scope rules (PORTAL.md §4).

---

## 3. Core Concepts

| Concept | Definition |
|---|---|
| **Review cycle** | One run of the process for a group of employees over a period, e.g. "2027 Semi-annual", "2027 Annual". Probation reviews are not run as cycles; each one is created per employee (§9). |
| **Review type** | **Probation** (checkpoints at 4, 10 and 16 weeks), **Semi-annual**, **Annual**, and **Ad hoc** for special cases. |
| **Form** | One of HR's review forms, loaded into the system (§13). A form has a **rating scale**, **sections** with rated items, comment boxes, an optional overall rating, and signature lines. HR has four forms today (§13.1). Forms are versioned: a launched cycle keeps the version it was launched with. |
| **Rating scale** | The rating levels of a form, each with a number, a label and a description. Each form has its own: 3 levels (probation and manager forms), 4 levels (salaried staff form) or 5 levels (weighted form). |
| **Section types** | **KPIs / responsibilities**: a list of items, each with a target or expected standard, a weight, an actual result and a rating. **Competencies**: fixed items from the form, each with a description, rated. **Comments**: free text such as strengths, areas for improvement, summary, and employee comments. **Development goals**: goal, measure of success, target date. **Overall rating**: picked or calculated. |
| **Calculated score** | Only for forms that define one (today the weighted form): a section score per section, a weighted total out of 5, and **score bands** that turn the total into a performance level (e.g. 3.75–4.49 = Exceeds Expectations). |
| **Form assignment** | Which form an employee gets. Today: managers → manager form; everyone else, salaried and hourly → salaried form; positions whose KPIs are ready → weighted form (§13.1, PR-CFG-06). |
| **Department KPI set** | The KPIs for one position (job title) in one department: KPI name, target / expected standard, weight. Set by the department manager, reviewed by HR, used in that position's weighted reviews and tracked during the year (§5.2, §5.3). |
| **Review** | One employee's record in one cycle, or one probation: stage (§5), owner, due dates, and all content (KPIs, progress, ratings, comments, signatures, attachments). |
| **Progress note** | A dated note by the supervisor during the period: progress against KPIs, an event worth remembering, an agreed action. It can be **shared** (the employee sees it, if they have a sign-in) or **private** (supervisor, department manager and HR only). |
| **Calibration session** | A meeting, run by HR, where supervisors and department managers compare ratings across a group and agree final ratings. |
| **Paper review** | A review whose acknowledgement is a signed printout, scanned and uploaded (§5.6). It is used when the employee has no sign-in. If the supervisor has no sign-in either, HR enters the whole review from paper. |
| **PIP** | Performance Improvement Plan: a time-boxed, separately restricted plan for an employee whose performance does not meet expectations (§8). |
| **Acknowledgement** | The employee's confirmation that the review was discussed with them. In the weighted form's words: "The employee's signature does not necessarily indicate agreement with the assessment." |

---

## 4. Review Cycle Administration (HR)

### 4.1 Creating a cycle

| ID | Requirement |
|---|---|
| PR-CYC-01 | HR creates a cycle with: name, type (Semi-annual / Annual / Ad hoc), review period (start and end date), form assignment rules, population and timeline. |
| PR-CYC-02 | **Population** comes from the Staff list (active and on-leave employees). It is chosen by rules and then adjusted by hand: departments, job titles, pay type, source (ADP / Non-ADP), and individual include / exclude. Employees whose probation review is still open are flagged. The resulting list is shown before launch with a count per form and per "in system / paper". |
| PR-CYC-03 | Before launch, HR sees an **eligibility check**. These cases **block** launch until fixed: an employee with no reviewer (no one suitable above them on the Org Chart, PR-ORG-02); an employee with no form assigned; a weighted-form employee whose position has no HR-approved KPI set. These cases are **warnings** only: the reviewer has no sign-in, so HR will complete it (§5.6); the Org Chart position is still marked "to review"; the employee is on leave; the employee is already in another open cycle of the same type. |
| PR-CYC-04 | **Timeline**: a due date for each phase: KPI confirmation (weighted form only), assessment, calibration, results sharing, acknowledgement. Dates must be in order. |
| PR-CYC-05 | A cycle can be copied from a previous cycle (forms, population rules and timeline shifted by one period). |
| PR-CYC-06 | Cycle states: **Draft → Launched → Closed**, plus **Cancelled** (from Draft or Launched, with a reason). Only Draft cycles can be edited freely. |
| PR-CYC-07 | **Semi-annual and annual**: both use the same form for the same employee. The annual review shows the employee's semi-annual review of the same year alongside: the ratings, comments and overall result, read-only. The annual rating is the supervisor's own, not an average. |

### 4.2 Launching

| ID | Requirement |
|---|---|
| PR-CYC-10 | Launching creates one Review per included employee, assigns the form, records the reviewer and department manager **at launch**, and moves each review to its first stage. |
| PR-CYC-11 | For weighted-form reviews, the HR-approved KPI set for the employee's position is copied into the review (§5.2). |
| PR-CYC-12 | Launch creates one Task Inbox task per **reviewer** listing their employees, and one per **HR** user for reviews HR must complete (§5.6). Employees get no task at launch. |

### 4.3 Changes during a launched cycle

| ID | Requirement |
|---|---|
| PR-CYC-20 | HR can add employees (new hires after probation, transfers in) and remove employees (left, long-term leave) during a launched cycle. Removed reviews become **Withdrawn**, keep their content and show the reason. |
| PR-CYC-21 | HR can extend the due date of any phase for the whole cycle or for one review. |
| PR-CYC-22 | HR can reassign the reviewer of a review (§11). |
| PR-CYC-23 | HR can send a reminder to everyone whose step is overdue, filtered by stage, department or reviewer, in one action. |
| PR-CYC-24 | **Closing** a cycle: allowed when every review is Closed or Withdrawn, or by HR force-close with a reason, which closes the remaining reviews as "Closed — incomplete" and records the stage each one reached. |
| PR-CYC-25 | A closed cycle is read-only. HR can reopen one review (not the whole cycle) with a reason (§5.5). |

---

## 5. The Review Workflow — Plan, Execute, Result

### 5.1 Stages of one review

Stages in order for a semi-annual or annual review; probation is in §9. A stage whose step is switched off in the form is skipped automatically. Steps in *italics* are off today.

| # | Phase | Stage | Waiting on | Done when |
|---|---|---|---|---|
| 1 | Plan | **KPI confirmation** (weighted form only) | Supervisor | Supervisor confirms the employee's KPIs copied from the department KPI set (PR-GOAL-04) |
| 2 | Execute | **In progress** | — (progress recorded during the period) | Assessment phase opens on its start date |
| — | Result | *Self-assessment* (off; future option) | Employee | — |
| 3 | Result | **Assessment** | Supervisor, or HR when the supervisor has no sign-in | Ratings, comments and overall rating submitted |
| — | Result | *Second-level review* (off) | — | — |
| 4 | Result | **Calibration** | HR | The calibration session containing this review is published |
| 5 | Result | **Ready to share** | Supervisor (or HR) | Meeting held and its date recorded: **Share in system** (employee has a sign-in) or **Print for signature** (paper, §5.6) |
| 6 | Result | **Acknowledgement** | Employee (in system), or the supervisor or HR (uploads the signed paper) | Acknowledged in the system, or the signed paper is uploaded |
| 7 | Result | **Closed** | — | Final, read-only, signed record |

Other end states: **Withdrawn** (removed from cycle), **Closed — incomplete** (force-closed), **Closed — not acknowledged** (PR-RES-09).

Rules:

- PR-WF-01: Each review shows its stage, who it is waiting on, the stage due date and whether it is overdue, on every screen where the review appears.
- PR-WF-02: Results (ratings, assessment comments, calibration changes) are **not visible to the employee until stage 5**. Before that, an employee with a sign-in sees only their KPIs and shared progress notes.
- PR-WF-03: When self-assessment is switched on in the future: the supervisor cannot see the self-assessment until it is submitted, and the employee never sees the supervisor's assessment before submitting their own.
- PR-WF-04: Peer feedback, if ever used, is visible to the supervisor and HR only and is **never** shown to the employee.
- PR-WF-05: A "return" (e.g. HR returning a KPI set) always requires a comment, which the recipient sees in their task.
- PR-WF-06: All changes in stages 1–3 are saved as drafts automatically. Submitting validates what the form requires, e.g. every item rated, KPI weights total 100%, and comments filled where the form makes them required.

### 5.2 Plan — department KPIs

HR is asking each department for its KPIs; positions move to the weighted form as their KPIs become ready (§13.1).

| ID | Requirement |
|---|---|
| PR-GOAL-01 | The **department manager** maintains a **KPI set for each position** (job title) in their department: KPI / responsibility name, target or expected standard, unit (optional) and weight. Weights total 100%. For positions without measurable KPIs, the items are key job responsibilities or deliverables, as the weighted form allows. |
| PR-GOAL-02 | The department manager submits a KPI set to HR. **HR reviews it** and approves it, or returns it with a comment (PR-RQ-04). Only an approved set can be used in reviews. |
| PR-GOAL-03 | Each KPI has a **target / expected standard** field, with guidance text on how to write a measurable target. |
| PR-GOAL-04 | When a weighted review starts, the position's approved KPI set is copied into the employee's review. The supervisor confirms it. **Adjusting it for one employee** (PR-RQ-14), for example a different target or weight: only the **department manager** may, and must give a reason. The change applies to that employee's review only, the position's KPI set is unchanged, and the old and new values are kept in the review history. HR sees every such change on the HR dashboard, and the KPI weights must still total 100%. |
| PR-GOAL-05 | A KPI set is versioned. Changing an approved set needs HR approval again and applies to reviews started after the change. Open reviews keep their copy unless HR applies the new version to them. |
| PR-GOAL-06 | HR sees which positions in each department have an approved KPI set, which are waiting for review, and which have none. This is the readiness view for moving positions to the weighted form. |

### 5.3 Execute — during the period

| ID | Requirement |
|---|---|
| PR-EXE-01 | **KPI tracking**: the supervisor or department manager records **actual results** against each KPI during the period (e.g. monthly), with a status (On track / At risk / Off track) and a comment. Each entry is kept in a history. The assessment shows the history next to each KPI. |
| PR-EXE-02 | **KPI change during the period**: after confirmation, changing a KPI on one review requires a reason and follows PR-GOAL-04. Changes are versioned. |
| PR-EXE-03 | **Check-ins**: the supervisor records a check-in (date, topics, KPI progress discussed, agreed actions with owner and due date). The form sets the expected frequency (none / monthly / quarterly). The HR dashboard shows employees with no check-in in the expected window. |
| PR-EXE-04 | **Progress notes**: the supervisor can record a note at any time as *shared* (the employee sees it, if they have a sign-in) or *private* (supervisor, department manager and HR only). Private notes are never shown to the employee. |
| PR-EXE-05 | **Department KPI view**: a department manager and HR see, per department, the KPIs of every position and the latest actuals across employees, so KPIs can be tracked outside review time too. |
| PR-EXE-06 | Attachments (evidence, certificates, documents) can be added to KPIs, notes and check-ins, stored through the platform file service. |

### 5.4 Result — assessment and close

| ID | Requirement |
|---|---|
| PR-RES-01 | **Self-assessment**: not used now. The form can switch it on later. |
| PR-RES-02 | **Peer feedback**: not used. |
| PR-RES-03 | **Assessment**: the supervisor fills in the form as HR designed it: a rating and comment for each item in each rated section, the comment boxes, development goals, and the overall rating if the form has one. The KPI tracking history and progress notes are shown alongside. |
| PR-RES-04 | **Calculated score** (forms that define one): the system calculates each section score and the weighted total exactly as the form defines, rounds the total to two decimals, and shows the performance level from the form's score bands. On the weighted form the level is the overall rating. The supervisor cannot type over it; it changes only through ratings or calibration. On the weighted form (PR-RQ-08, PR-RQ-09): Results score = the KPI ratings weighted by the KPI weights (weights total 100%); Core Competencies score = plain average of the six ratings; total = Results × 60% + Competencies × 40%, out of 5.00. Example from the form: KPI weights 30/20/20/15/15 with ratings 4/3/5/3/4 give a Results score of 3.85. |
| PR-RES-05 | **Recommendations** recorded by the supervisor (optional, form-controlled): promotion readiness (Ready now / Ready in 1–2 years / Not at this time), merit recommendation (text only, §15), and "start a PIP" (§8). Visible only to HR, the supervisor and the department manager, never to the employee. No 9-box. |
| PR-RES-06 | *Second-level review*: not used. |
| PR-RES-07 | **Share**: when calibration is done, the supervisor (or HR) holds the review meeting, records its date, then either clicks **Share** (the employee has a sign-in and now sees the employee-visible parts) or **Print for signature** (§5.6). |
| PR-RES-08 | **Acknowledgement in the system**: the employee writes their comments in the form's Employee Comments box (optional), confirms the review was discussed, and may tick **"I disagree with this review"**. A disagreement notifies HR and requires a comment. Acknowledgement closes the review whether or not the employee agrees. |
| PR-RES-09 | **Acknowledgement deadline**: if the review is not acknowledged (in the system or on paper) by the due date plus a grace period (default 10 days), HR can close it as "Closed — not acknowledged" with a note, e.g. "employee refused to sign". |
| PR-RES-10 | **Signatures**: the record shows every signature line on the form (employee, supervisor or manager, and HR if the form has it), each with who and when, or the uploaded paper. The user's saved signature image from My Profile is shown where available. |
| PR-RES-11 | **Development goals**: the form's goals for the next period (goal, measure of success, target date) are carried into the employee's next review and shown there. |
| PR-RES-12 | **PDF**: every review prints in the layout of its HR form: header, company footer, sections, the rating scale or guideline, comment boxes and signature lines. The HR version also includes recommendations and private notes. |

### 5.5 Disagreement handling

| ID | Requirement |
|---|---|
| PR-DIS-01 | When an employee records disagreement (in the system, or on the signed paper and entered when uploading), HR gets a task to follow up. HR records the outcome: no change, or reopen. |
| PR-DIS-02 | **Reopen** (HR only, with reason): moves a closed review back to Assessment or Ready to share. Prior versions of every changed field are kept, and the record shows "Reopened on … by … because …". The employee must acknowledge again. |

### 5.6 Employees without a UniOps sign-in (paper reviews)

On the ADP roster of 2026-11-02, 89 of 167 employees (mostly plant staff) had no UniOps sign-in, and they are reviewed too. Accounts are not created for them just for reviews.

| ID | Requirement |
|---|---|
| PR-PAP-01 | A review is a paper review when the employee has no active UniOps account linked to their Staff record. This is shown on the review and in every list. If the employee later gets an account, open reviews switch to in-system acknowledgement. |
| PR-PAP-02 | The supervisor does all steps in the system as for any review. At **Ready to share**, **Print for signature** produces the form PDF with the Employee Comments box and the signature lines. |
| PR-PAP-03 | After the meeting, the supervisor or HR uploads the signed scan (PDF or photo, several pages allowed). They enter the date signed and whether the employee wrote comments or disagreed (the comments can be typed in; the scan stays the original). The review closes as **Acknowledged on paper**. |
| PR-PAP-04 | If the employee refuses to sign, the supervisor records "refused to sign" with the meeting date and, optionally, a witness name. HR then closes it per PR-RES-09. |
| PR-PAP-05 | The HR dashboard shows paper reviews waiting for a signed upload as their own count (PR-TRK-01). |
| PR-PAP-06 | KPIs and shared progress notes for a paper-review employee can be printed by the supervisor. Nothing is e-mailed to the employee. |
| PR-PAP-07 | An employee with a sign-in can also be reviewed on paper if the supervisor chooses Print for signature; the same upload rules apply. |
| PR-PAP-08 | **Supervisor without a sign-in** (PR-RQ-01): the review is done manually. HR prints the blank form for the supervisor, the supervisor fills it in on paper and holds the meeting, and HR enters the ratings and comments from the paper and uploads the signed copy. The record shows "Entered by HR on behalf of {supervisor}". Such reviews are assigned to HR from the start and appear in HR's task list. |

---

## 6. Progress Tracking and Dashboards

| ID | Requirement |
|---|---|
| PR-TRK-01 | **Cycle dashboard (HR)**: for a cycle, the number and percentage of reviews in each stage (funnel), completion percentage overall and by department, the number overdue, the number entered by HR for supervisors without a sign-in, and the number of paper reviews waiting for a signed upload. Clicking any number opens the filtered list. |
| PR-TRK-02 | **Review list (HR)**: one row per review: employee, employee number, department, job title, form, reviewer, paper / in-system, stage, waiting on, stage due date, days overdue, last activity. Filter by stage, department, form, reviewer, overdue, paper. Sort on any column; export to Excel. |
| PR-TRK-03 | **Overdue and stuck**: a view of reviews that are overdue or have had no activity for N days (configurable), grouped by the person they are waiting on, with a "remind" action for one, several or all. |
| PR-TRK-04 | **Supervisor — My reviews to do**: each employee they review, with current stage, what they owe and by when, KPI status summary, last note date, and paper / in-system. |
| PR-TRK-05 | **Department manager — My department**: every review in the department with its stage, and the department's KPI sets and their approval state. |
| PR-TRK-06 | **Employee — My reviews** (employees with a sign-in): current review with its stage, KPIs and shared notes, and past closed reviews (employee-visible parts only). |
| PR-TRK-07 | **Probation tracker (HR)**: every employee in probation, with their 4, 10 and 16-week checkpoint dates and the state of each checkpoint (§9). Overdue checkpoints are highlighted. |
| PR-TRK-08 | **Employee history (HR, the department manager and the current supervisor)**: all of an employee's reviews across cycles on one page: probation checkpoints, semi-annual, annual, overall rating per review, PIPs, development goals and promotion recommendations. This is the record HR uses for promotion and discipline decisions. |
| PR-TRK-09 | **Rating distribution**: per cycle and form, the distribution of ratings by department and by supervisor, compared with the target distribution if one is set (guidance only). |
| PR-TRK-10 | **Activity log per review**: every stage change, submission, return, reassignment, due-date change, rating change, upload and reopen, with who and when. |

---

## 7. Calibration

Calibration is used (PR-RQ-02).

| ID | Requirement |
|---|---|
| PR-CAL-01 | HR creates a calibration session in a cycle: name, scope (departments, a form, or a hand-picked list of reviews), facilitator (HR), participants (supervisors and department managers), meeting date. A review can be in only one open session. Reviews on different forms (different rating scales) are calibrated in separate sessions. |
| PR-CAL-02 | A review enters calibration when its assessment is submitted. The session view shows each employee's ratings, calculated score (if any), overall rating, previous review results, KPI summary and supervisor comments. |
| PR-CAL-03 | The session view shows the live distribution of overall ratings against the target distribution (if set; guidance only, never enforced), grouped by supervisor or department. |
| PR-CAL-04 | No 9-box. |
| PR-CAL-05 | During the session the facilitator can change an item rating or, on forms without a calculated score, the overall rating. A reason is required for every change. Changes are drafts until the session is **published**. |
| PR-CAL-06 | On publish, the final ratings are written to the reviews, supervisors are notified of every change with the reason, and each review moves to Ready to share. |
| PR-CAL-07 | The audit trail keeps every rating change in the session (from, to, reason, who, when), not only the last one. |
| PR-CAL-08 | Calibration notes are visible only to HR and the session participants, and to participants only while the session is open. |

---

## 8. Performance Improvement Plan (PIP)

| ID | Requirement |
|---|---|
| PR-PIP-01 | A PIP can be started by the supervisor from a review (PR-RES-05) or on its own at any time. HR must approve before the PIP is issued to the employee. |
| PR-PIP-02 | Content: performance gaps (what is expected vs. what is happening, with examples), improvement objectives with measures, support to be provided (training, coaching, resources), duration (30 / 60 / 90 days, or custom), checkpoint dates, and the consequences if objectives are not met (wording from an HR-maintained standard text). |
| PR-PIP-03 | States: **Draft → HR approval → Issued → In progress → Outcome recorded → Closed**, plus Cancelled. Issued requires the meeting date and the employee's acknowledgement, in the system or on signed paper (same rules as PR-RES-08/09 and §5.6). |
| PR-PIP-04 | Checkpoints: at each checkpoint the supervisor records progress per objective; an employee with a sign-in can add comments. Missed checkpoints show on HR's dashboard. |
| PR-PIP-05 | Outcomes: **Successfully completed**, **Extended** (new end date, reason, HR approval), **Not met** (HR decides next action outside this system). The outcome is acknowledged by the employee (system or paper). |
| PR-PIP-06 | A PIP is visible only to the employee (if they have a sign-in), the supervisor, the department manager and HR. Viewer grants include PIPs only if HR ticks "include PIPs". PIPs do not appear on calibration screens. |
| PR-PIP-07 | PIP records are never deleted by users; they follow the retention rule (PR-PRV-06). |

---

## 9. Probation Reviews

HR's probation form is the **Employee Progress Review (4/10/16 weeks)**. It is used for new employees **and for employees transferred or promoted into a new role**. One form records three checkpoints side by side.

| ID | Requirement |
|---|---|
| PR-PRB-01 | A probation review is **one review with three checkpoints**: 4, 10 and 16 weeks after the start date. The start date is the hire date for new employees, or the date of the transfer or promotion. Each checkpoint has its own due date, task and stage. |
| PR-PRB-02 | **Automatic creation**: when Staff receives a new employee with a hire date (§11.3), a probation review is created, unless HR has switched this off for a pay type or job title. When an employee's job title or department changes in Staff, HR gets a task: "start a progress review for this transfer / promotion?", with yes or no. |
| PR-PRB-03 | **At each checkpoint** the supervisor rates each competency on the form's 3-level scale (Needs Improvement / Meets Expectations / Exceeds Expectations) in that checkpoint's column. Earlier checkpoints' ratings are shown read-only. |
| PR-PRB-04 | **At every checkpoint** (4, 10 and 16 weeks) the supervisor also gives an **overall rating**, and the supervisor and employee sign (PR-RQ-11). The form therefore shows an overall rating and signature lines per checkpoint. Strengths and accomplishments, areas for improvement and development goals are **optional at 4 weeks and required at 10 and 16 weeks** (PR-RQ-16). |
| PR-PRB-05 | Each checkpoint is shared and acknowledged like any review (in system or on paper, §5.6). Calibration does not apply to probation. |
| PR-PRB-06 | **Outcome** after the 16-week checkpoint (optional, form-controlled): **Confirm**, **Extend** (new end date; HR approval) or **Do not confirm** (HR approval). |
| PR-PRB-07 | Until hire dates arrive from the ADP export, HR starts each probation review by hand, entering the start date. |

---

## 10. Confidentiality, Privacy and Audit

| ID | Requirement |
|---|---|
| PR-PRV-01 | Access is per review and per field according to §2 and §5. The server enforces every rule; hiding a field in the screen is not enough. |
| PR-PRV-02 | System administrators, IT staff and other modules have no access to review content unless granted `hr.performance.admin` or a viewer grant by HR. Database-level support access is outside this module but should be logged by IT. |
| PR-PRV-03 | Viewing a review by anyone other than the employee, their supervisor and their department manager is logged (who, when). Every export, print and grant is logged. |
| PR-PRV-04 | (Not used) Peer feedback. |
| PR-PRV-05 | The AI Assistant and the AI Financial Analysis module do **not** index or answer questions about performance reviews. Any future AI-assisted writing (e.g. drafting a summary from progress notes) is opt-in per user, uses only the content the user can already see, and follows the platform rule that application AI calls use the Haiku model. |
| PR-PRV-06 | **Retention**: closed reviews, PIPs, signed paper scans and audit logs are kept for the length of employment plus **7 years**, then purged by a scheduled job. "Left" is the date the employee was marked Left in Staff. Users cannot delete submitted content. |
| PR-PRV-07 | An employee with a sign-in can download a PDF of all their own closed, employee-visible reviews. An employee without one asks HR, who can print it. |
| PR-PRV-08 | E-mails do not contain ratings or review text; they say what action is needed and link to the review. User-entered text that does appear in e-mails (e.g. a return comment) is escaped. |
| PR-PRV-09 | Uploaded signed papers are stored as attachments of the review with the same access as the review itself. |

---

## 11. Organisation Data and Reviewer Changes

### 11.1 Where employee data comes from

| Data | Source | Notes |
|---|---|---|
| Employee, employee number, name, job title, department, status (active / on leave / left) | **Staff** (employee master, kept up to date from the ADP roster HR uploads every two weeks; Non-ADP staff entered by hand) | Reviews belong to the Staff employee, not to a user account. |
| Hire date, pay type | **Staff**, once the ADP export includes them (§11.3) | Hire date drives probation and the forms' "Length of Service". Pay type is used for filters and reports; it no longer decides the form, since hourly and salaried staff use the same form today (PR-CFG-06). |
| Manager | **Staff**: a **Manager** tick set by HR (§11.3, PR-RQ-15) | Decides who gets the manager form (PR-CFG-06). |
| UniOps sign-in | The user account linked to the Staff employee (by employee number) | No linked active account → paper review (§5.6). |
| Supervisor (reviewer) | **Org Chart**: the nearest person above the employee who is not a lead hand (PR-ORG-02) | The user account's supervisor field is **not** used. It is deliberately left empty for most users so purchasing approvals stay simple. |
| Department manager | **Org Chart**: the head of the employee's department | |
| Department | Staff → departments (MDM) | Population rules, department scope, KPI sets. |

### 11.2 Requirements

| ID | Requirement |
|---|---|
| PR-ORG-01 | The reviewer and department manager are recorded on each review at launch. |
| PR-ORG-02 | **Who reviews** (PR-RQ-01): supervisors always review; **lead hands never do**, because they have no direct reports. The reviewer is the nearest person above the employee on the Org Chart whose job title is not on HR's "does not review" list (default: Lead Hand). If that person has no UniOps sign-in, the review is done manually by HR (PR-PAP-08). HR can change the reviewer of any review (PR-CYC-22). |
| PR-ORG-03 | **Supervisor change during a cycle**: when the person above an employee on the Org Chart changes, HR gets a task to confirm the reviewer change for each open review. It is not automatic, because the old supervisor may be the right person to finish a review for a period they supervised. On confirmation, open tasks move to the new reviewer; content already written by the old supervisor is kept and attributed to them. |
| PR-ORG-04 | Optionally (form setting), when the previous supervisor supervised the employee for more than a set part of the period, the previous supervisor is asked for input before the new supervisor's assessment. |
| PR-ORG-05 | **Employee leaves** (marked Left in Staff): open reviews and probation checkpoints are withdrawn automatically with reason "left the company"; open tasks for those reviews are closed. HR is notified. Closed reviews are kept (PR-PRV-06). |
| PR-ORG-06 | **Reviewer is inactive or absent**: HR can reassign any step to another user, or take it over (PR-PAP-08), with a reason. |
| PR-ORG-07 | **Job change**: a change of job title or department in Staff offers HR a transfer / promotion progress review (PR-PRB-02). A change of position also moves future reviews to the new position's form and KPI set. |

### 11.3 Hire date, pay type and the Manager tick in Staff

HR uploads the ADP roster to Staff every two weeks. Today the export has six columns, and none of them is hire date or pay type. **HR has confirmed it can add both** (PR-RQ-06). This needs a change to the Staff import (EMPLOYEES.md), outside this module: two optional columns, **Hire Date** and **Pay Type**, are stored on the employee and shown in Staff. Once they are there, probation reviews start automatically. Until then, HR enters the start date by hand (PR-PRB-07).

The same Staff change adds a **Manager** tick on the employee (PR-RQ-15). It is not in the ADP export: HR sets it, first from HR's list of all managers (PR-OI-09) and then whenever someone becomes or stops being a manager. The Org Chart shows it. The manager form follows the tick (PR-CFG-06). Until the Staff change exists, HR picks the form per employee.

---

## 12. Tasks and Notifications

Every to-do is a Task Inbox task with a clear owner, and every task closes itself when its reason goes away (stage moves on, review withdrawn, reviewer reassigned, cycle cancelled). E-mail follows the platform notification outbox settings (immediate or digest per task type). Employees without a sign-in get no tasks or e-mails.

| Task | Owner | Created when | Closed when |
|---|---|---|---|
| Set KPIs for {position} | Department manager | HR asks the department for a position's KPIs, or HR returns a set | Set submitted |
| Review KPI set for {position} | HR | Department manager submits a set | Approved / returned |
| Confirm KPIs for {n} employees | Supervisor | Weighted-form cycle launched | Confirmed for all; withdrawn; reassigned |
| Record KPI actuals | Supervisor or department manager | Each tracking period ends with no actual entered (if the form sets a frequency) | Actual entered; period closed |
| Check-in due | Supervisor | Expected check-in window passes with none recorded (if frequency set) | Check-in recorded; window ends |
| Complete review for {employee} | Supervisor, or HR when the supervisor has no sign-in | Assessment phase opens, or a probation checkpoint is due | Submitted; reassigned; withdrawn |
| Run calibration | HR | All reviews in a session's scope are submitted | Session published |
| Share review with {employee} | Supervisor (or HR) | Calibration published, or a probation checkpoint submitted | Shared or printed; withdrawn |
| Acknowledge your review | Employee (with sign-in) | Review shared | Acknowledged; HR closes as not acknowledged |
| Upload signed review for {employee} | Supervisor (or HR) | Review printed for signature | Signed paper uploaded; refusal recorded; HR closes |
| Start a progress review for {employee}? | HR | Job title or department changed in Staff | Started / dismissed |
| Follow up disagreement | HR | Employee records disagreement | HR records outcome |
| Confirm reviewer change | HR | The person above the employee on the Org Chart changes during an open review | Confirmed / dismissed |
| Approve PIP / extension / probation outcome | HR | Submitted | Decided |
| PIP checkpoint | Supervisor | Checkpoint date reached | Checkpoint recorded |

Reminders (UAT round 1, §16.4): reminders go out **on Mondays only**, from 07:00 (Toronto time). Each Monday every open step that is overdue or due within the next 7 days is reminded once, whether it is a probation checkpoint or a cycle step. A step whose task was created that Monday or in the 12 hours before is not reminded, since its first e-mail has just gone out. A step HR has already reminded that Monday is not reminded again. HR's *Remind* (PR-CYC-23) sends at once on any day. There is also a weekly overdue summary on Mondays: one task for HR counting every overdue review (and every review waiting on an inactive reviewer, PR-ORG-06), and one task for each department manager counting the overdue reviews in their department. A summary task that appears on another day (or on Monday before 07:00) is in the Task Inbox at once and is e-mailed on the Monday. The department manager's task links to *My team → Overdue in my department*. A department manager without an active sign-in gets no task; HR's count includes those reviews, and HR's task and the *Overdue* page name those departments (§16.5). Supervisors get their own step reminders instead of a summary.

---

## 13. Configuration (HR)

HR uses its own forms (§13.1). The system must reproduce them, not force HR into a built-in form.

| ID | Requirement |
|---|---|
| PR-CFG-01 | **Rating scales belong to forms.** Each form has its own scale: number of levels, and for each level a number, label and description (HR's "rating guideline"). A scale in use by a launched review cannot be changed, only copied to a new version. |
| PR-CFG-02 | **Competencies**: each competency has a name, a description (HR's forms use bullet points of expected behaviour), and optionally a description per level. A competency can be reused across forms; Safety, for example, is on all four. |
| PR-CFG-03 | **Form builder**: header fields (date, supervisor name and title, employee name and title, hire date and length of service, review period, review date, all filled from Staff and the Org Chart); sections in HR's order. Section types: KPIs / responsibilities, competencies, comments, development goals, overall rating, employee comments, acknowledgement text, signature lines. Columns per section where the form has them (e.g. the probation form's 4 / 10 / 16-week columns). Optional steps on or off: self-assessment (off), second-level review (off), calibration (on for cycles). There is a preview as supervisor and as employee, and a print preview. Forms are versioned on launch. |
| PR-CFG-04 | **Scoring rules** (forms with a calculated score): section weights, how a section score is computed (average of ratings, or weighted by item weights), the total, the rounding, and the **score bands** that map a total to a performance level. For forms without a calculated score, the overall rating is picked from the form's scale, or the form has no overall rating. |
| PR-CFG-05 | **Loading HR's forms**: the four current forms (§13.1) are set up once with the form builder, and HR checks the printed output against the Word / PDF originals before go-live. Department KPI sets can also be imported from an Excel sheet (department, job title, KPI, target, weight), with a preview and validation (weights total 100% per position). |
| PR-CFG-06 | **Form assignment rules**: which form applies, by manager status, job title and department. More specific rules win over general ones, and HR can override the form for one employee. Default rules today (PR-RQ-13): probation → probation form; employees with the **Manager** tick in Staff (PR-RQ-15, §11.3) → manager form; everyone else, **salaried and hourly** → salaried form. When a position gets an approved KPI set, HR can switch it to the weighted form (PR-GOAL-06). |
| PR-CFG-07 | **Target distribution** (optional): percentage per level of a form's scale, shown in calibration as guidance only, never enforced. |
| PR-CFG-08 | **Standard texts and settings**: acknowledgement wording, form header and footer (e.g. the company address line), PIP consequence wording, reminder settings, inactivity threshold, and the "does not review" job title list (PR-ORG-02). |
| PR-CFG-09 | **Viewer grants** (PR-ROL-03): grant, list and remove read access by person, scope and end date. |

### 13.1 HR's current forms (received 2026-11-17)

| Form | Used for | Rating scale | Rated content | Overall rating | Other parts |
|---|---|---|---|---|---|
| **Employee Progress Review (4/10/16 weeks)** | Probation: new employees, and employees transferred or promoted to a new role (§9) | 3 levels: 1 Needs Improvement, 2 Meets Expectations, 3 Exceeds Expectations | 4 competencies, each rated at 4, 10 and 16 weeks: Safety, Continuous Improvement, Initiative, Technical Skill | Picked: Needs Improvement / Meets / Exceeds | Strengths and accomplishments, areas for improvement, development goals; supervisor and employee signatures |
| **Employee Progress Review — Annual (manager form)** | Managers, at both the semi-annual and the annual review | 3 levels (as above) | 6 competencies, each with a comment: Safety, Skill, Result (KPI, task completion), Attitude, Teamwork, Leadership | None on the form | Comments; employee and manager signatures; header has hire date and length of service |
| **Employee Progress Review (salaried staff)** | Salaried staff, semi-annual and annual | 4 levels: 1 Does Not Meet Expectations, 2 Needs Improvement, 3 Meets Expectations, 4 Exceeds Expectations | 4 competencies, each with a comment: Safety, Continuous Improvement, Initiative, Technical Skill | None on the form | Supervisor summary (key strengths, areas for growth and development), supervisor comments, employee comments; signatures |
| **Performance Review Form (weighted)** | Coming soon: positions whose department KPIs are ready. In future, **all positions** | 5 levels: 5 Exceptional, 4 Exceeds Expectations, 3 Meets Expectations, 2 Needs Improvement, 1 Unsatisfactory | **Results / Job Performance**: up to 5 KPIs or responsibilities, each with target, weight (total 100%), actual result and rating. **Core Competencies**: Communication; Teamwork & Collaboration; Accountability, Reliability & Initiative; Problem Solving, Judgment & Continuous Improvement; Quality; Safety | **Calculated**: section scores × section weights = total out of 5.00, mapped by bands (4.50–5.00 Exceptional, 3.75–4.49 Exceeds, 3.00–3.74 Meets, 2.00–2.99 Needs Improvement, 1.00–1.99 Unsatisfactory) | Manager comments per section; key strengths, areas for improvement, summary; goals for next period; employee comments; acknowledgement text; employee, manager and HR signatures |

What this means for the system:

- **Four forms with three different scales.** The answer "5 levels" (PR-D02) applies to the weighted form. The other forms keep their own scales until HR changes them (PR-RQ-10).
- **Hourly employees' semi-annual and annual reviews** use the salaried form until the weighted form replaces it (PR-RQ-13).
- **Manager form vs. salaried form**: managers are the employees HR ticks as Manager in Staff, loaded first from HR's list (PR-RQ-13, PR-RQ-15, PR-CFG-06).
- **The weighted form's maths** is as printed: 60% results / 40% competencies, and the results score weighted by the KPI weights (PR-RQ-08, PR-RQ-09, PR-RES-04). The form's "Rating is average" means the weighted average. The 70 / 30 of round 1 (PR-D13) is replaced.
- **Probation form**: an overall rating and signatures at each of the three checkpoints (PR-RQ-11, PR-PRB-04); the printed layout gets one overall rating and signature line per checkpoint. The text sections are optional at 4 weeks and required at 10 and 16 weeks (PR-RQ-16).

---

## 14. Delivery Phases (proposal)

| Phase | Content | Why first |
|---|---|---|
| **P1 — HR's forms and the core cycle** | Rating scales, competencies, form builder with scoring rules and print layout, and HR's four forms loaded. Probation reviews with 4/10/16-week checkpoints (start date entered by HR). Semi-annual and annual cycles, population from Staff, reviewer from the Org Chart (with the lead hand rule). Assessment, share, acknowledgement in the system **and on paper**, HR entry for supervisors without a sign-in, close, PDF. HR dashboard, probation tracker, review list, supervisor, department manager and employee views. Task Inbox tasks and reminders, access rules, viewer grants, private notes, audit log. | Gives HR its current forms in the system, every employee covered, and progress tracking from the next probation and semi-annual review. |
| **P2 — KPIs and calibration** | Department KPI sets with HR review and Excel import, KPI readiness view, weighted form with calculated score, KPI tracking (actuals during the period), department KPI view. Calibration sessions, disagreement and reopen, employee history page, reports. Automatic probation once the hire date comes from Staff, and automatic form assignment from the Manager tick in Staff (PR-CFG-06). | Matches HR's plan: the weighted form starts as department KPIs arrive. |
| **P3 — Improve and grow** | PIP, development goals carried forward across forms, check-ins, and the options switched off today: self-assessment, second-level review, peer feedback. | Depends on HR's process maturing. |

Each phase would also need: the module's own app in the Portal navigation, the `hr.performance.admin` permission in the Access Control matrix, and guide-layer entries for the AI Assistant's module guide. The guide entries cover navigation help only, never review data (PR-PRV-05). The UI is English only, consistent with the other modules. P2's automatic probation needs the Staff import change (§11.3).

---

## 15. Out of Scope

- Compensation planning: merit budgets, salary increase calculation, bonus calculation, payroll. Only a merit *recommendation* is recorded (PR-RES-05). Automatic increases for hourly employees stay outside this system.
- Engagement and pulse surveys.
- Learning management (course catalogue, enrolment). Development goals can reference training by name only.
- Recruiting and onboarding.
- Disciplinary and termination processes, beyond recording a PIP outcome. Review history is available to HR as evidence (PR-TRK-08).
- Time and attendance.
- Creating UniOps accounts for plant employees or supervisors just for reviews (§5.6).
- Company-level KPI dashboards beyond the per-position KPIs used in reviews (PR-EXE-05).

---

## 16. Decisions Needed from HR (discussion list)

Round 1 (answered by Sana, 2026-11-12):

| # | Question | Proposal (v0.1) | HR answer | Built in as |
|---|---|---|---|---|
| PR-D01 | Which cycles do we run? | Annual, optional mid-year, probation | Probation, annual and semi-annual | §3 review types; §9; PR-CYC-07 |
| PR-D02 | Rating scale | 5 levels | 5 levels | Weighted form's scale. The other forms have 3 or 4 levels (§13.1, PR-RQ-10) |
| PR-D03 | Forced / target distribution? | Guidance only, never enforced | Agree | PR-CAL-03, PR-CFG-07 |
| PR-D04 | Who is reviewed? Plant hourly employees and sign-ins | Paper acknowledgement for those without sign-in | Hourly employees take part; they have no UniOps sign-in; signed paper acknowledgement is uploaded | §5.6 |
| PR-D05 | Employees covered by a collective agreement? | Separate form or excluded | Use our own forms and evaluation grid: KPI-based with weights for KPIs and job responsibilities. Employees with automatic increases are still evaluated, for our records (discipline, promotion); separate form or the standard one | §13, §13.1, PR-CFG-06, PR-TRK-08 |
| PR-D06 | Which steps in the first cycle? | Self + manager + second-level + calibration | No self-assessment now; keep it for the future | §5.1, PR-RES-01 |
| PR-D07 | Department heads see results for their departments? | Read-only after close | Yes, but only if HR gives access | PR-ROL-03, PR-CFG-09; see also PR-ROL-02 |
| PR-D08 | Allow private manager notes? | HR to decide | Yes, allow | PR-EXE-04 |
| PR-D09 | Capture "potential" and use a 9-box? | Not in the first cycle | Agreed | PR-RES-05, PR-CAL-04 |
| PR-D10 | Retention period | Employment + 7 years | Agreed | PR-PRV-06 |
| PR-D11 | Overall rating: calculated or judgement? | Calculated as reference; manager decides | Agreed | Weighted form: calculated by the form's rules (PR-RES-04). Other forms: picked |
| PR-D12 | Existing forms | HR to provide current forms | Agreed | Received 2026-11-17 (§13.1) |
| PR-D13 | Weighting | 70 goals / 30 competencies | 70 for KPIs / job responsibilities, 30 for competencies | Replaced in round 3 by 60 / 40 as printed on the form (PR-RQ-08) |
| PR-D14 | Should the employee see peer feedback? | Aggregated, unattributed, 3+ responses | Absolutely not | PR-WF-04 |

### 16.1 Round 2 questions

Answered by Sana, 2026-11-17.

| # | Question | HR answer | Built in as |
|---|---|---|---|
| PR-RQ-01 | Which reviews does a manager see? Who reviews when the direct manager has no sign-in? | **C, everyone in their department** (department manager only, PR-RQ-12). Lead hands never do performance reviews (they have no direct reports); supervisors always do. The next person up does the review. If they don't have UniOps access, it will be done manually. | PR-ROL-02, PR-ORG-02, PR-PAP-08; PR-RQ-12 |
| PR-RQ-02 | Second-level review and calibration in the first cycle? | Agreed with the proposal: calibration yes, second-level review no | §5.1, §7 |
| PR-RQ-03 | Please send the current forms | Sent: four forms | §13.1 |
| PR-RQ-04 | Who sets KPIs, and does HR check them? | Department managers set KPIs; HR reviews them | §5.2 |
| PR-RQ-05 | How do semi-annual and annual relate? | Same form; the annual review has the semi-annual results | PR-CYC-07 |
| PR-RQ-06 | Can HR add hire date and pay type to the ADP export? | Yes | §11.3 |
| PR-RQ-07 | Who gets full HR access? | HR Generalist Sana Shah and HR Manager RJ Noftall, both full access | §2 |

### 16.2 Round 3 questions

Answered by Sana, 2026-11-17.

| # | Question | HR answer | Built in as |
|---|---|---|---|
| PR-RQ-08 | Weighted form: 60 / 40 as printed, or 70 / 30 as in round 1? | **A: 60 / 40, as printed.** | PR-RES-04, PR-CFG-04, PR-D13 |
| PR-RQ-09 | Weighted form: is the Results score weighted by the KPI weights (3.85 in the form's example) or a plain average (3.80)? | **A: weighted by the KPI weights.** | PR-RES-04 |
| PR-RQ-10 | Keep each form's own rating scale, or move all forms to 5 levels now? | **Keep each form as it is today.** | PR-CFG-01, §13.1 |
| PR-RQ-11 | Probation: rate only at 4 and 10 weeks, or discuss and sign at every checkpoint? | **Overall rating and signatures at each checkpoint.** | PR-PRB-04, PR-PRB-05; follow-up PR-RQ-16 |
| PR-RQ-12 | Does "everyone in their department" also apply to every supervisor? | **The department manager sees the whole department. A supervisor sees only the employees they review.** | PR-ROL-02 |
| PR-RQ-13 | Which form do hourly employees get at semi-annual and annual reviews? Who counts as a manager? | **They get the salaried form for now. HR will send a list of all managers; it will be reflected in the Org Chart.** | PR-CFG-06, §13.1; follow-up PR-RQ-15 |
| PR-RQ-14 | Can KPIs be adjusted for one employee, and by whom? | Not answered in round 3 | Asked again as PR-RQ-14 in §16.3 |

### 16.3 Round 4 questions

Answered by Sana, 2026-11-18.

| # | Question | HR answer | Built in as |
|---|---|---|---|
| PR-RQ-14 | Can KPIs be adjusted for one employee, and by whom? (Proposed: only the department manager, with a reason, and HR sees every change.) | **Agree with the proposal.** | PR-GOAL-04 |
| PR-RQ-15 | How does the system know who is a manager? (Proposed A: HR ticks "Manager" in Staff, loaded once from HR's list.) | **Agree with the proposal.** | PR-CFG-06, §11.1, §11.3, PR-OI-09 |
| PR-RQ-16 | Probation: are strengths, areas for improvement and development goals also written at 4 and 10 weeks? | **Optional at 4 weeks, required at 10 and 16 weeks.** | PR-PRB-04, §13.1 |

### 16.4 UAT round 1 answers

HR's answers to the questions raised during the first round of user acceptance testing (recorded 2026-12-14).

| # | Question | HR answer | Built in as |
|---|---|---|---|
| A | Should department managers also get a weekly summary of their department's overdue reviews? | **Yes.** | Built: one task per department manager, "Overdue performance reviews in your department: n" (a count, no names), e-mailed on Mondays while n is above 0 and closed when it reaches 0. It opens *My team → Overdue in my department* (`/performance/team/overdue`). Department manager as on *My team* (the review's department manager); one without an active sign-in gets no task. §12 |
| B | When should reminders go out? | **Weekly, every Monday.** | Built: on Mondays only, every open step that is overdue or due within the next 7 days, once per Monday. Nothing is sent "N days before" or on the first overdue day any more, so the reminder-days setting is no longer used. HR's *Remind* is unchanged. §12 |
| C | Does a probation **Confirm** outcome also wait for HR's approval? | **No.** | Unchanged: only Extend and Do not confirm need HR's approval (PR-PRB-06). |
| D | Is one view log entry per person and review every 15 minutes enough? | **Yes.** | Unchanged (PR-PRV-03). |
| E | Does the PDF need to print Chinese text? | **No, not needed.** | Unchanged. |

### 16.5 UAT round 2 answers

Recorded 2026-12-21.

| # | Question | HR answer | Built in as |
|---|---|---|---|
| A | Automatic reminders only on Mondays, for steps overdue or due within 7 days: is that what you meant? | **Yes.** | Unchanged (§12). |
| B | Monday e-mails at 07:00 Toronto time? | **Yes.** | Unchanged (§12). |
| C | Should HR be told separately which departments have no manager to receive the weekly summary? | **Yes, HR should be told separately.** | Built: HR's weekly overdue task and e-mail, and the *Overdue* page, name each department with late reviews that reach no department manager (nobody heads it, or the head has no active sign-in), with the number of reviews. The head's own review is not counted: it has no department manager by design. §12 |

---

## 17. Related Documents

- PORTAL.md — sign-in, roles, Access Control matrix, Task Inbox, notification outbox, Data Maintenance.
- EMPLOYEES.md — Staff employee master, ADP roster import, Org Chart (the source of employees, supervisors and department managers for this module). The hire date and pay type columns and the Manager tick (§11.3) are a change there.
- EPMS.md §3.7, §3.9 — Task Inbox and notification behaviour shared by all modules; §3.19–3.20 AI Assistant and UI conventions.
- SAFETY.md — the other HR-owned module (training records may later feed development goals).

### References (market review, §1.2)

- PerformYard, "Lattice vs 15Five vs Culture Amp: A Research-Backed 2026 Comparison" — https://www.performyard.com/articles/lattice-vs-15five-vs-culture-amp
- Culture Amp Support, "Create and share calibration views" — https://support.cultureamp.com/en/articles/10425688-create-and-share-calibration-views
- Culture Amp, "Performance review calibrations: what you need to know" — https://cultureamp.com/blog/performance-review-calibrations
- SAP Learning, "SAP SuccessFactors Performance Management Administration — Adding and Modifying Route Maps" — https://learning.sap.com/courses/sap-successfactors-performance-management-administration/adding-and-modifying-route-maps
- SAP Learning, "Adding and Modifying Calibration Route Maps" — https://learning.sap.com/courses/sap-successfactors-calibration-administration/adding-and-modifying-calibration-route-maps
- Confirm, "Best performance calibration software 2026" — https://www.confirm.com/blog/best-performance-calibration-software-2026-top-8-tools
- G2, "Best performance management software" — https://learn.g2.com/best-performance-management-software
- Profit.co, "Features to look for in performance management software" — https://www.profit.co/blog/performance-mgmt-software/features-to-look-for-in-performance-management-software/
- Teamflect, "Performance review software features" — https://teamflect.com/comparisons/performance-review-software-features
- Lattice, "Performance improvement plan process: a documentation guide" — https://lattice.com/articles/performance-improvement-plan-process
- Creately, "SOC 2 performance review process" (Culture Amp / BambooHR cycle set-up) — https://creately.com/process/soc2/performance-review/

---

## 18. Version History

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-10-23 | First draft for discussion. |
| 0.2 | 2026-11-17 | HR round 1 built in; round 2 questions added (§16.1). |
| 0.3 | 2026-11-17 | HR round 2 and HR's four forms built in; round 3 questions added (§16.2). |
| 0.4 | 2026-11-17 | HR round 3 built in; round 4 questions added (§16.3). |
| 0.5 | 2026-11-18 | HR round 4 built in. All HR questions answered. |
| 0.6 | 2026-11-18 | Implementation started as the first feature of the HR module. |
| 0.7 | 2026-11-18 | Review cycles built. |
| 0.8 | 2026-11-19 | Viewer grants, reminders, the Overdue view, employee history and the split My team built (see the summary at the top). |
| 0.9 | 2026-12-14 | UAT round 1 answers (§16.4): Monday-only reminders and the department managers' weekly overdue summary built. |
| 0.10 | 2026-12-21 | UAT round 2 answers (§16.5): HR is told which departments have no manager to receive the weekly summary. |

## 19. Open Items

| # | Item | Status |
|---|---|---|
| PR-OI-01 | HR decisions PR-D01 … PR-D14 | Answered 2026-11-12; built in |
| PR-OI-02 | Staff change (§11.3): hire date and pay type columns in the ADP export and the Staff import, and the Manager tick | HR confirmed it can export the columns; the Staff change is not started |
| PR-OI-03 | Every employee to be reviewed needs a position on the Org Chart with a suitable reviewer above them (PR-ORG-02). Gaps, and reviews HR will have to enter for supervisors without a sign-in, are to be counted before the first launch. | Open |
| PR-OI-04 | Legal review of acknowledgement wording, PIP wording, private notes, the "refused to sign" handling and retention (Ontario) | Open |
| PR-OI-05 | HR's forms | Received 2026-11-17 (§13.1); printed output to be checked by HR against the originals before go-live (PR-CFG-05) |
| PR-OI-06 | Round 2 questions PR-RQ-01 … PR-RQ-07 | Answered 2026-11-17; built in |
| PR-OI-07 | Round 3 questions PR-RQ-08 … PR-RQ-14 | Answered 2026-11-17 and built in; PR-RQ-14 answered in round 4 |
| PR-OI-08 | Department KPI sets: HR is collecting them from each department | Open (HR) |
| PR-OI-09 | List of all managers (PR-RQ-13), to set the Manager tick in Staff (PR-RQ-15) | Open (HR will send) |
| PR-OI-10 | Round 4 questions PR-RQ-14 … PR-RQ-16 | Answered 2026-11-18; built in |
| PR-OI-11 | UAT round 1 questions A … E (§16.4) | Answered; A and B built 2026-12-14, C to E need no change |
