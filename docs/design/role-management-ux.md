# Role management: the whole role screen (UX)

Status: **APPROVED 2026-12-15 — option C**, with the user's answers in §6. Proposed 2026-12-15 on branch
`feat/base-demo`, after 6c5023a8 (P1.2 slice 1). Built before P1.2 slice 2; it replaces slice 1's minimal Data access
tab. §5 keeps the questions as they were asked.

## 0. Where we are, and what the reference gets right

**Today a role is four separate places:**
- Properties: the name, Default.
- Permissions: the ABP-style tree of keys, grouped by module, each key a checkbox, with Save.
- Network: one zone the whole role counts from.
- Data access (P1.2): an entity × Read / Edit / Delete / Export table whose cells are None / All / Conditions.
- History.

To answer "what can a Contacts reader do with contacts?" you read two tabs and join them in your head. A key is named
by its label ("Add and change contacts") rather than by what it does to which thing.

**What the reference (a Zoho Creator profile) does well:**
1. **One matrix**: things × verbs (Access / View / Edit / Delete / More). The question "can this role edit orders?"
   is one glance at one cell.
2. **A cell is a short summary** ("5 Reports"). Its detail opens in a small popover next to it, so the table stays
   calm.
3. **"More"** gathers the long tail (Import, Export / Print, …), so every row has the same columns.
4. **One Update / Cancel** for the whole screen: you change several things, then commit them once.
5. Data Sharing, Field Permission and API & Security sit beside it, as their own tabs.

**What it lacks, and we must not lose:**
- Its "View: 5 Reports" chooses *screens*, not *rows*. Our View cell must say **which rows** (None / All / Own / My
  unit / Conditions…). That is P1.2's Read cell.
- It has no reason for a change, no history and no diff.
- It never says why you cannot tick a box. We have rules that refuse (R3: a key you don't hold; a feature that is
  off; a zone), and the screen must say them in place.
- There is no effective view per person: what this person gets from all their roles and units, and from where.

The rest of this note is how we combine the two halves we already have (keys and rows) into that one matrix.

## 1. The building block: a cell = a key + a scope

For an entity E and a verb V, a cell has two parts:
- **The key**: whether the role gives E's V permission. This is a checkbox.
- **The scope**: which rows that key reaches. This is a chip.
  - Read: None, All, Own, My unit, or Conditions….
  - Edit, Delete and Export: Same as View, None, or Conditions….

```
 ☑ All ▾          key given, every row
 ☑ Own · My unit ▾  key given, rows: own or my unit and below (a template's name, or "Conditions (3)")
 ☑ Same as View    (Edit/Delete/Export: no rule of its own)
 ☐ —               key not given (the chip is hidden: a scope without the key gives nothing)
 🔒 ☐ —            locked: you cannot give it (hover / focus / tap: why)
```

**Verb columns come from the record type, not from typed key names:**
- **View** is `RecordType.read`.
- **Edit** is `.write`.
- **Delete** is the new optional `.delete` (P1.2 §3.1, N3: every removal verb).
- **Export** is the resource's export key.
- **More**: the record type's other keys, such as record actions ("Approve", "Post") and Import. It shows a count
  ("3 of 5"), and a popover holds the checkboxes, with a scope chip where the action has one.

When two verbs share one key (Contacts: "Add and change" covers both create and edit), the cells show it as **one
key** and link them: ticking one ticks the other, with the note "One permission: Add and change contacts".

Keys that belong to no entity go in their own groups at the end of the table, as checkboxes without scope:
- the identity keys;
- Login-as;
- settings;
- jobs.

These groups are called **Security & system**. The reference's "API & Security" lives here.

## 2. Options

### Option A: one unified tree-table (modules → entities)

