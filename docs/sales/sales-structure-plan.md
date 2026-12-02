# Sales structure move: plan (draft for approval)

Author: sales-structure-co, 2026-12-02. Status: **DONE 2026-12-02** (562128e7, 1f70b16a, a4c7fe74, 157bb395; map: sales-structure-map.tsv). **approved 2026-12-02 with scope: all but platform-ui; backend tests/ stay** (user's answers). Base: origin/dev/amir 76bfcd99. Surveyed on `feat/sales-customers`
(76bfcd99 = origin/dev/amir 3b3192d7 + the 5 Customers commits), so the Customers files are already in it.

Scope: **moves and import updates only.** No behaviour change, no renamed exported symbol, no logic edit. The two
exceptions are test plumbing that would otherwise give a false green, both listed under "Required non-move edits".

## 0. Start conditions (Phase 2 begins only when all hold)

1. Every `sales-*` session idle, none mid-task or waiting on tests.
2. No uncommitted changes under `sales/` or `sales-api/` in the user's worktrees.
3. `git cherry origin/dev/amir <branch>` shows no `+` for every Sales feature branch (today: `feat/sales-customers`
   +5 not yet merged/pushed).
4. The user says go.

Then: FREEZE message → worktree `/srv/uniops/amir-sales-structure` on `feat/sales-structure` from the *then*
`origin/dev/amir` → re-run the survey script (section 9) so the plan matches that commit → move area by area.

## 1. Principles

- **A feature's public face stays at its top level.** Files that other features or `app/` import (the Page, the
  `*Api.ts`, the DetailView, `orderActions.ts`) do not move, so cross-feature imports do not change.
- A subfolder only when it gathers ≥3 files of one kind. Small features (≤8 files) stay flat.
- A test moves with the file it tests.
- New `__init__.py` files stay **empty**: no re-exports, no shims, no import side effects.
- One area = one commit, gates green before the commit (section 7).

## 2. Frontend: `sales/src/features/orders/` (46 files; the main target)

```
orders/
  OrdersPage.tsx  OrdersPage.test.tsx  OrderDetailView.tsx  ordersApi.ts  orderActions.ts  README.md   (stay)
  model/    orderTypes.ts  orderDetailTypes.ts  orderStatus.ts  orderStatusColour.test.ts
            orderPaymentFacts.ts  draftRules.ts  useOrderInvoice.ts
  tabs/     (existing 8) + Shipments.tsx  Shipments.test.tsx  PaymentsAndRefunds.tsx  InvoicePrices.tsx  Returned.tsx
  actions/  Amend.tsx  DraftActions.tsx  draftItems.tsx  FulfilInShopify.tsx  Recheck.tsx  recheckItems.ts
            Send940.tsx  OrderHoldActions.tsx  OrderHoldActions.test.tsx  orderHoldItems.tsx
            OrderPayment.tsx  OrderPayment.test.tsx  ResolveRow.tsx  ResolveRow.test.tsx
  manual/   ManualOrderForm.tsx  ManualOrderSettingsButton.tsx  ManualOrderSettingsButton.test.tsx
  cells/    OrderStatusCells.tsx  LineNo.tsx  NextStep.test.tsx
```

Import facts (measured): `ordersApi` has 45 importers (stays put); `OrdersPage` is imported by routes, itemTabs,
CustomerRecord, DeliveryPage (stays put); `OrderDetailView` and `orderActions` by `app/records/recordPages.tsx`
(stay put). `OrderHoldActions.tsx` has no importer but its test: reported, not removed.

## 3. Frontend: other features

| feature | files | proposal |
|---|---|---|
| configuration | 46 | already one subfolder per page: unchanged |
| health | 11 | `sections/` (LogLevelsSection, SchedulerSection, SwitchesSection + tests); the eslint block `src/features/health/**` still matches |
| invoices | 10 | `actions/` only if ≥3 fit (ReturnAfterShipment, invoiceActions, bulkSend.test); else unchanged |
| common | 13 | `files/` (Attachments, RecordFilesTable, recordFiles); rest stays |
| inventory, operations, transfers, lots, payments, reports, settlements, customers, auditLog, help, trees | ≤9 | unchanged |

