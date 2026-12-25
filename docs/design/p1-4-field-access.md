# P1.4: field access, one mechanism for which fields a person sees and changes (design note)

Status: r2, **approved with fixes 2026-12-16** (F1–F4 below are in; Q1–Q12 as recommended). Slices 1, 2 and 3 are built (§11, §12, §13). Branch `feat/base-demo`, on top of 74d4081e (P1.2
complete). The order approved by the user on 2026-12-15 is P1.2 → field access (this note) → P1.3 OIDC.

This note was called L2 in P1.2 (`p1-2-data-rules.md` §12). The role screen already has a place for it: the legend
"Fields (later)" under the Access matrix (`role-management-ux.md` §11 item 6).

**What it is.** On a role or a unit, for each record type, you choose per field whether the role's holders
**cannot see** the field, **see it masked**, **see it but cannot change it**, or **can change it**. When nothing is
set, everything works as it does today.

**What exists today, and stays the base of this design:**
- **Sensitive paths** (`uniops_base/sensitive.py`, copied from Sales).
  - `declare(Model, {path: kind}, reveal=permission)` marks a field as sensitive.
  - A sensitive field is masked in every JSON answer, in export (unless you hold the reveal key), in the record
    history, in the audit log and in the request log's parameters.
  - The "eye" (`POST /{id}/reveal?field=`, a POST since it writes the audit row) shows the real value. It needs the reveal key, goes through the record's
    read contract, and is logged without the value.
  - A write that sends a masked value back keeps the stored value; any other bullet-shaped value is refused.
- **Gated fields** (`Repository.gated`: field → permission).
  - To a person without the permission, a gated field does not exist: `/meta` leaves it out, and a filter, sort or
    group on it gets the very same refusal as a field the list does not have (`query.unknown_field`).
  - Saved views treat it as missing (`views.py`).
- **P1.2's owner × record type cell, its sources and no-escalation.**
  - Sources are direct grants, roles, and unit roles, with zones.
  - Your own cell bounds what you may give (§8).
  - Granting a role, giving a unit a role, adding a member and Login-as are checked against your own rows (§8.4).

**A gap found while writing this note.** Today a masked field can still be **filtered, sorted, searched and
suggested** by anyone who can read the list. For example, `email starts_with "a"` and sort by `phone` work for a
person who only ever sees bullets. Bisection recovers the value. Sales has the same gap. P1.4 closes it (§4.3).
That makes the base stronger than the Sales original, not weaker (§5).

## 1. Model

### 1.1 Levels

A field has one of four levels, ordered from least to most:

| Level | Read (list, record, export, history) | Filter / sort / search | Write |
|---|---|---|---|
| **Hidden** | absent, as if the field did not exist | refused as an unknown field | refused (`field_access.denied`) |
| **Masked** | masked (as `sensitive.py` does); no eye, even with the reveal key | equality only (§4.3) | refused |
| **Read-only** | whole | as today | refused |
| **Editable** | whole | as today | allowed (subject to the write key and Edit rows, as today) |

- Masked applies only to a field declared sensitive. A field with no mask kind has three levels.
- A sensitive field's ceiling for reading stays what it is today: masked in answers, whole only through the audited
  eye. A role can never make a sensitive field show whole in lists (§5). For such a field, "Read-only" and
  "Editable" mean masked in lists plus the eye.

### 1.2 Where a level lives: the P1.2 cell, one more axis

- New table `identity_field_access`: one row per owner (role or unit), record type and field, with its level.
  - The table is revocable and audited, like `identity_data_rules`.
  - A change retires the live row and adds the new one; "Default" retires the row and adds nothing.
- **Per action.** The level itself already is per action: Read covers list, record, export and history; Write
  covers create, update, import and bulk.
  - An "excluded from Export only" setting would be a fifth level. It is not proposed (Q4).
- **Per block (per row condition)**, e.g. "phone visible on my own rows, hidden on the others".
  - **Not in P1.4** (Q3). A field's level is per owner and record type; the rows are P1.2's business.
  - Mixing the two means each row's answer has its own shape, and a list's columns would vary by row.
- **Zones.** A level counts only from a source that counts from here: a role with a zone gives its levels only
  from that zone, as its keys. Time windows on field levels are not proposed (Q5).

### 1.3 Combining sources: most visible wins, among the sources that give the key

