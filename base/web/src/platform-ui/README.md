# `src/platform-ui` — UI library

Components for the Sales module's pages, built on `@uniops/shell` (design `docs/superpowers/specs/2026-10-23-order-bridge-design.md` §13.15). The Sales module uses it first; whether it moves into a shared package is decided after go-live (§14.7).

## Layers (STEP 1, 2026-10-29)

```
primitives/  visual only — Dialog, Sheet, Popover, Combobox, Tabs, Toast, StatusBadge,
             States (EmptyState, ErrorState, ErrorLine), DataTable (the view), and
             shell.ts: thin re-exports of Button, Input, Label, Badge, Card, FormField,
             Pagination, Skeleton (+ prop types) from @uniops/shell
             → may import primitives, lib and @uniops/shell; no API, permission or query code
resource/    the API side — ResourceClient, useCrudResource, querySpec, businessError
             → may import resource and lib
patterns/    composes primitives and resource — ActionButton, ConfirmAction, SchemaForm,
             QueryTable (DataTable ↔ QuerySpec), CrudPage, PermissionGate / useCan, ErrorMessage
             → may import patterns, primitives, resource, lib
identity/    the base's Users / Roles screens for any module: createIdentityClient(http) (the module's own
             HttpClient, which needs `patch`), UsersPage / RolesPage / OrgUnitsPage ({ client }; OrgUnitsPage is
             a TreePage whose `nodeDetail` slot shows a unit's Members and Roles), IDENTITY_ERRORS ({keys}
             filled from the refusal's details); their tabs are internal (UserSignInTab is exported too: a person's
             sign-in accounts and sessions, also shown alone in the gallery), among them PermissionEditor (≈ ABP's
             permission dialog: group tabs, search, a parent/child tree, Grant all / Select all in this group,
             keys you do not hold locked, a person's role and unit keys ticked and locked with the source
             named; a person's Organization units tab); ImpersonationBanner ({ me, elsewhere, onEnd }: the Login-as band,
             for AppShell's `banner`, in every tab: `elsewhere` = client.myImpersonation) and UsersPage's "Log in as" (with `onLoginAs`; the app keeps the session and
             sends it in IMPERSONATION_HEADER)
             → may import identity, patterns, primitives, resource, lib; no shell, no router
lib/         cn
```

Features (`src/features/<area>/`) and pages build on `@/platform-ui` only. Enforced by ESLint (`eslint.config.js`) and by `importRule.test.ts`, each with a planted-violation proof in `tools/check-scope.sh`.

**One source for every component.** Sales imports `Button`, `Input`, `Label`, `Badge`, `Card`, `FormField`, `Pagination` and `Skeleton` from `@/platform-ui`; only `primitives/shell.ts` imports them from `@uniops/shell` (ESLint bans `@uniops/shell` everywhere else except the app shell: `src/main.tsx`, `src/components/layout/`, `src/app/`). They are re-exported, never copied; a variant Sales needs is a wrapper in `primitives/`, never a fork.

**shadcn CLI.** `sales/components.json` points the CLI at this folder (`ui` → `@/platform-ui/primitives`, css → `src/index.css`). It has not been run. After any use of it, `tools/check-scope.sh` must still show the repository root, `packages/shell` and the root `package-lock.json` unchanged — the CLI must only add files under `sales/`.

## Rules

