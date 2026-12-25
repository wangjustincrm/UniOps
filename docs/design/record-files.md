# Record files: a person's files on any record (phase-2 gap 8)

Approved 2026-12-23 with Q1–Q13 as recommended (the full round: Q6 field access and Q8 History in the record), and six
additions from the review (§12).

A person attaches files to a record (a contact's signed form, an order's photo) and later finds, opens, downloads,
replaces or removes them. The base gets the table's mixin, the upload checks, the routes on any resource that declares
them, and the web tab. A module says only which record types take files and, if it wants, stricter keys or limits.
Domain-free: nothing here knows what a contact or an order is. Demo database only; no push.

## 1. What Sales does today (read from /srv/uniops/uniops-amir at 492685474 with `git show`, nothing changed)

- `services/system/record_files.py` (`Attachments`), `api/v1/attachments.py`, web `features/common/files/`
  (`Attachments.tsx`, `RecordFilesTable.tsx`).
- Two record types (order, transfer), declared in a dict `RECORDS` of `RecordKind(entity_type, model, change, max_bytes,
  extensions)`. `Resource.attachments` carries the kind, and `/meta` says `{type, allowed, max_bytes, extensions}`.
- Routes: `GET/POST /attachments/{entity_type}/{entity_id}`, `POST …/{document_id}/remove` (a reason, 3–500
  characters). The bytes come from `GET /documents/{id}/raw` (documents.read: the operations key, not the record's).
- An attachment is a row in the same `sales_documents` table as the EDI files (kind ATTACHMENT, origin USER) and a
  `sales_document_links` row.
  - The same bytes are stored once across the whole app: attaching them again only adds a link.
- Checks on attach:
  - the record's change key, then the record exists;
  - the name has `\ / controls` replaced and is cut to 200;
  - empty refused; over 20 MB refused;
  - the **extension** must be in a list (pdf, pictures, txt, csv, Office, msg, eml, edi, json, xml);
  - the same file already on the record is refused;
  - a note, cut to 500.
- Read: the record's read through the record-access contract (403 / 404). Attach and remove: the record's change key
  only, **without** its data rules (a person who may change one order may attach to any order they can name).
- Remove deletes the link (audited "delete" of the link, with the reason, and a log line). The bytes stay for ever.
- Its own docstring names an open problem (F5.2, "ghost link"): because bytes are shared app-wide, attaching a file
  whose stored copy the person may not see links that hidden document. The fix it names is to keep the name and note
  per link.
- The web shows the record's files (received, sent, attached) in one Documents tab. Attach uses a file field limited
  to the extensions; the file opens in the FileViewer or downloads.
- Not in Sales:
  - a check of the bytes (a `.pdf` that is a program is accepted);
  - a per-record cap;
  - a replace;
  - a download that is recorded.

## 2. What the base already has (reused as it is)

| Piece | Where | Used for |
|---|---|---|
| `read_upload(file, limit)`: at most limit + 1 bytes | `files.py` | the per-file cap without the whole upload in memory |
| `FileResult` / `content_disposition`: attachment, ASCII `filename` + `filename*`, nosniff | `files.py` | every download |
| `RecordFile(..., audited=True)` + `audited(...)`: a GET saved as an audit-log action | `resource.py`, `crud_router.py` | every download recorded: who, which file, when |
| sha256 of the bytes, `max_bytes(environ, prefix)` (default 20 MB) | `file_register/intake.py` | the same hash and the same kind of server setting |
| `sentences.one_line(text, limit)` | `sentences.py` | the note and every reason |
| The record-access contract (`RECORD_ACCESS.may_read`, the write engine behind `/{id}/allowed`) | `record_access.py`, `services.py` | read, and write with data rules |
| `Resource.attachments` and `/meta capabilities.attachments` (a placeholder, always None today) | `resource.py`, `services.py` | where a resource declares its files |
| Field access (P1.4) | `fieldAccess`, `p1-4-field-access.md` §11 limit 5 | "record files gated by level" (the row phase-2 asks for with this gap) |
| Web: `FilePicker`, `FileViewer` (pdf / image / text drawn in the page from a blob, anything else "download it"), `DownloadButton`, `RecordHistory` | base-ui | the tab |

## 3. Where record files differ from the file register

| | File register (gap 7) | Record files (this gap) |
|---|---|---|
| Comes from | a connection fetches it, or the app makes it | a person uploads it |
| Belongs to | 0..n records through links, decided by the module | exactly one record, chosen by the person |
| Who may see | `files.read`, bytes `files.content.read` | the record's own read (and its data rules), as its other fields |
| Who may change | `files.retry` (Read again, Ignore) | the record's own write (and its data rules) |
| Lifecycle | a status machine (PENDING … SENT) | there, or removed (with a reason), or replaced by a newer one |
| Same bytes twice | one stored copy, a DUPLICATE identity row | refused on the same record; allowed on another, as its own copy (Q2) |
| Type | whatever the partner sends (the module classifies it) | checked from the bytes against an allowlist; refused otherwise (§6) |
| Caps | per file | per file **and** per record |
| Download | attachment, nosniff, octet-stream, audited | the same, plus a sandbox CSP header (§6.6) |

## 4. The model

`RecordFileMixin` (a module's own table `<prefix>_record_files`, like the register's mixins):

- `record_type` (the record type key, e.g. `contacts.contact`) and `record_key` (string). These are the same pair
  tasks, file links and the audit log use. No foreign key: one table serves every record type.
- `name`: the cleaned name (§6.4), at most 200 characters.
- `note`: optional, one line, 500 characters at most.
- `size`, `sha256`, `media_type`: the type **found from the bytes** (§6.2), never the name's or the browser's.
- `content`: bytea, deferred (never loaded by a list).
- `created_at` / `created_by_*` (CreationAudited).
- `removed_at`, `removed_by_id`, `removed_by_name`, `remove_reason`: soft remove (Q3).
- `replaced_by_id`: self FK, set when a newer file replaced this one (Q4).
- Constraints:
  - `ix_<t>_record (record_type, record_key)`;
  - `uq_<t>_same_file (record_type, record_key, sha256) WHERE removed_at IS NULL`, so the same bytes are on one record once;
  - `ck_<t>_removed`: removed_at, removed_by and remove_reason are all set or all null.
- Audited: the row is a record type of its own (`<module>.record_file`, read through its parent, §5) with `Audited`.
  The upload (insert), a remove and a replace are each one audit row (name, size, sha256, note; never the bytes). The
  parent record's History shows them (Q8).

## 5. Routes, keys, service

A resource takes files by declaring them, once, on its service:

```python
resource = Resource(path="/contacts", ..., attachments=RecordFiles(model=ContactFile))
```

`RecordFiles(model, *, max_bytes=None, max_record_bytes=None, max_count=None, types=DEFAULT_TYPES,
download_permission=None, write_permission=None)`. None means the server settings in §6.1, and the record's own keys.

| Route | Who | What |
|---|---|---|
| `GET {path}/{id}/files` | may read the record | its files (no bytes), newest first; a removed file is not listed (it is in the record's History only, §12.5) |
| `POST {path}/{id}/files` (multipart: `file`, `note`) | may write the record | upload (§6); 201 with the new row |
| `GET {path}/{id}/files/{fid}/content` | may read the record (and `download_permission` when set) | the bytes: attachment, audited action (§6.6); a removed file answers 404 for everyone in v1 (§12.5) |
| `POST {path}/{id}/files/{fid}/replace` (multipart: `file`, `note`, `reason`) | may write the record | the new file uploaded and the old removed "replaced by #n", in one unit |
| `POST {path}/{id}/files/{fid}/remove` (`reason`) | may write the record | soft remove; the reason through `one_line(…, 300)`, required |

- "May read the record" is the record-access contract: the record type's read key, the row visible under the
  person's data rules (403 / 404 as for `GET {path}/{id}`). A file of a record you may not see answers 404, as the
  record does. A file id under the wrong record answers 404.
- "May write the record" is the same engine as `/{id}/allowed` write: the write key **and** the record's edit data
  rule. This differs from Sales, which checks only the key. A record whose write is refused (inactive, or outside
  the person's rules) takes no upload, replace or remove, and the refusal says why in the allowed engine's own words.
- No new keys by default (Q1). A module may add a stricter key per record type: `download_permission` (Sales' customer
  documents) and `write_permission`.
- Field access (phase-2's "record files gated by level"): the files count as one pseudo-field `files` of the record
  type (Q6):
  - hidden: no tab, the routes answer 403;
  - read_only: list and download, no upload or remove;
  - masked: the list shows names, sizes and dates; no download.
- `/meta capabilities.attachments` (exists, None today) becomes `{allowed, max_bytes, max_record_bytes, max_count,
  types: [{label, extensions}]}`. `allowed` is per list (the key); the record's own `/allowed` gets `files: {allowed,
  reason}` (the data rules).
- Export: never the bytes. The list may show a computed "Files" count column (optional per module).

## 6. Upload safety

### 6.1 Caps

- Per file: `<PREFIX>_RECORD_FILES_MAX_BYTES`, default 20 MB, the same default as the register.
  - Refused **before the body is read whole**:
    - a `Content-Length` over cap + 64 KB (the form's own overhead) is answered 413 before parsing;
    - a chunked body is counted as it arrives by a small ASGI wrapper on the upload routes, and stopped at the same
      bound;
    - then `read_upload(file, cap)` reads at most cap + 1 bytes.
  - The reason: Starlette spools every file part to a temporary file before the route runs. Without the first two
    steps, a 5 GB upload fills the server's disk even though the route refuses it.
  - The proxy's own body limit (Caddy `request_body max_size`) is a deployment setting; the base does not rely on it.
- Per record: `<PREFIX>_RECORD_FILES_MAX_PER_RECORD_BYTES`, default 200 MB, and `<PREFIX>_RECORD_FILES_MAX_COUNT`,
  default 100. Both count only the files not removed.
  - Checked in the upload's unit after `SELECT … FOR UPDATE` on the record's row, so two uploads at once cannot both
    pass the cap.
- One file per request (`max_files=1`), at most 3 form fields, and the note's form part at most 2 KB.

### 6.2 The type comes from the bytes

- The first bytes decide the type, from a fixed table in the base (`record_files/types.py`). Allowlisted by default:

| Type | How it is known |
|---|---|
| PDF | `%PDF-` |
| PNG, JPEG, GIF, WebP, TIFF, HEIC | their signatures (`\x89PNG`, `\xff\xd8\xff`, `GIF8`, `RIFF….WEBP`, `II*\0`/`MM\0*`, `ftypheic`/`ftypmif1`) |
| Word, Excel, PowerPoint (2007+) | a ZIP whose `[Content_Types].xml` names the matching main part, and **no** `vbaProject.bin` (no macros) |
| Word, Excel, Outlook mail (old) | an OLE2 file (`D0 CF 11 E0`) whose root names the matching stream; no `Macros` / `_VBA_PROJECT` storage |
| E-mail (`.eml`) | text with mail headers |
| Text, CSV, JSON, XML | valid UTF-8 (or UTF-16 with its mark), no NUL, and not markup that a browser runs (below) |

- Always refused, whatever the name:
  - programs and scripts: `MZ`, ELF, Mach-O, `#!`, Java class, WebAssembly;
  - HTML, SVG and XHTML: text whose first non-space characters are `<!doctype html`, `<html`, `<svg`, `<script`, or
    an XML root in the XHTML or SVG namespace;
  - other archives (ZIP that is not Office, RAR, 7z, gzip, tar);
  - disk images; anything not in the table.
- The name must agree with the type found. A `report.pdf` that is a PNG is refused: "report.pdf is a PNG picture, not
  a PDF: rename it .png". Q5 has the other choice, keeping the file under the type found.
- `media_type` is stored from the type found. The web viewer chooses how to show the file from that stored type,
  never from the name (today `fileKind` looks at the name first).
- A module may narrow the allowlist (`types=`), never widen it past the table. A new type is a base change with its
  own tests.
- No virus scan in v1 (Q9). A `scan(bytes) -> verdict` hook is in the interface. With no scanner configured it does
  nothing, and Health says "no virus scanner is set: uploaded files are not scanned" (a WARNING, 2026-12-25: Health
  must not say every check passed; §12.6).

### 6.3 What is kept, what is said

- Bytes are stored as received. Nothing is converted or stripped, and nothing in them is run on the server (no
  thumbnails, no previews made server-side).

### 6.4 Names cleaned

- Only the last path part is kept: everything up to the last `/` or `\` is dropped.
- NFC normalized.
- Controls, `\x7f`–`\x9f`, and the bidirectional and invisible format characters are removed: U+200B–U+200F,
  U+202A–U+202E, U+2066–U+2069, U+FEFF. "invoice‮fdp.exe" therefore cannot read as a PDF.
- Leading dots and spaces are stripped, trailing dots and spaces too.
- Cut to 200 characters, keeping the extension.
- Empty → "file" plus the type's extension.
- The name is data: shown escaped (React), searchable, never put in a task's title, never in a header except through
  `content_disposition`.

### 6.5 What a refused file says

Each refusal is a `BusinessError` with a code and words naming the file, the limit and what to do. Nothing is stored.

| Code | Status | Words |
|---|---|---|
| `record_file.too_large` | 413 | "notes.pdf is 31.2 MB; a file may be at most 20 MB." |
| `record_file.record_full` | 422 | "This record already holds 196 MB in 12 files; at most 200 MB. Remove a file first." (or "at most 100 files") |
| `record_file.type` | 422 | "setup.exe is a program: programs cannot be attached. Allowed: PDF, pictures, Office files without macros, text, CSV, mail." |
| `record_file.markup` | 422 | "page.txt holds a web page (HTML): web pages cannot be attached." |
| `record_file.macros` | 422 | "budget.xlsm holds macros: save it without macros (.xlsx) and attach that." |
| `record_file.mismatch` | 422 | "photo.pdf is a PNG picture, not a PDF: rename it .png." |
| `record_file.empty` | 422 | "notes.pdf is empty." |
| `record_file.already` | 409 | "This file is already on this record, as notes-v2.pdf." (the same record: the person can see that file) |
| `record_file.not_allowed` | 403 | the allowed engine's reason ("This contact is outside your data rules", "inactive") |

- The web checks size and extension before sending (the `/meta` caps), only to answer quickly. The server decides.
- A refused program, markup or macro file goes in the security log (`record_file_refused`, the type found, the name;
  never the bytes), because someone tried to place one (Q7).
- A refused size or count is only the answer, not a log line.

### 6.6 Serving

- `GET …/content` always answers:
  - `Content-Disposition: attachment` with a safe ASCII `filename` + `filename*`;
  - `Content-Type: application/octet-stream`;
  - `X-Content-Type-Options: nosniff`;
  - `Content-Security-Policy: default-src 'none'; sandbox`;
  - `Cache-Control: private, no-store`.
- Never inline, and never a type from the name. The CSP header is new: added to `FileResult` for every attachment
  download, so the register's original gets it too. Not on an inline answer (a record's PDF shown by the browser): a
  sandboxed document is refused by the browser's PDF viewer.
- Each download is an audit-log action (who, which record, which file, when), as a reveal is.
  - The in-page viewer uses the same route, so a preview is a download and is recorded too.
- The viewer draws only PDF (the browser's viewer, from a blob), pictures (`<img>`, which runs no script) and text
  (as text). Anything else says "download it to open it".

## 7. The record's tab (web)

- base-ui `RecordFilesTab({ client, record })` and `createRecordFilesClient(http, path)`.
  - `CrudPage` adds a **Files** tab by itself when `/meta capabilities.attachments` is set, with a count. A module
    page adds it with one line.
- The table: name, note, size, type, added (by, when).
  - Each row: View (pdf / image / text), Download, and Replace… / Remove… (record write).
  - A removed file is not in the table: the record's History says who removed it, when and why (§12.5).
- Upload: a FilePicker plus drop onto the tab.
  - One file at a time in v1. Q10 covers several at once.
  - An optional note. Uploading shows the file being sent; a refusal shows the server's words beside the file's
    name.
  - The picker's `accept` lists the extensions of the allowed types, a hint only.
- Replace…: choose the new file, a reason (required), then "Replace". The old file shows as "replaced by <name>".
- Remove…: a reason (required). The file leaves the list; the record's History keeps the line.
- Field access: hidden means no tab; read_only means no upload, replace or remove; masked means no View or Download
  ("Your role shows the names of this record's files, not their contents").

## 8. The demo

- Contacts take files: `ContactService.resource.attachments = RecordFiles(model=ContactFile)`.
  - Read follows `contacts.read`, write follows `contacts.manage`, both with the contacts' data rules (Ray sees only
    his units' contacts, so only their files).
- Migration `demo06_record_files`, after `demo05_files`: the table `demo_record_files`. The downgrade refuses while
  rows exist.
- Seed: no files. The person tries it.
- The contact's sheet gets the Files tab. The gallery gets `RecordFilesTab` over an in-memory client.
- Tests:
  - Ray may not see another unit's contact's files (404) and sees his own;
  - a reader cannot upload (403);
  - a manager can upload, replace and remove;
  - each refusal in §6.5, with an admit beside it;
  - one audit action per download.

## 9. Slices

1. **Base backend**:
   - `RecordFileMixin`, `RecordFiles`, the type table and sniffing, name cleaning, the caps (the body guard, the
     bounded read, the per-record cap under a row lock);
   - the five routes, `/meta` and `/allowed`, audit and security log, the CSP header in `FileResult`, the field-access
     pseudo-field.
   - Tests with deny proofs:
     - each refusal code, with a normal file admitted beside it;
     - an `.exe` renamed `.pdf`, an HTML file renamed `.txt`, an SVG renamed `.png`, an `.xlsm` renamed `.xlsx`, and
       a bidi-override name;
     - a 2 × cap body refused before the route's read (no temp file over the bound);
     - two concurrent uploads at the record cap: one refused;
     - reading another unit's record's file: 404, and no bytes;
     - a write refused by data rules: 403 with the reason;
     - each download one audit action; the headers exact.
2. **Demo**: `ContactFile`, `demo06_record_files`, the resource wired, the tests in §8.
3. **Web**:
   - `RecordFilesTab`, `createRecordFilesClient`, CrudPage's automatic tab;
   - the viewer choosing by the stored type;
   - the demo's contact tab and the gallery samples;
   - the demo typecheck, lint and vitest.

Each slice is committed locally after green tests and sent for review. No push.

## 10. Questions (my recommendation first)

- **Q1. Keys.** **None new: the record's own read and write, with its data rules**, plus an optional stricter key per
  record type for the bytes or the writes. The other choice is `record_files.read` / `.write` keys as in the
  register. Files on a contact are the contact's data, and two keys would let someone see a record's files without
  the record.
- **Q2. The same bytes on two records.** **Each record keeps its own copy.** Same bytes on the same record are
  refused; on another record they are stored again. Sales stores them once app-wide, which caused its own "ghost
  link" problem (F5.2). It also means an upload can tell whether a file exists somewhere you may not see. Storage
  costs more; the caps bound it.
- **Q3. Remove.** **A soft remove with a reason: hidden from the list, kept with its bytes, in the History.** Sales'
  remove also keeps the bytes. The other choice is "Erase": the bytes deleted, the row kept as a tombstone. That is
  for a file attached by mistake that must not be kept (personal data on the wrong record). I recommend Erase as a
  later, separate action under a system key, recorded, not in this round.
- **Q4. Replace.** **Yes: one action, the old file removed "replaced by #n", the new one linked back.** Without it, a
  person uploads the new file and removes the old one, and the History does not say they belong together.
- **Q5. A name that disagrees with its bytes.** **Refused, with the right extension said.** The other choice is to
  accept it and store it under the type found (renamed `.png`). I recommend refusing: the person learns what they
  actually have, and no file changes name silently.
- **Q6. Field access for files.** **One pseudo-field `files` per record type, with the usual levels** (§5). The other
  choice is no field access for files in v1, as Sales. Phase-2 lists this row with this gap; Sales masks customer
  data, and a contact's files can hold it.
- **Q7. Security log for a refused program or web page.** **Yes, those three kinds only** (program, markup, macros).
  A wrong size or a full record is a normal mistake and is not logged.
- **Q8. Where the uploads show in the History.** **In the record's own History**, as Sales' Activity shows its
  attachment links. This needs the record's history query to include its files' rows (`record_type` / `record_key`
  match), a small change to `ReadOnlyService.history`. The other choice is a History on each file only.
- **Q9. Virus scanning.** **Not in v1; the hook is there and Health says none is set.** A scanner (ClamAV) is a
  deployment decision for the user. The type allowlist, macros refused and never inline are the v1 protections.
- **Q10. Several files at once.** **One per request in v1.** The web may queue several picks, each its own upload and
  answer. A multi-file request makes the caps and the refusals per file harder to say.
- **Q11. Where the bytes live.** **Postgres bytea, as the register,** behind a small `store` interface, so an
  object store later changes no route. At 20 MB per file and 200 MB per record this is fine for the demo and for
  Sales' volumes.
- **Q12. The defaults.** **20 MB per file, 200 MB and 100 files per record**, as server settings, and a module may
  lower them per record type. Sales has 20 MB per file and no record cap.
- **Q13. The register's files on a record's tab.** **Not in this gap.** A record's tab shows its uploaded files only.
  Showing the register's files that belong to the record (Sales' Documents tab shows received, sent and attached
  together) is a later, small addition for the Sales adoption; it would follow `files.read`.

## 11. Mapping Sales on adoption (for later, not built here)

- Sales' ATTACHMENT rows in `sales_documents` + `sales_document_links` → `RecordFileMixin` rows, one per link. Bytes are
  copied per record (Q2), and the name and note go per row, which closes F5.2.
- `RecordKind.change` becomes the record's own write with its data rules. That is stricter than Sales today, so
  Sales' review decides it.
- `extensions` becomes the base's type table. Sales' `edi`, `json` and `xml` are text types; `msg` is OLE2 mail.
- `/attachments/{entity_type}/{id}` routes become `{path}/{id}/files`, and Sales' web moves to `RecordFilesTab`.
- The Documents tab keeps the register's files (Q13).
- Each of these is a Sales migration, done with Sales' own review.

## 12. Added in the review (2026-12-23), each built with a deny test and an admit test

1. **Office files are checked without extracting anything.** Only the zip's central directory is read: the names, the
   count and the declared sizes. Nothing is inflated. Caps:
   - at most 2,000 entries;
   - at most 200 MB declared uncompressed in total;
   - a compression ratio (declared uncompressed / compressed) of at most 100, per entry and in total.
   - Over any cap: refused `record_file.type` ("… is not a file that can be attached").
   - OLE2 is read the same way: only its directory sectors, with the same entry cap.
   - Deny: a small zip whose central directory declares a huge uncompressed size (a zip bomb's shape) is refused, and
     no entry is inflated. Admit: a real .docx passes.
2. **The body counter refuses a chunked body too.** The ASGI wrapper on the upload routes counts the bytes as they
   arrive, with or without a `Content-Length`. At cap + form allowance + 1 byte it stops with 413, so the multipart
   parser's temporary spool never holds more than that bound.
   - Deny: a chunked body past the bound is refused 413, and the spool holds at most the bound (the test counts what
     reached the parser). Admit: a body just under passes.
   - **The edge proxy needs its own body limit on these routes.** The base's counter protects the API process; a proxy
     in front buffers the body before the API sees it. The demo's static container (`demo/nginx.dev.conf`) proxies
     `/api/`; its `client_max_body_size 20m;` becomes `client_max_body_size 21m;` (20 MB + the form's allowance). In
     production the same holds for Caddy: `request_body { max_size 21MB }` on the module's API routes.
3. **The in-page preview renders from a blob, and only PDF and pictures.** The page fetches the bytes through the
   download route and draws a PDF (`<iframe>` of a blob typed `application/pdf`) or a picture (`<img>` of a blob).
   Text is shown as text (`<pre>`, React-escaped), never as HTML. Nothing is ever rendered from a server URL inline.
   The kind comes from the stored `media_type`, not the name. Deny: an uploaded `.txt` holding `<script>` shows the
   characters `<script>` as text, and no script element enters the page. Admit: a PDF and a PNG are drawn.
4. **The per-record cap is race-free.** The upload's one transaction does `SELECT … FOR UPDATE` on the record's own
   row, then the cap check, then the insert. Deny: two uploads at once that each fit alone but not together: one is
   stored, the other gets `record_file.record_full`. Admit: one upload alone passes.
5. **A removed file's bytes are kept (Q3), and nobody downloads them in v1.** A removed file is not listed, and its
   download answers 404 for everyone. It shows in the record's History only (who removed it, when, why, its name and
   size), with no download. **Erase** (the bytes deleted, for personal data attached by mistake) is the later action;
   until it exists, the removed bytes are reachable only by a database administrator, and that access is outside the
   app. Deny: the uploader, a manager and the administrator each get 404 on a removed file's content. Admit: the
   History lists the removal.
6. **No virus scanning in v1.** This is a known gap the coordinator tells the user. Health's line, while no scanner is
   set: "no virus scanner is set: uploaded files are not scanned" (a WARNING since 2026-12-25: amber, never red, and
   never "Every check passed" while uploads go unscanned).
