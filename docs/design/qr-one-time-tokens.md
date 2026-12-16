# QR codes and one-time tokens in the base (design note)

Status: **r1, draft for review: no code until the user answers §5.** Branch `feat/base-demo`. Checklist row: "(c) QR
codes" in the VMS queue (feature-checklist.md). VMS is the first pilot module to move onto the base; this note is
what the base would offer it. Rule: the base is not weaker than the module it replaces, and it does not copy a weakness.

## 1. What VMS has (feat/vms-visitor-self-registration, read from git only)

- **The registration link** (a visit's contact fills in the visitors):
  - `secrets.token_urlsafe(24)` (192 bits) in the URL path, `/register/{code}`.
  - Stored as sha256 (`token_hash`, unique) **and** a Fernet-encrypted copy (`token_enc`), with a key derived from the
    JWT secret, so reminders can e-mail the same link again.
  - Valid until the end of the visit day (plant time); usable many times until the contact confirms, then both columns
    are cleared. Sending again issues a new code (the old one stops).
- **The check-in pass**: `"VMSP-" + token_urlsafe(18)`, sha256 only (`vms_visit_passes.token_hash`), rotated when
  issued again. Checked by prefix and length. Not single use: it checks in again after a check-out, on the visit day.
- **QR**:
  - The pass is e-mailed as a PNG made on the server with `segno` (inline `cid:` image, with the code also as text).
  - The badge shows `qrcode.react`'s SVG of the visit's UUID (an id, not a secret).
  - The scanner (`QrScanner.tsx`) wraps npm `qr-scanner`: rear camera, at most 4 scans a second, a 1.5 s de-duplication
    window, and an error message with a reload button. The check-in page also has a typed mode (a USB wedge scanner or
    a person), which pulls the code out with `VMSP-[A-Za-z0-9_-]+`.
  - No poster or PDF.
- **Not to copy**:
  - A reversible copy of a live credential (a leaked JWT secret plus the database opens every live link; rotating the
    secret silently breaks them).
  - The code in the URL path: VMS's request-logging middleware logs `request.url.path`, so live codes are in its logs
    (and in any proxy's).
  - A badge QR that is a record id.

## 2. What the base has today

- `identity/sign_in.py`: `new_token()` (256 random bits, URL-safe) and `digest()` (sha256 hex: the only form stored).
  The sign-in's login state is already a one-time token: random, hashed, single use, expiring, taken under a row lock
  ("burn before compare").
- The request log records the route template, never the path or the query; the demo runs uvicorn with no access log,
  and nginx has none on `/auth/` (P1.3 slice 2).
- No QR library in base/web or demo/web; no PDF library in the base backend.

## 3. Proposal

### 3.1 One-time tokens (base backend, `uniops_base/access_tokens.py`)

- **One table**, `base_access_tokens`:
  - `id`, `token_hash` (sha256 hex, unique);
  - `purpose` (a key a module declares, e.g. `vms.registration`, `vms.pass`), `prefix` (e.g. `VMSP-`, or none);
  - the record it opens: `record_type`, `record_id` (a record type of the registry: its parts follow it);
  - `label` (who holds it, in words: "Contact of visit 1042", for the audit log, never a person's id);
  - `created_at`, `created_by`, `expires_at` (required: no token lives for ever), `uses_left` (null: until it expires
    or is revoked), `last_used_at`, `revoked_at`, `revoked_reason`.
- **The service** (`AccessTokens`), in the caller's unit of work:
  - `issue(purpose, record, *, expires_at, uses=None, label)` → the plain token, **returned once**, never stored. The
    caller puts it in an e-mail or a QR right away.
  - `redeem(token, purpose)` → the row, taken under a row lock: unknown, expired, revoked, used up or for another
    purpose → one refusal (`token.invalid`, no reason given to the holder; the reason goes to the security log). A use
    is counted before the caller acts (burn before compare, as the sign-in).
  - `peek(token, purpose)`: the same checks, no use counted (a form that is read before it is sent).
  - `revoke_for(record, purpose, reason)`: a record cancelled or a link sent again.
- **Format**: `prefix + token_urlsafe(32)`. The prefix lets a scanner and a typed field find the code in noise; it is
  not a secret. Comparison is by the hash (a unique index lookup), never by the plain value.
- **Sending again** issues a new token and revokes the old one (`revoked_reason = "sent_again"`). No reversible copy
  is kept (§1). A reminder therefore carries a new link (Q2).
- **Never in a log**: the base's request log keeps the route template; a token is sent in a header or a body, not in
  an API path. A link a person opens carries it in the fragment (`/r#<token>`), which a browser never sends to a
  server, so no proxy logs it either (the public-routes note uses this).
- **Housekeeping**: a scheduled job deletes rows expired or revoked more than 30 days ago (their use is in the audit
  log).

### 3.2 QR codes (base-ui, and the backend for e-mail)

- **Render** (base-ui `QrCode`): an SVG of a string (a URL or a code), with a size, a quiet zone and an
  `aria-label` ("QR code for …"); the code or URL is always printed beside it as text (a camera is not always there).
  Library: `qrcode` (npm, MIT, no dependencies), wrapped so the library can change.
- **Poster** (base-ui `QrPoster`): one page made for printing (print CSS, A4 / Letter): a title, the QR, the URL in
  text, one line of instructions. "Save as PDF" is the browser's print. No PDF library in the base for r1 (Q3).
- **In an e-mail**: a PNG made on the server (`uniops_base/qr.py`, `segno`: pure Python, no dependency), attached
  inline, with the code as text too (as VMS).
- **Scanner** (base-ui `QrScanner`): `qr-scanner` (npm, MIT; uses the browser's BarcodeDetector where there is one),
  rear camera, at most 4 scans a second, the same value ignored for 1.5 s. Every failure is said in words (no camera,
  permission refused, not https) with the next step. A typed field beside it (a wedge scanner types and presses
  Enter) and a `pattern` that pulls the code out of what was read. The page decides what a code does.
- **What a QR holds**: a URL whose fragment is a token, or a token alone. Never a record id: an id is not a secret and
  is easy to guess (§1).

## 4. Slices

1. **Tokens**: the table, `AccessTokens`, the housekeeping job, tests (a deny and an admit for each rule: unknown,
   expired, revoked, used up, another purpose, a second redeem racing the first, peek counts nothing; no plain token
   in the table or the logs).
2. **QR**: `QrCode`, `QrPoster`, `QrScanner` (with the typed field), `qr.py` for e-mail; tests (the SVG decodes back
   to its string; the scanner's text is the fallback; the poster prints the URL).
3. **Demo**: a contact's "update your details" link as a poster and a QR in the record, and a scan page that opens a
   contact from its code. It also serves the public-routes note.

## 5. Questions (my recommended answer first)

- **Q1. One table for every module's tokens, or a table per module?** **One base table**, with a `purpose` a module
  declares: one place to revoke, expire and audit. A module keeps its own meaning (a pass is "checked in" in VMS's
  tables, not here).
- **Q2. A reminder with the same link?** **No: a new token, the old one revoked.** The other way needs a reversible
  copy of a live credential (VMS's `token_enc`). The cost: an older e-mail's link stops working, and the page says so
  in words ("This link was replaced by a newer one. Use the latest e-mail.").
- **Q3. PDF of a poster?** **The browser's print for r1.** A server PDF (ReportLab, as Sales) when a module needs a
  file it stores or e-mails.
- **Q4. The scanner library?** **`qr-scanner`**, as VMS, behind a base-ui component, so VMS keeps its behaviour and the
  library can change in one place.
- **Q5. Token lifetime defaults?** **None in the base**: `expires_at` is required, and each purpose says its own (VMS:
  the end of the visit day).