- **One-way dependency.** Nothing here imports business code: no `@/…` outside `@/platform-ui`, and no relative path that climbs out of this folder. This is enforced twice: by the ESLint `no-restricted-imports` rule for `src/platform-ui/**` (in `eslint.config.js`), and by `importRule.test.ts`, which resolves every import and also proves that it catches a bad one.
- **No business names.** Permission keys, the status → style map, API types and paths are passed in by the pages.
- **Shell first.** `Button`, `Badge`, `Card`, `Input`, `Label`, `FormField`, `Pagination` and `Skeleton` come from `@uniops/shell` through `primitives/shell.ts`; nothing here duplicates them, and `packages/shell` is not modified.
- **Light theme only**, using the shell's tokens (the shell has no dark tokens yet). Colours are never hard-coded: neutral / primary / warning / danger / success tokens only, so a dark set in the shell would apply as is. Numbers are `tabular-nums`; money right-aligned through `MoneyCell`.
- **One detail frame (the user's ask, 2026-11-03).** A record's detail is a `RecordSheet`, opened by its list (`ListPage` / `CrudPage` `renderDetail`) — never a hand-made sheet. A settings form that is not a record's detail is a `FormSheet`. ESLint refuses `<Sheet>` and `import { Sheet }` in features and pages (planted proofs in `tools/check-scope.sh`).
- **The version a form sends (2026-11-25).** A form that edits a record is given its `version` and sends `versionOf(edit)`: the one its content was read with, never the record's latest (ESLint). Refused as stale it keeps what was typed, reads the record again and says what changed; Reload takes theirs (and tells the parent, `onChange`). Its own save is its new starting point, also before the page has read the record again. What moves a record whose version several pages hold is read again from one list of the feature (Sales: `features/common/moved.ts`).
- **Making and editing records (the user's rule, 2026-11-02).** A page never carries a form. "New" is ListPage's `create` slot — the standard New button at the end of the toolbar, the form in the standard Sheet; on save the sheet closes, the list refreshes and the new record's detail opens (CrudPage uses the same slot). A record's own form is `SchemaForm`; a record with lines (an order, a transfer, an invoice) is `MasterDetailForm` (header fields + `EditableTable` lines + an optional preview, one submit). Editing opens the same form inside the record's detail Sheet; a step with its own fields (a return, a bulk confirmation) opens a Dialog. An action that needs a reason is `ConfirmAction` with `reason` — never an ad-hoc bordered section. ESLint refuses a raw `<form>` in features and pages; where a form is rendered is reviewed, not linted.

## Responsive (the user, 2026-11-13 / 2026-11-16)

Most of what the module shows sits in a Sheet, a panel or a card narrower than the window, so layouts follow **their own box's width** (a Tailwind container query, or a measured width), not the window's. A page uses these shapes instead of a hand-made flex / grid that only fits a desktop:

| Export | Use |
| --- | --- |
| `Responsive` | a container (`@container`, `name` → `@container/<name>`): `@sm:…` / `@lg:…` inside it follow this box (primitive) |
| `AutoGrid` | as many columns as fit, each ≥ `min` (default 12rem), one column on a phone — tiles, cards, form fields (primitive) |
| `Cluster` | a row that wraps (badges, buttons, chips) — never pushes the page sideways (primitive) |
| `Toolbar` | a row of actions (role=toolbar) that wraps; items marked `collapse` move into a "More" menu when the bar is under `collapseBelow` px (default 480), with `more` always there (primitive) |
| `ActionBar` | a form's / record's main buttons: on a phone a bar stuck to the bottom of the sheet, full-width buttons; from `sm` a plain row at the end (primitive). SchemaForm and MasterDetailForm put Save / Cancel in it; a line editor (EditableTable) is cards on a phone, its × at the top right |
| `useBreakpoint()`, `useMediaQuery(q)`, `useElementWidth(ref)` | behaviour only (what to render); a look is a Tailwind class |
| `DataTable` `cardsBelow` / column meta `card` | under 640 px of its own width (`cardsBelow`; `false` = always a table) each row is a card: the title (meta `card: 'title'`, else the first column), badges at the top right (`'badge'`; `col.status` is one), the rest as "label: value" lines (at most `cardLines`, 6, when the row opens a record), `'hide'` leaves a column out; sorting is a Sort menu, the column chooser sits in the toolbar, groups, totals, the highlight and row details work as in the table |

Guards: ESLint refuses, in features and pages, a fixed wide width (`min-w-[16rem]`, `w-[480px]`) or a fixed grid track (`grid-cols-[10rem_1fr]`) at phone size; prefixed from a breakpoint (`sm:min-w-[16rem]`) it passes (planted proofs in `tools/check-scope.sh`). `sales/e2e/responsive.mjs` (`npm run e2e:responsive`, the docker command at its top) opens Orders, an order's Lines, Payments by week, Inventory with lots and the new-order form at 390 px and 1440 px against a running front end, every API answer mocked from `sales/e2e/fixtures`, and fails on a sideways overflow or a missing status row / pinned ActionBar (~30 s; not in the default gates).

## Help (the user, 2026-11-16)

`help/` is a self-contained module (its own README; `importRule.test.ts` keeps it importing only itself, React, the Radix popover and the icons), to take to another project as one folder: `HelpProvider` (the module's texts), `HelpTip` (a ? or a tappable badge), `DisabledReason` (why a disabled control can't be used), `useHelp`, typed ids (`HelpRegistry`). `ActionButton`, `IconButton` and `RowActions` take `disabledReason` (a missing permission gives its own); `ConfirmAction` says what its required reason needs while Confirm is unavailable; a `DropdownMenu` item shows its `disabledReason` under its label. Sales' texts: order statuses, On Hold reasons, Details and next steps from `sales-api/app/domain/status_help.py`, the glossary (EDI documents, order words, inventory and payment figures) from `app/domain/glossary.py`, both at `GET /help/texts`; screen-only texts in `features/help`. A column takes help with `withHelp(col, id)` (or `meta.help`), a DetailList item as its third element, a RecordSheet fact as `help`.

## Public interface (`@/platform-ui`)

`index.ts` exports only what features, pages and the app use (trimmed 2026-11-04); a name a feature needs for the first time is added there. The table below describes the library: some of what it names is reached by its direct path (the tests do), not through the barrel.

| Export | Use |
| --- | --- |
| `createResourceClient(http, basePath)` / `ResourceClient` | `list(spec)`, `get`, `create`, `update(id, changes, version)`, `deactivate`, `exportPath`, `exportCsv(spec, columns?, name?)`, `importCsv(file, dryRun)`, `action`, `history(id)` against the back end's `resource_router`; `http` is the module's own API client |
| `useCrudResource(client, spec)` | TanStack Query list + create / update / deactivate mutations |
| `QuerySpec`, `toSearchParams`, `defaultSpec` | the list contract (`page`, `page_size` ≤ 200, `sort=a,-b`, `search`, `filter=f:op:v`) |
| `DataTable<T>` (primitive) | the table view: sortable header, controlled search, filter slot, paging, empty / error / loading states — no API knowledge |
| `QueryTable<T>` (pattern) | `DataTable` adapted to `QuerySpec`: sort / page (clamped to 200) / search / filters (`FilterControl`) / error text; `setFilter`, `getFilter`, `clearFilter`, `clampPageSize` |
| `CrudPage<T>` | list + create sheet + the record's `RecordSheet` (its form as the "Details" tab, read-only without the write permission with a "Read only" badge; Deactivate under More) + CSV import with dry-run preview, for one config table; `recordTitle` / `recordSubtitle` / `recordFacts` fill the sheet's header; `detailTabs(row, details)` orders the tabs; the record's History (`RecordHistory`) comes last where `/meta` capabilities offer it, a field's values in words where they are labelled (`historyValues`: `/meta` `enum_labels`, the form's `options`, a status map); `singular` names one record in titles |
| `ListPage<T>` export | Export CSV where `/meta` capabilities offer it to this person, on a list with a title (`exportable`: false never, true in a part of a page too): Visible columns — those each row carries and the page's own the server computes — or All fields; a shown column a file cannot carry is named (pattern, `ExportMenu`) |
| `RecordSheet` | one record's detail (pattern): a sticky header — title with a copy icon, subtitle, badges; Refresh with "updated Xs ago"; previous / next record (J / K, Alt+↑ / Alt+↓, from the list's current rows, with "3 of 50"); Full width (remembered in localStorage, guarded); close — then `facts` (4–6 tiles, `tone` for warnings), the action bar (`actions`: ActionButtons with their permission; `more`: a "More" menu, each item with an optional `permission`), and `tabs` (`count`, `tone` → a dot, `hidden`, `empty` → an empty state; only the shown tab renders). `loading` → skeleton, `error` → its text + Try again (`onRefresh`). `size` md / lg / xl (default lg; the list's `detailSize`). Opened by a ListPage (its host, `RecordSheetHostContext`), the chosen tab is kept from record to record and a linked tab (`requestOpen(basePath, id, tab)`, e.g. from a Task Inbox link) opens first; alone, `open` / `onOpenChange` |
| `Section` | a titled block (a region named by its title, or by `label`): a card inside a tab, or `plain` with no card for a page's panel or part of a sheet; `level` 2 for a page's panels (pattern) |
| `Muted`, `Hint` | secondary text: at the size around it, or as a small line of explanation; `as` for p or dt (primitive) |
| `TrackingLink` | a tracking number: a copy chip, and the carrier's page in a new tab when there is a link (primitive) |
| `FormSheet` | a settings form in the standard sheet (not a record's detail) (pattern) |
| `Timeline` | a record's events as a vertical timeline: when, who, what, a before → after (primitive) |
| `CopyButton`, `CopyChip` | copy a value (a title; a tracking number or lot as a chip); a check shows it worked; no clipboard → nothing, no error (primitives) |
| `useRefresh(query, { queryKey, compare, auto, setAuto })` | **THE one way to refresh what a user sees** (pattern). Every arrival of the query's data — a click, an auto-refresh tick, a record sheet's refresh, the incidental fetches (window focus, an action's invalidation) — is compared with the last one in one place: one busy state (a click and a tick: the bar and the spin at once, ≥ 600 ms), one message ("Up to date: no changes" / "1 new · 2 updated · 1 gone" / "Refresh failed: try again"; an incidental fetch speaks only when something changed), one highlight (new and changed rows, 2 s). `compareRows(key)` for a list page, `compareRecord` for one record. `auto`: seconds (its own ticker; paused while the tab is hidden, a tick at once when it is shown again) or `'follow'` (a record sheet ticks with the list that opened it). Features never call `refetch()` (ESLint, proved in `tools/check-scope.sh`) |
| `useLiveInterval(live)` / Table settings | **A list follows its own work** (pattern): `/meta` `table_settings.live` (the server's table settings: the repository's code default, or an administrator's saved override) says which rows are "in progress"; while such rows are on screen `ListPage` reads itself again every `every_seconds` (only while its page is shown), the status row says "N in progress · refreshing", and after `stop_after_quiet_minutes` with nothing changing it stops with "Still in progress · Refresh" (null: never). `useRecord` does the same for one record when its resource has `meta`. A page's own `refetchInterval` wins. Changed at the foot of the Views popover, "This table" → Table settings… (where `/meta` `capabilities.table_settings.allowed`; `TableSettingsDialog`, a FormDialog + SchemaForm). `ViewPicker` and `TableSettingsDialog` are exported, with the `TableSettingsClient` / `TableSettingsTarget` types, so a gallery or a page of its own can show them |
| `StackedBarChart`, `LineChart`, `DeltaBadge`, `compactNumber`, `CHART_COLORS` / `RollupChart` | **Charts** (ported from Sales, no business words): SVG, width follows the container, one tab stop per chart (←/→, Enter opens a bar or point), a tooltip on hover or focus, a legend from two series, and the numbers as a table for a screen reader; colours keep a series' slot by its place. `DeltaBadge`: "▲ 12.3% vs LY" with the words read aloud. `RollupChart` ({ client: createRollupClient(http, path), label, records, record, node, split }): the server's roll-up (rollup.py) as a bar per node, a bar opens the level below, the path leads back; "in North itself (not in a unit below)", "8 contacts have no unit" and withheld sums said in words (`node`: the tree's own noun). A list's footer shows a withheld total's words (`ListTotal.withheld`) instead of a number |
| `useNotices()` / `createNoticeStore()` | **THE one way a list or a record sheet says what happened** (pattern): `notify({ tone, text, action?, sticky?, key? })` into the scope it is in (each ListPage and each RecordSheet has its own; ListPage `notices` lets the page around it share one, as CrudPage does for import / export). A key replaces the earlier notice with that key (a refresh that works clears 'refresh' failures). Info and success fade after ~4 s; a warning or an error stays until closed or cleared; every notice has ×; the session's last 20 stay in the history (also when closed). useRefresh, ActionButton (a failure always, a success with `done`), the view picker, CSV import / export, Re-check, Send 940, runs and bulk confirmations report here. Features never render their own `role="status"` / `role="alert"` / `aria-live` elements (ESLint, proved in check-scope); a standing fact ("on hold", "automatic runs off", "login refused") is a `Callout` |
| `TableStatusBar` | **THE status row** (pattern): one reserved row (h-9) that always takes its space — the current notice as a chip tinted by its tone (icon, text, its action, ×, "+N" for more open sticky ones; read aloud politely, an error at once), a bell with the unseen count opening the history (Clear), and the row count and pages on the right (wrapping below under ~480 px). ListPage pins it to the bottom of the table card; RecordSheet pins it under its tabs |
| `NoticeScope` | a notice scope with its status row for what is neither a list nor a sheet (a dashboard's section) (pattern) |
| `DataTable` `fit` / `statusBar` | the card fills what is left of the view (`fit: 'viewport'`, ListPage's default; a number caps it): the rows scroll inside it — sideways too — under a sticky header and above sticky totals; the status row is outside the scroll, pinned at the card's bottom (sticky to the page's bottom when the page itself scrolls, on a phone); a short list shrinks to its rows; columns that do not fit: a fade, and "More columns →" in a thin strip pinned with the status row (it covers no heading; at the last column "← First columns"); a refresh's new rows are brought into view only for a user still at the top |
| `Callout` | a standing fact shown where it applies, in a tone (primitive); `label` names it as a region |
| `RefreshControl` | **THE refresh control** (pattern): a split button — the icon refreshes and spins while a refresh runs (click and tick alike), the chevron chooses Off / 30s / 1m / 5m (lists; a record sheet follows its list); with auto on, the interval sits on the icon ("30", "1m", "5m") and the button is tinted; the tooltip says "Refresh · auto every 30s · updated 2:05:31 p.m."; the last refresh's message beside it, briefly. ListPage's toolbar and RecordSheet's header use it; the auto choice is kept in the saved view, else per list in localStorage |
| `ToolbarPopover` | **THE toolbar control that opens something** (pattern): an icon (aria-label, tooltip, focus ring, optional count badge) opening a small popover with a title, a body and its actions — Save as new, the advanced Search. Plain toolbar actions are `IconButton`s with tooltips (Save view, Reset, Export / Import CSV); the record's main action stays a labelled button (New) |
| `SchemaForm` | a record's form from a zod schema and a field list (types: text, email, number, textarea, checkbox, select, date, reference, multiselect) (its fields are `SchemaFields`, shared with MasterDetailForm); `changesOnly` sends only changed fields, and a cleared field as `null`; a server refusal is shown on the field it names (`details.field`, or each of `details.errors`); `readOnly` disables every input and drops the save button |
| `FieldSpec` `section` / `advanced` / `showWhen` | titled groups; a collapsed Advanced part of a group (it opens on an error); a field that applies only to some values: when not, it is neither shown nor validated, and its value is not sent. Types `segmented` (`Segmented`: a few short choices) and `days` (`DayChips`) |
| `FieldSpec` `alwaysSent`, types `presets` and `note` | with `showWhen`: not shown but still sent, at its starting value (a value the server requires); `PresetNumber` (a few usual numbers, or Custom); a line computed from the values, sending nothing |
| `StatusBadge` | status shown through a map supplied by the page |
| `ActionButton` | disabled while its action is pending; checks a permission key passed in |
| `PermissionProvider`, `PermissionGate`, `useCan`, `useWhyNot` | the module passes in one `can(key)` function, and optionally `whyNot(key)`: why a key it holds elsewhere does not count here (a network zone; `whyNotFromMe(/me)` builds it). `AppShell`'s ready access takes the same `whyNot`: such a page stays in the menu disabled with the reason, its address shows the reason, and an `ActionButton` for such a key is shown disabled with it (even with `whenDenied="hide"`) |
| `BlockedScreen`, `sessionAccess`, `signInFailedAccess` | the screen `AppShell` shows instead of the app for a `blocked` access: the app's name, one heading, a short why, one button. `sessionAccess(state)` gives the words for signed out, signed out after a while, signed out here and an account turned off; `signInFailedAccess()` for a sign-in that did not work (with its reference). `BlockedScreen` is exported so the gallery shows all five |
| `Dialog`, `Sheet`, `Popover`, `Tabs`, `Combobox`, `ToastProvider` | Radix-based overlays and inputs, rendered in portals (primitives); `Sheet` takes `size` (md / lg / xl / full) and a custom `header` (with `SheetTitle` / `SheetClose`) — features use RecordSheet / FormSheet, not Sheet; `Tabs` items take `count` and `attention` |
| `ConfirmAction` | confirm dialog that runs an action once (in-flight guard), shows its error; `reason` asks for a required text first and passes it to `onConfirm`; `record`: when the server says it moved (`entity.stale`) the dialog and the text stay, the record is read again and what changed is said (pattern) |
| `MasterDetailForm` | a record with lines: SchemaForm-style header fields + optional `addresses` (AddressFields sections) + `EditableTable` lines + optional `preview` / `blocked`; one submit, field and line errors (a server error on `ship_to.zip` lands on that input), a ref-guarded submit; in a Sheet or Dialog only (pattern) |
| `AddressFields` / `addressSchema()` | an address under one form key, in a fieldset: name, attention, phone, address, line 2, city, province (the Canadian provinces as a Select when the country is Canada, else text), postal code (A1A 1A1 in Canada), country (default CA); `addressSchema({ phone })` holds the same rules as the server — in Canada the postal code must be in the province (`postalMismatch`, first letter); a PO box (`isPoBox`) shows a warning with a confirm box (`po_box_ok`, never sent), not an error; `phoneRequired` marks the phone; `cleanAddress()` drops empty parts before sending (pattern) |
| `AddressView` | an address shown as its lines, with an optional note under it (where it came from); a dash when empty (primitive) |
| `StatCard` | a count with its label (dashboard / health); with `onOpen` the whole card is a button that opens the list behind the count (primitive) |
| `IconPopover`, `TipButton` | primitives under ToolbarPopover and RefreshControl: an icon button that opens a Radix popover (tooltip, badge), and a button whose name is its tooltip |
| `requestOpen(basePath, id, tab?)` | asks the list at `basePath` to open record `id` in its sheet, on `tab` when given (fetched by `get` when the client has it) — a Task Inbox link; `requestView(resource, { name, state })` opens a list with a view made on the spot (a dashboard card's filters, under its name) (resource) |
| `ListPage` `create` | the standard New: toolbar button (permission-gated), the form in the standard Sheet, `done(created)` closes, refreshes and opens the record (pattern) |
| `Button`, `Input`, `Label`, `Badge`, `Card…`, `FormField`, `Pagination`, `Skeleton…` | `@uniops/shell`, re-exported (primitives) |
| `EmptyState`, `ErrorState(message)`, `ErrorLine` | primitives; `ErrorMessage(error)`, `ErrorView(error)` turn an error into text by `BusinessError` code (patterns); `businessErrorOf`, `errorText` (resource) |

## The guardrails (`@uniops/base-ui/eslint`)

One ESLint preset carries the rules every app's own code is held to (from the first module's `eslint.config.js`,
made generic). Each rule group is its own rule (`guardrails/raw-tables`, …), so a report names its group.

| Group | What it stops |
|---|---|
| SHELL | importing `@uniops/shell` outside the app shell (components come from base-ui) |
| BUSINESS, LIBRARY_LAYERS | only for a UI library kept inside an app (`library` option): business imports, and layers importing the wrong way |
| DATES | `new Date(…)` and `toLocale…()` by hand (use the date cells and formatters) |
| RAW_CONTROLS | raw `<select>`, `<textarea>`, typed `<input>`, and a `//` line inside JSX |
| RAW_TABLES, RAW_FORMS, RAW_SHEETS | raw tables, `<form>`, `<Sheet>` (LocalTable…, SchemaForm…, RecordSheet / FormSheet) |
| ROW_AND_PROMPT | `stopPropagation` in table cells, `window.confirm / alert / prompt` |
| EDIT_VERSION | a form sending the record's latest version instead of `versionOf(edit)` |
| DIRECT_REFETCH | `refetch()` (use useRefresh) |
| AD_HOC_MESSAGES | `aria-live`, `role="status" / "alert"` (use useNotices or Callout) |
| RAW_HEADINGS | raw `h2` / `h3` (use Section) |
| FIXED_WIDTHS | a fixed wide width or grid track at phone size |
| LIST_CELLS | a date cell written by hand in a column (use `col.date` / `col.datetime`) |
| RAW_LAYOUT | flex / grid / gap / text utilities on raw elements (use Stack, Cluster, Columns, AutoGrid, Text) |
| NO_TOAST_IMPORT, NO_RAW_OPEN_IMPORT, NO_RAW_SHEET_IMPORT, NO_RAW_QUERY_IMPORT, NO_RAW_ERROR_VIEW_IMPORT, NO_RAW_DIALOG_IMPORT | `useToast`, `requestOpen`, `Sheet`, react-query's `useQuery`…, `ErrorView`, `Dialog` |
| MAX_LINES | a page or feature file over 200 lines of code |

Which files carry which groups:
- **features**: every group above except the library-only ones;
- **pages** (route-level): the lighter set, without DATES, LIST_CELLS, AD_HOC_MESSAGES and RAW_HEADINGS;
- **shell** (the frame, `main.tsx`): may import `@uniops/shell` and react-query, but renders no raw control;
- **every other file**: the import groups SHELL, NO_TOAST, NO_RAW_SHEET, NO_RAW_OPEN, plus RAW_CONTROLS;
- **tests of pages and features**: the import groups only.

An app turns the preset on in its `eslint.config.js` (the demo's is the example):

```js
import { guardrails } from '@uniops/base-ui/eslint'
export default defineConfig([
  /* js, typescript-eslint, react-hooks, react-refresh */,
  ...guardrails({ shell: ['src/main.tsx', 'src/App.tsx'], pages: ['src/pages/**'], features: ['src/features/**'] }),
])
```

An exception is never a blanket "off". `exemptions: [{ files, groups, why }]` turns the named groups off for the named
files only. The reason is required, and two exemptions on one file add up. `eslint/guardrails.test.ts` proves every
group both ways (a planted violation is reported, the library's way is clean).

**Plan:** the demo is the first user. Every other module opts in later, one at a time, starting as warnings. The first
module keeps its own `eslint.config.js` until it moves onto base-ui.

## Serving the page (`@uniops/base-ui/serving`)

`pageHeaders()` / `contentSecurityPolicy({ frameAncestors, connect, dev })`: the page's Content-Security-Policy
(review #4). Only the page's own origin may frame it, plus the origins named in `frameAncestors`. Scripts may come
from its own origin only. `dev: true` is for the dev server only: it allows the React refresh inline script and hot
reload's websocket. Options take origins only.

```ts
// vite.config.ts
import { pageHeaders } from '@uniops/base-ui/serving'
server: { headers: pageHeaders({ dev: true }) }, preview: { headers: pageHeaders() },
```

A server that cannot import it, such as nginx, writes the same string on every location that serves the page. The
app's own test keeps the two equal, as `demo/web/src/serving.test.ts` does.

### In production (nginx)

`serving/nginx/` ships with the package. `serving/nginx.test.ts` keeps it equal to `contentSecurityPolicy()`.

- `page-headers.conf`: the policy with no dev allowance (no inline script, no `ws:`), HSTS for this host,
  `nosniff` and `Referrer-Policy: same-origin`.
- `proxied-headers.conf`: HSTS only, for what nginx passes to the api (`/api/`, `/auth/`, `/idp/`). The api sets its own
  policy and referrer where it needs them. A second `Referrer-Policy` from nginx would override the api's.
- `example.conf`: a server block to copy. Fill in the `<...>` parts.

To use them:

1. Include `page-headers.conf` in every location that answers with the page (`= /index.html`, `/`, `= /auth/failed`)
   and in `/assets/`. Include `proxied-headers.conf` in each api location.
2. Put the include in each location, not once at the server level. nginx drops the server's `add_header` lines in any
   location that adds a header of its own, such as `Cache-Control`.
3. If a portal frames the module, change only `frame-ancestors`, to what `contentSecurityPolicy({ frameAncestors })`
   gives. Keep a test in the module that compares its conf with that string.
4. Never use `Referrer-Policy: no-referrer` on the page. A browser then posts the sign-in form with `Origin: null`, and
   the sign-in refuses every browser, while curl still passes (12-17).
5. If an edge (a load balancer or another nginx) sits in front, send these headers from one place only.

**Check the page in a real browser after any change to these headers.** Sign in, sign out, open a record and a file,
and look at the console: a CSP violation is reported there. A curl check, or a test reading the conf, shows which
headers are sent, but not what a browser refuses.

**An app that uses this policy must import a `z.config({ jitless: true })` module first in its entry**, as
`demo/web/src/zodJitless.ts` is imported first in `demo/web/src/main.tsx`. The policy allows no eval. Without that
module, zod calls `new Function()` once to check whether it may compile its schemas, and the browser reports a CSP
violation on every page. The checks give the same results without it.

## Third-party dependencies

Declared in `sales/package.json` only: `@radix-ui/react-dialog`, `@radix-ui/react-popover`, `@radix-ui/react-tabs`, `@radix-ui/react-toast`, `@tanstack/react-table`, `@tanstack/react-query`, `react-hook-form`, `zod` (with a small resolver of its own in `patterns/zodResolver.ts` — `@hookform/resolvers` breaks `npm ci`), `lucide-react`, `clsx`, `tailwind-merge`, and `@uniops/shell`.

## Build facts

The folder sits inside `src/`, so `tsconfig.app.json` (typecheck), Vite (build, `@/platform-ui` alias) and Tailwind's source scanning cover it with no extra configuration. `tools/check-scope.sh` confirms three things:

- a deliberate type error placed here is reported by `tsc`, which guards against the TS5101 "diagnostics skipped" trap;
- the library's classes appear in the built CSS;
- the import rule passes.

## Tests

`*.test.ts(x)` next to the code: `npm test` (vitest, jsdom).

## List columns

A list column says what it holds: `const col = columnsOf<OrderRead>()`, then `col.date('order_date', 'Ordered')`, `col.money('total', 'Total', { currency: 'currency' })`, `col.countdown(...)`, `col.relative(...)`, `col.status(...)`, `col.number(...)`, `col.bool(...)`, `col.tags(...)`, `col.reference(...)`, `col.tracking(...)`, `col.duration(...)`, `col.file(...)`, `col.text(...)`. A kind of value then looks the same in every list; a column with a look of its own stays a plain `ColumnDef`. ESLint refuses a hand-made date cell in a feature. Countdown and relative cells share one clock (`useNow`).

## Choosing and searching

`MultiSelect` shows what is chosen as tags in the box, and the box is the search for the list below it, which offers what is not chosen yet; the search panel always uses it. `MultiChoice` is the same in forms; `display="checkboxes"` keeps every choice in view. A search form puts `submitOnEnter` on `onKeyDownCapture`: while a list is open, or text waits to be added, Enter chooses; after that Enter confirms and searches. An input that owns its Enter carries `CHOOSING`.
