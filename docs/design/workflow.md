# Workflow in the base: states, transitions, who may move a record, and how it is shown (design note)

Status: **in Demo v1 (the user, 2026-12-18): built with the components of `components.md`.** Q4 is answered by the
user: React Flow (`@xyflow/react`) beside a plain-words list. Q1, Q2, Q3, Q5, Q6, Q7: the recommended answers below,
unless the user overrules. Branch `feat/base-demo`.
This note is what the base would offer a module (Sales first, VMS next) for a record that moves through states.
Rule: the base is not weaker than the module it replaces, and it does not copy a weakness.

## 1. What exists (read from git only)

### 1.1 Sales (dev/amir)

- **Six machines** (`app/domain/status.py`): the order's Fulfillment (14 states) and Invoice (9), a Transfer (11), and
  the documents' Inbound file, Outbound file and Ack. Each is a `StateMachine` built from an allowed-transition table transcribed from PRD 9.1, with
  **hold states**. On Hold remembers the status it came from (`<field>_before_hold`) and may only return there or go
  to its own explicit targets.
- **`transition(entity, to, actor=, events=)`** refuses anything not in the table. It sets the field and raises a
  `StatusChanged` event; a transition nobody hears about is a bug. `bind(Model)` makes the audit trail write an
  old/new row for every transition.
- **What people see is derived, never stored** (`order_status.py`). There is one display Status (Draft, To Fulfill,
  Sent, Fulfilling, Shipped, To Invoice, Completed, On Hold, Cancelled), an On Hold reason (11 reasons) and a Detail.
  Each rule is written once as data: run over Python values it is the row's status; run over SQL columns it is the
  CASE that every list filter, sort, group and Home count uses.
- **`status_help.py`**: one plain-words text per status and per hold reason, with the buttons each text names.
  The badge shows it, and a test checks every button is a real label.
- **Who may move an order**: each button is a record action with its own key (`sales.operate`, `sales.settle`…). The
  action's `check` refuses with words when the state does not fit ("Already on hold"), and the button shows disabled
  with that reason. Effects (a 940, an email, a Shopify write) go through the outbox, never inline.
- **Weaknesses not to copy**: the state is checked in each action by hand (the table and the checks can drift); there
  is no "which transitions are open to me on this record" read; and nothing lets an administrator narrow a transition
  by data (only by key).

### 1.2 VMS (dev/amir, `vms-api`, and `approval-api`)

- **Two vocabularies on one row**:
  - the user-facing `Visit.status`: pending_approval, confirmed, checked_in, checked_out, cancelled, no_show;
  - the approval engine's `approval_status`: draft, submitted, in_review, approved, returned, rejected, cancelled,
    plus `approval_step_idx`.
- **Approval is a separate service** (approval-api). Its steps (Department Manager, Zone Manager, …) are set in
  Portal → Admin → Approval Workflows; each step gives one task per approver, and the first to act decides. vms-api
  snapshots the zone's managers onto the visit before it calls the engine over HTTP.
- **Status is synced on read**: `sync_status_from_approval` moves the visit once the engine is done. One-shot flags
  (`host_notified_at`, `reminder_sent_at`…) keep e-mails from repeating. No-show is a scheduler moving confirmed →
  no_show.
- **Weaknesses not to copy**: two services writing one row; a status that changes on someone's read; no table of
  allowed moves (any code may set any status); flags instead of a history.

### 1.3 The base today

- `state.py`: the same `StateMachine` as Sales (the table, hold states, `bind`, `StatusChanged`, an audit row per
  transition).
- **Record actions** (`bulk_actions.Action`): a key per action, `reason` none/optional/required, `check` (refuses with
  words), `confirm`, `sends`, dry run, one or many records, each in its own savepoint. `/allowed` and the record's ⋯
  show an action disabled with its reason.
- **P1.2 data rules**: read/write/delete/export cells per role, with conditions over fields (tree, person, state,
  time). §5 of that note: "Edit only while status = Draft" is an Edit cell condition; state-machine actions are
  writes.
- The **audit log** (who, when, before/after, reason, Login-as marked), the **outbox**, **help texts**
  (`help_texts.py`) and **notification rules** (note (b), not built).

### 1.4 The user's examples (the components shared on 2026-12-14)

The pictures showed three parts, and each maps to something here:

1. **"What this discount does"**: one plain sentence for the whole rule. Here: a workflow, and each transition, says
   in words who may do it and when ("A Zone manager approves a visit while it is Submitted; a reason is required").
2. **"Edit criteria"**: AND/OR blocks with a short note under each choice. Here: the transition's data condition,
   edited with the P1.2 ConditionBuilder (the same words as the Data access tab, not a second editor).
