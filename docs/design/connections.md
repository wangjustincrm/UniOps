# Connections and the SFTP gateway (phase-2 gaps 5 and 6)

Approved 2026-12-23 with Q1–Q10 as recommended.

A connection is an outside system the app talks to on a schedule: its settings, its secret by reference only, a
schedule, a Test button and its last run. The base gets the connection record, the schedule rules, the scheduler, the
Test and the screens; a module registers the kinds it needs. The SFTP kind is the base's own, on top of
`uniops_base/sftp.py`. Demo database only; no push.

## 1. What Sales does today (read from /srv/uniops/uniops-amir with `git show`, nothing changed)

- `domain/schedule.py` (88): `Window(start, end, days)` in business time (Toronto); an end before the start crosses
  midnight and belongs to the start day. `is_due(now, next_run_at, paused, window)`; `next_run = started_at + minutes`;
  overdue after `max(2 × minutes, 10 min)`; `describe` gives "every 5 min, Mon–Fri 06:00–22:00 (paused)";
  `parse_days` / `format_days`.
- `domain/connections.py` (88): SFTP needs host, user name and secret name; a read folder when it reads, a write
  folder when it writes; the read, archive and error folders may not be the write folder; "move after read" needs an
  archive folder. API kinds (Shopify, gateways) have their own required fields; `secret_variables(kind, name)` gives
  the server variables a secret name stands for.
- `services/config/connections.py` (352): read `sales.read`, write `sales.config`. The answer carries
  `secret_present` (every variable set), never the value; `secret_name` and `host_key` are hidden from list filters
  (never echoed in a filter error). Turning Write on needs a reason (audited "writing turned on: why") and passes a
  go-live gate (the shadow run). Run now (`sales.file.retry`, single flight, refused while running), Reset cursor
  (audited), Clear login latch (resolves the task), Test (reads only: the host key without a login, compared with the
  pinned one; folders only when the key matches; every failure through `readable()`). List presets: All, Paused or
  failing, Inactive, Login refused. A settings group pauses every automatic run (a reason to turn them on again).
- `models` `Connection`: name (unique), kind, host, port, username, folders, after_read, stable_seconds, can_read
  (default on), can_write (default off), auth_failed_at / reason, secret_name, host_key, the store fields (api_version,
  cursor, page_size, order_number_cutoff, partner_code), schedule_minutes (≥ 1), schedule_paused, active_from /
  active_to (both or neither), active_days; the scheduler's own columns last_run_at / status / summary, last_error,
  next_run_at. Audited, Versioned, Deactivatable.
- `services/intake/cycle.py`: one `ConnectionJob` per connection, scope `connection:<id>`; `due` = `is_due` and not
  the global pause; `run_once` dispatches by kind; `on_closed` writes the last run and the next run time with a Core
  UPDATE (no audit row, no new version: an open edit form stays valid). The scheduler ticks every active connection,
  then the system job.

## 2. What the base already has

- `jobs.py`: `ScheduledJob` with single flight per job and scope, `due`, `on_closed`, `claim` / `execute`, a stale
  run taken over, heartbeats; `RunRecordMixin` (job, trigger, status, summary, error, scope); `Background`.
- `guard.py`: `GuardedGateway`: a write runs only with its switch on and its `allow` check passing; otherwise it is
  refused, logged as "would have written" and raises `Suppressed`. Reads pass through.
- `sftp.py` (26b7326a3, 9 tests): the protocol, `FakeSftp`, `AsyncsshSftp` (refuses before any traffic unless the
  host is in `<PREFIX>_SFTP_ALLOWED_HOSTS`, the host key is pinned and the secret is set, read at call time), the
  write rules (`write_folder`, `writes_allowed` with `<PREFIX>_SFTP_WRITE_HOSTS`), the HMAC summary and `readable()`.
  So **gap 6 is mostly built**. What is left of it is the wiring into a connection: the SFTP kind's checks, its Test
  and the guard around the gateway the scheduler uses (§4).
- `tasks/`: a login refused can open a task (§6, Q5). `settings_group.py`: the global pause (§5).

Not in the demo yet: a runs table, a scheduler loop.

## 3. The model

```python
class Connection(ConnectionMixin, SftpFields, Audited, Versioned, Deactivatable, Base):
    __tablename__ = "<prefix>_connections"          # record type "<module>.connection"
class JobRun(RunRecordMixin, Base):
    __tablename__ = "<prefix>_job_runs"
```

`ConnectionMixin` (every kind):

