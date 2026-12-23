# Record PDF: "Print / PDF" on any record (phase-2 gap 9)

Approved 2026-12-23 with Q1–Q10 as recommended (Q4 included), and five additions from the review (§12).

A person opens a record and takes it as a PDF: to print it, to file it or to send it. The base gets a small document
model, a renderer port, the route on any resource that declares it, the access rules applied to what is printed, the
audit of each print, the limits and the web button. A module says only which record types print and builds the
document from what the person may see. Domain-free: nothing here knows what a contact or an invoice is. Demo database
only; no push.

DIP: the services and the module's document builder depend on `uniops_base.documents` (plain dataclasses and a
`DocumentRenderer` Protocol). reportlab is imported in one place only, the ReportLab adapter, and the composition
root (`main.py`) binds it. Tests bind a fake renderer that keeps the document it was given.

## 1. What Sales does today (read from /srv/uniops/uniops-amir at 492685474 with `git show`, nothing changed)

- `sales-api/app/services/invoicing/print_docs.py` (523 lines) builds the PO, the invoice and the packing lists with
  its own `pdf_layout` (a copy of what became `uniops_base/pdf.py`). The builders take ORM rows and call reportlab
  blocks directly: the service layer depends on reportlab.
- Routes:
  - `invoice_views`: `files=(RecordFile("invoice.pdf", "pdf"),)`; `transfer_views`: `RecordFile("print.pdf", "pdf")`;
  - `orders.py`: `packing-list.pdf` by hand, `FileResult(pdf, name, media_type="application/pdf", inline=True)`.
  - All three are `inline=True`, and none is audited.
- Masking: one switch per document, `whole = await may(uow, CUSTOMER_READ)`. Without it the bill-to address is
  `mask("address", ...)` and the notes `mask("free_text", ...)`. Field access (P1.4 levels) is not applied: a field
  hidden from a person on screen still prints.
- File names: `doc_name` gives `<Doc>-<partner abbrev>-<order number>-<PO>.pdf`; `_name_part` keeps letters, digits
  and `._-`, the rest become `_`.
- The same bytes are attached to the invoice emails (the outbox), built by the same function.
- No size or time limit: a packing list of a very large order renders in the request, on the event loop.

## 2. What the base already has (reused as it is)

| Piece | Where | Used for |
|---|---|---|
| The layout: header, section, cards, item table (repeats its head, subtotals, totals), closing, note, "Page n of m", logo, themes | `uniops_base/pdf.py` | the ReportLab adapter draws with it, unchanged |
| Value formats `text`, `money`, `qty`, `day`; XML escaping of every value | `pdf.py` | moved to the domain-free model (§4.3); pdf.py keeps re-exports |
| CJK font embedded (WenQuanYi Zen Hei, `PDF_CJK_FONT`), `cjk_font_status()` | `pdf.py`, Health "pdf" check | unchanged; the check also names the bound renderer (§7) |
| `RecordFile(path, method, media_type, inline, over, permission, audited)` and `_file_route` | `resource.py`, `crud_router.py` | the route mechanism; print is a declared kind of it (§5) |
| `FileResult`, `content_disposition`, `DOWNLOAD_HEADERS` (CSP `sandbox`, `no-store`) when `inline=False` | `files.py` | the answer (§6) |
| Record read with data rules (404 for a record the person may not see) | `service.get(id)` / `detail(id)`, `RECORD_ACCESS.may_read` | step 1 of every print |
| Field plan (hidden / masked / read_only / editable), `sensitive.declare`, `mask`, `MaskedRead` | `field_access.py`, `sensitive.py` | what is printed (§5.2) |
| `@audited` + `scope.log.extra`, `note_action` | `auditing/` | one audit action per print (§5.4) |
| Record files `files_of().list(id)`, `history(id)` (already masked) | `record_files/`, `services.py` | the demo's related tables |
| Web `FileViewer` drawing a PDF from a blob URL, `useFileViewer` | `platform-ui/patterns/` | the preview (§6) |

What is missing:

1. A document model and a renderer port: today the only way to make a PDF is to call reportlab blocks
   (`demo_app/samples.py` imports `uniops_base.pdf` directly; that import moves behind the port too).
2. A declaration "this record type prints" with its own route, `/meta` capability and button.
3. Access applied to what is printed: hidden fields left out, masked fields printed masked, the file name built only
   from what the person may see.