A person's level for field F of type T is computed like this:
- **Read side** (Hidden, Masked or Read-only/Editable as "visible"): the highest level among the sources that give
  T's **read key** and count from here. A source that gives the key but sets nothing for F counts as the field's
  default (§2).
- **Write side** (Read-only vs Editable): the highest level among the sources that give T's **write key** and count
  from here. A source with only the read key says nothing about writing.
- **You cannot edit what you cannot see (F1).** The effective write level is the lower of the write side and the
  read side: a field that is not visible whole (Hidden or Masked on the read side) is never Editable. Example: a
  person who holds `contacts.manage` directly (no levels: default Editable) and `contacts.read` only from Contacts
  reader (Phone Hidden) reads Phone as Hidden, so writes it as Hidden too, not blind-Editable. This is P1.2's
  write ⊆ read, one axis more.
- **Direct key grants** carry no field levels and count as the default. This matches P1.2: a direct key gives no
  rows.
- **Consequence (deliberate, like keys and rows).** Hiding phone on "Contacts reader" does not hide it from someone
  who also gets `contacts.read` from a role that says nothing about phone.
  - The person's Access view and the explainer show this per field and per source (§6).
  - "Deny wins" is the alternative (Q1).

### 1.4 Shown where: a "Fields" drill-down from the same Access matrix

- The matrix stays things × verbs. Each entity row whose type declares access fields gets a **Fields** control
  (replacing the "Fields (later)" legend), showing a summary such as "2 restricted".
- The control opens the side panel used for conditions. The panel has one line per declared field, with Default /
  Hidden / Masked / Read-only / Editable.
- Changes go into the same change bar and the same single save, with one reason and the version (`PATCH
  /identity/roles/{id}/access` gains `fields: [{record_type, field, level | null}]`; a unit's access gains the same).
- Refusals are marked per field.
- A separate tab is the alternative (Q2). The drill-down keeps "what can this role do with contacts?" on one screen.

## 2. Declaration and the default

- **Opt in per record type**, the same way `DataRules` uses `rule_fields`: a mixin `FieldAccess` and a class keyword
  `access_fields={"phone": AccessField("Phone"), "email": AccessField("Email"), …}`.
  - Only declared fields can be restricted.
  - Never declarable: `id`, `version`, the key field, and the fields a data rule or the system needs to work
    (`owner_id`, `org_unit_id`, `active`, `rule_fields` with role `state`). The class line refuses them.
- `AccessField(label, default="editable")`.
  - A declared default lower than Editable is possible, for example "salary: hidden unless granted", but it changes
    behaviour for everyone. It is meant for new fields only (Q6).
  - A sensitive path's level comes from the same declaration, and its mask kind comes from `sensitive.declare`. The
    start check refuses a sensitive path that is not declared as an access field, and the reverse when Masked is set
    on a non-sensitive field.
- **With nothing set, nothing changes.**
  - Every declared field is at its default (Editable), and sensitive fields are masked as today.
  - No new table rows exist, the read schema's output is identical, and every existing test passes unchanged.

## 3. The effective plan

- One request-scoped **field plan** per record type: `{field: level}` for the acting person. Under Login-as, the
  acting person is the target.
- It is computed in one statement over the P1.2 sources (`KEY_SOURCES` join `identity_field_access`), cached on the
  unit of work, and empty (all defaults) for the system actor.
- Every path below reads this one plan. No path computes its own.

## 4. Enforcement on every path

### 4.1 Read

- **Serializer.** The read schemas gain one base, `FieldPlanRead`, which extends `MaskedRead`.
  - When it serializes JSON, it drops Hidden keys and masks Masked keys, using the plan of the request's
    record type.
  - Server code (`model_dump()`, the ORM row) keeps the real values, as `MaskedRead` does today.
  - This covers list, get, detail, and the bodies returned by create, update and deactivate in one place.
- **Computed fields and `enrich`.** A computed value derived from a declared field (e.g. "Contact (phone)") declares
  `derived_from=("phone",)`. If any of its sources is Hidden for the reader, it is dropped too. Undeclared
  derivations are a module's bug; the start check cannot see them (Q7).
- **`/meta`**: Hidden fields are left out, exactly as gated fields are. Masked fields are listed with `sensitive`.
  Read-only fields carry `editable: false` and the reason.
- **Record refs and link labels.** A ref label built from a Hidden field shows the record's key instead.
- **Files.** A file field that is Hidden for the reader gets a 404 on its file routes.

### 4.2 Write: `field_access.denied`

- Checked in the base service, which is the one point create, update, CSV import, bulk actions and record actions
  all pass through (`BaseService.create` / `apply_changes`). Commands run as the system actor are not affected.
- **Update.** A change (value different from the stored one) to a field below Editable is refused with **403
  `field_access.denied` `{record_type, field, level, reason}`**, naming the first such field, and nothing is saved.
  - Sending a field unchanged is not a change. Forms send changes only anyway.
  - A masked value sent back is "unchanged", as today.
- **Create.** A value for a field below Editable is refused the same way, unless it equals the field's default, so
  that a form showing the default still works. The field then takes its default.
- **Import.** The refusal is a row error naming the field and the line, and the dry run shows it.
- **Hidden on write**: same code. The reason says "you may not change this field"; it never says the field is
  hidden, and never shows its value.

### 4.3 List, search, filter, sort, group, suggest, saved views

- **Hidden**: the field joins the gated set for this person.
  - Filter, scope, sort and group get the same refusals as a field the list does not have.
  - It is dropped from `search_fields`' `ilike` for this person (otherwise searching "416" finds a hidden phone).
  - It is left out of `/suggest` and of totals.
  - A hidden (or masked) **currency**: the amounts are not totalled, in the list or its groups ("Not totalled: you do
    not see the currency of these amounts"). Totals per currency would name it, one sum would add two currencies. (A
    roll-up never sums an amount with a currency, and is not split by a hidden one.) `/meta` does not name it
    beside the amount, and an exported amount does not bring it along. This looks at field access only: a currency
    behind a key (`Repository.gated`) is not considered, so an amount in it must be gated with the same key.
  - The list's own default sort skips it: the order of the rows would tell its values.
  - A saved or shared view naming it loses that column or filter for this person, as `views.py` already does for
    gated fields.
- **Masked**:
  - Allowed: `eq` / `in` on the whole value, and search on the whole value (typing a full email finds the
    customer, which Sales relies on).
  - Refused, as unknown: `contains`, `starts_with`, `ends_with`, sort, group and suggest. These are what bisection
    needs.
  - This also closes today's gap for every sensitive field (Q8: apply it to sensitive fields even with no field
    level set, i.e. a stronger default).