3. **A node diagram** (React Flow): the states as boxes and the transitions as arrows. Here: a **read-only** map
   beside the plain-words list, never the only way to read or change it (a canvas is poor by keyboard, on a phone
   and to a screen reader).

## 2. What a module declares

One declaration per status field, next to the model, replacing the bare `StateMachine`:

```python
VISIT = Workflow(Visit, field="status", name="visit", states=[
    State("pending_approval", "Waiting for approval", tone="warning", help="…"),
    State("confirmed", "Confirmed", tone="info"),
    State("checked_in", "On site", tone="success"),
    State("checked_out", "Left", tone="neutral", final=True),
    State("cancelled", "Cancelled", tone="neutral", final=True),
    State("no_show", "No show", tone="danger", final=True),
], transitions=[
    Transition("approve", "pending_approval", "confirmed", key="vms.visits.approve", label="Approve"),
    Transition("check_in", "confirmed", "checked_in", key="vms.visits.desk", label="Check in",
               guard=on_visit_day),
    Transition("cancel", ["pending_approval", "confirmed"], "cancelled", key="vms.visits.manage",
               label="Cancel visit", reason="required", confirm="The host is told."),
    Transition("no_show", "confirmed", "no_show", system=True),        # the scheduler only, never a button
], holds={...})
```

- **States**: a key, a label, a tone (for the badge), whether it is final, and its help text. The help is the text
  `status_help.py` keeps today, served by `help_texts.py`, so one source serves the badge and the guide layer.
- **Transitions**: an id, from (one or several), to, a label, a key, and optional `reason`, `confirm`, `sends`,
  `guard`, `condition` (§3.2), and `system=True` (the scheduler or an integration only, never a person).
- **Checked at start-up**: every state has a row, each from/to is a state, each key is a declared permission, a final
  state has no way out, and each label is unique per from-state. A test-time helper lists every pair, as Sales'
  PRD comparison test does now.
- **A transition is a record action**: the base builds the `Action` from it, with the key, reason, confirm, sends, one
  or many, the dry run, and the savepoint per record. A module writes no action for a move, so the table and the check
  cannot drift (Sales' weakness).

## 3. Who may move which record

### 3.1 The key

Each transition has its own key, so an administrator can let a role Approve and not Cancel. Several transitions may
share one key (e.g. every desk move: `vms.visits.desk`).

### 3.2 A data condition per transition (P1.2)

- **Default**: a transition is a write, so the role's **Edit** cell applies: a person moves only rows they may edit.
  This is P1.2 as built.
- **Optional, per transition**: `condition=True` gives the transition its own row on a role's Data access tab
  ("Approve: visits in my zone", "Cancel: visits I host"). It is edited with the same ConditionBuilder and the same
  field kinds (tree, person, state, time) and words. It is always ⊆ the Edit cell, as every P1.2 action is ⊆ read.
  Built in slice 5b (components.md §4: how it is stored, joined over roles, and shown).
- The record's own state is never a data condition: the table already says from where a transition starts. A data
  condition is about *which* records (zone, unit, owner, amount), not *when*.

### 3.3 A reason

`reason="required"` on chosen transitions (Cancel, Reject, Return for edit). The dialog asks for it and the server
refuses an empty one, as record actions do now. It goes into the audit row and the history.

### 3.4 Guards a module adds

`guard(uow, record) -> None | str` is the module's own rule ("only on the visit day", "not while a 940 is out"). It
returns why not, in words, and the button shows that reason. It runs at three points:
- when the record's actions are listed (`/allowed`): the button is disabled with the reason;
- in the dry run: the record is skipped with the reason;
- in the run, under the record's lock: refused with the same words.

A guard reads; it never writes or calls out.

Limits, accepted:
- The key and the data rules are judged when the request starts. A right taken away while the step waits for the
  record's lock does not stop that one step; the next request is refused.
- Whether a step takes the record out of sight (`leaves_sight`) is computed from the person's own View rule, so it
  may tell something of a field that rule names even if the field is hidden from them, as taking the step would.
- A child record's step asks its parent's Edit rule (as the save does); its own Edit/Remove flags in the record's
  meta do not yet.

### 3.5 History

Every transition writes one row a person can read: who, when, from, to, the transition's label, the reason, and
Login-as if any. These are the audit rows `bind` already writes, so no new store. The record's History tab shows them
as "Approved by Dana Clarke · Waiting for approval → Confirmed · reason". The audit log's Changes tab finds them by
record type and transition.

### 3.6 Side effects

A transition's effects (an e-mail to the host, a file to a warehouse, a task for an approver) are **outbox rows
written in the same transaction**, sent after commit, with the outbox's retry and "outcome unknown" rules. Never a
call inside the transition. `StatusChanged` stays the event that notification rules (note (b)) and tasks (gap 4)
listen to.

## 4. The API and base-ui

- **`/meta`** carries the workflow: states with labels, tones and help; transitions with labels, from/to, whether a
  reason is needed, and the plain-words summary (§1.4).
- **Per record**: the open transitions for this person, each `{id, allowed, why_not}` (the existing `/allowed`). It is
  answered in one query for a page of rows, so a list can show a "Next step" column.
- **Run**: the record-action route that exists now. One record or many, dry run first for many.
- **base-ui**:
  - **`StatusStepper`**: the path a record has taken and the usual way ahead (the states in the declared order, the
    current one marked, a hold shown as a side branch with what it will return to). It is text and a list, readable
    by keyboard and screen reader.
  - **`TransitionButtons`**: the record's open transitions as buttons, each disabled with its reason (no key, outside
    your data, a guard), the reason dialog where needed, and the dry run for many records. Built on
    `RecordActionBar`.
  - **`WorkflowMap`**: the read-only diagram from §1.4. States as boxes, transitions as arrows labelled with their
    key's words. Beside it, the same as a list: "From Waiting for approval: Approve → Confirmed (Zone managers)…".
    It is drawn with our own SVG first (as the charts are); React Flow only if a later editor needs it (Q4).
  - **The status badge** shows the state's help in its popover, as Sales' badge does now.

