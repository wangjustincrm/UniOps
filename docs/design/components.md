# Rule and workflow components (spec for review)

Status: **r1, for co's review before any code** (2026-12-18). Branch `feat/base-demo`. Asked by the user: "create a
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
  only for a complete condition; "Counting…", "Could not count", the number). Data access passes its existing preview
  endpoint; others may pass none.
- `notes?: boolean` (default on): the short note under each choice.

**Field kinds:** the server's `KINDS` today: text, enum, number, date, datetime, bool, tree (org unit and any
hierarchy), person ("Me" as a variable). Relative dates are the `today ± N days` variable (built). **Money** is new: a
number shown with the field's currency and 2 decimals (`kind="money"` on the server is a number with a `currency`
attribute; the operators are the number's). Nothing else is added in this slice.

**The note under each choice** (the sample's grey text), generated, not written per field:
- under the group's mode: "Every line must be true" / "At least one line must be true" / "No line may be true";
- under the operator: its meaning for the kind ("on or after: the day itself counts", "is under: the unit and every
  unit below it");
- under a variable: what it is at run time ("Me: the person using it", "My units: the person's units and below").
These are one table, `criteriaNotes.ts`, keyed by operator and kind, and its server twin (§2).

**Nesting.** A new prop `maxDepth`: how deep groups may nest; "+ Group" is offered only above it. Data access keeps
3, as built (saved rules use it; less would break them). Workflow transitions and notification rules pass 1: the
lines plus one level of groups, the user's sample's shape.

**Reorder.** "Move up" and "Move down" in each line's ⋯ menu (keyboard and touch), not drag and drop.

**Validation in words.** The existing `incomplete()` ("Every line needs a value.") is shown under the editor,
`role="alert"` on save; the server's `validate()` problems are shown on the line they name.

**States:**
- empty: "No criteria: every record" plus "+ Condition";
- error: the problem under its line, the save button disabled with the reason;
- read-only: the sentence (§2) instead of the controls, with "Edit criteria" if the person may edit;
- narrow (phone): already done by its container query (field and trash on one line, operator and value below);
- keyboard: everything is a native control in reading order; Tab never lands on a hidden control.

**A11y.** `role="group"` per group with its words as the label ("Any of"); each line `aria-label` = its sentence; the
note is linked with `aria-describedby`; Remove buttons name their line ("Remove: Owner is Me").

**Used by:** Data access (identity), notification rule conditions (gap 3), workflow transition conditions (§4).

## 2. RuleSentence ("What this … does")

**Goal.** One plain sentence for a rule, made from the same data as the editor and the who/when parts:
"A Zone manager approves a visit while it is Submitted, for visits in their zone; a reason is required."
It updates live while editing and is never hand-written.

**Two renderers, one set of words.**
- Server: `uniops_base/sentences.py`: `condition_words(node, fields)` (the web's `describe()` ported) and
  `rule_sentence(parts)`.
- Web: `platform-ui/criteria/sentence.ts`: the existing `describe()` plus `ruleSentence(parts)`.
- **Tested against each other**: one fixture file, `base/shared/sentences.json` (cases: parts in, sentence out), read
  by a pytest test and a vitest test. A change to one renderer without the other fails both.

**Parts (data):** `who` (the role or key words, e.g. "A Zone manager"; "Someone allowed to approve"), `verb` (the
transition's label in the present, "approves"), `object` (the record type's label with an article), `while` (the
from-states' labels: "while it is Submitted or Returned"), `criteria` (a RuleNode or none), `reason`
(none/optional/required), `confirm` (the confirm text, if any), `then` (what it sends, e.g. "the host is told").

**Uses on the server:** the audit row of a transition and of a rule change carries the sentence; notification e-mails
quote the rule's sentence ("You get this because: …").

**Props (web):** `parts`, `fields`, `as="p" | "span"`. Read-only. `aria-live="polite"` while editing, so a screen
reader hears the change once it settles.

**States:** an incomplete condition reads "…" where the value is missing (as `describe()` does); a field no longer
offered reads "(no longer offered)"; no criteria leaves out the "for …" part.

## 3. FlowDiagram + FlowList (the node diagram)

**Goal.** Show a workflow: states as boxes, transitions as labelled arrows; for one record, its current state
highlighted. The diagram is a map beside the list, never the only way to read it.

**Library.**
- `@xyflow/react` 13.1.0, MIT (checked 2026-12-18 on npm). Peers react ≥ 18 (we have 19.2); dependencies zustand,
  classcat, @xyflow/system.
- Layout: **`@dagrejs/dagre` 3.1.5, MIT**, about 1.4 MB unpacked, synchronous. Not elkjs: its licence is
  EPL-2.0 or GPL-3.0 and it is about 8 MB; a workflow is a small graph, so dagre's layered layout is enough.
- Both are loaded with `React.lazy` only on a page that shows a diagram, so no other page gets bigger.
- Versions and licences are checked again at install and written in the commit.

**Our wrapper hides React Flow.** `FlowDiagram` takes our own props; nothing outside it imports `@xyflow/react`
(a lint rule: `no-restricted-imports` outside `criteria/flow/`). It can be swapped later.

**Props (data):**
- `states: {key, label, tone, final, help}[]`;
- `transitions: {id, from: string[], to, label, who, sentence}[]`;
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

**States:** empty ("No workflow"), one state, a state with no way in (shown, flagged), current state final.

## 4. Workflow on records

**Backend (`uniops_base/workflow.py`, workflow.md §2–3):**
- `Workflow(model, field, name, states=[State…], transitions=[Transition…], holds=…)` over `state.py`.
- `Transition(id, from, to, key, label, reason=none|optional|required, confirm, sends, guard, condition=False,
  system=False)`.
- Start-up checks: every state has a row, from/to are states, keys are declared, final states have no exit, labels
  unique per from-state.
- **Transitions are record actions (Q1)**, built by the base; `/allowed` gives `{id, allowed, why_not}` per record
  for a page of rows in one query.
- **Criteria per transition (Q2):** the default is the Edit cell; `condition=True` gives the transition its own
  column on Data access, edited with `CriteriaEditor` (`maxDepth=1`). Always inside the Edit cell.
- Guards (`guard(uow, record) -> None | str`) at list, dry run and run; a required reason refused empty by the server.
- History: the audit rows `bind` writes, with the transition's label, reason and sentence; side effects through the
  outbox.
- `/meta` carries states, transitions, the parts for `RuleSentence`, and the field list for criteria.

**Web:**
- **RecordStatus** bar: the StatusBadge of the current state (its help in the popover), then the open transitions as
  buttons (RecordActionBar), each with its sentence as the hint; disabled with `why_not`; the reason dialog when
  needed. On a phone, the buttons collapse into the existing ⋯ menu.
- **StatusHistory**: the record's transitions on the existing `Timeline` ("Approved by Dana Clarke · Waiting for
  approval → Confirmed · reason"), newest first.
- **Workflow admin page** per record type: FlowDiagram + FlowList; choosing a transition opens a panel with its
  sentence, its keys (who), and its criteria (CriteriaEditor, when `condition=True`), saved through the existing data
  access routes. Reading needs the record type's admin read key; saving, the role edit key (no new keys).

## 5. Demo

- Contacts gets `status`: **Lead → Active → Archived** (Archive needs a reason; Reopen: Archived → Active). Its
  transitions: Activate, Archive (reason required, `condition=True`), Reopen. This needs a demo migration (a new
  column, existing rows = Active).
- The Contacts record shows RecordStatus and StatusHistory; an admin "Workflow" page shows the diagram and list.
- Notification rules (gap 3) use the same CriteriaEditor for their conditions.
- Visible on :5198 after co restarts the demo.

## 6. Slices (one commit each, reviewed one by one)

1. This spec.
2. CriteriaEditor promotion: the move, the re-export, notes, money, reorder, `maxDepth`, `count`. All ConditionBuilder
   tests stay green unchanged.
3. RuleSentence: the server renderer, the web renderer, the shared fixtures.
4. FlowDiagram + FlowList: the install (versions and licences in the commit), the wrapper, the lint rule, the gallery
   sample.
5. Workflow backend.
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
