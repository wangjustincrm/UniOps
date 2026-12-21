# P1.2: data access, one mechanism for which rows a person sees and acts on (design note)

Status: r2, **approved by user 2026-12-15** (§15, §17). Branch `feat/base-demo`, on top of 60c71228 (P1.1b complete).
- r1 was the engine-first draft.
- r2 puts the role's **Data access** section at the centre (the user's restatement). It adds the delete and export
  actions, relations, row state, time, zones on a rule, the manager view, templates, and the later phases.
- Built in four slices, each its own commit and review (§18): 1. the engine and Read; 2. Edit / Delete / Export, row
  state and the after-change check; 3. relations, windows, zones, the export cap; 4. Manager, templates, the explainer,
  unit attributes.

**What the user wants.** On each **role**, a section where, for each entity, you choose:
- "can see all"; or
- field conditions: equals one of these values, contains, or is under a branch of a tree.

This one mechanism expresses **every** level of data access: own rows, my unit, my team, a region, a state, a time
window, the intranet only. There are no special cases beside it.

What exists today, and stays the base of it:
- **One enforcement point** (`uniops_base/data_filter.py`, from Sales F0.3).
  - Every ORM statement on a record type gets the installed `ScopePolicy`'s `Specification`, through
    `with_loader_criteria`. That covers lists, counts, exports, gets, ORM UPDATE and DELETE, and relationship loads.
  - A loaded row is checked again on the Python side (`admitted`, `DataFilterSession.get`).
  - The installed policy is `Unrestricted`, so no SQL changes today.
- **A child record type** (`parent=`) follows its parent through a derived criterion. A rule for a child type is
  refused.
- **`RecordAccess`** (`may_read` / `may_write` / `may_see`) gives one 404 for a hidden record and for a missing one.
- **Bypasses:** `integrity()` for bookkeeping (never from api/), and `disabled()`, which is logged.
- **A session with no scope context:** `MissingContext` WARN / REFUSE.
- **Keys:** one statement, `identity.access.KEY_SOURCES` (direct ∪ role ∪ OU-role), with role zones (P1.1b §10).
  Trees: `uniops_base/tree.py` (`path` "/1/4/", `under`); the query layer's operators and `FilterRule.through` / `.tree`.

---

## 1. The centre: a role's "Data access" section

RolesPage → a role → tab **Data access**. It is a table:

| Entity | Read | Edit | Delete | Export |
|---|---|---|---|---|
| Contact | **Conditions** · Own rows, or my unit and below | Same as read | None | Same as read · cap 500 |
| Company | **All** | Same as read | None | Same as read |
| Contact note *(follows Contact)* | — | — | — | — |
| Order *(the role does not give `sales.read`)* | — greyed: "This role does not give View orders" | | | |

- **Rows**: every opted-in entity (§6), grouped by module. A child entity is listed under its parent as "follows
  <parent>" and cannot be edited.
- **Read cell**: one of three states.
  - **None**: no rows. This is the state of a cell with no rule.
  - **All**: every row.
  - **Conditions…**: a summary in words.
- **Edit / Delete / Export cells** (each ⊆ read, §3.3): one of three states.
  - **Same as read**: the default; no rule stored.
  - **None**: explicitly nothing.
  - **Conditions…**: narrows read. "All" is not offered: it would equal "Same as read".
- **A cell is live only if the role gives the action's key** (§3.1). Otherwise it is greyed with the reason ("This
  role does not give Delete contacts"), and a rule kept there from before shows as "kept, gives nothing".
- **Badges on a cell**:
  - "Temporary · until Dec 31" (§5.2);
  - "Intranet only" (§5.3);
  - "Cap 500" (export, §3.4);
  - "Broken" (a rule naming a field no longer exposed: it denies, §6).
- **Clicking a cell opens the cell editor** (a `FormDialog`):
  1. The state: None / All / Conditions, or for derived cells Same as read / None / Conditions.
  2. **Templates** (§9): one click fills the condition tree. "All", "Own rows", "My unit and below", "My team", and the
     entity's own presets.
  3. **The condition builder**, from FilterBar's pieces:
     - groups "All of", "Any of" and "Not", which nest;
     - a condition row: Field → Operator → Value. The value is a literal input of the field's kind (multi-select for
       "one of", TreePicker for "under", date / number range) or **a variable** (only those that fit the field);
     - fields include those **through a relation** ("Company › Region", §4).
  4. **Optional**, per condition block:
     - "Only from" zones (§5.3);
     - "Valid from / until" (§5.2);
     - for Export, "At most N rows" (§3.4).
  5. **"Any of these"**: a cell may hold several blocks (ORed), each with its own window and zones. An example is a
     permanent rule plus a temporary one. Each block is one stored rule.
  6. The **summary in words**, the **live preview** ("As you: this shows N of the M rows you can see"; for Ray: N of
     M), and Save with a **reason**.
- **The same table** sits on OrgUnitsPage → a unit → tab **Data access**. Its cells refine what the unit's roles give
  its members and the members of the units below (§3.1). An OU cell has no "None": absence means it adds nothing.
- **On a person** (Users → Permissions tab), a read-only "Data access" summary per entity: what each source gives,
  with **a warning** where a key gives no rows. Example: "Contacts: you hold View contacts directly, but direct keys
  carry no row rules, so it shows no contacts" (§3.1, Q2).

The rest of this note is what the cells mean (§2–§5), where they are enforced (§7), and who may change them (§8).

## 2. What a rule is

One stored rule = one condition block of one cell. Table `identity_data_rules` (`Revocable` + `Audited`,
retire-only, §11):

| Column | What |
|---|---|
| `role_ref` \| `org_unit_ref` | the owner: exactly one |
| `record_type` | an opted-in `RecordType.key`, never a child type |
| `action` | `read` \| `write` \| `delete` \| `export` |
| `mode` | `all` \| `conditions` \| `none` (`none` only for a derived action; a read cell with no rule is None) |
| `condition` | JSONB condition tree (for `conditions`) |
| `zones` | text[] or NULL: counts only from these network zones (§5.3) |
| `valid_from`, `valid_until` | timestamptz or NULL: counts only inside the window (§5.2) |
| `max_rows` | int or NULL: export only (§3.4) |
| `label` | optional: the block's name ("Ontario, until year end") |

**The condition tree** is JSON, one node per object:

```
{"all": [node, ...]}      AND (an empty list is refused at the top: use mode "all")
{"any": [node, ...]}      OR
{"not": node}
{"field": "<rule field>", "op": "<op>", "value": <operand>}
{"var": "<variable>", "op": "<op>", "value": <operand>}      a condition on the request, not the row
```