- **Read-only / Editable**: unchanged.

### 4.4 Export

- A Hidden column is refused as `export.unknown_column` and left out of the default columns.
- A sensitive column is written as today: whole with the reveal key, masked without (§5). At level Masked it is
  always masked, even with the reveal key.

### 4.5 History, audit log, request log

- **Record history (`/{id}/audit`)**: Hidden keys are dropped from `before` / `after`, and Masked keys are masked
  (`mask_change`, extended with the reader's plan).
  - A change that touched only Hidden fields shows as "a field you cannot see changed", with who and when, never the
    values.
- **The global Audit log page**: the same, using the plan of the record type each row names.
- **The request log's parameters (`mask_parameters`)**: the same, by the service's model.

### 4.6 `/allowed`

- Gains `fields: {name: {level, reason}}` for every declared field below Editable, so a record form renders read-only
  fields and leaves out hidden fields before anyone types (UX round 2 H3's pattern).
- Hidden fields are listed as `hidden` without a reason; the form simply omits them.

### 4.7 The explainer

- The values it prints ("the contact's unit is Toronto") are shown only for fields the **asker** sees whole.
  Otherwise it prints "a value you cannot see".
- New, optional (slice 3): "why can't X see field F of this record": per source, the level it gives and whether it
  counts from here.

### 4.8 Login-as

- Refused if the target's plan is above the asker's for any declared field of any type the target reads, with
  `impersonation.field_escalation` `{fields}` (P1.2's `impersonation.data_escalation`, one axis more).
- Both sides are compared (F4): the read level, and the effective write level after F1's clamp. A target who may
  edit a field the asker may only read is refused too.
- While impersonating, the plan is the target's.

### 4.9 Data rules on hidden fields

- An administrator cannot build or keep a condition on a field that is Hidden **for them**. The preview count would
  leak the value. Such a condition is refused with `data_rule.invalid` "a field you cannot see", and the condition
  builder does not offer the field.
- A holder's own rule may name a field that is hidden from that holder: the rule is the administrator's. Two
  consequences:
  - The `/allowed` reason ("your Edit rows are City is Toronto") then names the field without its value.
  - The template "Yours: …" is not offered to that holder.

### 4.10 Not covered (system paths)

- Events, outbox and webhooks, jobs, `integrity()`, and seeds run as the system actor: full values, as today.
- A unique constraint still says "already exists" (e.g. `contact.email_taken`) for a value in a field or row you
  cannot see. This is the existence oracle P1.2 also has (Q9).
- `eq` / `in` and whole-value search on a **Masked** field are a guessing oracle ("is phone = 416-555-0101?"): a
  person who guesses the whole value learns whether it is right. Accepted (F2), because whole-value search is what
  Sales relies on; written here beside the uniqueness oracle as a known limit.

## 5. Compared with Sales masking and reveal

| Sales today (base `sensitive.py`) | P1.4 |
|---|---|
| Sensitive paths are masked for every reader, whole by the audited eye with the reveal key | The same, unchanged, at every level ≥ Masked. No level shows a sensitive path whole in lists |
| Export: whole with the reveal key, masked without | The same. Hidden: the column is refused |
| History, audit and request log: masked | The same, plus Hidden keys dropped |
| A masked value written back is kept; bullets are refused | The same |
| Filter, sort, search, suggest on a masked field: **allowed (a leak)** | Equality / whole-value search only; the rest refused |
| No "hidden" or "read-only" per role | Hidden / Read-only per role or unit, per field |

**Never weaker.** No level, source or combination shows a sensitive path more than Sales does today. The single
change is that the gap above is closed (Q8 decides whether for everyone or only when a level is set).

## 6. No-escalation

These follow P1.2 §8, one axis more:

1. **Setting a level** on an owner (role or unit) needs your own level for that field to be at least the higher of
   the old and the new level. You cannot give, nor take away, more than you have. Refused with **403
   `field_access.escalation` `{fields: [{record_type, field, yours}]}`**.
   - Changing the cells of a role you hold, or of a unit you are in, is refused as in P1.2 (`data_rule.self`).
2. **Granting a role, giving a unit a role, adding a member**: refused if this gives the person a level above yours
   for any field (`user_role.field_escalation`, `org_unit_role.field_escalation`,
   `org_unit_member.field_escalation`). This is P1.2 §8.4's check with field levels added.
3. **Login-as**: §4.8.
4. **The explainer and preview** show a person's field levels only for persons whose keys you hold (P1.2 Q7). Values
   are shown only where you see them (§4.7).
5. **Your own level** is computed on your own plan from here: a level you hold only from another zone does not
   count, as in P1.2.

## 7. Screens

The user's rule: admin screens must be correct and clear, not polished.

- **Role or unit → Access → an entity's Fields**: the side panel, one line per declared field.
  - Each line shows the label, a choice of Default (shown as "Default: Editable") / Hidden / Masked (sensitive only)
    / Read-only / Editable, and the level the field has today in words.
  - A choice above your own level is disabled, with the reason ("you see Phone masked yourself").
  - The change bar lists "Contact › Phone: Default → Hidden".
- **Users → a person → Access**: the Fields control shows the person's effective level per field and, per field,
  each source with its level and whether it counts from here.
- **Record form**:
  - A Hidden field is absent: no label, no placeholder, no "hidden" marker.
  - A Read-only field is shown as text with a DisabledReason ("You may see this field but not change it: Contacts
    editor gives Email read-only").
  - A sensitive field shows its mask, and the eye only at Read-only or Editable with the reveal key; it is never an
    input. At Masked there is no eye.
- **List**: a Hidden column is absent from the table, the column chooser, the filter panel and the search hint. A
  Masked column cannot be sorted (no sort affordance) and offers only "is" / "is one of".

## 8. Demo scenario and probes

**Seed** (applied once, as in P1.2):
- Contact declares `access_fields`: phone, email, company, city.
- **Contacts reader**: Phone **Hidden**. This applies to Ray (reader only) and Tom (reader through North).
- **Contacts editor**: Email **Read-only**. This applies to Eve (editor only).
- Sam (Ontario desk, reader and editor keys, nothing set) keeps everything as today. That shows "most visible wins"
  for someone who also holds the reader role, if a probe gives it to him.
- **Contacts reader is the Default role (F3)**: every new user gets it, so every new user without another read
  source does not see Phone. That is intended and part of the demo (probe 20).

**Probes the coordinator will run** (each deny with its admit):

| # | As | Do | Expect |
|---|---|---|---|
| 1 | ray | `GET /contacts`, `GET /contacts/{id}` | no `phone` key; ava: `phone` present |
| 2 | ray | `/contacts/meta` | no `phone` field; ava: present |
| 3 | ray | filter `phone eq …`, sort `phone`, group `phone` | 422 `query.unknown_field`, same body as a made-up field |
| 4 | ray | search a phone's digits | not found; the same search as ava finds it |
| 5 | ray | `export.csv?columns=phone` | 422 `export.unknown_column`; default export has no Phone |
| 6 | ray | `/contacts/{id}/audit` after ava changed a phone | entry "a field you cannot see changed", no values; ava sees both values |
| 7 | eve | `PUT /contacts/{id}` changing email | 403 `field_access.denied` `{field: "email"}`; changing name: 200 |
| 8 | eve | `PUT` sending email unchanged plus a name change | 200 |
| 9 | eve | `/contacts/{id}/allowed` | `fields.email.level = read_only` with the reason; ava: no `fields` entry |
| 10 | eve | CSV import changing an email | row error naming email; ava: imported |
| 11 | eve | open a contact in the UI | Email as text with the reason; Name editable |
| 12 | ray | open the Contacts page | no Phone column, chooser or filter; as ava all three |
| 13 | delegate holding Phone Hidden | set Phone Editable on another role | 403 `field_access.escalation`; ava: saved |
| 14 | the same delegate | grant Contacts editor (phone visible) to someone | 403 `user_role.field_escalation`; ava: granted |
| 15 | fay (sees Phone Hidden) | log in as a person holding `contacts.read` directly (no rows, Phone default) | 403 `impersonation.field_escalation`; as Ray: allowed |
| 16 | ava | give Sam the reader role too | Sam still sees phone (editor-side source silent → default) |
| 17 | ray | the explainer about a contact | not available (P1.2 rule); ava explaining Ray: values shown |
| 18 | ava | Roles → Contacts reader → Access → Contact → Fields | Phone: Hidden; the change bar shows the edit; the person view for Ray shows the source |
| 19 | ray + a direct `contacts.manage` | `PUT` changing phone (F1) | 403 `field_access.denied` `{field: "phone"}`; ava's change: 200 |
| 20 | a user just created | `GET /contacts/{id}` (F3) | no `phone` key; ava: present |

A delegate for 13–15 is seeded: **Fay Fields**, holding "Contacts reader" plus the identity keys for roles and
Login-as. Placeholders only. Slice 1 also carries the write refusal on update and create (enough for probe 19);
import's row errors, `/allowed` and the forms stay in slice 2.

## 9. Slices

1. **Engine and read.**
   - The declaration and start checks, the table, the plan.
   - Read enforcement everywhere: serializer, `/meta`, gated query paths and search, suggest, views, export,
     history, audit log, request log, refs, files.
   - The admin API (`fields` in the access PATCH and in the read) with no-escalation 1, 2 and 5; Login-as (4.8).
   - The person's access read with field sources; demo seed and backend tests (probes 1–6, 13–16).
2. **Write and the forms.**
   - `field_access.denied` on create, update, import, bulk and record actions; `/allowed` fields.
   - The record form (hidden absent, read-only with the reason, masked never an input); list column chooser and
     filter panel (probes 7–12).
3. **Admin screens and explaining.**
   - The Fields side panel in the matrix, the change bar lines, refusals per field; the person view's fields.
   - The explainer's values rule (4.7) and "why can't X see field F"; the condition builder leaving out fields hidden
     for you (4.9); probes 17–18.

Each slice is its own commit and review, with a deny and an admit per rule.

## 10. Open questions (my recommended answer first)

- **Q1. Combining sources: most visible wins, or deny wins?** **Most visible wins**, among the sources that give the
  key (§1.3), as keys and rows combine. Deny-wins would make "hide phone on the reader role" also hide it from every
  editor who holds the default reader role. The person view says where a level comes from.
- **Q2. Fields: a drill-down in the Access matrix, or a separate tab?** **The drill-down** (§1.4): one screen and one
  save per role.
- **Q3. Levels per row block ("phone visible on my own rows only")?** **Not in P1.4.** Revisit with L3 (masked rows).
  Row-varying shapes break list columns and export.
- **Q4. A level "excluded from export only"?** **No.** The export key and P1.2's export cap already govern export. Add
  it later if a real case comes.
- **Q5. Time windows or zones on a field level itself?** **No.** The source's zone applies (§1.2), and windows stay on
  row blocks.
- **Q6. Declared defaults below Editable (`AccessField(default="hidden")`)?** **Allowed, for new fields only.** The
  start check refuses changing an existing field's default without a note in its module.
- **Q7. Computed fields derived from a declared field?** **Declare `derived_from`.** An undeclared derivation is the
  module's bug; the start check lists computed fields of a FieldAccess type that declare nothing, as a warning.
- **Q8. Close the masked-field filter/sort/suggest gap for everyone, or only where a level is set?** **For everyone**
  (equality and whole-value search stay). It is a fix to a real leak, it is small, and it makes the base stronger
  than Sales. This changes today's behaviour for sensitive fields only.
- **Q9. Uniqueness oracle (`email_taken` for a hidden value or row)?** **Accept for P1.4 and list it**, as P1.2 does.
  The fix (a generic "cannot be saved" message) costs usability for the common case.
- **Q10. Hidden field on create: refuse a value, or silently take the default?** **Refuse a non-default value**
  (§4.2). Silently dropping input is the "gate without the path" pattern.
- **Q11. A level on a child record type (contact notes)?** **Its own declaration and levels.** A child's rows follow
  the parent; its fields are its own.
- **Q12. Should Masked exist as a role level, or stay only as the sensitive default?** **Exist**, for sensitive paths
  only. It lets an administrator lower a role from "masked + eye" to "masked, never revealed" without taking the
  reveal key from every role.

## 11. Slice 1 as built

The engine, read enforcement, the admin API with no-escalation 1, 2 and 5, Login-as (§4.8, F4), the person's field
sources, the demo seed, and the backend tests for probes 1–6, 13–16, 19 and 20. Slice 1 also carries the write refusal
on create, update and import (F1, probe 19).

- **Base, generic** (`field_access.py`): `FieldAccess` (a record capability, `access_fields={column:
  AccessField(label, default="editable")}`). The class refuses a field that is not a column, the primary key, or a
  system column (id, version, active, created_*, updated_*). The start check (`check_access_fields`, beside
  `check_record_types`) refuses the record's key and its parent key, a rule field the rules need whole (role "state",
  kind person or tree), and a masked default on a field that is not sensitive. A service whose model declares access
  fields must read through a `MaskedRead` with `masks` = the model (else `TypeError` at import).
  - The plan reaches the answer as a private attribute the service sets on every row it reads. A row with none
    attached (some other code path) leaves out every declared field: it fails closed.
  - `effective(reads, writes)`: the most visible read level; editable only if the read is whole (above masked) and a
    write-key source says editable (F1), else read-only.
  - Read paths: the row; `/meta` (hidden left out; read-only and masked carry `editable: false`; masked is not
    revealable); filter, sort, group, search, suggest (hidden = unknown, with the same body as a made-up field); export
    (hidden = unknown column; masked stays masked for a holder of the reveal key); history (hidden values left out,
    `withheld` counts them); reveal (masked: 403 `field_access.denied`; hidden: as not sensitive).
  - Q8, for everyone: a sensitive or masked field takes only `eq` / `in` and whole-value search; sort, group, suggest
    and partial operators answer as unknown.
  - Writes: `check_writes` on create, update and each import row. A value sent unchanged passes; on create, empty or
    the column default passes. Else 403 `field_access.denied` `{record_type, field, level: read_only | denied,
    reason}` (a hidden field says `denied`, never `hidden`).
- **Identity**: `identity_field_access` (role or unit, record type, field, level; revocable, audited; one live row per
  owner and field). The plan is computed in identity's prepare, beside the data rules, from the sources that count
  from here (rule 5).
  - `PATCH /identity/roles/{id}/access` and `/org-units/{id}/access` take `fields: [{record_type, field, level |
    null}]`; the reads carry `fields` per type (`level`, `default`, `masked_allowed`, `yours`). Rule 1 refusals go in
    `role_access.refused` cells with `part: "field"`: `field_access.escalation` `{fields: [{record_type, field,
    yours}]}`, and 422 `field_access.invalid`. A clone copies the levels under the same rule.
  - Rule 2: `user_role.field_escalation`, `org_unit_member.field_escalation`, `org_unit_role.field_escalation`, and
    `org_unit.move_field_escalation` for a move (after its row check; no test of its own yet). The other three run
    before the row check, so the field code is the one given.
  - Login-as: `impersonation.field_escalation` `{fields}`, read and write sides compared with the F1 clamp (F4).
  - `GET /identity/users/{id}/access`: per type, each field's level and its sources (`key: read | write`, role or
    unit, zone, `counts_here`, level).
- **Demo**: Contact declares phone, email, company and city. Seeded once: the Contacts reader's Phone Hidden, the
  Contacts editor's Email Read-only. Fay Fields holds a new role **Field delegate** with Phone Hidden. Its keys are
  contacts.read, contacts.manage, identity.users.read / roles / impersonate, identity.roles.read and
  identity.data_rules.read / manage, plus View All.
- **Deviations and limits**:
  1. Fay holds "Field delegate", not "Contacts reader plus identity keys" (§8). Granting Contacts editor (probe 14)
     needs every key of it (R3), and a second role giving contacts.read would show her Phone (most visible wins).
     Because of that, Fay holds identity.users.impersonate besides the Impersonator role (Q9's "only Ivy" no longer
     holds). Nobody can grant Field delegate on the screens: the administrator lacks that key.
  2. The demo's contact search now includes phone, so probe 4's admit (Ava finds it) holds.
  3. With Email Read-only, Eve cannot create a contact (email is required). That is the rule as written; slice 2's
     form will show it.
  4. A clone sets each copied level as rule 1 does, starting from the default. A delegate who sees a field hidden
     cannot clone a role that sets it, even to hidden.
  5. Not built yet: `derived_from` for computed columns; record files and refs gated by level; custom
     `Resource.detail` schemas; the audit log page and the request-log reader (none in base yet).
  6. A saved view sorting or grouping on a sensitive field now answers 422 (Q8). Fixed in slice 2 (§12).

## 12. Slice 2 as built

Writes everywhere, `/allowed` fields, the record form, the list, Eve's New, the saved-view fix (slice 1's deviation 6),
and probes 7–12.

- **Reasons.** Identity's prepare stores, beside the plan, why each read-only or masked field is so, naming the
  sources: "You may see Email but not change it: Contacts editor gives Email read-only." (a unit's role: "Reader
  (through North)"; no write key: "you do not hold the key that changes a contact"). The same words are the
  `field_access.denied` reason, the `/allowed` and `/meta` reason, and the form's. A hidden field's refusal still says
  only "You may not change this field."
- **Record actions** (one record or many, `bulk_actions.run_action`): the fields below editable are noted before the
  run and compared after it. A change to one fails that record with `field_access.denied` (its savepoint undone); the
  other records go on.
- **`/allowed`** gains `fields: {name: {level, reason}}` for every declared field below editable (hidden: reason
  null). Absent when there are none (Ava).
- **`/meta`** gains `field_access` (the same map), `search_fields` (the search box's fields, never a hidden one), a
  `reason` on read-only fields, and `capabilities.create {allowed, reason}`: refused when the write key is missing,
  or when a field required by the create schema is below editable for this person.
- **Views** (deviation 6): a saved view (`ViewService`) and a system view (`/meta` views) reach the person without
  what they may not run: a hidden field anywhere; a sort, a group or a partial filter on a sensitive or masked field.
  The rest of the view stays; a saved view so trimmed is `stale` (review and save). The stored view is unchanged; a
  direct request naming those parts is still refused (422).
- **Screens** (base-ui):
  - `withFieldLevels`: a form leaves out hidden fields and shows read-only and masked ones as text, with a lock whose
    DisabledReason gives the reason (`FieldSpec.readOnlyReason`). A form read-only as a whole only drops the hidden.
  - CrudPage applies it to New (from `/meta`) and to a record (`/allowed`, else `/meta`).
  - ListPage drops the columns of hidden fields (so the chooser has none); the filter panel and the sort already
    follow `/meta` (no hidden field; a masked or sensitive one unsortable, "is" / "is one of" only).
  - The search box's placeholder names its fields ("Search Name, Email, Company…").
  - New stays visible but greyed with the server's reason when `capabilities.create.allowed` is false (Eve: "You
    cannot create a contact: Email is required, and you may not set it (Contacts editor gives Email read-only).").
- **Tests**: base `tests/test_field_access.py` (allowed, reasons, meta, create, actions, views); base-ui
  `fieldAccess.test.tsx` (probes 11 and 12, Eve's New, a masked column); demo probes 7–10 and Eve's create.
- **Limits**: a record action's dry run cannot know what the run will change, so it says "done" for a record the run
  then refuses. Probe 10: email is the demo import's key, so "an import changing an email" is a row with another
  email, i.e. a new contact, refused naming email. Gated fields in saved views still only mark the view stale (as
  before); the trimming is for field access.

## 13. Slice 3 as built

The admin screens and the explainer, and probes 17–18. Proportionate, per the user's rule (correct and clear, not
polished).

- **Fields side panel** (role and unit → Access). The "Fields (later)" legend is gone. Under the matrix, per entity
  that declares fields: "Fields (hide or lock one field of a record): Contact: 1 restricted" (fields below Editable as
  drafted; "none restricted"). The button opens the side panel `Contact · Fields` (the same SidePanel as the rows; one
  at a time). One line per field:
  - a Select: "Default: Editable" / Hidden / Masked (sensitive fields only) / Read-only / Editable;
  - "Now: …" (the saved level, "(set here)" when it is the owner's own);
  - choices above your own level disabled, with "You see Company read-only yourself: choices above that are
    disabled."; a field whose present level is above yours is locked entirely, with "… you cannot change a level
    above yours." (the server's rule: your level must be at least the old and the new one);
  - a refusal from the save, per field ("Refused: …"), from `role_access.refused` cells with `part: "field"`.
- **Change bar**: "Contact › Phone: Hidden → Default", in the same draft, count and one save as keys and rows (role:
  `fields` in the PATCH; unit: `fields` beside `scopes`). A refused field line is marked like a refused cell.
- **Person view** (Users → a person → Access): under the matrix, a table per entity ("Contact: fields"): Field / Level
  here / From, each source as "Contacts reader (View key): Hidden", ", not from here (only from intranet)" when its
  zone does not count from this network.
- **A source's words** (review fix): the person view and the explainer's field answer give each source as `words`
  that agree with the level it makes. The View key only decides whether the field is seen (Hidden / Masked /
  Visible); changing it comes from the Edit key. So a role giving only the View key reads "Contacts reader (View
  key): Visible; no Edit key, so read-only" (not "Editable" beside "Level here: Read-only"); with an Edit key from
  here it reads "Visible", and the Edit source says its own level.
- **Explainer, values (4.7)**: a condition on a field the asker sees hidden (or masked: the value would leak) gives "a
  value you cannot see" instead of the record's value. Ray still gets 403 (the P1.2 rule); Fay, who holds the
  explainer keys but sees City hidden, gets the words without the value; Ava gets `is "Toronto"`.
- **"Why can't X see field F"**: `POST /identity/data-rules/explain` takes an optional `field` (an access field of the
  type, else 422 `field_access.invalid`). The answer gains `field: {name, label, level, level_words, summary ("Ray
  Reader does not see Phone."), sources: [{name, key, level, counts_here, role_zone}]}`. The ExplainDialog takes
  `fields` and then offers a Field select ("Whole record" by default); the demo Contacts page passes Phone, Email,
  Company and City.
- **Condition builder (4.9)**: `/identity/data-rules/types` leaves out fields whose access field (direct, or the
  related type's through `through`) is hidden for the asker; storing a cell (`blocks.{i}`) or previewing a condition
  naming one is 422 `data_rule.invalid` "City: a field you cannot see". A rule already stored stays and still works.
- **Tests**: base `tests/test_field_access_explain.py` (the field answer, the words, the builder; Ledger in
  `tests/test_data_rules.py` declares Amount as an access field, no level set); demo `tests/test_field_access.py` (probe 17, 4.9 offered and refused, why-can't-Ray-see-Phone, probe 18 on
  the API); base-ui `identityAccess.test.tsx` (summary and panel, the change-bar line and the PATCH, disabled choices
  and the lock, a refused field) and `identitySlice4.test.tsx` (the Field select and its answer).
- **Limits**: the demo's Field delegate role carries Login-as, so only Ivy may change its levels (Ava lacks
  `identity.users.impersonate`); the demo test sets City hidden on it as Ivy. The builder's generic
  `data_rule.invalid` message is what the UI shows if an old client sends such a field; the builder itself no longer
  offers it.