4. Audit of every print (today optional, off in Sales).
5. Limits: rows, text length, pages, bytes, time, concurrent renders; rendering off the event loop.
6. A rule for inline vs attachment that does not break Chrome (§6).

## 3. Where printing differs from record files and from the export

- Record files serve bytes a person uploaded; a print is made now from the record, so its content follows the
  person's access at the moment of printing. Nothing is stored (Q6).
- The export is many rows, columns chosen by the list; a print is one record laid out by the module, with related
  parts (lines, files, history). The access rules are the same as the record's read (§5.2), not the export's (Q3).
- A print is a copy that leaves the system: every print is audited, without a switch.

## 4. The document model and the port (`uniops_base/documents/`, no reportlab)

### 4.1 Blocks (frozen dataclasses)

```python
@dataclass(frozen=True)
class Document:
    title: str                      # "Contact"
    number: str                     # "C-1042"; shown in the header and the footer
    facts: tuple[Fact, ...] = ()    # header right side: ("Status", "Active")
    blocks: tuple[Block, ...] = ()
    theme: str = "blue"             # a name; the adapter maps it (blue/gold/green/grey/teal)
    company: Company | None = None  # None: the app's (settings), bound at the composition root

Block = Section | Cards | Table | Totals | Note | Gap
Section(title, subtitle=None); Cards(cards=(Card(title, lines),...)); Note(text)
Table(cols=(Col(label, kind="text"|"money"|"qty"|"day", share=1.0, align=None),...), rows=(...), totals=(...),
      more=0)                       # `more`: rows left out by the row cap, printed as "... 312 more rows not printed"
```

- Values are `str | int | Decimal | date | None`; the model formats them (§4.3). No markup: every value is text, the
  adapter escapes it. A value is never a callable or a reportlab object.
- The model is renderer-neutral: the same `Document` could be drawn as HTML for an email body later (Q8).

### 4.2 The port

```python
class DocumentRenderer(Protocol):
    media_type: str                  # "application/pdf"
    extension: str                   # "pdf"
    def render(self, doc: Document, *, limits: RenderLimits) -> Rendered: ...   # Rendered(data: bytes, pages: int)
    def status(self) -> HealthLine: ...                                         # font present, version
```

- `documents.use_renderer(r)` / `documents.renderer()`: bound once in `main.py` (as `security.use_sink`). Unbound:
  a printable resource fails at start-up (the same start-up check as an undeclared access field), not at the first
  print.
- `uniops_base/documents/reportlab.py` (`ReportLabRenderer`): the only module that imports reportlab besides
  `pdf.py`. It maps each block to the existing `pdf.py` functions and calls `pdf.build`. An import-boundary test
  (`ast` walk over `uniops_base` and `demo_app`) fails if anything else imports reportlab or `uniops_base.pdf`.
- `FakeRenderer` (tests): returns fixed bytes and keeps the last `Document`, so access tests assert on the document
  (which fields, which values), not on text pulled out of a PDF. Two adapter tests prove real bytes (`%PDF-`, page
  count, CJK font embedded).

### 4.3 Formats

`text`, `money`, `qty`, `day` move from `pdf.py` to `documents/formats.py` (domain-free); `pdf.py` re-exports them so
its tests and the gallery keep working. `day` keeps the date-only rule (no `new Date`-style UTC shift: a `date` is
printed as it is stored).

## 5. Declaration, route, access, audit

### 5.1 Declaration

```python
Resource(path="/contacts", ..., print=RecordPrint(
    method="print_document",        # async (self, id, view) -> Document
    name=("name",),                 # fields that make the file name's title part (§5.5)
    permission=None,                # stricter than read; None: reading the record is enough (Q1)
))
```

- `RecordPrint` becomes a `RecordFile(path="print.pdf", media_type=renderer.media_type, inline=False,
  audited=True)` inside `_file_route`, so the mechanism stays one. `audited` and `inline` are not settable on
  `RecordPrint`.
- `/meta` `capabilities.print = {path, allowed}`; `allowed` is false when the person lacks `permission`. The record's
  `/allowed` answer carries it per record (data rules), as `files` does.

### 5.2 Route `POST {path}/{id}/print.pdf` (§12.6; first designed as a GET), in this order