| op | kinds | meaning |
|---|---|---|
| `eq`, `in` | every kind | equals; one of these values |
| `contains`, `starts_with` | text | case-insensitive (`ILIKE`, autoescaped) |
| `under` | tree, org_unit, person-via-unit (§5.4) | the node or anywhere below it (several: ORed), by `path` |
| `is_empty` | every kind | NULL (text: or `''`) |
| `gt`, `gte`, `lt`, `lte`, `between` | number, date, datetime | comparisons; `between` with either side open |

An operand is a literal, a list, or a **variable** (`{"var": "me.user_id"}`; dates take `"days": -90`). `not` wraps any
node, so there is no separate `ne` / `not_in`.

## 3. Semantics

### 3.1 Which rules count for a person: rules ride with the key

For entity `T` and action `a`, the action's key is:
- `T.read` for read;
- `T.write` for write;
- `T.delete` (new optional `RecordType.delete`, default `T.write`) for delete;
- the resource's `export_permission` (default `T.read`) for export.

Per **source row** of `KEY_SOURCES` that gives that key **and counts from this request's network** (a role's zone
applies to its rules exactly as to its keys):
- **role** R (given directly): R's rules for (T, a);
- **org_unit** (role R given by unit U): R's rules **plus** the rules owned by **U** for (T, a). An OU cell refines
  the roles that unit gives its members, and the members of the units below it (Q2 of P1.1b);
- **direct** key: no rows of an opted-in type (deny by default). The person's Permissions tab warns (§1).

The person's rows for (T, a) are the **OR over those sources**. A role carrying rules without the key gives nothing,
and a key without a read rule gives no rows. The key still decides whether the screen and the action exist; the rules
decide which rows.

### 3.2 Deny by default, and opting in

- A type **opts in** by declaring rule fields (§6). It is then deny by default; a type that has not opted in stays
  unrestricted, as today.
- **On opt-in, the migration seeds `mode = all` on Read for every role that gives `T.read`** (written as SYSTEM, reason
  "opted in"), so nothing changes on day 1. Narrowing is then a deliberate edit per cell (Q5).

### 3.3 Edit, delete and export are each ⊆ read

Per source s:
- `READ_s` = OR of s's read blocks that are valid now (false when none).
- `A_s(a)` for a ∈ {write, delete, export}:
  - = `READ_s` when s has **no** rule for a ("Same as read");
  - = `READ_s AND (OR of s's a-blocks)` otherwise. `none` contributes false.
- The person's `A(a)` = OR of `A_s(a)` over the sources that give a's key.

Since each `A_s ⊆ READ_s`, `A(a) ⊆ READ` holds by construction. No rule can widen an action past read.

A workflow transition may add an action of its own (`move:<workflow>.<transition>`), ⊆ Edit: components.md §4.

| Action | Checked where |
|---|---|
| write | `may_write` and ORM UPDATE (before the change), and the after-change check at flush (§5.1) |
| delete | DELETE routes, soft delete and deactivate/archive: a removal verb, see new question N3 |
| export | the export route (same statement as the list), plus the cap (§3.4) |

### 3.4 Export cap

- `max_rows` on an export block. A person's cap is the **largest** cap among their export blocks that match; a block
  with no cap means no cap. This is consistent with "OR across sources: the most generous wins".
- An export whose filtered count is over the cap is **refused**, not truncated: 403 `data_rule.export_cap`, details
  `{rows, cap}`, "Narrow the filter: 1,240 rows; your limit is 500". A silently cut file reads as complete.

### 3.5 Children follow the parent

Unchanged from F0.3: a child type has no rules and no rule fields. A child is seen or changed when its parent is, for
the same action: a contact note is edited when its contact is. A rule on a child type is refused
(`data_rule.child_type`).

### 3.6 Rows that become invisible mid-edit

The change can be a rule retired or expired, a role revoked, a unit left, or the row changed by someone else.

- The next request reads with the new rules; nothing is cached across requests.
- A list drops the row.
- An open sheet's next read is the one 404: "This record is no longer available to you", and the tab closes.
- A save in flight is refused: 404 if hidden, 403 `data_rule.write_denied` if visible but no longer editable. Nothing
  half-saves.

### 3.7 Escalation elsewhere (Login-as, role grants)

- **Login-as** (P1.1b slice 4): the per-request guard adds, for each opted-in type where the target has any rule, that
  the real person's read is `all` there, from this network. Otherwise `impersonation.escalation` with `record_types`.
- **Granting a role** (R2) and **giving a unit a role** (R7): every rule the role carries must be admissible for the
  grantor (§8). Otherwise `user_role.data_escalation` / `org_unit_role.data_escalation`.

## 4. Conditions through a relation

"Orders whose customer's region is under Ontario." A rule field may name a field of a **related** record type:

```python
rule_fields={
    "customer.region_id": RuleField("Customer › Region", kind="tree", tree="sales.region",
                                    through=Through("sales.customer", "customer_id")),
}
```

- **One hop now.** `Through(target_type, fk_column)`: the row's `fk_column` points at the target's key. It compiles to
  `fk_column IN (SELECT key FROM target WHERE <atom on target>)`. The existing `FilterRule.through` (an EXISTS) is the
  same idea; we use IN for one hop because the planner handles it well with an index on `fk_column`.
- **The related row's own visibility does not apply inside the condition.** The subquery is a condition, not a read:
  "orders of Ontario customers" must not mean "orders of Ontario customers *I can also see*". Otherwise the cell
  would mean something different for each holder. The subquery is built on the target's table (a classified Core
  statement in the data filter's allowlist), and it reveals nothing, since only the primary rows are returned.
  - **Exception:** the explainer (§10) shows the related value only when the asker can see that related row. Otherwise
    it says "the customer's region (hidden from you) is not under Ontario".
- **Two hops** ("orders whose customer's account manager's unit is under North") are **feasible**: nested IN
  subqueries, each hop needing an index on its foreign key. They are **declared paths only**, at most two hops, named
  by the module (`Through(...).then(...)`), never composed by the admin.
  - Cost: one more subquery level per hop, and an explainer that must walk the hops.
  - Proposed: allow two hops when a module declares one. The demo uses one. Arbitrary paths stay out (no path builder
    in the UI).
- **A relation to a child type** (an order "has a line with item X") is the reverse direction, an EXISTS over
  children. That is `FilterRule.through`'s shape, allowed the same way (declared, one hop).

## 5. State, time, zones, teams

### 5.1 Conditions on the row's state

"Edit only while status = Draft" is an **Edit** cell condition `status eq Draft`. The interaction with the
after-change check (`data_rule.out_of_scope`: a change must not move a row out of what you may edit or see) needs one
rule, or every legitimate transition (Draft → Submitted) would be refused.