| column | |
|---|---|
| `name` | unique, String(80) |
| `kind` | a registered kind (§4), String(40) |
| `host`, `port`, `username` | optional per kind; port 1–65535 |
| `secret_name` | the NAME of a server variable, never its value (§6) |
| `schedule_minutes` | 1–1440, default 15 |
| `schedule_paused` | default true: a new connection runs only when someone turns it on |
| `active_from`, `active_to`, `active_days` | the window: both times or neither; days "Mon–Fri" form, empty = every day |
| `auth_failed_at`, `auth_failed_reason` | the login latch (§5) |
| `last_run_at`, `last_run_status`, `last_run_summary`, `last_error`, `next_run_at` | written by the scheduler only |

`SftpFields` (the SFTP kind): `host_key` (the pinned key, "type base64"), `can_read` (default on), `can_write`
(default off), `inbound_folder` (read), `outbound_folder` (write), `processed_folder` (archive), `error_folder`,
`after_read` (`leave` / `move`), `stable_seconds` (a file must be unchanged this long before it is read). As built:
the first module's own column names, which `sftp.py` already reads; the screens say Read, Write and Archive folder.

Store fields (cursor, page size, API version, order cutoff, partner code) stay in the module: they belong to its kinds,
not to every connection (Q6).

## 4. Kinds

A module gives its kinds to `connections_module(kinds=…)` (as built; one module owns the connections table, as
`tasks_module` owns the task table):

```python
@dataclass(frozen=True)
class ConnectionKind:
    name: str                      # "SFTP"
    label: str                     # "SFTP server"
    required: tuple[str, ...]      # fields a save must have
    check: Callable[[dict], None]  # the kind's rules on the values; raises a field error in plain words
    secret_variables: Callable[[str], list[str]]   # the variables a secret name stands for (default: the name)
    test: Callable[..., Awaitable[TestResult]]     # reads only
    run: Callable[..., Awaitable[RunSummary]]      # one scheduled or manual run
    on_write_on: Callable[..., Awaitable[None]] | None = None   # a module's go-live gate (Sales: the shadow run)
```

The base ships `sftp_kind(gateway_factory, run=…)`: Sales' folder rules (§1), required host, user name and secret
name, and the Test of §5. Its `run` is the module's (what a file means is the module's business); the demo's lists
the read folder only (§8).

The gateway the kind uses is always `GuardedGateway(gateway, guarded(switch), allow=writes_allowed(settings))` plus
the connection's own Write tick: a put, move or delete passes only with Write ticked, into the right folder, on a
host in `<PREFIX>_SFTP_WRITE_HOSTS`. Lists and reads pass.

## 5. Service, Test, schedule and runs

`ConnectionService` (a `CrudService`):

- **Read**: every field but the secret's value; `secret_present` = every variable of `secret_variables` set (looked
  up, never read into the answer); `schedule_text` (`describe`); `overdue`. `secret_name` and `host_key` are hidden
  from list filters, as Sales.
- **Save**: the kind's `required` and `check`, the window (both or neither, days parsed), the secret name's form
  (§6). Ticking Write needs a reason (audited "writing turned on: why") and the kind's `on_write_on` gate.