1. **Read the record as the person**: `service.detail(id)` (or `get`) with its data rules. Not visible: **404**, no
   bytes, no audit row (the security log keeps the refusal as for any read).
2. **Stricter key**, if declared: **403** `print.denied` with the reason.
3. **What is printed**: the module's builder receives a `PrintView`, not the ORM row:
   - `view.values`: the record's read schema as this person reads it (`detail`): **hidden fields absent**, sensitive
     and **masked fields already masked** (the `MaskedRead` path). `view.get("phone")` on a hidden field is `None`;
     `view.shown("phone")` says whether to print the line at all, so a hidden field leaves no empty label.
   - `view.files()`, `view.history(limit)`: through `files_of().list` and `history(id)`, which already apply the
     `files` pseudo-field and masking. `files` hidden: `view.files()` is `()`.
   - The builder may load other data through its own services (as the person), never through repositories; a test
     per printable type checks that a hidden field's stored value appears nowhere in the `Document`.
4. **Render** off the event loop with the limits (§7). Over a limit: **422** `print.too_large` or **503**
   `print.busy`, in words.
5. **Audit**, then answer (§6).

### 5.3 Masked stays masked

A print never holds a whole sensitive value in v1, even for a person who holds the reveal key (Q3). Reveal is one
value, on screen, audited per field; a printed copy of whole values would be a bulk reveal without the reveal's audit.
The export's rule (whole for reveal holders) is not reused.

### 5.4 Audit of each print

- Always: the route is `@audited`; action `record_printed`; `extra = {record_type, id, file_name, pages, bytes,
  renderer}`. Never the content or any value.
- Refusals (404 / 403 / too large / busy) go to the security log as `record_print_refused` with the code.
- The record's History shows "Printed by Ivy" lines (Q5).

### 5.5 File name

`<Title>-<number>[-<title part>].pdf`, e.g. `Contact-1042-Lena_Park.pdf`:

- `Title` and `number` from the `Document`; the title part from `RecordPrint.name` fields **only if the person may
  see them unmasked** (a hidden or masked field is left out of the name; a name must not leak what the page hides).