**Each rule field is either a `scope` field (default) or a `state` field** (`RuleField(..., role="state")`). Scope
fields say *whose* the row is: owner, unit, region. State fields say *where it is in its life*: status, a posted flag.

- **The before check** (may you touch this row at all) evaluates the whole condition on the row as stored. Edit a
  draft: yes. Edit a submitted one: no (403 `data_rule.write_denied`).
- **The after check** evaluates the condition on a **hybrid row**: the *new* values of scope fields, and the *old*
  values of state fields. "A change is judged by where it starts": submitting a draft passes (status is taken from
  before), while moving the draft to another owner outside your rows is refused (owner is taken from after).
  - This is sound under NOT, because no atom is dropped; a whole field's value source changes.
- **Create**: there is no before row, so state fields come from the new row. You create only in an allowed state
  (a Draft).
- **Read rules with state** ("clerks see only Approved") use the same hybrid for the "out of your own sight" check, so
  a legitimate transition never strands its own author.
- **State-machine actions** (record actions: Submit, Approve) are writes. Their before check uses the Edit cell, or the
  action's own permission plus `may_see` where it has one, as today.

### 5.2 Time

- **Relative row conditions**: "created in the last 90 days" = `created_at gte {"var": "today", "days": -90}`.
  `created_at` (or any date field) must be an exposed rule field, kind date/datetime, indexed. Rows drift out of scope
  as days pass, and mid-edit (§3.6) applies. `today` is the business date (`clock()`, the business time zone).
- **A validity window on a rule**: `valid_from` / `valid_until`, for temporary access ("Ontario desk for Sam until Dec
  31").
  - It is checked at every request against `clock().now()`. Outside the window the block counts for nobody; no job is
    needed.
  - UI:
    - the cell badge "Temporary · until Dec 31";
    - a block's header shows "Starts Jan 5", "Ends in 3 days" (warning tone) or "Expired Dec 31" (greyed, kept in
      history);
    - the role's Data access tab has a filter "Temporary only".
  - Changing a window is retire-and-add (§11). An expired block stays as history until retired; Health lists expired
    blocks older than 30 days, so they can be cleaned up.

### 5.3 A zone on a rule

- "These rows only from the intranet": a block's `zones` column. It is the same as wrapping the condition in
  `all: [request.zones in [...], …]`, but stored as its own column so the cell can badge it ("Intranet only") and the
  explainer can say it.
- It compiles to a literal true/false per request. It stacks with the role's own zone (both must hold).
- An example of the two together: the role counts anywhere, but the salary rows only from the intranet.

### 5.4 Manager view: "my team's rows"

There are two ways a row belongs to a team:
- **Filed to a unit** (`org_unit_id`): "My unit and below" = `org_unit_id under me.org_units`. That needs nothing new.
- **Owned by a person** (`owner_id`): "rows owned by the people of my team".

Membership alone is not management: every member of Toronto would see all of Toronto's people's rows. So:

- **Proposed: a manager grant per unit**, `identity_org_unit_managers` (`org_unit_ref`, `user_ref`; retire-only, R1/R8
  rules as for members: no self, and the manager role's keys ⊆ the grantor's).
  - Shown in OrgUnitsPage → Members as a "Manager" toggle on a member row.
  - Variables:
    - `me.managed_units`: units I manage; with `under`, that unit and everything below;
    - `me.managed_people`: live members of the units I manage and every unit below them, plus myself.
  - `owner_id in me.managed_people` compiles to `owner_id IN (SELECT u.user_id FROM identity_users u JOIN
    identity_org_unit_members m … JOIN identity_org_units ou ON ou.path LIKE <my managed path> || '%')`. It is bound
    once per request: one statement, and the uuid list is reused for the request.
- **The template "My team"** = `any: [owner_id eq me.user_id, owner_id in me.managed_people, org_unit_id under
  me.managed_units]`. Each part appears only when the entity has that field.

## 6. Field metadata: what an entity exposes

Opt-in per model, in the `Record` class line (a `Capability`, kept in `RecordType.capabilities["rules"]`):

```python
class Contact(Record, Audited, Versioned, Deactivatable, DemoBase, record_type="contacts.contact", label="Contact",
              read="contacts.read", write="contacts.manage",
              rule_fields={
                  "owner_id": RuleField("Owner", kind="person"),
                  "org_unit_id": RuleField("Organization unit", kind="tree", tree="identity.org_unit"),
                  "company.region_id": RuleField("Company › Region", kind="tree", tree="contacts.region",
                                                 through=Through("contacts.company", "company_id")),
                  "city": RuleField("City", kind="text"),
                  "active": RuleField("Enabled", kind="bool", role="state"),
                  "created_at": RuleField("Created", kind="datetime"),
              },
              rule_templates=[Template("Toronto desk", {"field": "city", "op": "eq", "value": "Toronto"})]):
```

- `RuleField(label, kind, tree=None, choices=None, through=None, role="scope"|"state")`.
  - Kinds are the query kinds (`text`, `number`, `date`, `datetime`, `enum`, `bool`, `tree`) plus **`person`** (a user
    uuid).
  - `tree` names a `Hierarchical` record type (`identity.org_unit` included).
- **Checked at start**:
  - the column exists and the kind fits;
  - the tree and the `Through` target exist;
  - an index exists on the column or the foreign key (the app refuses to start; tests too). `contains` fields need a
    `text_pattern_ops` / trigram index;
  - a child type with `rule_fields` is refused.
- **No personal fields** (Q9): a field the model marks sensitive (`__audit_redacted__`, the Sales masking paths) cannot
  be a rule field. The start check refuses one.
- **A rule naming a field no longer exposed denies** (that block counts as false). Its cell shows "Broken", and Health
  counts it. It is never ignored.
- `GET /identity/data-rules/types` lists entities, actions with their keys, fields (label, kind, operators, tree,
  through), the variables that fit each field, and the templates. The editor is built from it.

## 7. Enforcement in one place

`RuleScopePolicy` replaces `Unrestricted` as the installed `ScopePolicy`. It is identity's, given by the module like
the actor resolver.

- **`spec(ctx, record_type, action)`** (the protocol gains `action`) compiles §3 into one `Specification`, with an SQL
  side and a Python side.
  - SELECT uses read; UPDATE uses write; DELETE uses delete; the export route uses export.
  - The Python side evaluates the same tree on a loaded row (and on the hybrid row for the after check, §5.1).
- **Compilation:**

