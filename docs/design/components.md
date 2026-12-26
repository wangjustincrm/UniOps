# Rule and workflow components (spec for review)

Status: **r3 (§8, the step builder) on r2, approved by co with the additions marked "(review)"** (2026-12-18). Branch `feat/base-demo`. Asked by the user: "create a
full components for this parts and goals"; the parts are the three samples of 2026-12-14 (workflow.md §1.4).

Every component here:
- lives in base-ui (`base/web/src/platform-ui`);
- is domain-free (no Contacts, Sales or VMS words inside);
- takes its configuration as data (fields, states, transitions, words come from the server's `/meta`);
- uses the existing primitives (Select, Segmented, IconButton, Timeline, StatusBadge, RecordActionBar, Sheet, Callout);
- has unit tests with deny proofs and a browser check at desktop width, at a phone width (390 px) and by keyboard only.

Goals to prove in review:
- **One editor everywhere**: data access, notification rules and workflow transitions all use `CriteriaEditor`.
- **Sentences are generated, never hand-written**: the same words on the server and in the browser.
- **Everything works without the diagram**.
- **Domain-free**.

## 1. CriteriaEditor ("Edit criteria")

**Goal.** Edit one condition over a record type's fields: groups that combine lines with "All of / Any of / None of",
each line Field → Operator → Value, a short note under each choice, and validation in words. One editor for every
place that narrows records.

**It is the existing `identity/ConditionBuilder`, promoted, not a second editor.**
- It moves to `platform-ui/criteria/CriteriaEditor.tsx`; `ConditionBuilder` stays as a re-export, so ScopePanel and
  every existing test keep working unchanged.
- Its model stays: `Group`/`Item`/`RuleAtom` and the server's `RuleNode` JSON (`{all|any|not|field, op, value}`),
  validated by `data_rules.validate`. No new format: a rule saved today opens in it.

**Props (data):**
- `value: Group`, `onChange(g)`, `disabled` (read-only).
- `fields: RuleFieldInfo[]`: name, label, kind, operators, choices, variables (Me, My units, Today ± N), and a new
  optional `help` (the note under the field).
- `count?: (node) => Promise<number>`: when given, a "Matches N records" line under the editor (debounced 400 ms,
  only for a complete condition; "Counting…", "Could not count", the number). Notification rules and workflow
  transitions pass one. **Data access passes none: it keeps its own preview** (ScopePanel), because that preview says
  more than a count: whose rows (the holder, or a chosen person), which action ("Rows of View where …", counted inside
  the holder's own View) and the condition in words. A bare "Matches N" beside it would be a second, different
  number for the same block.
- `notes?: boolean` (default on): the short note under each choice.

**Field kinds:** the server's `KINDS` today: text, enum, number, date, datetime, bool, tree (org unit and any
hierarchy), person ("Me" as a variable). Relative dates are the `today ± N days` variable (built). **Money** is new: a
number field with a `currency` (`RuleField(kind="number", currency="CAD")`; a 3-letter code, on a number field only,
or the start refuses), typed in that currency and said to the cent ("Amount is at least CAD 1,000.00"). It is not a
new kind, so every kind switch on the server stays as it is. `help=` on a RuleField is the note under the field.

**The note under each choice** (the sample's grey text), generated, not written per field:
- under the group's mode: "Every line must be true" / "At least one line must be true" / "No line may be true";
- under the operator: its meaning for the kind ("on or after: the day itself counts", "is under: the unit and every
  unit below it");
- under a variable: what it is at run time ("Me: the person using it", "My units: the person's units and below").
These are one table, `criteria/criteriaNotes.ts`, keyed by operator and kind (its server twin comes with §2). The
mode's note is under the mode; a line's notes are in one row under the line, in the order of its choices, each its
control's `aria-describedby` (the line's layout and its tests stay as built).

**Nesting.** A new prop `maxDepth`: how deep groups may nest; "+ Group" is offered only above it. Data access keeps
3, as built (saved rules use it; less would break them). Workflow transitions and notification rules pass 1: the
lines plus one level of groups, the user's sample's shape.

**Reorder.** "Move up" and "Move down" in each line's ⋯ menu (keyboard and touch), not drag and drop; the menu shows
once a group has two items; the first cannot go up and the last cannot go down (each says why).

**Validation in words.** The existing `incomplete()` ("Every line needs a value.") is shown under the editor,
`role="alert"` on save; the server's `validate()` problems are shown on the line they name.

**States:**
- empty: "No criteria: every record" plus "+ Condition";
- error: the problem under its line, the save button disabled with the reason;
- read-only: the sentence (§2) instead of the controls, with "Edit criteria" if the person may edit;
- narrow (phone): already done by its container query (field and trash on one line, operator and value below);
- keyboard: everything is a native control in reading order; Tab never lands on a hidden control.

**A11y.** `role="group"` per group; each line is a group named by its sentence; the notes are linked with
`aria-describedby`; the line's menu names its line ("Move: Owner is Me"). The Remove buttons keep their built name.

**Layer.** `platform-ui/criteria/` is a layer of its own (the import rule and ESLint): it may import identity (the
condition model, `identity/dataRules`, still lives there), patterns, primitives, resource, lib, help; identity may import
it. Exported from the barrel: `CriteriaEditor`, the notes, and the model helpers (`toGroup`, `toNode`,
`describeCriteria`, `criteriaProblem`, `CriteriaGroup`).

**Used by:** Data access (identity), notification rule conditions (gap 3), workflow transition conditions (§4).

## 2. RuleSentence ("What this … does")

**Goal.** One plain sentence for a rule, made from the same data as the editor and the who/when parts:
"Zone managers can approve a visit while it is Submitted, for visits where Zone is under My organization units; a
reason is required." ("can" + the plain verb: no verb forms to get wrong.)
It updates live while editing and is never hand-written.

**Two renderers, one set of words.**
- Server: `uniops_base/sentences.py`: `condition_words(node, fields)` (the web's `describe()` ported),
  `rule_sentence(parts, fields)`, `holders()`, and the notes' twin (`op_note`, `variable_note`, `MODE_NOTE`). `fields`
  is the list the types route sends, so both sides read one shape.
- Web: `platform-ui/criteria/sentence.ts` (`ruleSentence`, `holders`) beside the existing `describe()`.
- **Tested against each other**: one file of cases, `base/shared/sentences.json` (conditions, rules, notes), read by
  `tests/test_sentences.py` (scripts/test.sh mounts the folder at /shared) and `criteria/sentences.test.ts` (through
  `import.meta.glob`, so no import leaves the library). A change to one renderer without the other fails that side.
- A datetime condition is a day (the editor sends its start in UTC), said as that day on both sides ("Jan 1, 2026");
  before, the web said it as a local time, a day early west of UTC.

**Parts (data):** `who` (the holders' labels; none: "No role"), `system` ("Only the system"), `verb` (plain: "approve"),
`one` / `many` (the record, lower case; "a" or "an" from its first letter), `from` (the states' labels: "while it is
Submitted or Returned"; none: any state), `criteria` (a RuleNode or none), `reason` (none / optional / required),
`then` (what follows, e.g. "the host is told"). A confirm text is the dialog's, not part of what the rule does.

**Uses on the server:** the audit row of a transition and of a rule change carries the sentence; notification e-mails
quote the rule's sentence ("You get this because: …").

**Props (web):** `parts`, `fields`, `as="p" | "span"`. Read-only. `aria-live="polite"` while editing, so a screen
reader hears the change once it settles.

**States:** an incomplete condition reads "…" where the value is missing (as `describe()` does); a field no longer
offered reads "(no longer offered)"; no criteria leaves out the "for …" part.

**A long "who" (review):** at most 2 role names, then "and N more" ("Zone managers, Desk staff and 3 more"); the full
list is in the detail panel. A case for it is in `sentences.json`.

## 3. FlowDiagram + FlowList (the node diagram)

**Goal.** Show a workflow: states as boxes, transitions as labelled arrows; for one record, its current state
highlighted. The diagram is a map beside the list, never the only way to read it.

**Library.**
- `@xyflow/react` 13.1.0, MIT (checked 2026-12-18 on npm). Peers react ≥ 18 (we have 19.2); dependencies zustand,
  classcat, @xyflow/system.
- Layout: **`@dagrejs/dagre` 3.1.5, MIT** (its one dependency `@dagrejs/graphlib` 4.1.0: licence checked at install),
  about 1.4 MB unpacked, synchronous. Not elkjs: its licence is
  EPL-2.0 or GPL-3.0 and it is about 8 MB; a workflow is a small graph, so dagre's layered layout is enough.
- Both are loaded with `React.lazy` only on a page that shows a diagram, so no other page gets bigger.
- Versions and licences are checked again at install and written in the commit.

**Our wrapper hides React Flow.** Only `criteria/flow/FlowCanvas.tsx` imports `@xyflow/react` and `@dagrejs/dagre`
(enforced by `importRule.test.ts`: no file outside `criteria/flow/` may import them, with its deny cases). It can be
swapped later.

**As built (slice 4):** the barrel exports **`FlowView`** (the diagram beside the list: the one way a page shows a
workflow) and **`FlowList`** (the list alone, for a narrow place), plus the model (`flowFlags`, `FlowState`,
`FlowTransition`, `FlowItem`). The diagram alone is not exported, so it can never be the only way. Arrows follow
dagre's routes with their labels where dagre made room (two moves between the same states never lie on each other);
fit to view keeps 16 px around the boxes (React Flow 13 reads a number as pixels).

**Readable without zooming:** fit never goes below zoom 0.9. Arrow labels and box sub-lines are 14 px and titles 15 px,
so on screen they are at least 12.6 and 13.5 px. The canvas grows taller to hold the flow at that zoom; a flow too wide
for its panel is dragged sideways. Arrow labels sit on a solid pill, so no line crosses them; arrowheads are 18 px. A
transition open from 3 or more states (Cancel, say) is drawn dashed and grey, so the main path reads first, and a legend
line under the diagram names it. The browser check measures font size × zoom at fit.

**Props (data):**
- `states: {key, label, tone, final, help}[]` (the first is where a record starts);
- `transitions: {id, from: string[], to, label, who, sentence, system}[]`;
- `current?: string` (a record's state, highlighted: thicker border and "Current" in its label);
- `onSelect?(item)`: a box or arrow was chosen; the page opens its detail (sentence + criteria + who) in a SidePanel.

**Behaviour:** automatic layout top to bottom, fit to view on load and on resize, zoom and pan buttons (React Flow's
Controls), no minimap. **Read-only**: nodes cannot be moved, edges cannot be added (Q5: the module declares the
flow; administrators choose who and the criteria). No editable mode in this set.

**FlowList (always beside it):** the same flow as text, the keyboard, phone and screen-reader way.
"From Submitted: Approve → Confirmed (Zone managers, visits in their zone; a reason is required)". Each entry is a
button that calls the same `onSelect`. On a phone width the diagram is hidden behind a "Show diagram" toggle and the
list is shown; on desktop they are side by side.

**A11y:** the diagram is `aria-hidden` with a visible caption "The same flow as a list: …" pointing to FlowList, so
a screen reader reads the list only once. Clicking a node or edge = choosing its list entry.
- (review) The aria-hidden part holds nothing focusable: `nodesFocusable={false}`, `edgesFocusable={false}`, and the
  zoom/fit Controls sit **outside** it, as our own labelled buttons. A test tabs across the page and never lands
  inside the diagram; mouse and touch clicks still call `onSelect`.

**States:** empty ("No workflow"), one state, a state with no way in (shown, flagged in words on the box and in the
list: "No transition leads here"), current state final.

## 4. Workflow on records

**Backend (`uniops_base/workflow.py`, workflow.md §2–3):**
- `Workflow(model, field, name, states=[State…], transitions=[Transition…], holds=…)` over `state.py`.
- `Transition(id, from, to, key, label, reason=none|optional|required, confirm, sends, guard, condition=False,
  system=False)`.
- Start-up checks: every state has a row, from/to are states, keys are declared, final states have no exit, labels
  unique per from-state. (review) A state with no way in (other than the initial one) is a **warning** in the log and
  a flag in `/meta`; a non-final state with no way out **refuses to start**.
- **Transitions are record actions (Q1)**, built by the base; `/allowed` gives `{id, allowed, why_not}` per record
  for a page of rows in one query.
- **Criteria per transition (Q2):** the default is the Edit cell; `condition=True` gives the transition its own
  column on Data access, edited with `CriteriaEditor` (`maxDepth=1`). Always inside the Edit cell.
- Guards (`guard(uow, record) -> None | str`) at list, dry run and run; a required reason refused empty by the server.
- (review) **Races:** a transition writes only while the record is still in a from-state and at the version that was
  read (`UPDATE … WHERE state IN (from…) AND version = :read`, the base's VersionedMixin). The second of two people
  pressing at once gets a 409 in words: "Someone else changed this record: it is now Confirmed." Tested with two
  concurrent runs.
- (review) **Criteria at run time:** the transition's criteria are checked on the server when it runs, not only in
  `/allowed`. A hand-built request for a record outside them is refused (403, a security log row) and the refusal
  names the transition. A deny proof for it.
- History: the audit rows `bind` writes, with the transition's label, reason and sentence; side effects through the
  outbox.
- `/meta` carries states, transitions, the parts for `RuleSentence`, and the field list for criteria.

**As built (slice 5, `uniops_base/workflow.py`):** `Resource(workflow=FLOW)` joins the transitions to the list's
record actions (with the module's own; an id used by both is refused) and gives `/meta` → `capabilities.workflow`,
`/{id}/allowed` → `transitions`, and `GET /transitions?ids=` (at most 100 rows, one query, hidden rows left out). The
run checks, under the record's lock: still in a from-state (else 409 "Someone else changed this record: it is now X."
for one record by id; among many, that record fails with the same words), the guard (skipped with its words), the
Edit cell (else 403 "You may not close this ledger: it is outside the ledgers you may change." plus a
`transition_refused` security log row; the dry run only says so). `Workflow.move` is the system's way (no key, no
criteria, still only from its states). Every key is checked when the app is built.

**As built (slice 5b, criteria per transition):**
- `Transition(condition=True)` declares one more data-rule action of the record type, `move:<workflow>.<transition>`
  (at most 100 characters), stored in `identity_data_rules` like Edit's or Delete's: conditions, windows, zones,
  history, no escalation. Base revision `base02_transition_rules` relaxes the action check to the four actions or
  `move:%` and widens the column; its downgrade refuses while such a rule exists (retired ones too). An action no
  transition declares is refused in words, with the ones the type has.
- **The rows:** the person's Edit cell AND, over the sources that give the transition's key, each source's own rules
  (none of its own: all of the Edit cell). A key given directly has no rules, so it gives the whole Edit cell. What a
  person may give is judged the same way: conditions only, from their own.
- **At run time**, under the record's lock: outside them is 403 "You may not approve this voucher: it is outside the
  vouchers you may approve." and a `transition_refused` security log row. `/allowed` and the dry run say the same.
- **Data access screen:** a line under the entity, named by the transition's label ("Approve", inside Edit), its rows
  in the Edit column: Same as Edit, None, the templates, or Conditions… in the same side panel (`CriteriaEditor`,
  `maxDepth=1`). Shown once the role gives the transition's key; else the cell says which permission it needs.
  "Who can see …?" offers the transition as an action.
- **Taking `condition=True` away** in a later release leaves its rules in the table, where they no longer count and no
  screen shows them: Health lists them (the transition is open to the whole Edit cell). Retire them in that release.

**Web:**
- **RecordStatus** bar: the StatusBadge of the current state (its help in the popover), then the open transitions as
  buttons (RecordActionBar), each with its sentence as the hint; disabled with `why_not`; the reason dialog when
  needed. On a phone, the buttons collapse into the existing ⋯ menu.
- **StatusHistory**: the record's transitions on the existing `Timeline` ("Approve, by Dana Clarke", then "Waiting for
  approval → Confirmed · reason"), newest first; the same "<label>, by <who>" on every line.
- **Workflow admin page** per record type: FlowDiagram + FlowList; choosing a transition opens a panel with its
  sentence, its keys (who), and its criteria (CriteriaEditor, when `condition=True`), saved through the existing data
  access routes. Reading needs the record type's admin read key; saving, the role edit key (no new keys).

**As built (slice 6, `criteria/flow/`):** `RecordStatus` (badge + help popover; the record's open transitions from
`/allowed` as RecordActionBar items, each with its sentence as the hint, greyed in ⋯ with `why_not`; the existing confirm
step runs it: the server's dry run, the reason required or optional), `StatusHistory` (`statusSteps` reads the audit rows
that moved the workflow's field; "<label>: <why>" gives the transition and its reason; a move the workflow did not make
is "Changed"), `WorkflowOverview` (FlowView + a detail panel: a state's help and ways out; a transition's sentence, its
permission's words and every holder). The admin page is WorkflowOverview on a route: the demo places it (slice 7).
`who` (holders per transition) comes from the page. The reason form gained an optional mode
(`{ reason: { label, optional: true } }`; an empty one is not sent).
For the one record whose page or sheet it is (`RecordActionDialog one`: RecordStatus, `useRecordActionItems`) the confirm
step has no counts: "Activate", and a refusal is only its reason with Close. The page then reads the record again; a form
with unsaved edits keeps them and says the record changed. A selection in a list, also of one, keeps the counts.

**r3, round 2, slice 1 (the criteria on the Workflow page):** `WorkflowAdmin` is WorkflowOverview plus, under a chosen
transition, one line per live role that may take it: the records it may take it on. With `condition=True` each line has
"Edit criteria" (the Access tab's own panel, one group deep); the change is saved with a reason through
`PATCH /identity/roles/{id}/access`, so the keys, the no-escalation check and the version check are the same, and both
places read one answer. One role at a time. Without it: "Follows Edit", the rows of Edit, and the way to the role's Access
tab. Who may not see data access gets the sentence only; who may not change roles gets the lines without the button.

**Slice 2 (how many, and who):** with `records` (the list's client and page) every state says how many records stand
there, on its box and in the list: one read of the list grouped by the workflow's field, so it counts what this person
may see; a click opens the list filtered on that state. A list that does not group shows no numbers. "Who can take these
steps?" (`identity.users.read`): choose a person; each step says that they can, through which role and on which records,
or the first thing they lack (the step's key, View, Edit, any rows). It reads the person's Access tab; one record's own
answer stays "Who can see this?" on the record.

**Slice 3 (steps on many records):** `useStepActions(client)` gives a list its workflow's steps as selection actions: each
with how many of the selection stand where it starts, "Archive (up to 2)" (the page knows their states only; the server may
leave out more), and none that fits nobody. The confirm step
is the one every action has: the server's dry run says how many will move and names each one left out with why (another
state, disabled, outside your criteria). Only those that apply are then sent, so a mixed selection never writes a refusal
to the security log; one that someone else moves in between fails with the words that say so, and the rest are done.

**Slice 4 (the status in rules, its age, and leaving one's sight):** the workflow's field may be a rule field: `RuleField(
kind="enum", choices=<the states>, role="state")`, checked against the workflow when declared; Contacts does it, so a role
may see or edit "Status is one of Lead, Active". Being a state field, Edit is judged by where the record stood, so a step out
of an allowed state runs. `RecordStatus entries` says how long the record is in its state, from its audit history: "for 12
days"; "for at least 40 days" where the history starts later than the move; where it does not tell, nothing beside the badge, only
"Since when is not recorded." in the badge's help. A step that takes the record out of the person's own View rows still runs, and the confirm step says it first
(`leaves_sight` on the dry run's rows): "After this you will no longer see Ada."; the sheet it ran from then closes, and
the list says "You no longer see Ada. …".

**Typed input when the record moves (a step, or any other save):** the form takes the new version by itself and keeps what was
typed only when that version changed none of the fields the form edits and surely nothing kept from the person: with hidden,
masked or sensitive fields it asks the record's history (`withheldSince`, given by CrudPage; a form not given it, or a history
that cannot tell, never does). Otherwise the notice names the changed fields, as before. Save always sends the version the form
stands on, and the server's check is unchanged.

## 5. Demo

- Contacts gets `status`: **Lead → Active → Archived** (Archive needs a reason; Reopen: Archived → Active). Its
  transitions: Activate (Lead → Active), Archive (reason required, `condition=True`), Reopen. This needs a demo
  migration (a new column, existing rows = Active). (review) New contacts start as Lead. At least one seeded Lead
  and one seeded Archived, so no state of the diagram is empty; set only on seed rows never edited on a screen.
- The Contacts record shows RecordStatus and StatusHistory; an admin "Workflow" page shows the diagram and list.
- Notification rules (gap 3) use the same CriteriaEditor for their conditions.
- Visible on :5198 after co restarts the demo.

**As built (slice 7, `demo_app/contacts/workflow.py`):**
- **Two facts, two words.** `status` is how far we are with the contact (Lead, Active, Archived); the older `active` flag
  is whether the record is in use at all, and is now called **Enabled** everywhere (column, filter, rule field "While
  Enabled", Disable). Neither sets the other. A disabled contact takes no step ("It is disabled: enable it first.").
  Deriving one from the other was rejected: contacts switched off today would become Archived though the migration says
  Active, and Archive would become a removal, which the contacts editor may not do.
- **Migration** `demo02_contact_status`: every contact there is becomes Active; the column has no default (the model
  starts a new one as Lead). Its downgrade refuses while a contact is not Active.
- **Only a step changes the status:** New, the form and the bulk edit refuse the field; an import leaves the column out,
  as it does Owner and Unit. (Code of the module could still assign the attribute: the workflow does not police that.)
- **Keys** `contacts.status` (Activate, Reopen) and `contacts.archive`: Administrator, Contacts editor, and the Field
  delegate, who grants that role. The Ontario desk edits contacts but takes no step.
- **Archive's criteria**, seeded once on the Contacts editor: "Own, or nobody's", inside its Edit cell.
- **The seed**, that same once: 12 Leads and 6 Archived (by the workflow's own step, so their history says it) among
  the made-up, enabled contacts nobody ever changed.
- **Screens:** the status and its steps above the form, a Status changes tab, the Status column (filter, group), and
  Administration › Workflow, whose "who" is read from the roles that hold each key (a permission given to one person
  on Users is not named).
- **In the base for this:** `Repository.enums` may be a mapping value → label (`/meta` `enum_labels`: filter, chips,
  groups, table settings); `StateBadge`; `CrudPage` `inactiveLabel`; RecordStatus reads the page again after a step, also
  when someone else was first; an open record that is not on the list's page (an action took it out of the filter, or
  it was opened by its address) is read again too. A CSV export still holds the value (`lead`), not its label.

## 6. Slices (one commit each, reviewed one by one)

1. This spec.
2. CriteriaEditor promotion: the move, the re-export, notes, money, reorder, `maxDepth`, `count`. All ConditionBuilder
   tests stay green unchanged.
3. RuleSentence: the server renderer, the web renderer, the shared fixtures.
4. FlowDiagram + FlowList: the install (versions and licences in the commit), the wrapper, the lint rule, the gallery
   sample.
5. Workflow backend.
5b. Per-transition criteria (`condition=True`): the identity migration, the Data access column, a browser check.
6. RecordStatus, StatusHistory, the Workflow admin page.
7. Demo: the Contacts workflow (migration), the screens on :5198.

Then gap 3 (notification rules, with condition-scoped rules from notification-rules.md, using slices 2–3).

## 7. Choices made here (say if you disagree)

- Nesting kept at 3 for data access (saved rules), 1 for transitions and notification rules.
- Reorder by Move up / Move down, not drag.
- dagre, not elkjs (licence and size).
- No editable diagram (Q5).
- Money as a new field kind with a currency attribute; no other new kind.
- The fixture file lives in `base/shared/` so neither side owns it.

## 8. StepBuilder ("Build the steps of a rule") (r3)

The user's samples show an **editable step builder**, not the read-only state map of §3 (we read them wrong the first
time). `StepBuilder` is that editor, domain-free, in `criteria/flow`. §3 stays for a record type's workflow, which the
module declares. First use: notification rules (the server side is theirs, on the same data).

**Data** (`stepModel.ts`; the server stores the same): a tree, so no loops can exist.
```
steps: Node | null
Node = {id, kind: "check", criteria: RuleNode, then: Node|null, otherwise: Node|null}
     | {id, kind: "action", action: string, config: object, next: Node|null}
```
At most 30 steps, at most 6 checks one after the other. A check without criteria yet is `{all: []}`; it cannot be saved.
What the actions are comes from the page: `{key, label, icon, help, describe(config), editor}`, so a new kind of action
changes nothing in the builder.

**Every edit is a pure function** on the tree, used by the canvas and the outline alike:
- *Add* at a way out (Then, Otherwise; what was there comes after the new step: under Then of a check).
- *Edit*: a check's criteria, an action's config.
- *Duplicate*: an action once more, next. A check with its Then steps, tried when the first does not match.
- *Move earlier / later*: trades places with the step before or after. Two checks in an Otherwise chain are tried in the
  other order, each with its own Then. An action moved before its check is always done; a check moved before an action
  takes it under Then.
- *Remove*: after an action comes what was next. A check with steps on both sides asks which side stays.
- *Undo / redo*: 100 steps back.

A move or a removal that changes the checks an action stands under says so at once, with Undo beside it, the same in both
views (`stepReach.ts`): "Send e-mail to the owner: now runs for every record, not only when Company is A."

**Canvas.** Left to right on a dotted ground: a start card ("When a contact is archived"), "Check if…" cards with their
criteria in words (AND / OR between, "+1 more", Show all) and "Edit criteria", and action cards with what they do. Ways
out are labelled Then / Otherwise, each with a +; an unused one reads "Nothing happens". Layout is ours and automatic (Then level with its card,
Otherwise below), from the cards' real heights. A card has Expand / Collapse, Help and Actions. Text never below 12 px at fit; zoom and
fit are buttons. The cards are real buttons in reading order; focus brings a card into view.

**Outline.** The same steps as a nested list with every edit; the only view on a phone, a choice on a desktop
("Canvas | Outline"). Only one of the two is on the page at a time, so nothing is read twice.

**Edit criteria.** `CriteriaEditor layout="blocks"`: the same model and JSON, a roomier layout. Each condition is a block
headed by its joining word, the operators are radio options with their note, Help, and duplicate / up / down / remove;
the footer has Add criteria and Save criteria. Data access keeps the compact layout.

**What this rule does**, above: one line per branch, in the shared words of §2. **Review steps**, below: problems in words
(an empty check, an action with nobody, a branch that can never be reached), each a link to its card; Save waits for
them. Steps that run off the canvas are said at its edge (a fade and "More steps to the right"). **Read-only** is the same component without the edits.

**Slices:** (a) this section and the model; (b) canvas and outline; (c) the criteria panel; (d) summary, review, undo,
read-only, gallery, browser check. Then workflow round 2 goes on.

## 9. Enter in forms (follows the shell's rule, form-keys.ts)

The shell, once imported, stops Enter in a one-line field from submitting its form (the browser's implicit
submission). Base follows that rule:

- **Document and settings forms** (SchemaForm, MasterDetailForm, a record's sheet): Enter never submits; only the
  form's own button does. Textareas keep Enter for a new line.
- **One-field forms** that exist to do one thing mark themselves `data-enter-submits`: a view's name (ViewPicker),
  a tree node's rename and its new child (TreeNodePanel), Try by number (TryRule).
- **Search forms** submit on Enter by themselves (SearchPanel, FieldSearch: `onKeyDownCapture`); a search picker
  picks its highlighted match on Enter.
- A new form says which of these it is. jsdom has no implicit submission, so the check is a real browser.