## 5. How Sales and VMS map

- **Sales**:
  - Each of the six machines becomes a `Workflow` on its field. The tables, hold states and PRD comparison test move
    as they are.
  - The buttons become transitions: Submit, Send 940 now, Cancel order, Confirm delivery, Put on hold / Release.
    The action code they have today for a move goes away; what is left is the guard ("Cancel order opens once no 997
    comes in time").
  - `status_help.py`'s texts become the states' help.
  - The **display Status and On Hold reason stay derived** (`order_status.py`). They combine two status fields and many facts,
    so they are not a workflow. The base would offer the "rule once, run in Python and in SQL" pattern as a separate
    small helper (`derived_status`), with no change to their meaning.
- **VMS**:
  - `Visit.status` becomes a `Workflow` with the six states.
  - The approval engine's states are not a second workflow on the same row. Approval is a **step list on the
    Approve transition**: who may approve (a key plus a data condition such as "visits in my zone"); with several
    steps, the record stays in pending_approval with the step it is at, and each step's people get a task (gap 4).
    This needs one writer on the row, not two services (Q3).
  - No-show is a `system=True` transition run by the scheduler. Reminders and the host's e-mail are outbox rows
    raised by transitions, so the one-shot flags are no longer needed: the transition happens once and its history
    row says so.

## 6. Slices (after the user's answers)

1. `Workflow` / `State` / `Transition` over `state.py`: the start-up checks, transitions as record actions,
   `/meta`, open transitions per record, history words. The demo gets a small workflow on Contacts
   (e.g. Lead → Active → Archived).
2. Guards and reasons end to end; base-ui `TransitionButtons` and `StatusStepper`, with gallery samples.
3. The per-transition data condition (P1.2 extension: a Data access column per transition that asks for one).
4. `WorkflowMap` and the plain-words summary.
5. Approval steps with tasks, after gap 4 (tasks).

Not in this note: a workflow an administrator draws on screen. States and transitions are the module's code (they
carry its guards and effects). Administrators choose who (keys, data conditions) and read the map.

## 7. Questions for the user (my recommended answer first)

- **Q1. Transitions as record actions.** **Yes: each transition is a record action built from the declaration**, so
  the table and the buttons cannot drift. (Alternative: keep hand-written actions and only check them against the
  table at start-up.)
- **Q2. Data condition per transition.** **Default to the Edit cell; a transition may ask for its own column on the
  Data access tab** (slice 3). (Alternatives: Edit cell only; or every transition its own column, which makes the tab
  wide.)
- **Q3. VMS approval.** **Approval becomes steps on the Approve transition, inside the module, with tasks from the
  base**; approval-api is not called for modules on the base. (Alternative: keep approval-api as the engine and sync
  the visit from it, as now.)
- **Q4. The diagram.** ~~Our own read-only SVG map~~ **Answered (the user, 2026-12-18): `@xyflow/react`** (MIT),
  read-only, beside the plain-words list; see components.md §3.
- **Q5. Can administrators add states or transitions on screen?** **No: the module declares them; administrators set
  who (keys and data conditions).** (Alternative: a configurable workflow per record type, which puts guards and
  effects out of the code's reach.)
- **Q6. Sales' derived display status.** **Keep it derived, with a small base helper for "one rule in Python and
  SQL"**. (Alternative: store a display status and update it on every change.)
- **Q7. Where the demo shows it.** **A small workflow on Contacts (Lead → Active → Archived, Archive needs a reason)
  in slice 1**, so it is visible on :5198. (Alternative: a new demo record type, e.g. a Request.)
