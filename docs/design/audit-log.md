# Audit log page and request-log reader in the base (design note)

Status: r1, **approved by the user 2026-12-16, Q1–Q7 as recommended** (the first answer of each). Slices in §4. Branch `feat/base-demo`.
Checklist row: "Audit log page and request-log reader in the base" (p1-4 limit 5). Rule: the base is not weaker than
Sales.

## 1. What Sales has (dev/amir, sales36, 2026-11-23)

- **Tables.**
  - `sales_audit_logs`: one row per saved request or background scope. It holds:
    - kind (request / job / outbox / intake / cli);
    - who (user, role), IP, method, route, URL, status;
    - time, duration, error code, exceptions;
    - the number of entity changes.
  - `sales_audit_log_actions`: the service methods a request ran, with their parameters.
  - `sales_audit`: the entity changes (before / after per record), linked by `audit_log_id`.
  - A view, `sales_audit_property_changes`, gives one row per changed property.
- **Store.** `SqlAuditingStore` writes the log in its own session, so the log of a failed (rolled-back) request is
  kept.
- **Append-only at the DB level.** Triggers refuse UPDATE, DELETE and TRUNCATE on the four tables.
  - `sales_break_glass(reason, who)` lifts this for one transaction and records it in `sales_log`.
- **Page.** Operations → Audit log, with two tabs:
  - "Requests and jobs": filters for When, Kind, Method and Outcome (failed / has an exception); presets All, Failed,
    Changed records, Runs and sends. A row opens a sheet with the request, its actions and its entity changes.
  - "Entity changes": time, entity, id, action, user, reason.
- **Access.** One key, `sales.config` ("until the user decides on one of its own"). There is no row access and no
  field access: anyone with the key sees every change. Personal data is masked (`mask_change`, and emails and phones
  in exceptions are masked too).
- **Export.** Off on both lists, on purpose ("who did what, with parameters: never handed out in bulk").

## 2. What the base records today

- **Entity changes** (`audit.py`, `AuditRecordMixin`): one row per change of an Audited model.
  - It holds before / after, user, reason, and `impersonator_user_id` / `impersonator_name` (Login-as).
  - `__audit_redacted__` fields are stored as "[redacted]".
  - The module names the table (demo: `demo_audit`, with `audit_log_id`).
- **Record history** (`GET /{id}/audit`, `Service.history`): goes through the record's read contract (type read,
  parent read, row visible). It masks sensitive paths, and field access drops hidden fields and says how many were
  withheld (P1.4). This is the reference behaviour for the page below.
- **Request log** (`auditing/`, copied from Sales): scope, middleware, contributors, `should_save` (ABP rules),
  `AuditLogMixin` + `AuditLogActionMixin`.
  - The base's mixin is already richer than Sales': `impersonator_*` and `network_zones`.
  - But the base ships only a null store and an in-memory one. **The demo saves no request log**: stdout only.
- **Security events** (`security.py`): a Store protocol; today they go to the log (stdout).
- **Login-as sessions**: `identity_impersonations` and `GET /identity/impersonations` (key
  `identity.users.impersonate`).
- **Not there**: no page, no list API over the changes or the requests, no audit key, no append-only guard.

## 3. Proposal

### 3.1 Storage (base mixins + a base SQL store; the module names the tables)

- `SqlAuditingStore(log_model, action_model)` moves into the base. It is Sales' store, generic and in its own
  session, and also writes `impersonator_*` and `network_zones`.
- The demo adds `demo_audit_logs` and `demo_audit_log_actions` from the mixins. It is a fresh volume: create_all, no
  migration in the base.
- What is saved is unchanged (`should_save`): writes, failures, forced routes such as a reveal, and background scopes
  that changed something. GETs are not saved.

### 3.2 Append-only (as in Sales)

- The base gives `append_only.install(conn, tables, prefix)`. It creates Sales' two functions and the triggers,
  named per module (`<prefix>_refuse_change`, `<prefix>_break_glass(reason, who)`).
- A module calls it from its migration. The demo calls it after create_all.
- The tables are the entity changes, the logs and the actions. Break-glass writes one row to the module's request
  log (kind `cli`) with who and why.
- Why at the DB level: the app's own role can write to these tables. Only a trigger stops a bug or a script that
  "fixes" history.