```
 Role: Contacts reader                                   [Compare…] [Copy from…] [⋯ Clone · Retire]
 ┌ Search entities or permissions…  ┐ [Only given] [Only conditional] [Temporary] [Locked]   View as: [Role ▾]
 ├──────────────────────────────────┼────────┬──────────────────┬──────────────┬──────────┬──────────┬─────────┤
 │ Entity                           │ Access │ View             │ Edit         │ Delete   │ Export   │ More    │
 ├──────────────────────────────────┼────────┼──────────────────┼──────────────┼──────────┼──────────┼─────────┤
 │ ▾ Contacts                  ◐    │  ◐     │ ◐                │ ☐            │ ☐        │ ◐        │ 0 of 1  │
 │     Contact                      │  ☑     │ ☑ Own · My unit ▾│ ☐ —          │ ☐ —      │ ☑ Same ▾ │ ☐ Import│
 │     Company                      │  ☑     │ ☑ All ▾          │ ☐ —          │ ☐ —      │ ☑ Same ▾ │ —       │
 │       Contact note (follows Contact)                 … follows Contact's cells …                          │
 │ ▸ Sales                     ☐    │  ☐     │ ☐                │ ☐            │ ☐        │ ☐        │ 0 of 6  │
 │ ▾ Security & system         ◐    │                                                                         │
 │     Users and roles              │  ☑ View users  ☐ Add/change users  🔒 Log in as (feature off)  …       │
 ├──────────────────────────────────┴────────┴──────────────────┴──────────────┴──────────┴──────────┴─────────┤
 │ Counts from: (•) Anywhere ( ) intranet only        Default role: [ ] given to every new user               │
 └──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 ▌ 3 changes: +Contacts › Company › View (All) · Contact › View narrowed (All → Own · My unit) · −Sales import
 ▌ Reason [_____________________________]                                  [Discard]  [Review changes]  [Save]
```

- **Access** is the "can open the module or entity at all" column. For us it is a computed summary of View (there
  is no separate key) and it carries the row's or module's tri-state.