| node | SQL |
|---|---|
| `eq` / `in` | `col = :v` / `col IN (:vs)` |
| `contains` | `col ILIKE '%' \|\| :v \|\| '%' ESCAPE '\'` |
| `under` | `col IN (SELECT id FROM <tree> WHERE path LIKE :p1 \|\| '%' OR …)`. The prefixes are bound once per request from the node ids; a missing node binds nothing (false). |
| `is_empty` | `col IS NULL` (text: `OR col = ''`) |
| comparisons | `col >= :v` … |
| through (one hop) | `fk IN (SELECT key FROM target WHERE <atom>)` |
| `var` node, `zones`, window, `mode all` | literal true/false, so a person with All gets no WHERE at all |

- **Every surface follows**, from the same session statement:
  - lists, counts, totals, exports and search;
  - get-by-id (one 404 for hidden and missing);
  - **related-record pickers** (they query the target through the same session). A saved ref to a now-hidden row shows
    "(not available)", never its name: the F5.2 "ghost link" fix, a link keeps its own label;
  - **tree rollups** (records counted through the filtered select);
  - child routes (`RecordAccess`);
  - bulk actions (the dry run lists the rows outside the action's scope).
- **Computed facts** (`column_property` subqueries over an opted-in type) are refused at start unless declared
  `scoped=True`. This closes F0.3's known gap for opted-in types.
- **Missing context:** an opted-in type always REFUSEs (a job names its actor, or uses `grant_system` / `integrity`).
- **Caching:**
  - per request, one statement reads the person's live rules joined to their `KEY_SOURCES` rows, memoized in
    `session.info` like `held_keys`, keyed by (user, zones);
  - variables (units, managed people, tree prefixes) are bound once per request;
  - compiled specs are memoized per (type, action) per session;
  - nothing is cached across requests.
- **Performance:**
  - indexes are enforced (§6);
  - `under` uses path prefixes, never a recursive CTE;
  - `managed_people` is one bound list;
  - a perf script runs a 100k-row type with 3 sources, 10 atoms and one hop, and checks the plan uses the indexes;
  - target: under 5 ms added to a list request.

## 8. No escalation (approved by user 2026-12-15)

The literal "no rule wider than what you see" cannot be defined:
- a rule with variables is a different row set for every holder;
- whether one AND/OR/NOT tree with `contains`, comparisons and relations is contained in another depends on the data;
- a preview count is not a guarantee.

What replaces it, per (entity, action) the cell touches:
1. **Keys first** (R2/R3):
   - managing a role's Data access needs `identity.data_rules.manage` plus every key of the role;
   - on a unit, every key the unit gives (R7/R8);
   - R1: not on a role you hold or a unit you are in (`data_rule.self`).
2. **Rows**, one of:
   - **(a)** your own cell for that (entity, action) is effectively **All** (from this network, inside its window);
   - **(b)** the new block is `all: [E, X]`, where `E` is **verbatim** one of your own live blocks for that cell (same
     variables), and X narrows it.
   - Otherwise `data_rule.escalation` ("you see only part of these rows; start from one of your own rules").
   - A block's **zones** may only narrow your own (a block limited to a zone you are not limited to is fine).
   - A **window** may not outlast your own block's window.
   - An **export cap** may not exceed your own.
3. **Retiring or changing** a block needs the same as adding it. A lesser administrator cannot strip a stronger one's
   rules.
4. **Granting a role, giving a unit a role, Login-as**: the same test for every block the role or target carries
   (§3.7).
5. **Manager grants** (§5.4): what a manager grant gives (the people below) counts as a row grant. Granting "Manager"
   on a unit needs All on every entity where a rule uses `me.managed_*`, or the grant is refused
   (`org_unit_manager.escalation`).

## 9. Templates

One-click presets in the cell editor. They **only fill the condition tree**: the stored rule is the plain tree, and the
template's name is kept as the block's default `label`. Changing it afterwards is just editing.

| Template | Fills | Offered when the entity has |
|---|---|---|
| All | `mode = all` | always |
| Own rows | `owner_id eq me.user_id` | a `person` field marked `owner=True` |
| My unit and below | `org_unit_id under me.org_units` | an `identity.org_unit` tree field |
| My team | §5.4's `any` | an owner field and/or a unit field (and manager grants exist) |
| My unit's region | `region under me.unit_attr.region` | a region tree field, **and** units carry a region (new question N1) |
| Created in the last N days | `created_at gte today-N` | a date field marked `created=True` |
| While in state … | `status in [...]` (Edit/Delete cells) | a `state` field |
| Module presets | the module's `rule_templates` | declared on the model |

The templates live in base (generic, driven by field flags) and in each module (its own). None is special at
enforcement time.

## 10. Preview and explainer

- **Preview** (with `identity.data_rules.read`): "As you: N of the M rows you can see". It always runs as `block AND
  the editor's own read`, so it never counts what the editor cannot see.
  - "For <person>" binds that person's variables (units, managed people). It is still intersected with the editor's
    sight, and is offered only for people whose keys ⊆ yours (Q7).
- **Explainer** ("Why can't X see row Y"): from a person's Data access summary or a record's ⋯ menu.
  - It needs `identity.data_rules.read` plus `identity.users.read`, and the asker must see Y (else the one 404).
  - X's keys must be ⊆ the asker's (Q7).
  - Per source of X it shows: the key (and from where), each block (window, zone), and the first false atom, with X's
    bound values ("Organization unit is under Ray's units (Toronto): this contact is in East").
  - It is computed by the same compiler's Python side, never a second implementation.

## 11. Audit and history

- Rules are **retire-only**, like grants. An edit is retire-and-add in one unit of work, shown in history as one
  change (old → new, both in words), with the reason, the actor and both people under Login-as.
- Retired roles and archived units: their rules count for nobody (Q8). A retired role's cells show read-only.
- A `data_rule.*` refusal is a security event. The request log carries the zones and both people.

## 12. Later phases (their place in the design; not designed here)

- **L1. Per-record sharing exceptions**: share one row with a person or a unit, for an action, with an expiry.
  - **Place**: one more OR branch in §3's formula, after the sources: `id IN (SELECT record_id FROM
    identity_record_shares WHERE record_type=:t AND action>=:a AND grantee matches me AND (expires_at IS NULL OR
    expires_at > now))`.
  - Shares are retire-only.
  - No escalation: you share only a row you can act on yourself, for an action you hold, and never past your own
    window.
  - UI: a record's ⋯ "Share…". Children follow.
- **L2. Field-level access**: per role × entity × field, one of hidden / read-only / masked.
  - **Place**: a second axis of the same Data access table (a "Fields" sub-tab per entity).
  - Enforced at the response serializer and the form (not in SQL), reusing Sales' masking and the always-masked,
    audited **Reveal** (row 60).
  - Combines across sources by "most visible wins".
- **L3. Masked-but-visible rows**: a row a role may know exists, but not read in full.
  - **Place**: a fourth read state, **Masked…**, in the cell. The spec returns two conditions, full and masked, and the
    serializer masks every non-key field of rows only in the masked set. Search and filters run on the masked set only
    over unmasked fields.
  - It needs L2's masking.
- **L4. Typed person attributes** (Q4: later): `me.attr.<name>`, defined by modules, set by administrators,
  retire-only.

## 13. Compared with ABP / Zero and with Sales' data filter

- **ABP / ASP.NET Zero:**
  - global data filters (`ISoftDelete`, `IMultiTenant`, `IDataFilter`) and permission checks;
  - **no row rules per role**. "Own", "my OU" and "my team" are code per entity (Zero's OU visibility is custom);
  - no export caps, no rule windows, no explainer.
- **Kept from Sales F0.3:**
  - the single enforcement point;
  - the Python side for the identity map;
  - child-follows-parent;
  - `integrity()` / `disabled()`;
  - one 404;
  - the guard tests;
  - WARN / REFUSE.
- **Improved:**
  - rules in data (the F5.2 plan's `access_rules` becomes `identity_data_rules`);
  - four actions, each ⊆ read;
  - the hybrid after-change check for state fields (F5.2 had a plain WriteScopeCheck at commit);
  - variables, relations, windows, zones and the manager grant;
  - deny by default, seeded All on opt-in;
  - no escalation;
  - preview and explainer;
  - REFUSE for opted-in types;
  - the ghost-link fix.

## 14. Tests (a deny and an admit for each)

| Area | Deny | Admit |
|---|---|---|
| cell None / All | a role with the key and no read rule: no rows | All: every row, and no WHERE in the SQL |
| `eq`, `in` | another value: not listed, not counted, 404 by id | the matching row |
| `contains` | "Tor" vs "Ottawa"; `%` / `_` plain | "Tor" in "Toronto", any case |
| `under` | filed in East, rule under North | filed in Toronto; a moved node follows next request |
| `is_empty` | a filled field | NULL and '' |
| comparisons | the day before; 101 with `lte 100` | the boundary, open sides |
| `not` / `any` / `all` | truth tables on 4 rows | the same |
| through (one hop) | an order of a Quebec customer, rule "customer under Ontario" | an Ontario customer's order, even when the customer row is hidden from the viewer |
| two hops (if declared) | the same, one level further | the same |
| `me.user_id` | another's row | own row |
| `me.org_units` (+ under) | a person in no unit: nothing | a member: their unit and below |
| `source.org_unit` | Clerk by East: not North's rows | Clerk by North |
| manager (§5.4) | a plain member of Toronto: not a teammate's rows | Toronto's manager: the rows of Toronto's people |
| state field | editing a Submitted row; creating a Submitted one | editing a Draft; submitting it (hybrid after check) |
| scope field after check | moving a Draft to another owner outside write | to an owner inside |
| `today` offset | created 91 days ago | 90 days ago |
| window | before `valid_from`, after `valid_until` | inside |
| block zones / role zone | from outside | from the intranet |
| edit / delete / export ⊆ read | a write block wider than read edits only the read part; delete None: no delete | Same as read: edits what is read |
| export cap | 501 rows with cap 500: 403, no file | 500 rows; a second source with no cap: no cap |
| OR across sources | — | a role block plus an OU block: the union |
| direct key | no rows, and the warning in the summary | the same person with a role rule |
| child follows parent | a note of a hidden contact: 404, not listed | of a visible one; editing a note follows the contact's Edit cell |
| mid-edit | a save after the block expires: 404/403, nothing saved | before |
| no escalation | a partial editor adds a wider literal block, a longer window, a bigger cap; retires a stronger block; grants a ruled role; grants Manager; Login-as to a ruled target | the full administrator; a delegated `all: [own, X]` |
| R1 | Data access of a role you hold | another role |
| broken rule | a removed field: that block denies, Health counts it | the other blocks still count |
| personal field | `rule_fields` naming a redacted field: the start refuses | a plain field |

**Bypass attempts**, each with its admit: by id (the same 404 bytes), export, count and totals, search, a ref picker,
a child's routes (files, history, links), tree rollups, bulk actions, ORM UPDATE / DELETE by query, `session.get`
from the identity map, a job with no context (REFUSE), a computed fact over an opted-in type (start refusal), and
`integrity()` from api/.

Web:
- the Data access table: cell states, greyed cells, badges, the direct-key warning;
- the cell editor: templates, each operator's input, variables by type, through fields, window, zones, cap, summary in
  words;
- the preview (intersected), the explainer (first false atom; hidden related value), and the "no longer available"
  sheet.

## 15. Answers to r1's questions: approved by user 2026-12-15

| # | Question | Answer |
|---|---|---|
| Q1 | Rule owners | Both roles and organization units (§3.1). |
| Q2 | A key given directly | No rows, plus a UI warning on the person's Data access summary (§1). |
| Q3 | No escalation | §8: All on the cell, or a verbatim narrowing of one of your own blocks. |
| Q4 | Departments | Organization units now; typed person attributes later (L4). |
| Q5 | Opting in an existing type | Seed All on Read for every role giving the read key (§3.2). |
| Q6 | Write rules | Edit / delete / export = read unless set; their rules only narrow; export may carry a cap (§3.3, §3.4). |
| Q7 | Explainer and preview targets | Only people whose keys ⊆ yours (§10). |
| Q8 | Retired roles, archived units | Their rules count for nobody (§11). |
| Q9 | Personal fields | Never rule fields; the start refuses one (§6). |
| Q10 | Field-level access | A later phase (L2), beside masked rows (L3). |

## 16. Demo plan

- **New demo entity Company** (`contacts.company`: name, `region_id` in a new demo tree `contacts.region`: Canada ›
  Ontario › Toronto / Ottawa; Quebec › Montreal). Contact gains `owner_id`, `org_unit_id` and `company_id` (one hop to
  the company's region), plus the existing `city`, `active` (a state field) and `created_at`.
- **The seed** (on opt-in, every role with `contacts.read` gets All, then narrowed here):
  - **Administrator**: All on every cell.
  - **Contacts reader** (default): Read "Own rows or my unit and below"; Edit None; Export Same as read with cap 50.
  - **Ontario desk**: Read "Company › Region under Ontario"; Edit "while Active"; Delete None.
  - **North** (unit cell): Read "Company › Region under Ontario", for North's and Toronto's members.
  - **Tom** is Manager of Toronto, so "My team" shows Toronto's people's contacts.
  - **A temporary block**: Sam (new seed person) gets Ontario desk with a block valid until a date one week after the
    seed.
  - Nia sees nothing; a direct-key test person shows the warning.
- **Probe pointers** (after the code):
  - Roles → Contacts reader → Data access: the table and its badges;
  - as Ray, Contacts shows his own and his units';
  - by id, another contact gives the same 404 as a missing one; export over 50 is refused;
  - as Tom, "My team";
  - as Ava, the preview and "why can't Ray see contact 17";
  - Outside drops an intranet-only block;
  - after the window, Sam's Ontario rows go.

## 17. r2's questions: decided by user 2026-12-15

- **N1. "My unit's region"**: should units carry typed attributes of their own (a unit's region, cost centre), so
  rules can say `me.unit_attr.region`? This is a small addition before L4's person attributes. The template is
  offered only if yes.
- **N2. Manager grant**: is a per-unit "Manager" toggle (§5.4) the right model for "my team"? The alternatives are a
  manager role given through the unit, or a `manager_id` on units (one manager only).
- **N3. Delete vs. archive**: does **Delete** cover deactivate/archive too (proposed: yes, every removal verb), or is
  archiving an Edit?
- **N4. Two-hop relations**: allow module-declared two-hop paths now (feasible, §4), or one hop only until a real need?
- **N5. An export over the cap**: refuse (proposed), or allow a truncated file clearly marked as partial?
- **N6. Expired blocks**: keep them visible (greyed) until an administrator retires them (proposed), or retire them
  automatically at expiry (as SYSTEM)?

| # | Decision |
|---|---|
| N1 | Yes: units carry typed attributes, a small set (e.g. region); `me.unit_attr.<name>` (slice 4). |
| N2 | Yes: a per-unit Manager grant (§5.4, slice 4). |
| N3 | Delete covers every removal verb: delete, deactivate, archive (slice 2). |
| N4 | One hop only (§4, slice 3); two-hop paths stay out until a real need. |
| N5 | An export over the cap is refused (§3.4, slice 3). |
| N6 | Expired blocks stay, greyed, until an administrator retires them; they count for nobody (§5.2, slice 3). |

## 18. Slice 1 as built

The engine and Read. What else the cells say ("Same as read") is shown and not yet stored.

- **Base, generic** (`uniops_base/data_rules.py`): `RuleField`, the `DataRules` capability (`rule_fields=` in the class
  line; a model inherits `DataRules` beside `Record`, as with `Hierarchical`), the operators per kind, the variables
  `me.user_id`, `me.org_units`, `source.org_unit`, `today` (± days), `validate` (every problem, with where), and the
  compiler: one `Cond` with an SQL side and a Python side per block, constant-folded (All is no WHERE). The start
  refuses a field that is not a column, a kind that does not fit, a column without an index, a personal field, an enum
  without choices, a tree field without its tree, and rule fields on a child type.
- **The data filter**: `ScopeContext.data` (what the policy read for this unit of work); a policy's optional
  `requires_context(type)`: an opted-in type (and its children) is refused without a scope context whatever
  `MISSING.mode` says. **The unit of work** runs the modules' `prepare` once its context is set; **BaseApp** installs a
  module's `scope_policy` and builds its `scope_prepare` (`ModuleDef`).
- **Identity** (`identity/data_rules.py`): `identity_data_rules` (retire-only, audited; the later slices' columns are
  there, unused), `identity_data_rule_opt_ins`, `RuleScopePolicy`, `prepare_rules` (key sources → live read blocks of
  those sources → my units → the subtrees `under` names → one compiled condition per opted-in type), `opt_in`, and
  `DataRuleService`: types, a role's / a unit's cells, setting a Read cell (retire and add, with a reason), the preview.
  Keys `identity.data_rules.read` (under roles' read) and `identity.data_rules.manage`.
- **Who may change a cell**: the manage key; every key the owner gives (`data_rule.key_escalation`); R1
  (`data_rule.self`: a role you hold, a unit you are in or above); rows per §8 — your own Read of that type is All from
  here, or the block is verbatim one of your blocks or `all: [one of yours, …]` (`data_rule.escalation`); retiring a
  block needs the same.
- **Screens** (base-ui): Roles → a role → **Data access**, and Organization units → a unit → **Data access**: the
  table (Read live, Edit / Delete / Export "Same as read"; a type the owner does not give greyed with why), the cell
  editor (None — "Adds nothing" on a unit — / All / Conditions; the builder: All of / Any of / None of groups that
  nest, lines Field → Operator → Value or a variable; the summary in words; the live preview "As you: N of the M rows
  you can see"; a reason).
- **Demo**: Contact opts in (owner, organization unit, city, active, created); the region tree and Company are seeded
  (Company › Region is slice 3); contacts are owned and filed by a fixed pattern; Contacts reader: "own rows, or my
  unit and below"; North's cell: "filed to the unit that gives the role, or below"; Ray is in East.

Deviations, for review:
1. `under` compiles to `col IN (<the ids at and below the named nodes>)`, read by path prefix once per unit of work,
   not to a path-prefix subquery per statement: the Python side then uses the same set (the two sides cannot differ).
   For a tree of a few thousand nodes this is the same cost; a large tree would want the subquery (noted for slice 3).
2. The preview binds `source.org_unit` to the unit itself (a unit's cell) or to the units that give the role (a role's
   cell); "for a person" waits for the explainer (slice 4).
3. A cell holding several blocks opens in the editor as one "Any of" and is saved as one block (windows and zones per
   block come with slice 3, and with them several blocks in the editor).
4. Not in slice 1, and not assigned to a slice: the row check of §3.7 / §8.4 (granting a role, giving a unit a role,
   adding a member, moving a unit, Login-as). Keys are checked there as before; rows are not yet. Proposed: slice 2.
5. `var` nodes (a condition on the request alone) are refused by `validate` until a slice needs them.
6. The demo's contacts show Owner and Unit (by name, `enrich`); the dev database is upgraded by the seed (columns and
   indexes added if missing), and the starting rules and the owners are seeded once, when contacts opt in.

## 19. Slice 2 as built

Edit, Delete and Export rows (§3.3), state fields and the hybrid after-check (§5.1), removal verbs (N3), and the row
checks of §3.7 / §8.4 (deviation 4 of slice 1).

- **Base, generic** (`data_rules.py`): `RuleField(..., role="scope" | "state")` (checked at the start);
  `state_fields(type)`; `action_key(type, action)`. All four actions are live.
- **The data filter** (`data_filter.py`): a policy's optional `action_spec(ctx, type, action)` and `state_fields(type)`.
  A SELECT is filtered by Read, or by the action `acting(session, "export")` names (the export route runs inside it);
  an ORM UPDATE's rows by Edit, a DELETE's by Delete. A `before_flush` check covers every row a flush creates, changes
  or deletes:
  - created: Edit admits the new row, else `data_rule.out_of_scope`;
  - changed: Edit admits the row as stored, else `data_rule.write_denied`; a removal (active true → false, or
    `deleted_at` set) is decided by Delete instead, else `data_rule.delete_denied`; then Edit admits the hybrid row
    (new values, state fields as stored), else `data_rule.out_of_scope`. Since Edit ⊆ Read, the hybrid row also stays
    in sight (§5.1's read case needs no check of its own);
  - deleted: Delete admits the row as stored, else `data_rule.delete_denied`;
  - a child follows its parent for the same action (the parent row asked of the database).
  All are `RowRefused` (403). `may_write` / `may_see(for_write=True)` check the root rows against Edit.
- **Identity** (`identity/data_rules.py`): the policy composes per source (§3.3): no block for the action → Read; else
  Read AND (OR of the action's blocks); `none` gives nothing. Read and Export count from the read key, Edit and Delete
  from the write key. Modes per action: Read all / conditions / none; Edit, Delete, Export same (no block) /
  conditions / none (a stored none block). `all` is refused for those (`data_rule.invalid`), an unknown action is
  `data_rule.action_unknown` (422). Admissibility (§8) per type and action: your own cell is All; or the block is a
  verbatim narrowing of your own blocks; a none block of a non-read action is always admissible; Same is admissible
  only when each of the owner's Read blocks is admissible for that action.
- **Row checks on grants** (`check_rows`): granting a role (`user_role.data_escalation`), giving a unit a role
  (`org_unit_role.data_escalation`), adding a member (the unit's and its ancestors' roles and own cells:
  `org_unit_member.data_escalation`), details `{"cells": [{record_type, action}]}`. **Login-as**
  (`check_login_as_rows`): for every opted-in type the target sees any of, your own Read must be All, else
  `impersonation.data_escalation` with `{record_types}`. Skipped for the system and when no type opted in.
- **Screens** (base-ui): the role's and the unit's matrix show the Edit, Delete and Export rows as chips beside the
  key box (Same as View / None — "Adds nothing" on a unit — / the templates / Conditions…); Create says "Same as Edit".
  A state field gives each action a "While {label}" template. The side panel holds one cell, View or an action; for an
  action it offers Same as View / None / Conditions (no All), says that state fields are judged by the row as it
  stands before the change, and counts only conditions ("the condition matches N of the M rows you can see"). The
  draft keys a scope by `type` (View) or `type|action`; the bar says "Contact › Delete rows: Same as View → None";
  the PATCH carries each action; a refusal marks its own cell.
- **Demo**: Contact's `active` is a state field. A **Contacts editor** role (View, Add and change contacts) and **Eve
  Editor** (East, holds it) are seeded; the editor's rules are seeded once (while the role never had a non-read rule):
  View own-or-my-unit, Edit "While Enabled", Delete None, Export Same. Eve sees East's 24 contacts, edits an active one,
  cannot edit a disabled one (`write_denied`) nor deactivate any (`delete_denied`), and exports her 24.

Deviations, for review:
1. No `RecordType.delete`: Delete counts from the write key (a type's write key already covers create, edit, delete).
   A type that needs a separate delete key would add it then.
2. Export's sources are the read key's (a type's export verb is its read key today).
3. Your own blocks for a non-read action (what you may start from, §8) are conservative: a source's Read blocks when it
   has no blocks for the action, and its action blocks only when its Read is All. A narrowing of a narrowing across
   two cells is refused rather than computed.
4. Row checks cover granting a role, giving a unit a role and adding a member; **moving a unit** is not covered yet
   (its keys are checked as before).
5. Login-as refuses rows with its own code, `impersonation.data_escalation` (the keys case keeps
   `impersonation.escalation`), and computes the target's rows without a zone gate (conservative: a source that does
   not count from here still counts as theirs).
6. A person's Access view shows View rows only (`actions` is empty there); their Edit / Delete / Export rows come with
   the explainer (slice 4).

## 20. Slice 3 as built

One hop to a related record (§4), a block's window (§5.2) and zones (§5.3), the export cap (§3.4), several blocks in
a cell, the limits in the no-escalation test (§8), and rows on a unit move (slice 2's deviation 4).

- **Base, generic** (`data_rules.py`): `Through(target, fk, column=None)` on a `RuleField` ("company.region_id":
  the related type's `region_id`). The class line checks the foreign key column (indexed, not personal), the kind and
  that it is a scope field; the start (`check_relations`, from `check_record_types`) checks the related type, its
  column (exists, indexed, fits the kind), and that the foreign key points at it. A related field never takes
  `source.org_unit` (its keys are read once per request, not per source).
- **Compilation**: a related atom is compiled on the related table (a Core statement: the related type's own rules
  do not apply), its keys read once per request into `Bindings.related`; the row's side is `fk IN (those keys)` in SQL
  and `fk in keys` in Python (the two sides cannot differ, as `under`'s subtrees in slice 1).
- **Identity** (`identity/data_rules.py`):
  - a block counts only inside its window (`valid_from` ≤ now < `valid_until`) and from its zones; outside it counts
    for nobody, but it is still a block (an Edit / Delete / Export cell whose only blocks are out of their window is
    not "Same as View": it gives nothing);
  - the export cap: the largest cap of the export blocks that count; a source with no Export block, or a block with no
    cap, means no cap. `export_csv` counts the export's rows first: over the cap is 403 `data_rule.export_cap`
    `{rows, cap}`, never a cut file;
  - "Same as View with a cap" (Export only) is stored as an All block with `max_rows` (read AND all = read);
  - a cell change carries `blocks` (each: condition, label, zones, `valid_from` / `valid_until` as business days, the
    last one inclusive, `max_rows`), or one `condition` as before. Checked: zones among the configured ones, a window
    not over before today and not reversed, a cap on Export only (1 to 1,000,000);
  - a block read back carries its limits, the window as business days, `days_left` and `status` (active / pending /
    expired); an expired block stays until an administrator retires it (N6);
  - §8: your own blocks are only those that count now; a new block must come from one of them (your All block, or a
    verbatim narrowing) and its limits may only narrow that block's: a window that does not outlast it, zones among
    its zones, a cap no bigger. Retiring a block needs the same, so a delegate whose All is temporary cannot retire a
    lasting block;
  - moving a unit: the roles and own cells of the units newly above it must be ones the mover may hand on
    (`org_unit.move_data_escalation`), beside the keys check (R9).
- **Screens** (base-ui): a cell is All (one block, its limits), Conditions (one or more blocks, each counted on its
  own), None or Same as View (Export: with a cap). The side panel edits each block (condition, From / Until, "Only from
  <zone>", "At most N rows" on Export), adds and removes blocks; templates fill the block in focus. Chips and the bar
  say the limits ("Own (temporary, until Dec 31 · intranet only)", "ends in 2 days", "expired Dec 1", "at most 50
  rows"); a block ending within 3 days or expired gives the chip the warning tone; "Temporary only" keeps the entities
  with a temporary block. One plain block is still sent as `condition`.
- **Demo**: Contact gains "Company › Region" (through `company_id`). The **Ontario desk** role and **Sam Seasonal**
  (holds it): View "Company in Ontario" plus a "Quebec cover" for one week after the seed, Edit "While Enabled, from the
  intranet", Delete None. The **Contacts reader** exports at most 50 rows (Same as View): Ray's 40 export, Tom's 60
  are refused. Both seeded once.

Deviations, for review:
1. A related atom's keys are read once per request and bound as a list (`fk IN (…)`), not a subquery per statement:
   the same trade as `under` (deviation 1 of slice 1). A related type of many thousand rows would want the subquery.
2. A related field may not use `source.org_unit`.
3. A cell is either All (one block) or Conditions (several): "All, temporary" beside a lasting condition is two cells'
   worth and is not stored in one.
4. The preview counts a block's condition, its window, zones and cap aside (it says so).
5. The window is entered as business days; `valid_until` is stored as the start of the day after the last one.

## 21. Slice 4 as built

The Manager grant (§5.4), unit attributes (N1), the templates My team and My unit's region (§9), the explainer
(§10), and a person's Edit / Delete / Export rows (slice 2's deviation 6).

- **Base, generic** (`data_rules.py`): two variables, `me.managed_units` ("Units I manage": tree fields of the unit
  tree, `in` / `under`) and `me.managed_people` ("People I manage (and me)": person fields, `in`). Unit attributes:
  `unit_attribute(UnitAttribute(name, label, kind, tree=None, choices=()))` registers a small typed attribute — `tree`
  (a record type's tree, checked at start like a related type), `text` or `enum` — and with it the variable
  `me.unit_attr.<name>` ("My unit's <label>": `in` / `under` for a tree, `eq` / `in` otherwise). `why_not(condition,
  row)` walks a condition with the compiled atoms' own `admits` and returns the parts that are false (the first false
  part of an `all`, every part of an `any`, De Morgan under `not`), each with the values it compared.
- **Identity**:
  - `identity_org_unit_managers` (unit, person; revocable, audited): a toggle on a member row, `PUT
    /identity/org-units/{id}/members/{grant}/manager {manager}` (identity.org_units.members). Not yourself (R1); only a
    live member of an active unit; leaving the unit ends managing it. `me.managed_units` = the units the person
    manages; `me.managed_people` = the live members of those units and of every unit below them, and the person.
  - `identity_org_unit_attributes` (unit, name, value; revocable, audited): `GET /identity/unit-attributes` (the types
    with their choices), `GET /identity/org-units/{id}/attributes` (each value, whether it is the unit's own or from
    the nearest unit above, and the history), `PUT /identity/org-units/{id}/attributes/{name} {value}`
    (identity.org_units.manage; `null` clears it here). Not on a unit you are in or above (as moving it); a value not
    among the choices, or text outside 1 to 255 characters, is 422 `org_unit_attribute.invalid`; an unknown name 404
    `org_unit_attribute.unknown`. A person's `me.unit_attr.<name>` is, per unit they are in, that unit's value or the
    nearest unit above's.
  - §8.5: making or ending a manager, and setting or clearing an attribute, change rows wherever a live rule names the
    variable, so the actor needs All on each such (type, action): else 403 `org_unit_manager.escalation` /
    `org_unit_attribute.escalation` with those `cells`. Removing a member who manages the unit needs the same.
  - The explainer, `POST /identity/data-rules/explain {user_id, record_type, record_id, action}` (identity.users.read
    and identity.data_rules.read): the asker must hold every key the person holds (`data_rule.explain_escalation`) and
    see the row themselves (else the one 404). It answers `sees`, a `summary` in words, and per source of the action's
    key: its name ("Reader", "Ontario desk (through East)", "given directly"), whether it counts from here, and each
    block of View (and of the action) with whether it includes the row and, if not, why — the first false part with
    its values ("Unit is under My organization units (East); the contact's unit is Toronto"), the window ("starts Jan
    5"), the zone ("only from intranet"). A key that does not count says so.
  - A person's access (`GET /identity/users/{id}/access`) carries Edit, Delete and Export per source of their key, each
    with its blocks (none: Same as View).
- **Screens** (base-ui): templates **My team** (own, owned by the people I manage, filed under the units I manage —
  where the type's person and unit fields offer the variables) and **My unit's <attribute>** (the first tree field,
  related ones too, offering it). Organization units: a member row's **Make manager / End manager** ("· Manager"
  beside the name); an **Attributes** tab when attributes are registered (the value, "from <unit>" when inherited,
  Save, Clear). Users → a person → **Access**: the matrix read-only; a chip lists each source with its rows, for View
  and for Edit / Delete / Export. `ExplainDialog` (a person, an action, Explain: the summary, each source and block);
  CrudPage's `recordMore` puts it in a record's ⋯.
- **Demo**: `UNIT_REGION` (a tree attribute over `contacts.region`); North's region is Ontario, East's Quebec. **Team
  lead** (Max Manager, in Toronto, its manager): View "My team". **Regional viewer** (Rita Regional, in East): View
  "Company in my unit's region". A contact's ⋯ has "Who can see this?…". Seeded once: an existing dev database needs
  a fresh volume (the new members are not added to seeded units).

Deviations, for review:
1. The escalation check for a manager or an attribute looks at every live rule naming the variable, whoever holds it,
   not only the rules that reach the person (the unit's members change over time).
2. `me.managed_people` includes the manager (so "People I manage" alone covers their own rows), and a manager must be
   a member of the unit.
3. An attribute is inherited from the nearest unit above that has one; kinds are tree, text and enum only (no number
   or date).
4. The explainer judges from the asker's connection (its zones), not the person's; it lists the sources of the
   action's key (for Edit: the manage key's), each with its View blocks then its action blocks.
5. A person's matrix chip for Edit / Delete / Export shows the mode over all sources together (a mix of Same as View
   and conditions reads as conditions); the sources list says which is which.