## 4. Frontend: `sales/src/platform-ui/`: DEFERRED to a later round (user, 2026-12-02)

Features import only through the barrel `@/platform-ui` (enforced by `importRule.test.ts`), so these moves change
only `platform-ui/index.ts` and platform-ui's own relative imports, not features.

- **Root (56 files, ~50 tests)** → `platform-ui/tests/`. Stays at the root: `index.ts`, `testing.ts`, `README.md`,
  `importRule.test.ts` (it names root paths). Check eslint `'src/platform-ui/*.{ts,tsx}'`: after the move it
  matches only the root files; the tests are covered by `'src/**/*.test.{ts,tsx}'`.
- **primitives/ (84)** → `table/` (DataTable, ColumnHeader, ColumnChooser, LocalTable, TableCard, TreeTable,
  treeTableRows, EditableTable, editableColumns, cells, columns, columnMeta, cellLink, rowClick, groupKey, PathCell,
  pathParts, linkTemplate + their tests), `inputs/` (Autocomplete, Checkbox, ChoiceControls, Combobox,
  DateRangeField, FieldInputs, FilePicker, MultiChoice, MultiSelect, Select, TagInput, Chip, ChipBar, chipBarDrag,
  FacetFilter, submitOnEnter), `overlays/` (Dialog, AlertDialog, Sheet, sheetLayer, sheetSizes, Popover,
  IconPopover, DropdownMenu, Tooltip, Toast, toastContext, ask), `hooks/` (useDelayed, useNow, useResponsive,
  useSynced, focusReturn, unsaved), rest at primitives/ root. ESLint `src/platform-ui/primitives/**` still matches.
- **patterns/ (79)** → `list/` (ListPage, CrudPage, QueryTable, QueryChips, QueryState, SearchPanel, searchDraft,
  FieldSearch, ColumnMenu, ExportMenu, TableStatusBar, SelectionBar, ViewPicker, views, listView, listHelp,
  sorting, queryKinds, useRowSelection), `record/` (RecordSheet, RecordActionBar, RecordActionDialog, RecordActions,
  recordActions, recordActionItems, RecordHistory, recordNav, recordSheetHost, useRecord, openRecord*,
  OpenRecordProvider, RefLink, RefCells, links), `form/` (SchemaForm, MasterDetailForm, FormDialog, AddressFields,
  address, formValues, zodResolver, ValueInput, fileField, editVersion), `tree/` (TreePage, TreePicker,
  TreeNodePanel, TreeValues), rest at patterns/ root.

**Order of risk:** platform-ui is the riskiest frontend area (QueryTable 639 lines, many internal relative
imports, the work every Sales session touches next). If the user prefers, step 4 can be left for a later round.

## 5. Backend: `sales-api/app/`

- **services/ (68 flat)** → subpackages with an empty `__init__.py`:
  - `orders/`: orders, order_views, order_actions, order_amend, order_columns, order_holds, order_payment,
    order_settings, order_status_sql, order_from_945, later_part, return_total, returns_944
  - `intake/`: intake, edi_intake, gateway_base, gateway_intake, paypal_intake, shopify_intake, inbox, cycle
  - `outbound/`: outbound, shipments, generated, queued, shadow
  - `invoicing/`: invoicing, invoice_views, invoice_actions, print_docs, pdf_layout
  - `inventory/`: stock, stock_counts, count_actions, lots, transfers, transfer_views, transfer_actions, items,
    warehouses
  - `payments/`: payment_list, paypal_settlements, settlement_list, shopify_finance
  - `config/`: connections, partners, carriers, settings, notifications, features, log_levels, views, trees,
    customer_tree, customers
  - `system/`: health, operations, oplog, audit_logs, security_log, problems, principals, record_files,
    doc_links, document_actions, rollup
  - `services/__init__.py` keeps its side effect (export timezone); importing a subpackage still runs it.
