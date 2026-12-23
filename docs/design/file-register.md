# The file register, the run log, and Health counting the runs (phase-2 gaps 7 and 11)

Approved 2026-12-23 with Q1–Q12 as recommended, and four additions from the review (§12).

Every file the app receives or sends is kept once, with its original bytes, where it came from, what became of it and
the records it belongs to. Every scheduled or manual run has a log of what happened, in plain words, enough to find the
cause. Health counts the runs, the connections that need someone and the files that are stuck. The base gets the
tables' mixins, the services, the intake pass and the screens; a module says what a file means (its kind, whether it is
ours, which records it belongs to). Demo database only; no push.

## 1. What Sales does today (read from /srv/uniops/uniops-amir at 492685474 with `git show`, nothing changed)

- `models/documents.py`, the document store:
  - Nothing is deleted and content is never updated (CreationAudited only).
  - A file has two identities: the remote file (connection, name, size, modified time) for an inbound file, and the
    sha256 of its bytes.
  - Identical bytes are stored once. A later copy is an identity row with no content (Duplicate). A file that is not
    ours is an identity row too (Skipped). The next pass recognises both rows and downloads nothing.
  - Columns:
    - where it came from: direction IN / OUT, origin, system, connection_id;
    - what it is: kind, remote_name, size, remote_mtime, sha256, content (deferred LargeBinary), body_json;
    - what became of it: processing_status (in), file_status (out), ack_status, error, replaced_by_id, sent_at;
    - EDI control numbers, partner_code, a Zoho id, shadow.
  - Every status change goes through a state machine (audited).
  - `sales_document_links`: (document, entity_type order | transfer, entity_id), unique.
  - `sales_runs`: the platform's RunRecordMixin.
  - `sales_log` is the run log: at, run_id, level ERROR / WARNING / INFO, step, message, context JSONB, and the
    audit_log_id of the request or background scope. Its record columns are connection_id, document_id, order_id and
    transfer_id.
- `domain/status.py`: inbound Pending → Processing → Processed / Failed / Skipped, plus Duplicate; outbound Ready To
  Send → Sending → Sent / Failed / Suppressed / Replaced / Cancelled; acknowledgement Not Required / Waiting /
  Accepted / Rejected / Timeout.
- `services/intake/intake.py`: one pass over one SFTP connection.
  - Each listed file, oldest first:
    - already here (same connection, name, size and time) → skipped, nothing downloaded;
    - younger than `stable_seconds` → too new, read on the next pass;
    - otherwise download, take the sha256 and classify it by content;
    - not ours → a Skipped identity row, the file left on the server;
    - bytes already stored → a Duplicate identity row;
    - anything else → stored as Pending with its bytes.
  - Then the after-read action (leave / move) runs on what was stored or duplicated. A move the guard refuses is
    logged "would have written" and treated as leave.
  - A file that could not be stored goes to the error folder.
  - Each file is its own unit of work (`isolated`): one bad file never stops the pass.
  - A refused login latches the connection.
  - The pass report is listed = too_new + already_here + not_ours + stored + duplicates + failed (it must balance).
  - Note: two log lines put the exception's own text in the message ("download failed: {e}", the store failure's
    message). The base does not copy that (§6).
- `services/system/operations.py` + `document_actions.py`, the Documents, Runs and Log lists (read `sales.read`):
  - Documents:
    - presets: Inbound failed, Duplicates / not ours, Outbound, 945 with no order;
    - each row names its orders and transfers (the first 50 and a count), or why it has none;
    - the raw bytes are a record file, with stricter rules for files that carry personal data (one kind needs the
      customer key; another is shown with its contacts masked);
    - no export.
  - Actions (`sales.file.retry`):
    - Read again: a failed or unreadable received file is classified again and goes back to Pending;
    - Ignore: a reason is required, the file becomes Skipped and "Ignored by X: why" is kept;
    - Send again: through its order's, transfer's or invoice's own rules and permission.
    - Each closes the file's problem task.
  - Runs: presets Failed or partial, System job, Connection jobs; followed live while RUNNING; Run everything now.
  - Log: presets Errors; search by message.