- **Limit:** a DB superuser can still drop the trigger. That is the same as in Sales; it is noted, not solved.

### 3.3 Keys (base core, group "Audit"; domain-free)

| Key | Gives |
|---|---|
| `audit.read` | The **Changes** tab: only changes of records you can read now (§3.5) |
| `audit.read_all` (child of `audit.read`) | Changes of every record, including deleted ones and ones outside your rows |
| `audit.requests.read` | The **Requests** tab: method, route, IP, status, errors, actions with parameters |

- Field access and masking apply to every key (§3.6). No key shows a hidden or masked value. The reveal key stays the
  only way to see a sensitive value, and only on the record itself.
- The demo seeds `audit.read` into the admin role. `audit.read_all` and `audit.requests.read` go to a new "Auditor"
  role, so the admin does not get them silently (as with Login-as, Q9).

### 3.4 The page (base-ui `AuditLogPage`, any module mounts it with its client)

**Changes tab (everyday use):**
- Columns: Time, Who, Action, Record type, Record (its title, linked), Reason, and a Login-as mark.
- Filters:
  - Who (person, suggestions);
  - When (date range, relative dates);
  - Record type (only the types you may read);
  - Action (create / update / delete / other).
- **Open the record**: the record link goes to its record route (`/contacts/42`, from the record type's page). A
  deleted record has no link; it says "Deleted".
- A row opens a sheet with the field-by-field before → after, masked, and "N fields hidden".
- **Login-as rows marked**: a badge "Login-as" on the row. The sheet says "Ivy Impersonator acting as Cal Clerk".
  There is a filter "Only Login-as" (`impersonator_user_id IS NOT NULL`).

**Requests tab (only with `audit.requests.read`):**
- Sales' tab, plus Login-as (who acted as whom) and network zones.
- It also has Sales' presets: All, Failed, Changed records, Background.
- A request opens with its actions and its changes. The changes are filtered as in the Changes tab, so someone without
  `audit.read_all` sees "N changes hidden".
- **Action parameters**: masked by `sensitive.py`, as today in stdout.

Both lists are `ListPage` with saved views, URL state and the existing filter bar. No one-off components.

### 3.5 Row access (who sees which change)

- `audit.read` without `read_all`: a change is listed only when
  - you hold the read key of its record type (and its parents', as in the record's read contract), and
  - the record is still visible to you: `entity_id IN (SELECT key FROM <table> WHERE <your data scope>)`.
- This uses `spec_for(...).where(model)`, the same predicate as the list. It is a SQL subquery per allowed type, so
  paging and totals stay exact.
- Changes of tables that are not a record type (parts, identity tables) are listed only with `audit.read_all`, except
  where a part belongs to a record. In that case they follow the parent record (`record_refs`); this is done in slice 2.
- **Deleted records** match no row, so they are hidden without `read_all`. This is on purpose (Q3).
- Identity changes (users, roles, units) count as record types only if identity registers them. Until then they are
  `read_all` only (Q4).

### 3.6 Field access on the audit page

- The same as the record history (`withhold(mask_change(...), field_plan)`), per row, with the plan of that row's
  record type.
- Hidden fields are dropped and counted. Masked fields are masked. "[redacted]" stays as stored.
- The Record title column uses the type's title field. If that field is hidden from you, the row shows "#42".
- Filters and search never run on a value you cannot see. Free-text search covers only Who, Reason and Record type,
  never before / after.

### 3.7 Export

- **Off by default, as in Sales.**
- Proposal: an `audit.export` key (child of `audit.read`) allows CSV of the Changes tab **as you see it** (row access,
  masks, hidden fields dropped), and the export itself is saved as a forced request log entry.
- The Requests tab is never exported (parameters). See Q5.

## 4. Slices

1. **Storage + Requests tab**: base SQL store and append-only helper; demo tables and triggers; keys; the Requests
   list, meta and detail API; the base-ui page (Requests tab); the demo menu item. Tests:
   - deny / admit for each key;
   - an UPDATE / DELETE / TRUNCATE is refused, and break-glass is recorded;
   - a failed request is still saved;
   - Login-as columns are filled.
2. **Changes tab**: the list over the module's audit table with row access (§3.5) and field access (§3.6); the record
   link; the Login-as filter; parts that follow their parent. Tests: deny / admit for each rule (type read, row
   scope, `read_all`, hidden field counted, masked value, deleted record).
3. **Export** (if Q5 = yes) and the in-app help text.

## 5. Questions (my recommended answer first)

- **Q1 Keys**: three keys as in §3.3 / one key as in Sales (`audit.read` for everything).
- **Q2 Who gets them in the demo**: admin gets `audit.read`; a new Auditor role gets all three / admin gets all.
- **Q3 Deleted records**: only with `audit.read_all` / visible to anyone who could read that type.
- **Q4 Identity changes on the page**: `read_all` only for now / register users, roles and units as record types
  first.
- **Q5 Export**: `audit.export`, Changes only, as seen / no export at all (Sales).
- **Q6 GET requests**: not saved, as in Sales and ABP / saved for some routes (`forced`), named by the module.
- **Q7 Retention**: keep everything; no purge in the base (append-only) / a purge job via break-glass.

## 6. Slice 1 as built

- **Base backend**:
  - `auditing/sql_store.py`: `SqlAuditingStore` writes the log in its own session, with Login-as and network zones;
    action parameters are masked.
  - `append_only.py`: `install(conn, prefix, tables, log_table)` makes `<prefix>_refuse_change()` and
    `<prefix>_break_glass(reason, who)`. Break-glass needs both arguments, writes a `cli` row named `break-glass`, and
    lasts one transaction.
  - `audit_log.py`: the three keys, the Requests list (`/audit-logs`, no export, no single-row GET) and
    `/audit-logs/{id}/detail`. The detail names changes (entity, id, action, time) only with `audit.read_all`;
    otherwise `changes_hidden` counts them. Values of changes never come in slice 1.
  - `identity/role_access.py`: a service model without `__record_registry__` is skipped (it was a 500).
- **Base web**: `AuditLogPage` + `createAuditLogClient` (the Requests list, filters When / Kind / Method / Outcome,
  a "Login-as by" badge, a row opens `AuditLogSheet`); the sheet shows Login-as, network zones and hidden changes.
- **Demo**: tables `demo_audit_logs` / `demo_audit_log_actions` with append-only triggers on them and on
  `demo_audit`; menu item Administration → Audit log (`audit.requests.read`); gallery sample.
  - Role Auditor (`audit.read`, `audit.read_all`, `audit.requests.read`) is given to **Ivy**, not Ava: Ivy logs in as
    Ava, and Login-as must not reach keys Ivy lacks. Admin gets `audit.read` only.
- **Tests**: base `tests/test_audit_log.py` (5), demo `tests/test_audit_log.py` (4); each key's deny beside its admit.
- **Limits**:
  1. Masking of action parameters is the existing `mask_parameters`; not tested again here.
  2. The live demo needs a fresh volume or a re-seed: new tables and triggers, and `ensure_user` does not add the
     Auditor role to an existing Ivy.
  3. Changes tab, values and row / field access: slice 2.

## 7. Slice 2 as built

- **Base backend** (`audit_log.py`):
  - `Reader`: the row condition of §3.5, built once per request. Without `audit.read_all` it is, per record type the
    reader may read (its read and its parents'): `entity = <table> AND entity_id IN (SELECT id FROM <table> WHERE
    <data scope>)`. A part (`__part_of__`) follows its root: `id IN (SELECT id FROM <part> WHERE fk IN (<visible
    roots>))`. Paging and totals stay exact.
  - `GET /audit-changes` (+ meta with `record_types`, suggest) and `GET /audit-changes/{id}`. No export, and no row of
    another reader's (404, as for a missing one).
  - Values as in the record history (§3.6): `mask_change` + `withhold` with the plan of the row's record type.
  - Each change names its record: the type's label, the title, `record` (to link) while the reader may open it,
    `record_state` open / deleted / hidden.
  - The Requests detail now lists the changes the reader may see, with values, and counts the rest.
- **Record types** (`records.py`): a `title=` keyword, the column that names a record. The demo's contact, company and
  region use `name`.
- **Base web**: `AuditLogPage` has two tabs, Changes and Requests; the app says which this person has. The Changes
  list:
  - filters When, Record type (the server's list), Action, Login-as;
  - the record is a `RefLink` while it may be opened, and "Deleted" when it is gone;
  - a row opens `AuditChangeSheet` (before → after, "N fields you may not see").
- **Demo**:
  - Ada Auditor holds the Auditor role and is in the person picker; Ivy is back to admin + impersonator (co's nit).
  - The menu item needs `audit.read`.
  - A contact opens on `/contacts/<id>`. The record links are given around the audit page only, so the rest of the
    demo is unchanged.
- **Tests**:
  - base `tests/test_audit_changes.py` (7): type read, `read_all`, deleted, other tables, parts, hidden and masked
    fields, title hidden, 404 outside the rows, the Requests detail;
  - demo (1): Ray's data rule and hidden Phone, Ava, Ada;
  - base-ui (+3).
- **Limits**:
  1. Someone without a type's read key has every restricted field of it hidden (P1.4). An Auditor without
     `contacts.read` therefore sees a contact's changes with its restricted fields left out, and a title only when the
     title is not a restricted field.
  2. Row scope for a part reads the part's current row: a part since deleted is `read_all` only, like its record.
  3. A person holding `audit.requests.read` without `audit.read` has no menu item in the demo (none is seeded).
  4. The live demo needs a fresh volume or a re-seed again: Ada is new, and Ivy's Auditor role must go.

## 8. Slice 3 as built

- **Export (Q5, §3.7)**:
  - Key `audit.export`, a child of `audit.read`. The demo gives it to the Auditor role only, so the admin may read
    the changes but not export them.
  - `GET /audit-changes/export.csv` gives the rows as the reader sees them: their rows, and the records named as on
    the page. Columns: Time, Who, Login-as by, Action, Record type, Record, Record id, Reason. "Visible columns"
    writes the page's columns by the same ids. A change's values are never a column (`columns=after` → 422).
  - `Resource.export_audited` (new, base) marks the export route `@audited`. Every export is kept in the request log,
    with `extra.export = {list, query}`: what was asked, never a value. The Requests tab stays unexported.
- **Fix found by the slice's test**: a record's title and link were read without the reader's data scope. With
  `read_all`, a person got the title and a link for a record outside their rows. The title query now has the same
  `spec_for` condition as the row condition.
  - So a reader whose scope holds none of a type's records sees "#id" for it. Ada, who has no `contacts.read`, now sees
    "#id" where slice 2 showed the contact's name.
- **Record states in words** (co's nit): `record_state` is now open, deleted, no_access, not_visible or untyped.
  - A row says "(no access)" or "(not in your records)" beside the name; "Deleted" stays a badge of its own.
  - The opened change says it in a sentence, e.g. "You cannot open this contact (no access to Contact records)."
  - A hidden field reads "1 field not shown to you." in both sheets.
- **Help**: `AUDIT_HELP` (`audit.changes`, `audit.requests`; each body ≤ 320 characters). Each tab's title has its "?"
  where the app gives the texts. The demo gives `PLATFORM_HELP` + `AUDIT_HELP` around the audit page only.
- **Tests**:
  - base: export deny (audit.read, read_all) / admit, rows as seen, visible columns, values refused, the export
    logged and a list read not;
  - demo: Ava 403 / Ada 200, Ray `not_visible` with read_all;
  - base-ui (+3): the words, Export CSV deny / admit, page help.
- **Limits**:
  1. An export runs under the export cell of the data rules (`acting(..., "export")`), so a narrower export rule on a
     record type narrows the audit export too.
  2. The demo menu still needs `audit.read`.
  3. The live demo needs a re-seed again for the Auditor's new key (`ensure_role` adds a key to an existing role
     once, so a restart is enough).

## 9. A request's parameters (security read, 2026-12-16)

- `GET /audit-logs/{id}/detail` leaves the actions' parameters out (`parameters_withheld`, in words) when the reader
  may not see all the request changed: a change outside their rows (`changes_hidden`) or a field their field access
  hides (an entry's `withheld`). The request body carries those values.
- Only `@requires` methods (and export, detail, reveal) record an action; plain create / update record none, so their
  bodies are not in the log at all.
- **Limit**: a refused or failed write changes nothing, so nothing counts as hidden and its body shows to whoever reads
  the request log (`audit.requests.read`). That is what someone tried to send, not stored data; accepted (no
  "read_all only" rule for now).