- **Clicking a scope chip** opens a popover: the state, the templates (Own, My unit, My team, the entity's presets),
  and "Conditions…". That last one opens the condition builder in a side sheet (slice 1's builder).
- **Good**: one place, one glance, the reference's shape. The table is the summary and the popover is the detail.
- **Bad**: wide (seven columns), so narrow screens need their own layout (§3.8). Conditions are too big for a cell,
  so they always go one level deeper.

### Option B: master–detail (entity list left, everything about it right)

```
 ┌ Entities ───────────────┐ ┌ Contact ─────────────────────────────────────────────────────────────────────┐
 │ Search…                 │ │ View      ☑ View contacts      Rows: ( ) All (•) Own · My unit ( ) Conditions │
 │ ▾ Contacts              │ │ Edit      ☐ Add and change     Rows: Same as View                           │
 │   ● Contact  View·Own   │ │ Delete    ☐ —                                                                │
 │   ● Company  View·All   │ │ Export    ☑ (with View)        Rows: Same as View   At most [ 50 ] rows      │
 │ ▸ Sales     not given   │ │ More      ☐ Import contacts                                                  │
 │ ▸ Security & system     │ │ ── Conditions for View ───────────────────────────────────────────────────── │
 │                         │ │  Any of: Owner is Me · Organization unit is under My units     [Edit…]      │
 │                         │ │  As you: 40 of 120 rows                                                      │
 └─────────────────────────┘ └──────────────────────────────────────────────────────────────────────────────┘
```

- **Good**: room for conditions, windows, zones and the preview inline. It works narrow, because the two panes
  stack.
- **Bad**: no overview. "Which entities can this role edit?" means clicking through each one. Comparing roles is
  harder. It is the opposite of what the user liked in the reference.

### Option C (recommended): A's matrix as the overview, with B's panel as the cell's detail, and the person as a lens on the same table

```
 Roles ▸ Contacts reader      [Matrix] [Members 12] [History]                    [Compare ▾] [⋯]
 ┌──────────────────────────────────────────────────────────────────────────┬───────────────────────────────┐
 │ (the Option A tree-table, full width when nothing is selected)            │ Contact · View         [×]    │
 │                                                                            │ ☑ View contacts               │
 │   … ▾ Contacts                                                             │ Rows                          │
 │         Contact   ☑  [☑ Own · My unit]◀── selected cell                    │  ○ None ○ All ● Conditions    │
 │                                                                            │  Templates: Own · My unit ·   │
 │                                                                            │   My team · Toronto desk      │
 │                                                                            │  Any of ─────────────────     │
 │                                                                            │   Owner  is  Me          [×]  │
 │                                                                            │   Unit   under My units  [×]  │
 │                                                                            │  + Condition  + Group         │
 │                                                                            │ Only from: [any zone ▾]       │
 │                                                                            │ Valid: [from] – [until]       │
 │                                                                            │ As you: 40 of 120 · For [Ray▾]│
 └────────────────────────────────────────────────────────────────────────────┴───────────────────────────────┘
 ▌ 2 changes …   Reason [________]                                    [Discard] [Review changes] [Save]
```

- **The matrix is the screen.** A **simple** scope (All, None, Same as View, one template) is chosen right in the
  cell's popover, without leaving the table.
- **Conditions…**, or any cell with a window, a zone or a cap, opens the **side panel** (B's detail) beside the
  matrix. The panel is not a modal, so the matrix stays visible and you can step to the next cell with the keyboard.
- **The same matrix is used read-only** for a person (§3.7), for an organization unit (its cells "add to" its roles'
  cells), and for comparing two roles (§3.4). One component, four uses.
- **Why C:**
  - it keeps the reference's strength (one overview, summaries in cells, one Save);
  - it gives conditions the room they need without modals stacked on modals;
  - it serves narrow screens (the panel becomes a full-height sheet);
  - it makes "role", "unit", "person" and "compare" the same picture, which is the user's real need: knowing what
    someone can do.

## 3. Details (for option C; most apply to A as well)

### 3.1 Group and module rows: tri-state and "all in this module"
- A module row's checkbox in each verb column is **tri-state** (☐ none / ◐ some / ☑ all of its entities' keys for that
  verb). Clicking ◐ or ☐ gives every key **you may give** in that column, and leaves locked ones as they were (it says
  "2 locked, left as they were"). Clicking ☑ takes them all.
- **Access** on a module row is "all in this module": every verb of every entity. It has the same tri-state and the
  same rule for locked cells.
- **The scope of a group row** is not edited (it is shown as "mixed" when the entities differ). A scope belongs to an
  entity.
- **A child type** (Contact note) is one greyed line under its parent: "follows Contact". It has no cells.

### 3.2 Bulk edit across rows and columns
- **Select cells** with a click on the first and Shift-click on the last (a rectangle), Ctrl/Cmd-click to add, or a
  column header's ⋯ menu ("Select column"). A **bulk bar** then offers:
  - **Give**, **Take away**;
  - **Set rows: All / None / Same as View / template…** (only where every selected cell is that kind of cell);
  - **Copy scope from…** (a cell).
- **Row ⋯**: "Same as … (another entity's row)", "Clear row". **Column ⋯**: "Give View on everything you may".
- Every bulk change goes into the same unsaved diff (§3.5). Nothing saves at once.

### 3.3 Search and filters
- **Search** finds an entity, a module or a permission label ("import" finds every Import in More, and expands their
  rows).
- **Filter chips** (FilterBar):
  - **Only given**: rows with any key;
  - **Only conditional**: a scope other than All / Same as View;
  - **Temporary**: a block with a window;
  - **Locked**: cells you cannot change, and why;
  - **Changed**: unsaved changes only.
- The chips combine. The module rows show only the entities that match, with counts ("Sales 2 of 9").

### 3.4 Compare, Copy from, Clone
- **Compare with [role ▾]**: the matrix shows both roles cell by cell. A cell that differs shows "A: Own · My unit /
  B: All", tinted. A toggle "Only differences" hides the rest. It is read-only, with one action per differing cell:
  "Take B's".
- **Copy from [role ▾]**: puts another role's keys and scopes **into the unsaved diff**, so you review them before
  Save. You choose "replace" or "add to". Keys you cannot give stay locked and are said so.
- **Clone role** (⋯): a new role with the same keys, scopes, zone and Default off. It is a create (a name and a
  reason), and it gets the escalation checks as one change. Each data rule is copied whole, with its dates, days,
  hours, zones, label and row limit, also one that has ended or not begun (left out, an ended Edit rule would turn the
  copy's cell into "Same as View": more than the source gives); it is checked with those limits.

### 3.5 The unsaved-changes bar, the diff, and one Save with a reason
- **A sticky bar** at the bottom: "3 changes" + a sentence per change, in words:
  - "+ Company › View (All)";
  - "Contact › View narrowed: All → Own · My unit";
  - "− Sales › Import".
  - "Review changes" opens the full diff (DiffTable): before / after per cell, the scope in words, and the preview
    count where it changes ("Ray: 120 → 40 contacts").
- **One Save** with a **required reason** sends everything as **one change**: keys, scopes, zone and Default, all or
  nothing. History shows it as one entry.
- **Leaving with unsaved changes** asks first (the existing unsaved-changes guard).
- **A refusal** (e.g. a scope wider than your own) marks the offending cells in red with the server's words. Nothing
  is saved.

### 3.6 Locked cells, with the reason
- A cell you cannot change shows 🔒 and is still focusable. Hover, focus or tap gives the reason, from the server:
  - "You don't hold Delete contacts, so you can't give it" (R3);
  - "Login-as is off on this server" (feature);
  - "This role counts only from the intranet; you are outside" (zone);
  - "You hold this role: another administrator changes it" (R1, the whole matrix);
  - "You see only some contacts: start from one of your rules" (the §8 rows rule, on the scope chip only).
- A locked cell still shows its value. Locking is about changing, never about seeing.

### 3.7 The effective view of a person
- Users → a person → **Access**: the same matrix, read-only, with the **person's result** per cell:
  - the key (held or not);
  - the union of scopes in words ("Own · My unit, or filed to North and below").
- **Each cell has a "from" line**: "Contacts reader (direct) · Contacts reader via North". Clicking it opens the
  sources, each with its own scope, and the network rule ("counts only from intranet: not from here").
- **Warnings sit in the cell**: "View contacts held directly: gives no rows" (P1.2 Q2).
- **Admins only (Q7: people whose keys ⊆ yours)**: the cell shows "N rows" (the preview for that person), and later
  "Why can't X see row Y?" (the explainer, slice 4).

### 3.8 Keyboard and accessibility
- The matrix is an ARIA **grid**: one tab stop, arrows move between cells, Home / End go to the row's ends, and
  PageUp / PageDown move by module.
- **Keys:**
  - Space toggles the key;
  - Enter opens the scope popover (or the panel for conditions);
  - Shift + arrows extend the selection (bulk);
  - Escape closes the popover or panel and returns focus to the cell.
  - ← and → on a module row collapse and expand it.
- **Each cell's accessible name says everything**: "Contact, View: given, rows Own or my unit. Locked: no" or
  "…Locked: you don't hold Delete contacts".
- **The tri-state** uses `aria-checked="mixed"`. Colour is never the only signal: the compare tint also has
  "differs" in text, and locks have the icon and the reason.
- **The bar** announces its change count politely (`aria-live`).

### 3.9 Mobile and narrow screens
- **Below about 900 px** the matrix becomes a list of entities (cards). Each card shows its verbs as chips: "View ·
  Own/My unit", "Edit —", "Export · Same". Tapping a chip opens the full-height sheet (the panel). The verbs keep a
  fixed order.
- **The module groups** become collapsible sections with their tri-state in the header.
- **Bulk selection** on touch: a "Select" mode with a checkbox per card. Compare shows "differs" badges only.
- **The bar** stays at the bottom as a sticky footer, with Save behind "Review".

### 3.10 How it maps onto what exists
| Existing piece | Becomes |
|---|---|
| `PermissionEditor` (key tree, delta) | its delta logic (`changesOf`) and "held" locking are reused; its tree view stays for "Security & system" groups and the person's raw key list |
| P1.2 `DataAccessTab` | replaced by the matrix's scope chips; `ConditionBuilder`, `dataRules.ts` (words, round trip) and the preview are reused in the side panel |
| `RolePermissionsTab` + Network section | merged into the matrix screen (zone and Default in its footer) |
| `TreePage` / `TreeTable` (`treeTableRows`) | the expandable module → entity rows (TreeTable's row model), not TreePage (which is a node browser) |
| `DataTable` / `LocalTable` | not used for the grid (cell-level focus and selection are new); used in the diff and history |
| `FilterBar` / `ChipBar` | search and the filter chips |
| `RecordSheet` / `CrudPage` detailTabs | the role record keeps its sheet; tabs become Matrix / Members / History (Properties go in the header and ⋯) |
| `DiffTable`, unsaved guard, `ActionButton`, `FormDialog` | the bar's review, leave-guard, Save with reason, Clone |

**New base-ui components, generic and domain-free:**
- **`MatrixGrid`**: a tree of rows × fixed columns of cells, as an ARIA grid. It provides:
  - tri-state roll-ups per column;
  - rectangular selection;
  - a per-cell render slot and a per-cell lock-with-reason;
  - a read-only mode, a compare mode (two values per cell) and a card layout when narrow.
  
  It knows nothing of permissions: the caller gives rows, columns and a cell model.
- **`ChipPopover`**: a summary chip that opens a small anchored popover of choices, with an "open more" link.
- **`ChangeBar`**: the sticky unsaved bar (a count, sentences, Discard / Review / Save with reason). It is generic over
  a list of changes in words.
- **`SidePanel`**: a non-modal panel docked right (a sheet on narrow screens) that keeps the page interactive. If
  `RecordSheet` can already be non-modal, this is that.

### 3.11 The backend
- **One combined read**: `GET /identity/roles/{id}/access` returns, per module and per entity:
  - the verbs with their key, label and whether the role gives it;
  - the lock reason for *you* (R1, R3, feature, zone);
  - the scope blocks (P1.2), in words too;
  - the "More" keys;
  - the Security & system keys;
  - the zone and Default.
  
  It is built from the permission definitions plus the record types (verb → key). For a person:
  `GET /identity/users/{id}/access` (the result per cell plus its sources). For a unit:
  `GET /identity/org-units/{id}/access`.
- **One combined write**: `PATCH /identity/roles/{id}/access {reason, base_version, keys: {add, remove}, scopes:
  [{record_type, action, mode, blocks}], zone?, is_default?}`.
  - It is one unit of work, so it applies everything or refuses with every offending cell (codes per cell).
  - `base_version` is the role's version: a concurrent edit gives "changed elsewhere" (the existing ChangedElsewhere
    pattern).
  - The existing endpoints (role permissions PATCH, zone PATCH, data-rule PUT) stay, as thin wrappers over the same
    service.
- **Compare** is two reads. **Copy from** is client-side into the diff. **Clone** is `POST /identity/roles/{id}/clone
  {key, label, reason}`.
- **Preview per cell** reuses `/identity/data-rules/preview` (plus `for_user` in slice 4).

## 4. Recommendation

**Option C.**
- The matrix answers the everyday question at a glance, like the reference.
- Conditions get a real panel instead of a cramped cell.
- The person's effective access, unit cells and compare are the same component read-only, so the screen teaches one
  picture.
- It reuses everything P1.2 slice 1 built under the cells: the engine, the builder and the preview. Only the
  container changes.
- Order of work, if approved:
  1. the combined read and write API, and `MatrixGrid` read-only;
  2. editing keys plus simple scopes, with the change bar;
  3. the side panel with conditions (the slice-1 builder);
  4. compare / copy / clone;
  5. the person's view;
  6. narrow layout polish.
  
  This would come before or alongside P1.2 slice 2, because Edit / Delete / Export then appear in the matrix directly.

## 5. Open questions for the user
1. **Option C?** Or A (all in the table, popovers only) or B (entity list plus panel)?
2. **Columns**: View / Edit / Delete / Export / More, plus a computed Access? Or drop Access (it only restates View)?
   Should "Create" be its own column (today create and edit are one key in most modules)?
3. **Shared keys**: where one permission covers two verbs (Contacts "Add and change"), is it OK that ticking Edit also
   ticks Create, with a note? Or should modules split such keys?
4. **One Save for everything** (keys, scopes, zone, Default) with one reason? Or keep saving per section?
5. **Security & system** (users, roles, Login-as, settings): bottom of the same table, or a separate tab like the
   reference's "API & Security"?
6. **Field permission** (L2 in P1.2): reserve a "Fields" control per entity row now (opening the per-field panel
   later), or a separate tab when it comes?
7. **The person view**: under Users → a person → Access (recommended), or also as a "View as person" switch on the
   role screen?
8. **Show row counts in cells** for admins ("40 rows"), at a small cost per cell, or only in the panel's preview?
9. **Retire the old tabs**: should the ABP-style permission tree stay available as an "Advanced: all keys" view, or
   go entirely?
10. **Order**: build this before P1.2 slice 2 (so Edit / Delete / Export arrive in the matrix), or finish P1.2's
    slices first on the minimal tab?

## 6. Decisions (the user, 2026-12-15)
1. **Option C**: the matrix is the screen, a docked side panel for conditions, the same matrix read-only for a person,
   a unit and Compare.
2. **Columns**: View / Create / Edit / Delete / Export / More. **Access** is computed from View (no key of its own).
3. **Shared keys**: where one key covers two verbs, the cells are shown linked, with a note ("One permission: …").
   New modules should split such keys.
4. **One Save** for everything (keys, scopes, zone, Default), with one reason.
5. **Security & system**: a separate group at the bottom of the same table.
6. **Fields**: reserve a "Fields (later)" control on each entity row.
7. **The person view**: both under Users → a person → Access, and behind a "View as" switch on the role screen.
8. **No counts in cells**: counts only in the panel's preview.
9. **The old tree stays** as "Advanced: all keys", behind a link.
10. **Order**: build this now, before P1.2 slice 2. Until slice 2, Edit / Delete / Export stay "Same as View" (read).

## 7. Scope (the user, 2026-12-15, later the same day): admin screens stay lean
Role and access management is used only by administrators: correct and clear, no extra polish. Built
(feat/base-demo): the matrix (role and unit), the side panel with conditions, the change bar, zone and Default in the
same change, "Advanced: all keys", "Fields (later)"; the preview **for a holder** (a picker; "Me" means each holder);
closing the panel never loses a change (finished: kept in the change bar; unfinished: asked first); wording (no
"Nothing yet", "Same as View", the combine control only from the second line). The API also has clone
(`POST /identity/roles/{id}/clone`) and a person's read (`GET /identity/users/{id}/access`), not yet on a screen.

**Later (admin screens):**
- Compare, Copy from and Clone on the role screen (§3.4); "View as" (§3.7); the person's Access tab (§3.7, M6).
- Filters over the matrix (§3.3: search, only given, only conditional, locked, changed).
- The narrow layout's polish (MatrixGrid already turns into cards below 900 px; not tuned).
- From the UX review of 2026-12-15: M1 (role pickers mark what you can't give; refusals inline in labels), M2 (a
  reason on every access change), M4 (the unit screen: inherited roles and scopes, "+ Add unit", first level open,
  labelled badge, history heading), M5 (row actions with text; "Permissions" → "Access"), M6 (a person's default tab:
  the read-only Access view; direct keys behind "Advanced"), M7 (the per-key zone vs the role's zone), M9 (a role's
  Members tab — the API `GET /identity/roles/{id}/holders` exists), M9b (a Roles column on Users), L2 (value
  suggestions, a more clickable chip), L5 (a role's key from its name), H1 beyond the empty-state wording (roles
  through units on a person's Roles tab).
- Login-as as it is: H5 (the banner on every tab, "End that session") and M3 (where Login-as lands).

**UX round 1 (done, its own commit):** H4 in base-ui: a disabled reason shows on hover, focus and tap
(`DisabledReason`, so ActionButton, IconButton / RowActions and the shell's menu, which also shows a lock); a menu item
greyed with a reason stays reachable (aria-disabled, a lock, selecting it does nothing). L3: no focus ring on the
heading a tab focuses at load; a sheet's sticky tabs stick flush to its top (no band of text above them). M8: tabs
that do not fit scroll sideways with a fade at each edge that has more; on a phone the header's own controls (the
demo's pickers) fold into the person's menu. H1 wording: "No roles given directly". A condition line in a narrow
place: the field and its trash, then the operator and the value (a container query; one line from 42rem).

**UX round 2 (done, its own commit), from the second independent UX review of 2026-12-15:**
- H1: a key shared by verbs or by entities names every one, with the boxes it ticks ("Company, Contact, Region ›
  Create · Edit · Delete (9 boxes)"), in the change bar, Review changes, the cell's words and the link's hint.
- H2: an Edit, Delete or Export preview counts inside the holder's own View ("Eve Editor may edit 19 of the 24 rows
  they see"); as you, of the rows you can see, inside this View. `POST /identity/data-rules/preview` takes `action`.
- H3: `GET <resource>/{id}/allowed` says what the person may do to one record now ({write, remove}, each allowed or
  the code and reason), from the same engine as the operations (the write key, then Edit's and Delete's data rules).
  The record opens read-only with the reason; Deactivate is greyed with Delete's reason. The operations still decide.
- H4 (base-ui, every module): a read-only form shows its values as text in the normal text colour (an `<output>`
  labelled by its field), not grey disabled inputs; a reference and a file keep their control.
- M1: the Security & system group's box never gives its keys at once: they are ticked one by one (chosen over a
  confirm; its hint says so). M2: Escape closes the innermost layer only (the side panel, then the sheet). M3: the lock
  and link icons explain themselves on hover, focus and tap (`DisabledReason` with `hint`), not a title. M5: the
  Access tab opens the sheet full width while the matrix shows (the person's own width comes back after). M6: in a
  sheet the change bar docks at its bottom, outside the scroll; its lines start with the entity and wrap, never cut.
  M8: "Advanced: all keys" ticks go into the same change bar and reason; no "Grant all" or "Select all" there. M9: Eve
  Editor and Sam Seasonal in the demo's person picker. L4, L5 ("Fields (later)" once, as a legend), L7: wording.

**Later, from the second review:** M4, M7, L1, L2, L3, L6, L8 and L9 (as that review words them; not yet built).