- `services/system/health.py` (the part that is not the order dashboard): RUNNING twice, a stale heartbeat, the last
  successful run, the system job's last runs. Health → Last runs shows the five latest.

## 2. What the base already has

- `jobs.py`: `RunRecordMixin` (job, trigger, status, summary, error, scope, heartbeat), `ScheduledJob`, `Background`.
- `connections/`: a connection per outside system; the SFTP kind's gateway, guarded; its `run` is the module's (the
  demo's only counts the read folder). The runs of a connection are in `<prefix>_job_runs`.
- `pipeline.py`: `isolated` (one unit of work per file; a failure rolled back, logged, reported).
- `state.py`: `StateMachine` (audited status changes). `bulk_actions.py`: record actions with a reason.
  `resource.py`: `RecordFile` (a record's bytes over HTTP). `record_refs.py`: a stored reference to any record type.
- `tasks/`: a stuck file can open a task.
- `health.py`: the Scheduled jobs check already reads a `run_model` when one is given. The demo gives none yet
  ("no scheduled jobs"), so gap 11 is mostly wiring plus two checks (§7).

## 3. The model

```python
class StoredFile(FileRecordMixin, Base):        # "<prefix>_files", record type "<module>.file"
class FileLink(FileLinkMixin, Base):            # "<prefix>_file_links"
class LogEntry(RunLogMixin, Base):              # "<prefix>_run_log"
```

`FileRecordMixin` (CreationAudited: never updated in place but through its state machine and the two actions):

| column | |
|---|---|
| `direction` | `IN` / `OUT` |
| `origin` | `CONNECTION` (a connection's pass), `APP` (made here to send), `PERSON` (an upload); a module may add more |
| `connection_id` | the connection it came from or went to, if any |
| `kind` | the module's word for what the file is ("CSV", "Order file"); `UNKNOWN` until classified |
| `remote_name`, `size`, `remote_mtime` | the file as it was on the other side |
| `sha256` | of the bytes, always |
| `content` | the original bytes, deferred (never loaded by a list); NULL only for `DUPLICATE` and `SKIPPED` |
| `status` | one column with two closed sets: in `PENDING → PROCESSING → PROCESSED / FAILED / SKIPPED`, plus `DUPLICATE`; out `READY → SENDING → SENT / FAILED / SUPPRESSED / REPLACED / CANCELLED` (Q2) |
| `error` | what went wrong, in words (never a remote server's text, §6) |
| `replaced_by_id` | a sent file replaced by a later one |
| `sent_at` | when an outbound file was sent |

Constraints:
- content is required unless the status is DUPLICATE or SKIPPED;
- sha256 is unique among the rows that have content;
- an inbound file is unique on (connection_id, remote_name, size, remote_mtime).

The module adds its own columns on its own table (Sales: control numbers, partner code, acknowledgement status,
shadow).

`FileLinkMixin`: (file_id, record_type, record_key), unique. A file belongs to a record once, whatever reads it again.
It uses the record types' names, not a closed list of "order | transfer" (Q4).

`RunLogMixin`: at, run_id (nullable: a request's own line), level `ERROR / WARNING / INFO`, step (String(40), the
module's word: "intake", "send"), message (words), context JSONB (counts, names, an error's TYPE), audit_log_id,
connection_id, file_id, record_type / record_key (one record, optional). Written by `run_log.write(session, …)` in the
caller's unit of work, or `run_log.write_alone(uow_factory, …)` for a failure whose unit was rolled back. Inside a
request its id goes into the context (one id finds the request, the 500 and the line). Append-only (Q7).

## 4. The intake pass (the SFTP kind's run, in the base)

`intake_run(classify, link=None, on_stored=None)` is what a module passes as `sftp_kind(run=…)`. It is Sales' pass,
domain-free:
- `classify(bytes, name) -> Classified(kind, ours, readable, problem)` is the module's.
- `link(uow, file, classified) -> [(record_type, key)]` is the module's, optional.
- `on_stored` is a hook for what comes next (parsing is the module's; a stored file stays PENDING until then).

Everything else is the base's:
- the order (oldest first);
- the four outcomes: already here, too new, not ours, duplicate / stored;
- one `isolated` unit per file;
- the after-read move through the guarded gateway. A refused move is logged "would have written: move a.csv to
  /archive" and treated as leave;
- the error folder for a file that could not be stored;
- the latch on a refused login part-way through the pass;
- the balanced `PassReport`, which becomes the run's summary ("3 stored, 1 duplicate, 1 not ours");
- one log line per file.

The size cap (Q9, §12.3): a file whose listed size is over `<PREFIX>_FILES_MAX_BYTES` (default 20 MB) is never
downloaded. It becomes a FAILED identity row, "too large", with no content: one row, so the next pass does not try it
again. Every download is also bounded: `get(conn, path, limit=max)` reads at most one byte past the cap, so a file
that grew after it was listed, or a server that lies about the size, cannot fill memory either. Content may be NULL
only for DUPLICATE, SKIPPED and that FAILED row.

A download that fails (the connection drops) makes no row: it is counted as failed, logged in words, and read again
on the next pass.

## 5. Services, actions, keys

Lists (read-only services, `resource_router`, no export, Q8):
- **Files**: list fields as §3 without content; search on name, sha256, error.
  - Presets: All; Received, failed; Duplicates and not ours; Sent; Sent, not delivered (FAILED, SUPPRESSED); Not
    linked.
  - Each row: its records (the first 50 and a count, each a link for whom may open it, else named only) or why it has
    none ("Duplicate of file 12", "Not ours", "Not read yet", "Not read: …").
- **Runs**: every job's runs, from `<prefix>_job_runs`.
  - Presets: All; Failed or partial; one per job.
  - Followed live while RUNNING (table settings); a run's sheet shows its log.
- **Run log**: presets All, Errors, Warnings; search by message; filter by run, connection, file, record.

A file's record: facts (direction, origin, connection, kind, status, size, sha256, received or sent), Belongs to (its
links), Log (its lines), History (its status changes), Original file (download, §6).

Actions (`bulk_actions`, one at a time, no version: the status refuses a repeat):
- **Read again**: a received file with bytes that is FAILED (its module could not read it), or PENDING with kind
  UNKNOWN. `classify` runs again; FAILED → PENDING; audited "read again"; the file's task closes.
- **Ignore**: a received file that is FAILED (with bytes or without) or PENDING with kind UNKNOWN. A reason is
  required. It goes through `sentences.one_line` and is cut to 300 characters, like the other reasons. The file goes to
  SKIPPED with error = "Ignored by Dan: why"; audited; the task closes.
- **Original file** (`GET /files/{id}/original`, `files.content.read`, §12.1–2): always saved in the audit log as an
  action (who, which file, when), like a reveal. It is always an attachment: a safe ASCII `filename` plus `filename*`,
  `X-Content-Type-Options: nosniff`, and `application/octet-stream` whatever the file's name says. Never inline.
- **Send again**: the module's (Q5). The base registers it only when the module gives a `resend(uow, file)` hook,
  under the module's own permission as well.

Keys (Q1):

| key | may |
|---|---|
| `files.read` | the Files list and a file's record, its links, its log lines; not its bytes |
| `files.content.read` | download a file's original bytes |
| `files.retry` | Read again, Ignore |
| `runs.read` | the Runs list and the Run log |

A module may ask for a stricter key per kind for the bytes (`content_permission(kind) -> key | None`): Sales' order
pages that carry buyers' data. Masking a file's contents on display stays the module's (it knows the format).

## 6. Secrets, privacy, audit

- A log line, a file's error and a run's summary are words or an error's TYPE, through the kind's `readable()`, never
  the exception's own text, a remote server's reply or a secret. This is Sales' "download failed: {e}" not copied. A
  deny test plants a secret value in the fake's error on get and on move.
- The bytes are a file a person downloads only with `files.content.read`. The list, the record and the log never
  carry content.
- Audited: Read again and Ignore (with the reason); every download of an original (§12.1); and every change of a
  file's status, kind or error after its row exists, whether a person or a module's later step makes it. The file
  model's status machine registers these fields for the audit trail.
- **Known difference from Sales (Q6).** The outcome a pass gives a new file (stored, duplicate, not ours, too large) is
  set on the row when it is inserted. That insert is not an audit row: the run log line and `created_by` (the system)
  record it. Sales' insert is not an audit row either, and Sales also audits the later changes. So as built, the base
  records what Sales records. If Sales ever audits the insert itself (it does not at 492685474), the base would have
  less. The pass's log lines are not audited: they are the log.
- A file's name may be data (a customer's PO number): it is searched and shown, never put in a task's title (the task
  says "A received file could not be read" and links the file).

## 7. Health (gap 11)

- The demo passes `run_model=JobRun`. "Scheduled jobs" then counts: running twice, no heartbeat, last run failed.
- New check **Connections** (when the app has connections): latched (login refused) → WARNING; overdue (not run
  within `overdue_after` while active and not paused) → WARNING; paused for all → said, not counted.
- New check **Files** (when the app has a file register): received FAILED, or PENDING longer than `pending_minutes`
  (default 60) → WARNING; sent FAILED or SUPPRESSED → WARNING; each with a count and a link to the preset.
- **Last runs**: the five latest runs (job, scope, trigger, status, started, the error's words) beside the checks.
- The demo's Health test changes from "no scheduled jobs" to the counted check (its expectation is part of slice 2).

## 8. The demo

- Tables: migration `demo05_files`, after `demo04_connections`: `demo_files`, `demo_file_links`, `demo_run_log`.
  The downgrade refuses while rows exist.
- The demo's run becomes the intake pass over the fake.
  - `classify`: a `.csv` whose first line is `code,name` is ours ("Contact list"). Anything else is not ours.
  - `link`: each row's code links the file to the contact with that code, when there is one.
  - The fake gets one file that is not ours and one copy of another file's bytes: a pass shows stored, duplicate and
    not ours.
- After read: move. `DEMO_SFTP_WRITE_HOSTS` stays empty, so each move is refused, logged "would have written", and the
  next pass finds them "already here".
- Seed: nothing in the register (the first pass fills it). A role `files_clerk` gets files.read, files.content.read,
  files.retry and runs.read. Dan gets the four keys too, so one person can follow a connection end to end. The admin
  gets the four keys.

## 9. Slices

1. Base: `FileRecordMixin`, `FileLinkMixin`, `RunLogMixin`, `run_log`, `intake_run`, `files_module` (Files, Runs, Run
   log, the actions, the keys), the Health checks. Tests with FakeSftp and a fixed clock, and the deny proofs:
   - each key, with its admission beside each refusal;
   - no bytes without files.content.read;
   - a planted secret in no log line, error or summary;
   - a refused move writes nothing, and the fake records no put or move;
   - the pass report balances;
   - a file read twice is linked once;
   - Ignore without a reason is refused; a reason with line breaks is kept in one line and cut at 300;
   - the original: 403 and no bytes without files.content.read; with it, the bytes and one audit-log action naming
     the person; a remote name with quotes, CR/LF, `../` and `.html` gives a safe attachment header, nosniff and
     octet-stream; a normal name comes through readable;
   - an oversized file in the fake ends FAILED "too large" with no get() call; a file that grows past the cap
     between list and get is cut at the bounded read and refused the same way.
2. Demo: models, `demo05_files`, classify and link, the fake's extra files, the seed, Health wired, tests.
3. Web: base-ui `FilesPage`, `RunsPage`, `RunLogTable`, the Health additions; the demo's pages; the demo typecheck,
   lint and vitest.

Each slice is committed locally after green tests and sent for review. No push.

## 10. Questions (my recommendation first)

- **Q1. Keys.** **Four: `files.read`, `files.content.read`, `files.retry`, `runs.read`.** Sales has one read key for
  everything plus a customer key for one kind's bytes. A file's bytes can hold more than its list shows, so they get
  their own key.
- **Q2. One status column or two.** **One, with a set per direction** (a check constraint per direction). Sales has
  `processing_status` and `file_status`, which adoption maps to one column (a Sales migration). The acknowledgement
  status stays Sales'.
- **Q3. The name: "file" or "document".** **"File"** (table `<prefix>_files`, record type `<module>.file`, screens
  "Files"). "Document" in Sales means EDI documents; the base has no such meaning.
- **Q4. Links.** **Record type and key**, as tasks and the audit log name a record, not `entity_type` + int. Sales'
  links map one to one on adoption.
- **Q5. Send again.** **The module's hook; the base registers the action only when given one.** What "send again"
  means (through an order's own rules) is the module's business. The demo sends nothing, so it has no Send again.
- **Q6. Audit of the pass's status changes.** **Not audited; the run log has them.** Sales audits every status
  change, including the pass's. In the base, the pass's changes would fill the audit log with the system's rows.
  The other choice is to audit them as Sales does.
- **Q7. The run log append-only.** **Yes, with the base's append-only triggers** (as the audit log), so a line cannot
  be changed after the fact. A clean-up of old lines (if wanted) is a later, recorded break-glass.
- **Q8. Export.** **None**, for Files, Runs and Run log, as in Sales (the user's 2026-11-24 decision: partner files'
  names and errors are not handed out in bulk).
- **Q9. A size limit.** **`<PREFIX>_FILES_MAX_BYTES`, default 20 MB, server setting**; a larger file is FAILED "too
  large" and stays on the server. Sales has none. Without one, a partner's 2 GB file fills the database.
- **Q10. Retention of the bytes.** **Kept for ever in this round**, as in Sales; a retention rule is its own design.
- **Q11. The demo's run.** **The intake pass with moves refused**, so the demo shows the register, duplicates, not
  ours, "would have written" and Read again / Ignore, and nothing is ever written to the fake.
- **Q12. Health's new checks.** **Connections and Files as WARNINGs, Last runs as a list.** Sales' order dashboard
  stays in Sales.

## 11. Mapping Sales on adoption (for later, not built here)

`sales_documents` → `FileRecordMixin` plus Sales' own columns:
- processing_status and file_status become one `status`, with values renamed to the base's capitals;
- origin `PARTNER` becomes `CONNECTION`; Zoho's two origins stay Sales' extra values.

`sales_document_links` → record type and key. `sales_log` → `RunLogMixin`; order_id and transfer_id become
record_type / record_key, and Sales keeps its two columns until its screens move. Each of these is a Sales migration,
done with Sales' own review.

## 12. Added in the review (2026-12-23), each with a deny test and an admit test

1. **A download of the original is recorded**: who, which file, when, as an audit-log action like a reveal (a GET is
   otherwise not saved). Deny: files.read without files.content.read → 403 and no bytes. Admit: files.content.read →
   the bytes, and one audit-log action names the person.
2. **The download is always an attachment**: `Content-Disposition: attachment` with a safe ASCII filename and
   `filename*`, `X-Content-Type-Options: nosniff`, a fixed `application/octet-stream`. Never inline; never a type taken
   from the remote name. Deny: a name with quotes, CR/LF, `../` and an `.html` ending gives a safe header and no
   inline. Admit: a normal name comes through readable.
3. **The size cap is checked before the bytes are read whole**: the listed size first, then a bounded read. Deny: an
   oversized file in the fake ends FAILED "too large" and the fake records no get(). Admit: a file under the cap is
   stored.
4. **Ignore's reason** goes through `sentences.one_line` and a 300-character cap, like the other reasons. Deny: a
   reason with CR/LF is stored on one line. Admit: a plain reason is kept as typed.
