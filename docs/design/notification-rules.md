# Notification rules with a scope, in the base (design note)

Status: **r1, draft for review: no code until the user answers §5.** Branch `feat/base-demo`. Checklist row: "(b)
Notification rules with a scope" in the VMS queue. Builds on P1.2's conditions (data rules), the base's outbox and
outbound guard, and the org units' managers. Rule: the base is not weaker than the module it replaces (here Sales and
VMS), and it does not copy a weakness.

**As built, slice 1 (the base half, `uniops_base/notifications`), where it differs from the proposal below:**
- No outbox table yet: a mail goes out after the commit (`uow.on_committed`) from a background task, 3 tries (1 and 5
  minutes apart). Its outcome is on the history row. A mail waiting when the server stops is not sent later; after 30
  minutes the history reads UNCONFIRMED.
- E-mail only: `TASK` / `BOTH` wait for the base's task table (gap 4, Q2).
- The last test is read from the history (`last_test_*`), not kept as `tested_at` / `test_result` on the rule.
- A rule's company and outside addresses go in two mails, so an outsider never sees the staff's; Sales sends one.
- The history keeps people by name and never an internal address; outside addresses are masked for everyone, and the
  rule managers reveal them (the "eye", logged).
- "That person's managers" are the managers of the units the person is in, not of units above, and never the person.
- **Many records in one commit** (an import): a rule sends a mail of their own for the first 20 records
  (`mails_per_commit`), then one closing mail for the rest ("… and 480 more"). The history has **one row** for that mail,
  saying how many records it stands for and why; a row each would bury the history under the import and repeat one
  sentence. The queries do not grow with the records (read 1,000 at a time).
- **Only who may read the record is told** (#3, 2026-12-26): the record type's read key and its parents', and the
  person's data rules, judged as the record's read route judges them, in the change's own transaction (a record it made
  counts). No request, so no network zone: a key a role gives only from a zone does not count, as for a job. Try says
  the same. A variable that shows a field names it (`Variable(..., field=)`): a reader it is hidden from reads "—", a
  sensitive one is masked; readers who see the same fields share a mail. A rule's author must hold the read key of
  what it is about to save its steps or turn it on.