- **domain/ (34 flat)** → `domain/edi/` (edi940, edi943, edi944, edi945, edi997, x12); rest unchanged.
- **models/ (17), schemas/ (22), api/v1/ (23), integrations/, core/, platform/**: unchanged (few files, one per
  area; a move buys little). `app/platform` is out of scope (shared base, other agents' work).
- **tests/ (124 at the root)**: stay (user, 2026-12-02). Was: optional last step, `tests/<area>/` mirroring services, each with `__init__.py`.
  Proposed to skip in this round.

## 6. Required non-move edits (test plumbing only)

1. **Service discovery goes blind on subpackages.** `tests/platform/test_authorization_coverage.py` (3×),
   `tests/platform/test_route_guards.py`, `tests/test_list_resources.py`, `tests/test_record_access_routes.py` walk `pkgutil.iter_modules(services.__path__)`,
   which does not descend into subpackages: after the move they would check ~0 modules and pass. Change to
   `pkgutil.walk_packages(services.__path__, "app.services.")`, and add a count assertion pinned to today's module
   count (66 modules today, measured again before the move), so a blind walk fails. `test_list_resources` already pins `len(LISTS) == 26`. (`test_models_imported` scans models, which do not move.)
2. **`vi.mock('./x')` paths are not type-checked.** 37 `vi.mock` calls; a stale path mocks nothing and the real
   module runs. After each frontend area: every `vi.mock` path must resolve to an existing file (script check).

## 7. Gates (per area; `set -euo pipefail`; a red gate stops the chain)

Baseline from the sessions' last runs on 3b3192d7 + Customers: backend 2809 passed; vitest 768; tsc 0; eslint 2
warnings; ruff 16 findings. Re-measured on the worktree before the first move.

- frontend: `tsc -p tsconfig.app.json --noEmit` (sales' own tsc), `eslint .`, `vitest run`, `tools/check-scope.sh`
- backend: full pytest in a one-off container against the test DB (never the host `.env`, which points at prod),
  `ruff check`
- string paths: `git grep` for every old module path (`app.services.<old>`, `'./<old>'`, `@/features/orders/<old>`)
  returns nothing; 35 quoted `app.*` module strings and 96 function-level imports in the backend today
- e2e: `records`, `searchPanel`, `rows`, `tabsMemory`, `responsive` (`a11y.mjs` is a helper they import, not a suite) (`sales/e2e/*.mjs`), mocked against
  fixtures, on a front end served from the worktree (not dev2)

## 8. Agents and order

Sequential in the one worktree (areas touch shared files such as `index.ts` and the test lists):
1. FE orders → 2. FE other features (health, common) → 3. BE domain/edi → 4. BE services (+ section 6.1).
(platform-ui and backend tests: deferred.)

Every agent prompt carries: run every command in the FOREGROUND; never `git stash`, `git add -N`, `git add -u`,
`git checkout -- <dir>`; `git mv` only, then fix imports; parse all files before writing any; if anything looks
wrong, STOP and report; work only in `/srv/uniops/amir-sales-structure`, never `/srv/uniops/uniops-amir`;
return files moved, imports changed, gate results with numbers.

After the merge (user's OK): UNFREEZE message to every `sales-*` session with the old → new path map
(`docs/…/sales-structure-map.tsv`, generated from `git diff -M --name-status`).

## 9. Survey script (re-run on the real base before moving)

Lists files with line counts, the importer map per orders file, `vi.mock` paths, quoted `app.*` module strings,
`pkgutil` users, and the eslint/check-scope patterns. Its output replaces the numbers above if they changed.