- Cleaned with the record-files name cleaner (controls and bidi removed, `/ \` replaced) then Sales' `_name_part`
  rule (letters including CJK, digits, `._-`; others `_`), cut to 120 characters; `content_disposition` writes the
  `filename*=UTF-8''` form.

## 6. Serving: attachment, preview from a blob

- The route answers **`attachment` with `DOWNLOAD_HEADERS`** (CSP `default-src 'none'; sandbox`, `Cache-Control:
  private, no-store`, `nosniff`). It never answers inline.
- Why not inline: Chrome's PDF viewer refuses a document served with CSP `sandbox` (found in gap 8), and inline without
  the sandbox would make our own origin serve a document mixing user text. One rule for every file the base serves.
- The web "Print / PDF" button fetches the bytes with the session (the token is in a header, not a URL), makes a
  `Blob` typed `application/pdf`, and opens it in `FileViewer` (already draws a PDF from a blob URL in an `<iframe>`;
  the blob carries no CSP header, so Chrome's viewer works). The viewer has **Download** (the blob, the file name from
  `Content-Disposition`) and **Print** (`iframe.contentWindow.print()`; Chrome's viewer print button also works).
  The blob URL is revoked when the viewer closes.
- Mobile Safari may not draw a PDF in an iframe; the Download button is always there. Not checked on an iPhone yet.
- Sales' existing `inline=True` routes are not changed here (§11).

## 7. Limits

| Limit | Default | Where | Over it |
|---|---|---|---|
| Rows per table | 500 | the model (`Table.more`), before rendering | printed with "... N more rows not printed" |
| Text per value | 2,000 characters | the model | cut with "..." |
| Blocks per document | 200 | the model | 422 `print.too_large` |
| Pages | 50 | the adapter (counted while drawing) | 422 `print.too_large` |
| Output bytes | 10 MB | after rendering | 422 `print.too_large` |
| Time | 20 s | `anyio.to_thread.run_sync` under `fail_after` | 503 `print.busy`, logged |
| Renders at once | 2 per process | an `anyio.CapacityLimiter`; waiting at most 5 s | 503 `print.busy` |

- A thread cannot be killed: after the timeout the answer goes back and the thread finishes on its own; the limiter
  slot is released only then, so a stuck render cannot pile up more than two. The row/page caps should keep a render far
  below 20 s; slice 1 measures a 500-row, 50-page render and reports the time.
- Each limit is a `RecordPrint` field with these defaults; a module may lower them, raising them past the defaults is
  refused at start-up.
- Health "pdf": the bound renderer's `status()` (font present; reportlab version). No printable resource: not
  applicable, as today without reportlab.

## 8. The demo: what a contact prints

`Contact-<id>-<name>.pdf`, the demo's company header (from settings, no real company name or logo), theme blue:

- **Header**: title "Contact", number `<id>`; facts Status, Owner (person's name), Unit, Printed (Toronto time) by
  (the person printing).
- **Cards**: "Contact" (name, email, phone), "Company" (company, city, region). Each line only if `view.shown`; with
  Ivy's grant set to hide phone, the phone line is not there.
- **Table "Files"** (if `files` is not hidden): name, type, size, added by, added. Names only, never the bytes.
- **Table "Recent changes"**: the last 20 History entries (when, who, what), as the History tab shows them (masked).
- **Note**: "Printed from UniOps Demo. This copy shows what <person> may see on <date>."

The demo declares no sensitive field today (`sensitive.declare` is not called in `demo_app`), so "masked prints
masked" would only be proven in base tests. Q4 proposes declaring `phone` sensitive in the demo.

## 9. Slices

1. **Base backend**:
   - `documents/` (model, formats, port, `use_renderer`, `FakeRenderer`), `documents/reportlab.py`, pdf.py formats
     moved with re-exports; samples.py moved onto the port;
   - `RecordPrint`, the route, `PrintView`, the file name, the limits, audit and security log, `/meta`, Health;
   - tests with deny proofs: invisible record 404 and no audit row; stricter key 403 with a reader admitted beside it;
     hidden field absent from the `Document` and its stored value found nowhere in it, a reader with the field
     visible gets it; a masked field masked for a reveal-key holder too; the file name without a hidden or masked
     name; each print one audit action with the extra exact; the headers exact (attachment, sandbox, no-store); each
     limit refused with one just under admitted; two renders running, the third busy; the import-boundary test.
2. **Demo**: `ContactService.print_document`, the declaration, the tests in §8 (Ivy, never ava). No migration.
3. **Web**: `PrintButton` in the record header (from `capabilities.print` and `/allowed`), blob fetch, `FileViewer`
   with Download and Print, refusal words; the gallery sample moved onto the button; demo typecheck, lint, vitest.

Each slice is committed locally after green tests and sent for review. No push.

## 10. Questions (my recommendation first)

- **Q1. Keys.** **None new: reading the record (with its data rules) prints it**, plus an optional stricter key per
  type (`RecordPrint.permission`). The other choice is `<type>.print` on every type. On screen the person already sees
  all of it; a separate key mainly adds grants to keep. Sales may use the stricter key for invoices.
- **Q2. Inline vs attachment.** **Attachment with the sandbox, preview from a blob in the page** (§6). The other
  choice is inline without the sandbox for generated PDFs only: simpler, but two rules and our origin drawing user text.
- **Q3. Masked fields.** **Always masked in a print, reveal key or not** (§5.3). Later, if asked: a "print with
  revealed values" that requires the reveal key and audits each field as a reveal.
- **Q4. Demo sensitive field.** **Declare `phone` sensitive (kind phone) in the demo** with reveal under
  `contacts.manage`, so the masked print is visible on :5198. This changes the demo's list and record (phone shown
  masked with an eye). Without it the demo shows hidden fields only.
- **Q5. History line.** **Yes: "Printed by Ivy" in the record's History**, from the audit row (no new table). The
  other choice is the audit log only.
- **Q6. Keep the printed copy.** **No: nothing stored**; the audit says who printed what and when, and the record's
  History says what it held then. Storing copies (into the record's Files) would keep personal data twice and break
  the "Files are what people uploaded" rule. A module that must keep a signed copy (an invoice sent) stores it itself.
- **Q7. Sync or background.** **Synchronous with the limits** (§7). A background job with a "ready" notice is for
  list-wide reports, not one record.
- **Q8. Email attachments.** **Not in this gap**: the outbox can later call the same builder with the recipient's
  view; the port makes that possible without reportlab in the outbox.
- **Q9. Paper.** **LETTER (as today), per app setting `DOCUMENT_PAPER=letter|a4`** read by the adapter.
- **Q10. Logo and company.** **From the app's settings at the composition root** (`Company`), none in the demo.

## 11. Mapping Sales on adoption (for later, not built here)

- `print_docs.py` builders return a `Document` instead of reportlab flowables; `pdf_layout` goes; the routes become
  `RecordPrint` (invoice with a stricter key if wanted, Q1).
- `whole = may(CUSTOMER_READ)` becomes field access on the customer fields (hidden/masked per grant set).
- `inline=True` becomes attachment + the blob preview; prints become audited.
- The emails keep calling the same builder (Q8).

## 12. Added in the review (2026-12-23), each built with a deny test and an admit test

1. **Markup only as text, through the real adapter.** `pdf.text` escapes every value (the only path a value takes into
   the layout); `ReportLabRenderer` passes every block's values through it. Tested over HTTP with the real adapter: a
   name holding `<img src="/etc/passwd"/>`, `<a href="javascript:x">`, `<font size=200>`, `&amp;` and `) Tj ET` is drawn
   whole as literal text; the PDF has no image, no annotation or link, no font size above the title's 19 pt, and no
   exception.
2. **Limits before the drawing.** `port.shape` cuts each value (2,000 characters) and each table (500 rows, the rest
   counted in `more`); `port.check` then refuses too many blocks (200), rows together (2,000) or characters together
   (200,000) **before a thread starts** (the test: the renderer never received the document). Pages (50, the adapter
   stops at the next page) and bytes (10 MB) are refused while or after drawing. Time and slots: `printing.Gate`, two
   drawings at once per process; a print waits at most `wait` (5 s) for a slot, then 503 `print.busy` (`reason:
   slots`); a drawing past `seconds` (20 s) is answered 503 `print.busy` (`reason: timeout`). **A thread cannot be
   killed: after the timeout it keeps drawing, and its slot is given back only by the thread itself when it really
   ends** (the test: one slot still taken after the 503, free once the drawing ends). So a stuck drawing can hold at
   most the two slots; a third print is refused, never queued without bound.
3. **File name.** Only fields the person sees whole make its last part: a hidden field, a field masked for them, and any
   sensitive path (masked for everyone in a print) are left out, of the name, of `Content-Disposition` and of the audit
   row (which carries no file name at all).
4. **Document information.** Title and Subject are the document's title ("Contact"), Author and Creator the app's name
   (the renderer's company); no Keywords. Tested by reading the PDF's information dictionary, for a person with hidden
   fields.
5. **No values in the audit row or the History line.** The request's audit row: action `record_printed`, `extra.
   record_print = {record_type, id, document, pages, bytes, renderer}`. The History line: a trail row, action `print`,
   `after = {"document": <title>}`, the person's name, no before, no reason. It is committed as any write
   (the print is a POST, §12.6).

Built differently from §1–§11 (said here so the review sees them):

- The stricter key's refusal is the platform's `403 auth.forbidden` (and its `permission_denied` security event), not a
  new `print.denied`.
- `/allowed` carries nothing for print: who may open the record may print it, so `capabilities.print.allowed` (the
  stricter key) is the whole answer.
- Table cells are text, written with `documents.formats` (money, qty, day), not typed values.
- `slots` is one process-wide constant (`printing.RENDER_SLOTS`), not a per-declaration limit.
- Health "PDF": without a bound renderer it is not applicable (before: without reportlab installed); it never imports
  reportlab itself.
- Security log: `record_print_refused` for the limits only (too large, busy); a 403 is already `permission_denied`.


6. **A print is a POST** (review of slice 1). It writes (its audit row, its History line), and the session cookie is
   SameSite=Lax: as a GET, a link on another site could make a signed-in person "print" a record by a top-level
   navigation, planting a false "Printed by" line. `POST {path}/{id}/print.pdf` falls under the session's CSRF check
   (Origin and `X-CSRF-Token`), as every write does, and is committed as any write. The web fetches the bytes from
   JavaScript (the blob preview) with the token. Tested with a real session: a GET is 405; a POST without the token,
   with a forged one or from another origin is 403 `auth.csrf`, nothing drawn, no History line, no audit action; with
   the page's token, 200.