- **Open after #3** (not built, for the owner to decide):
  - A task given to a role is one row every holder of the role sees in My tasks, also one whose data rules hide the
    record; its title follows the field defaults, as for someone outside. Since 2026-12-29 (option C) no role task is
    opened when no holder may read the record (history: "nobody holding the role may read this record"). Hiding the
    task from a holder who cannot read it (option B: the tasks module's read path) is parked for the owner.
  - External addresses get the field defaults and masking, with no read check (they are nobody's account).
  - The demo application does not mount notifications: #3 is tested in the base only.
- **Steps instead of a scope and one list of people** (`steps.py`; the shape is components.md §8's): checks with a Then
  and an Otherwise, and actions one after the other; at most 30 steps and 6 checks deep. The criteria are P1.2's, on the
  record as committed; of the variables only Today, since nobody is asking. A person two steps reach is told once, and
  the limit of 20 mails is the rule's, whichever way its records go. Each history row says which step made it.
- **External addresses are never in the steps' JSON**: they stay in the rule's own masked text column, a line for each
  step. Every read puts them back masked. A mask sent back gives the address it stands for only when there is no doubt
  which one (two can look the same); else the person types it again.
- **A refused rule names each step and what is wrong with it** (`details.problems: [{node, problem, path?}]`), never an
  address as typed: refusals are logged.
- **Try this rule** (`GET /{id}/try?record=`): the way a real record would go now, the lines that decided, and who would
  be told, by name. It sends and writes nothing, and only knows records the person asking may read. It does show a rule
  manager whether a record matches a check, so a check may only name fields that person may see.
- **The record to try is found by name** (`GET /{id}/records?q=`): the record type's `title`, or its number, among the
  records this person may read, with the number and two of its fields to tell namesakes apart. Where the type has no
  title, or this person does not see it whole, it is tried by number.
- **The page**: New makes a rule with one e-mail; the rule's Steps tab is the step builder (components.md §8), with what
  the server refused on its step; Try is a tab beside it.
- **A workflow's steps are events without writing each** (`flow_events.py`: `*workflow_events(CONTACT_FLOW, …)`): one
  for each transition, a person's or the system's. The mail has the state before and now, who, the day and the typed
  reason (body only, escaped). A refused, held, tried or rolled-back step tells nobody. A workflow whose state a role
  may be denied is refused.
- **"State before" is a check only on a step's event, and only where the step can leave more than one state.** Limit:
  no other field has a from and to; a write's event names the fields it changed, never their old values. Try judges
  the record as it would be after the step, and refuses one the step does not apply to.
- **Two events about one record are two mails**: a step's event and a "record changed" event can both reach a person.
- **A mail does not quote the rule's criteria**: they hold values of the record that its reader may be denied.

## 1. What Sales and VMS have (read from git only)

**Sales** (dev/amir: `services/config/notifications.py`, `domain/notifications.py`):
- **A rule per event**: `sales_notification_rules`, with `event_type` unique (one rule per event), `channel` TASK /
  EMAIL / BOTH, `recipients` `{"users": [...], "emails": [...]}`, `tested_at` / `test_result`; audited, versioned,
  deactivatable.
- **The events** are a fixed list of about 33 Sales events, each `action` (always a task) or `notify`.
- **Raised by** the business code (`raise_problem(event, entity, …)`): one open task per problem, and an e-mail only
  when the task is new (a refresh does not send again). With no rule, the task goes to the operator and no e-mail is
  sent.
- **Recipients**: users (inactive ones refused when the rule is saved, left out when it is used) and external
  addresses (a regex check); a rule that e-mails must name someone. No roles, nothing from the record.
- **Delivery**: the outbox (`notify_email`, `retry_while_not_accepted(3)`, the outbound guard: SUPPRESSED when the
  switch is off); a history table (`sales_notifications`: one row per task or e-mail, its delivery status read from
  the outbox row); "Send test notification" per rule.
- **Text**: plain-text mail, so nothing to escape; but record and file names reach subjects (`f"Unreadable file
  {f.name}"`), protected only by the e-mail library's refusal of a line break.
- **Tasks**: written into EPMS's shared `tasks` table; each task type is also listed by hand in three other apps.

**VMS** (feat/vms-visitor-self-registration, vms/zone-config):
- **Recipients**: two addresses in `vms_config.notification_contacts` (training, PPE). No per-zone recipients yet: a
  zone has managers who approve, not who are told.
- **Delivery**: SMTP sent at once (in a thread), no outbox and no retry: a failed send is logged and lost. Tasks for
  the host (review, PPE, check-out).
- **Text**: HTML and text parts; every value escaped with `html.escape` (URLs too); user text (the invitation label)
  in subjects.

## 2. What the base has today

- **The outbox** (`outbox.py`): kinds with a retry policy, at most once, a lease, SUPPRESSED by the outbound guard
  (`guard.py`), `requeue` by a person.
- **Events**: `RecordCreated` / `RecordUpdated` / `RecordDeleted` and `StatusChanged`, through an `EventBuffer` and a
  `HandlerRegistry`.
- **Conditions** (P1.2): a rule's condition compiles to a `Specification` with an SQL side and a Python side
  (`admits(row)`), over a record type's declared rule fields, including a field through a related record and the
  `person` and `tree` kinds.
- **People**: users, roles, org units with members and managers (`OrgUnitManager`); deactivation.
- **No e-mail sender** (Sales keeps it in `app/integrations/email.py`), **no task inbox**, no templates.

## 3. Proposal

### 3.1 Events a module declares

- **`ModuleDef.notification_events`**: each event has a key (`vms.visit.checked_in`), a label, the record type it is
  about, a kind (`action`: someone must act; `notify`: for information), and the variables its text may use, each
  marked `safe_for_subject` or not.
- **The base raises them** from the record events it already has (created, updated with these fields, status
  changed to …) where a declaration says so; a module raises the others itself (`notify(event, record, **values)`), in
  the business transaction, so a rolled-back change sends nothing.

### 3.2 Rules

- **`base_notification_rules`**: `event`, `name`, `channel` (EMAIL / TASK / BOTH), `recipients`, an optional `scope`,
  `active`, `tested_at` / `test_result`; audited, versioned, deactivatable.
- **Several rules per event** (Sales has one): VMS needs "check-ins in Laboratory to the lab's manager" beside
  "every check-in to reception". Every matching rule sends; a person in two is sent one message per event (de-duplicated
  by address).
- **The scope** is a P1.2 condition over the event's record type (the same editor, the same fields, e.g. `zone =
  Laboratory`), judged on the record as committed, with its Python side. A rule with no scope matches every record.
- **Recipients**, any mix of:
  - users (inactive ones refused when saved, left out when used, as Sales);
  - roles (their active holders when the event happens);
  - external addresses (a strict address check; an external address is a separate outbound switch, as Sales);
  - **people from the record**: a `person` rule field of the record type (VMS's host), and that person's managers
    (the managers of the units the person is in: `OrgUnitManager`), named in words in the editor ("Host", "Host's
    manager").
- A rule that would reach nobody when it fires sends nothing and writes a history row "no recipient", so it is seen.

### 3.3 Delivery and history

- **E-mail** through the outbox (`notify_email`, `retry_while_not_accepted(3)`) and the outbound guard (off: the row
  ends SUPPRESSED, as Sales). The base gets an `EmailSender` protocol with SMTP and a fake for tests, ported from
  Sales' `integrations/email.py` without its names.
- **Tasks** (Q2): a base task table (assignee: a user or a role; the record; open / done; one open task per event and
  record, as Sales' problem key) and a small "My tasks" page. A module can keep its own inbox by registering a task
  sink instead.
- **History**, `base_notifications`: one row per rule and message (event, rule, record, channel, recipients, the
  subject, test or not, the outbox row); its delivery status read from the outbox. Readers without the history key see
  no addresses; external addresses are masked for everyone except the rule's managers.
- **Test send** per rule, to the person pressing it only (not the rule's recipients), marked as a test.

### 3.4 Text and escaping

- **Templates** per event, in the code, with `{name}` placeholders of the declared variables. Not edited on a screen
  in r1 (Q4).
- **Subjects** use only variables marked `safe_for_subject` (codes, dates, a record's number), and every line break
  and control character is removed. A name a person typed never reaches a subject (the checklist row; both Sales and
  VMS do it today).
- **HTML bodies**: every variable is escaped (`html.escape(quote=True)`, URLs too, as VMS), and a text part is always
  sent beside the HTML.
- The record's link is built by the base from the app's public URL and the record route, never from user text.

### 3.5 Keys and screens

- Keys: `notifications.rules.read`, `notifications.rules.manage` (child), `notifications.history.read`.
- base-ui: a Notification rules page (event, channel, recipients with the people-from-record choices, the scope with
  P1.2's condition editor, Send test) and a History page (filters by event, rule, record, outcome).

## 4. Slices

1. **Events, rules, e-mail**: `notification_events`, the rules table and service, recipients (users, roles, external,
   people from the record), the scope, `EmailSender` and the outbox kind, history, test send; tests (a scope that
   matches and one that does not; an inactive user left out; a manager found through units; a typed name refused in a
   subject; HTML escaped; SUPPRESSED when the switch is off; nothing sent when the change rolls back).
2. **Screens**: the rules page and the history page, with help.
3. **Tasks** (after Q2): the task table, "My tasks", one open task per event and record.
4. **Demo**: "a contact filed under Toronto deactivated → its owner's manager" (Max, Toronto's manager in the seed) as
   a scoped rule, with the fake sender's outbox shown in the history.

## 5. Questions (my recommended answer first)

- **Q1. One rule per event (Sales) or several?** **Several**, each with its own scope: the scope is the point of this
  row. Sales' "one per event" is a special case.
- **Q2. Tasks in the base?** **A small base task table and "My tasks"**, so a module that moves onto the base does not
  write another app's tables (Sales writes EPMS's and lists its types in three apps). A module that must keep using
  EPMS's inbox registers a task sink. Slice 3, after e-mail.
- **Q3. People from the record: which?** **A `person` rule field and that person's unit managers** in r1. Other paths
  (a role in the record's unit) when a module asks.
- **Q4. Templates editable on a screen?** **Not in r1**: in the code, per event, reviewed like code. A screen for the
  wording is a later step, with the same escaping.
- **Q5. External addresses?** **Allowed per rule, behind their own outbound switch** (as Sales), and masked in the
  history for readers who do not manage the rule.
