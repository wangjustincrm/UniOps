# Tasks (phase-2 gap 4, Q3; notification-rules.md slice 3 / Q2)

A task is "someone must do something about this record". The base gets its own task table, one open task per problem
and record, a "My tasks" page for every user and "All tasks" for administrators. Code opens and closes tasks (a
problem appears, a problem is fixed); a notification rule's action can open one. A module that must keep another
inbox (Sales: EPMS's shared `tasks` table) registers a sink.

## 1. What Sales does today (read from /srv/uniops/uniops-amir, files only)

- `integrations/epms_tasks.py`: `raise_problem(session, event, entity, task)` writes EPMS's `tasks` table: the problem
  key `<prefix>:<event>:<entity>` (≤ 40 characters) is the task's `document_number`; a second raise while one is open
  refreshes its title, text and priority; `resolve_problem` completes it. A SAVEPOINT (a failed task never fails the
  business change) and a transaction-scoped advisory lock on the key (two units raising the same problem make one
  task). Assignee: one user (the rule's first, or the operator setting) and a role name; priority urgent / normal.
- `services/system/problems.py`: about 33 events, each with an entity type in a comment; the shadow-run filter; a
  notification rule decides task, e-mail or both (an e-mail only when the task is new); `SETTLED_BY_SHIPMENT` closes
  several kinds at once; a system job raises "partner without abbreviation" for each one and the fix closes it.
- What it lacks, and the base adds: a record link (EPMS's table has a document UUID made from the key), a due date,
  "dismissed" as an end apart from "done", who may see a task, and an inbox of its own (each task type is listed by
  hand in three other apps).

## 2. Model (a mixin, as the notification tables)

```python
class Task(TaskMixin, Base): __tablename__ = "<prefix>_tasks"      # record type "base.task", key: id
```

| column | |
|---|---|
| `kind` | a declared task kind (§3), String(100) |
| `record_type`, `record_id` | the record it is about (record_refs: a link, or "#id" for who may not open it) |
| `problem` | `<kind>:<record_type>:<record_id>`, String(250): **a partial unique index where state = open** (one open task per problem and record), plus Sales' advisory lock so two units wait instead of failing |
| `title` | the kind's words, **no record values** ("Give this contact an owner"): a role's task is shown to every holder, also to one whose data rules hide the record |
| `detail` | Text, optional: what to do; the same rule, no record values |
| `assignee_user_id` / `assignee_role_id` | exactly one (a CHECK): a person, or everyone holding a role (given or through a unit, as `holders`) |
| `state` | `open` / `done` / `dismissed` |
| `due_on` | Date, optional (the kind's default days, or the caller's) |
| `priority` | `normal` / `urgent` |
| `opened_by_rule_id`, `opened_by_step` | set when a notification rule's action opened it (§5) |
| `closed_at`, `closed_by`, `close_reason` | `closed_by` NULL = closed by the code (the problem was fixed) |

Audited, Versioned. Not Deactivatable: a task ends by its state. A closed task is kept (history); the same problem
coming back opens a new row.

## 3. Kinds and the code's calls

A module declares its kinds (`ModuleDef.task_kinds`, like `notification_events`):

```python
CONTACT_NO_OWNER = TaskKind("contacts.no_owner", label="Contact without an owner", record_type=CONTACT,
                            title="Give this contact an owner", ends="Closes by itself when the contact has an owner",
                            assign_role="contacts_manager", due_days=3, done_by="code")
```

- `done_by`: `"code"` (closed only when the problem is fixed: a person cannot "Done" it away) or `"person"` (the
  assignee marks it Done). Either may be **Dismissed** by who manages tasks, with a reason.
- Calls, in the business transaction (rolled back with it):
  - `await tasks.open(uow, KIND, record, *, user=None, role=None, due_on=None, values=None)` → the open task,
    refreshed (detail, due) if one is open; else a new one, to the caller's assignee or the kind's default.
  - The record is shown in a column of its own, read at read time through `record_refs`: its name as a link for whoever
    may read it, "#id" for whoever may not. Nothing of the record is stored in the task.
  - `await tasks.close(uow, KIND, record)` → closes the open one as done by the code; nothing open: nothing happens.
  - `await tasks.close_all(uow, [KIND, …], record)` (Sales' `SETTLED_BY_SHIPMENT`).
- As Sales: a SAVEPOINT, so a task that cannot be written is logged and never stops the change; a wiring mistake (an
  undeclared kind, a title over 255) is raised.
- **Sinks.** `tasks_module(…, sinks={"sales.": EpmsInbox(...)})`: a kind whose key starts with the prefix is also
  (or only: `mirror=False`) written to that sink (`open(...)`, `close(...)`), each in its own SAVEPOINT. Sales keeps
  EPMS's inbox while its tasks show in "My tasks" too; when people look in one place, the sink is removed.

## 4. Who sees which task

- **Keys**: none for "My tasks" (every signed-in person); `tasks.read` (All tasks), `tasks.manage` under it (reassign,
  dismiss, change the due date).
- **My tasks**: open tasks assigned to me, or to a role I hold now, **counted exactly as the permission gate counts
  it**: given or through a unit, and only from the network zones the role counts from (a role that counts only from the
  intranet gives no task from outside). Done or dismissed: the last 30 days.
- **All tasks**: everyone's, for `tasks.read`. The task table is a record type (`base.task`), so **data rules and
  field access apply to it as to any list** (e.g. "Toronto's tasks only" by the record's unit is a data rule on the
  task's own fields: kind, assignee, state, due).
- **The record behind it**: the link asks the record's own access. A task whose record I may not open shows its title
  (the kind's words, no record values), "#id" for the record, and "You cannot open this record: ask whoever assigned it". The task list never
  joins the record's columns, so a task does not show what the record's data rules or field access hide.
- An assignee who is deactivated: their open tasks show in All tasks as "Assigned to an inactive person" (a preset)
  so an administrator reassigns them; the code's next `open` gives the kind's default.

## 5. The notification action "Open a task"

- `ACTION_KINDS["task"] = ActionKind("task", "Open a task", TaskConfig)`; the step builder's action list grows with
  no change to its shape. `TaskConfig`: **one** assignee (a person, a role, or a person from the record: "Owner";
  not "Owner's managers", which may be several people), `due_days` (optional), `urgent`. Offered only where the
  application has the tasks module (the rule options say; saving one elsewhere is refused).
- The task's kind is `notify.<event>` (declared by the base for each event); its title is the event's subject line
  (number and state only, already safe for a subject); its problem key includes the rule and step, so the same rule on the same record keeps one open task
  and two rules make two.
- Done by a person (`done_by="person"`): nothing in the code would close it.
- The history (`base_notifications`) gets a row with channel `TASK`, the assignee by name and the task's id; Try says
  "Open a task for Sam Patel (owner)"; Send test opens nothing and says so.
- An e-mail and a task in one rule are two actions, as the builder already allows.

## 6. Screens (base-ui)

- **My tasks** (nav, every user; a count beside it of **the signed-in person's own** overdue and due-today tasks; never a
  count of anyone else's):
  - Open tasks in groups: **Overdue**, **Today**, **This week**, **Later**, **No date**; each row: title, the
    record (its name as a link, or "#id"), the kind, due ("in 2 days", "3 days late"), "for: Contacts manager" when it came through a role.
  - Its action: **Done** for `done_by="person"`; for a code kind the row says how it ends: "Closes by itself when
    the contact has an owner" (the kind's `ends` sentence).
  - "Recently closed" tab (30 days): done by whom, or "fixed", or dismissed with its reason.
  - Empty: "Nothing to do. Tasks come here when something needs you: a rule, or a problem with a record you look
    after." At 390 px: cards, the Done button full width.
- **All tasks** (`tasks.read`): a ListPage with presets Open, Overdue, Assigned to an inactive person, Closed; filters
  by kind, assignee, state, due; group by kind or assignee; row actions (with `tasks.manage`): Reassign (a person or
  a role, PersonPicker), Change due date, Dismiss (reason required). History tab per task (the audit log).
- Help entries for both, and the words in the gallery.

## 7. Demo

- **Contact without an owner** (kind `contacts.no_owner`, done by code; demo_app/contacts/tasks.py): a Lead or Active
  contact, enabled, with no owner opens a task for the Contacts manager role, "Give this contact an owner", due in 3
  days. Setting an owner, archiving or disabling the contact closes it. Opened when a contact is made so, or loses its
  owner, or is enabled again; a change of anything else (Lead → Active included) leaves the open task as it is, so a
  due date someone changed stays.
- **Set owner** (contacts.manage): a contact action (row, selection, and the open contact's ⋯ "Set owner…"), an active
  person picked through `GET /contact-owners?q=` (names only). Without it nobody could do what the task asks: the
  contact form has no owner field.
- **Seed**: the Contacts manager role (contacts.read, contacts.manage) and Cam Contacts who holds it; the
  administrator gets tasks.read and tasks.manage; tasks.task opts in to data rules (the administrator: All). The
  seed's made-up contacts are written under the reason "sample contacts" (they open nothing) and get their owners
  later without a change event, so `seed_tasks` opens a task for each contact still nobody's that never had one and
  closes an open one whose contact has an owner now; it never reopens a done or dismissed task or touches an open one.
  On a database with a users.txt made before Cam, Cam has no password until one is added.
- **Pages**: My tasks (section Demo, every signed-in person; the menu number is their own overdue and due today, a
  background poll every minute; `landing: false`, so "/" still opens each person's first other page), All tasks
  (Administration, tasks.read, with saved views and the presets through the demo's views: `task_list(Task)`).
- **A rule's task**: once the demo's notifications are wired (base-demo-ag), the sample rule "Tell the owner" gets a
  sibling "When a contact is archived, open a task for its owner's manager", due in 2 days.
- Migration: `demo03_tasks`, chained after `demo02_contact_status`; base-demo-ag's notification revision, whichever
  lands second, is rebased onto the other. Its downgrade refuses while a task is there.

## 8. Slices

1. Model, kinds, `open` / `close` / `close_all`, the advisory lock, sinks; tests: one open task per problem across
   two concurrent units; a refresh keeps the id; a role that counts only from the intranet gives no task in My tasks
   from outside and one from inside; close by code; a failed write never fails the change; a rolled-back
   change opens nothing; a sink gets the same calls; deny/admit pairs for My tasks (mine, my role's, not another's)
   and All tasks (data rule on `base.task`). Routes: `GET /my-tasks` (open + 30 days closed), `GET /my-tasks/count`
   (own overdue + today), `POST /my-tasks/{id}/done` (with the version), `GET /tasks` (`tasks.read`).
2. The notification action: TaskConfig, the engine path, history rows, Try.
3. Manage actions (`tasks.manage`, only on tasks the manager's data rules show): `POST /tasks/{id}/reassign` (one
   active person or role), `/due`, `/dismiss` (reason required), `GET /tasks/assignees`; presets Overdue and Assigned
   to an inactive person; screens My tasks, All tasks, the menu count, help, gallery.
4. Demo wiring, Set owner, seed, pages, the menu number; browser at 1400 and 390. The migration `demo03_tasks` comes
   with it (the demo's tests and seed make the tables through the chains), after `demo02_contact_status`.

## 9. Questions (my recommendation first)

- **T1. One assignee per task, or several people?** **One (a person or a role)**: a role already means "any of
  these"; several named people make "who does it" unclear. Sales sends to the rule's first user today.
- **T2. May the assignee Done a code-closed task?** **No**: it would come back on the next check; Dismiss (with a
  reason) is for "this is not a problem", by who manages tasks.
- **T3. Done tasks kept for how long?** **Forever in the table** (audited); "My tasks" shows 30 days.
- **T4. A count in the nav?** **Only overdue + today**, so it is not a number people learn to ignore.

Decided 2026-12-22: T1-T4 as recommended; no record values in a stored title or detail (the record is read at read
time); a role counts as the permission gate counts it, zones included; the nav count is the person's own only.