- **Test** (reads only, nothing saved): steps in order, each "ok" or what failed in plain words, stopping at the
  first that fails:
  1. the secret is set on the server ("The secret DEMO_SECRET_CONN_PARTNER is not set on this server");
  2. the host is allowed on this server: `<PREFIX>_SFTP_ALLOWED_HOSTS` only (fail closed: unset = none), never a
     value a person can edit in the app; steps 1 and 2 make no network contact, so a host not allowed is never
     reached;
  3. the host key, read without a login: no key pinned → the fingerprint and "Pin this key" (§6); different → the
     mismatch text, and no login is tried;
  4. the login; **not tried while the connection is latched** ("login not tried: the last login was refused; a
     manager clears the latch first"), so pressing Test again and again cannot lock the partner's account; a refused
     login in a Test latches the connection as a run's does;
  5. each folder it uses (exists, readable; the write folder: writable is reported as "not checked: writing is not
     tried by a test").
  Every error goes through `readable()`; an unknown one is "The connection failed (TimeoutError)", the type only,
  never the library's or the remote server's text, and never the secret's value.
- **Run now**: claims a run (single flight per `connection:<id>`), refused while one runs ("a run is in progress,
  started 10:04"); the run goes through `Background.spawn`; the answer is the run id.
- **Pin host key**: takes the key the last Test read (the server is asked again; pinned only when it still matches),
  audited "host key pinned: SHA256:…" (a fingerprint is public).
- **Clear login latch**: audited, closes the task.
- **Runs** of a connection: the job runs with its scope, newest first, read-only.

The schedule (`uniops_base/schedule.py`, a port of Sales' `domain/schedule.py` with its tests): `Window`, `is_due`,
`next_run`, `overdue_after`, `describe`, `parse_days` / `format_days`, all in `clock()` business time.

The scheduler (`uniops_base/connections/scheduler.py`): a `ConnectionJob(ScheduledJob)` per connection,
`scope = "connection:<id>"`; `due` = active, not paused here or globally, not latched, and `is_due`; `on_closed`
writes the scheduler's columns with a Core UPDATE (no audit row, no new version); `ConnectionScheduler.tick()` goes
over the active connections; `loop()` is started by the app's startup hook and stopped by its shutdown hook. A run
that raises `SftpAuthFailed` latches the connection: no more scheduled runs until someone clears it (a refused login
repeated every few minutes locks the partner's account).

The global pause: a `SettingsGroup` "Automatic runs": `paused`, and a reason to turn them on again (audited "automatic
runs on: why"; off needs none).

## 6. Secrets, keys, audit

**The secret**: only its name is stored. The value is read from the server environment at call time, by the gateway,
and goes nowhere else: not in an answer, an error, a log line, an audit row or a run summary. The name must be
`<PREFIX>_SECRET_CONN_` followed by capitals, digits and `_` (Q2): an administrator cannot point a connection at
`DATABASE_URL`, the signing key or the module's other secrets (`<PREFIX>_SECRET_SMTP`, e-mail's password) and have
the app send it to an outside host as a password. The field's help says it in plain words: "The name of a server
variable that starts with DEMO_SECRET_CONN_ (capitals, digits and _). Only a name: the password itself is set on the
server, never here." A field error names the rule, not any variable's value.

**Keys** (Q1):

| key | may |
|---|---|
| `connections.read` | the list, a connection's settings (with the secret's NAME and whether it is set), its schedule, last run and runs |
| `connections.run` | Test and Run now (talk to the outside system, change no setting) |
| `connections.manage` | create, edit, deactivate, pause, Write on (with a reason), pin a host key, clear the login latch, the global pause |

`connections.manage` implies nothing: a manager without `connections.run` cannot Test (seeded roles hold both).

**Audited** (Operations → Audit log): every create, change and deactivation with the fields changed (a secret NAME
change shows old and new names); "writing turned on: why"; "host key pinned: SHA256:…"; "login latch cleared";
"automatic runs on: why" / "off". Not audited: the scheduler's bookkeeping columns. A Test and a Run now change no
record: the request log has who called them and when, the run row has its trigger (MANUAL) and outcome (Q8).

**Login refused**: the latch opens a task "A connection's login was refused" for the role holding
`connections.manage` (record link: the connection; no record values in the title); Clear login latch closes it (Q5).

## 7. Screens (base-ui parts, the demo's pages)

- **Connections** list: name, kind, host, schedule text, last run (status and when), next run, active. Presets: All,
  Needs attention (paused, last run failed or partial, overdue, or login refused), Inactive, Login refused.
- **Connection** record page: Settings (kind's fields; the secret as "DEMO_SECRET_CONN_PARTNER · set on this server"
  or "· not set"), Schedule (a `ScheduleField`: every N minutes, days, from / to, paused), Last run, a Runs tab.
  Actions in the record's ⋯ and its header: Test (a panel listing the steps), Run now, Pin host key (shown when the
  last Test read an unpinned key), Clear login latch (when latched), Deactivate.
- **Automatic runs** settings card on the same page's toolbar (managers).
- base-ui gets `ScheduleField`, `ConnectionTestPanel` and `RunsTable`, configured, not one-off.

## 8. The demo

- Tables (migration `demo04_connections`, after `demo03_tasks`; downgrade refuses while rows exist):
  `demo_connections`, `demo_job_runs`.
- The gateway is always `FakeSftp` (in memory, reset on restart, seeded with three files in `/out/partner`); the
  demo builds no `AsyncsshSftp`, so nothing reaches outside whatever a person types. The fake's host key is fixed.
  `DEMO_SFTP_ALLOWED_HOSTS` = `fake.sftp.invalid` (the fake's host) and `DEMO_SFTP_WRITE_HOSTS` empty: every write
  is refused and logged "would have written".
- Seeded connections:
  1. "Partner SFTP (fake)": host `fake.sftp.invalid`, secret `DEMO_SECRET_CONN_PARTNER` (set in the demo's dev env:
     a throwaway value), key pinned: Test passes; running every 5 minutes lists the read folder ("3 files waiting").
  2. "Carrier SFTP (fake, no secret)": secret `DEMO_SECRET_CONN_CARRIER`, not set: Test stops at step 1.
  3. "Old partner (key changed)": a pinned key that differs from the fake's: Test stops at step 3 with the mismatch.
  Two are paused, so the demo's run table stays small.
- A demo run lists the read folder and counts the files; it reads, moves and writes nothing. Reading files and the
  file register come with gap 7 (Q9).
- Role `connections_manager` (read, run, manage); person "Dan Connections"; the admin keys get the three keys.

## 9. Slices

1. Base: `schedule.py`; `connections/` (mixin, kinds, the SFTP kind, service, Test, scheduler, latch task, settings
   group, router); tests with `FakeSftp`, a fixed clock and the deny proofs (no key → 403 for each action; the
   secret's value in no answer, error, log or audit row; a Write tick without a reason refused; a mismatched key
   never logs in).
2. Demo: model, `demo04_connections`, seed, the fake gateway, the loop in start-up, tests.
3. Web: base-ui `ScheduleField`, `ConnectionTestPanel`, `RunsTable`; the demo's list and record pages; the demo
   typecheck, lint and vitest.

Each slice is committed locally after green tests and sent for review. No push.

## 10. Questions (my recommendation first)

- **Q1. Keys.** **Three: `connections.read`, `connections.run`, `connections.manage`.** Sales has two (`sales.config`
  for changes, `sales.file.retry` for Run now; Test under read). Testing reaches outside, so it goes with Run now,
  not with reading.
- **Q2. The secret's name.** **Only `<PREFIX>_SECRET_CONN_…`** (not `<PREFIX>_SECRET_…`: e-mail's
  `<PREFIX>_SECRET_SMTP` would pass that). Sales takes any name; with any name an administrator could
  send the database password to a host as a login. Whether Sales' live secret names fit the
  rule is not checked (they are on dev2 and production, which I do not read); adoption may need a rename.
- **Q3. Pinning a host key.** **A "Pin this key" action after a Test that read an unpinned key, showing the
  fingerprint to compare with the partner's, audited.** Sales has the key typed into the form. Typing stays possible;
  no automatic trust on first use.
- **Q4. The runs table.** **One table for every scheduled job (`<prefix>_job_runs`), which gap 7's run log builds
  on.** Not a connection-only table.
- **Q5. A refused login.** **Latch the connection and open a task for `connections.manage` holders**; Clear login
  latch closes it. Sales does the same through EPMS's tasks.
- **Q6. Store fields (cursor, page size, API version).** **Stay in the module**, on its own columns and kinds; the
  base keeps only what every connection has.
- **Q7. The go-live gate.** **A hook on the kind (`on_write_on`)**; Sales supplies its shadow-run gate, the demo none.
- **Q8. Audit of Test and Run now.** **Not in the audit log** (no record changes); the request log and the run row
  hold who and when. The other choice is a `requested_by` column on the runs table, which changes `RunRecordMixin`
  and needs a Sales migration on adoption.
- **Q9. What a demo run does.** **List the read folder only**; reading and moving files wait for gap 7's file
  register, so the guard's refused writes show in the Test and in tests, not in the demo's runs.
- **Q10. The global pause.** **In the base, as a settings group**, as Sales has.

## 11. Held to while building (the review, 2026-12-23)

- Allowed hosts come only from the server's settings, fail closed, checked before any network contact. Deny: a
  manager edits the host to one not allowed; Test stops at step 2 and the fake records no call. Admit: an allowed
  host passes.
- Test never gives the secret's value or the remote server's raw text. Deny: a secret value planted in the fake's
  error does not appear in the answer.
- The name rule refuses the module's own non-secret and other-secret variables; the field's help says the rule.
- A refused login latches; while latched Test does not log in again.
- The demo builds no `AsyncsshSftp`; a test proves the demo app has no route to a real network gateway.

## 12. As built (slice 1)

- A refused login's latch is an audited change ("login refused: latched"), not bookkeeping: a person must act on it.
  The scheduler's last-run columns stay a Core UPDATE (listed in tests/test_audit_bypass.py).
- "Automatic runs" starts paused on a new database (a stored value that no longer parses reads as paused too).
- A run's error is the kind's words; the cause's own text is neither in the run row nor in the log.
- Needs attention: paused, last run failed or partial, or login refused. Overdue is shown per row, not filtered on
  (its window is worked out when read).
