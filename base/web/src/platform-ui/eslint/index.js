// The base's guardrails for an app's own code, as one ESLint flat-config preset (from the first module's
// eslint.config.js, made generic). An app turns it on with one import:
//
//   import { guardrails } from '@uniops/base-ui/eslint'
//   export default defineConfig([...yourBase, ...guardrails({ shell: [...], features: [...], pages: [...] })])
//
// Every rule group below has a name; a file group the app names gets the groups its kind carries. An exception is
// never a blanket "off": `exemptions` lifts named groups from named files, with the reason written next to it.
// Flat config replaces (never merges) a rule's options in a later block, so each file group gets ONE complete list.

import { builtinRules } from 'eslint/use-at-your-own-risk'

/** The core rules the groups run as come from ESLint's unstable entry (use-at-your-own-risk): an ESLint upgrade that
 *  moves or renames one must fail loudly here, never leave the groups silently without a rule. */
export function checkCoreRules(rules) {
  const missing = ['no-restricted-syntax', 'no-restricted-imports', 'max-lines'].filter((r) => typeof rules?.get?.(r)?.create !== 'function')
  if (missing.length) throw new Error(`guardrails: ESLint's builtinRules no longer has ${missing.join(', ')}: the preset cannot run its groups (check the ESLint version)`)
}
checkCoreRules(builtinRules)

// ── rule groups ──────────────────────────────────────────────────────────────

/** Every group, built for the import name of the UI library (`ui`). */
function groupsFor(ui) {
  // Pages show dates, times and amounts through the library's cells and formatters, never by hand: one format
  // everywhere, and a date-only value never goes through `new Date("YYYY-MM-DD")`, which loses a day west of Greenwich.
  const DATES = [
    { selector: 'CallExpression[callee.property.name=/^toLocale(String|DateString|TimeString)$/]',
      message: `Use DateTimeCell / DateCell / MoneyCell or formatDateTime / formatDate / formatTime / formatMoney from ${ui}.` },
    { selector: "NewExpression[callee.name='Date']",
      message: `Use the date cells and formatters from ${ui} (Date.now() for "now").` },
  ]
  // Form controls come from the primitives (Select, Checkbox, CheckboxList, NumberInput, DateInput, DateTimeInput,
  // Textarea, Autocomplete…): pages never render a raw one (user 2026-10-30).
  const TYPES = '/^(checkbox|radio|date|datetime-local|number|file)$/'
  const RAW_CONTROLS = [
    // A // line between JSX tags is not a comment: it renders as text (2026-11-27, the app showed one above every page).
    { selector: String.raw`JSXText[value=/(^|\n)\s*\/\/ /]`, message: 'A // line inside JSX renders as text: use {/* … */} or put the comment above the JSX.' },
    { selector: "JSXOpeningElement[name.name='select']", message: `Use Select (or CheckboxList) from ${ui}, not a raw <select>.` },
    { selector: "JSXOpeningElement[name.name='textarea']", message: `Use Textarea from ${ui}, not a raw <textarea>.` },
    { selector: `JSXOpeningElement[name.name=/^(input|Input)$/] > JSXAttribute[name.name='type'][value.value=${TYPES}]`,
      message: `Use Checkbox, NumberInput, DateInput, DateTimeInput or FilePicker from ${ui} for this input type.` },
    { selector: "JSXOpeningElement[name.name=/^(input|Input)$/] > JSXAttribute[name.name='type'][value.type='JSXExpressionContainer']",
      message: `A computed input type hides which control this is: use the matching primitive from ${ui}.` },
  ]
  // Tables come from the library: LocalTable (rows in memory), EditableTable (edited in place), DiffTable (side by
  // side), ListPage / QueryTable (server lists), never hand-made (user 2026-11-02).
  const RAW_TABLES = [
    { selector: 'JSXOpeningElement[name.name=/^(table|thead|tbody|tfoot|tr|td|th)$/]',
      message: `Use LocalTable, EditableTable or DiffTable from ${ui} (ListPage for a server list), not a raw table element.` },
  ]
  // Forms come from the library: SchemaForm (a record's fields) or MasterDetailForm (fields + lines), in a Sheet or a
  // Dialog (user 2026-11-02). The placement half cannot be seen by ESLint across components: it is in the README.
  const RAW_FORMS = [
    { selector: "JSXOpeningElement[name.name='form']", message: `Use SchemaForm or MasterDetailForm from ${ui} (in a Sheet or Dialog), not a raw <form>.` },
  ]
  // A record's detail is a RecordSheet (one detail frame: header, facts, actions, tabs); a settings form a FormSheet.
  const RAW_SHEETS = [
    { selector: "JSXOpeningElement[name.name='Sheet']", message: `A record detail is a RecordSheet (a form: FormSheet) from ${ui}, not a raw Sheet.` },
  ]
  // A table opens a row only for a click not meant for something in the cell (clickOpensRow), and a question is
  // asked in the app's dialog (ask / ConfirmAction), 2026-11-10.
  const ROW_AND_PROMPT = [
    { selector: "CallExpression[callee.property.name='stopPropagation']", message: 'A table never opens the row for a click on a button, link or popover in a cell (clickOpensRow): no stopPropagation needed.' },
    { selector: "CallExpression[callee.object.name='window'][callee.property.name=/^(confirm|alert|prompt)$/]", message: `Ask in the app dialog: ask() or ConfirmAction from ${ui}, not window.confirm / alert / prompt.` },
    { selector: "CallExpression[callee.type='Identifier'][callee.name=/^(confirm|alert|prompt)$/]", message: `Ask in the app dialog: ask() or ConfirmAction from ${ui}.` },
  ]
  // A form that edits a record sends the version its content was read with (versionOf(edit)), never the record's
  // latest: the server would take old content with a new version, over someone else's change (2026-11-25).
  const EDIT_VERSION = [
    { selector: "JSXAttribute[name.name='onSubmit'] MemberExpression[property.name='version'][object.name!='edit']",
      message: "Send versionOf(edit): the version this form started from, not the record's latest (give the form `version`)." },
  ]
  // A refresh the person sees goes through useRefresh (the busy time, what changed, the highlight), 2026-11-03.
  const DIRECT_REFETCH = [
    { selector: "CallExpression[callee.property.name='refetch']", message: `Refresh through useRefresh (and RefreshControl) from ${ui}, not refetch().` },
  ]
  // What happened is said through useNotices (the list's or the sheet's status row); a standing fact is a Callout.
  const AD_HOC_MESSAGES = [
    { selector: "JSXAttribute[name.name='aria-live']", message: `Say it with useNotices (the status row) from ${ui}, not an aria-live element.` },
    { selector: "JSXAttribute[name.name='role'][value.value=/^(status|alert)$/]", message: `Say it with useNotices (the status row), or show a standing fact with Callout, from ${ui}, not role="status" / role="alert".` },
  ]
  // A titled block is a Section (a card, or `plain`): no h2 / h3 of a page's own.
  const RAW_HEADINGS = [
    { selector: 'JSXOpeningElement[name.name=/^h[23]$/]', message: `Use Section from ${ui}, not a raw heading.` },
  ]
  // Responsive (2026-11-13): no fixed wide width or grid track at phone size; wide from a breakpoint is fine.
  const FIXED_WIDTH = String.raw`/(^|\s)(min-w|w)-\[((1[2-9]|[2-9]\d)rem|([2-9]\d\d|\d{4,})px)\]|(^|\s)grid-cols-\[\d/`
  const FIXED_WIDTH_MESSAGE = `No fixed wide width or grid track at phone size: prefix it (sm:…) or use AutoGrid / Cluster / DetailList from ${ui}.`
  const FIXED_WIDTHS = [
    { selector: `JSXAttribute[name.name='className'][value.value=${FIXED_WIDTH}]`, message: FIXED_WIDTH_MESSAGE },
    { selector: `JSXAttribute[name.name='className'] Literal[value=${FIXED_WIDTH}]`, message: FIXED_WIDTH_MESSAGE },
    { selector: `JSXAttribute[name.name='className'] TemplateElement[value.raw=${FIXED_WIDTH}]`, message: FIXED_WIDTH_MESSAGE },
  ]
  // A list column names what it holds (columnsOf), so a date looks the same in every list.
  const LIST_CELLS = [
    { selector: "Property[key.name='cell'] > ArrowFunctionExpression > JSXElement > JSXOpeningElement[name.name=/^(DateCell|DateTimeCell)$/]",
      message: `Declare the column with col.date / col.datetime from columnsOf() in ${ui}.` },
  ]
  // Layout and the look of text come from the primitives (2026-11-18): Stack / Cluster / Columns / AutoGrid and Text.
  // A raw element may still carry other utilities (margin, width, border); never these.
  const LAYOUT_TEXT = '\\b(flex|inline-flex|grid|gap-[\\w.]+|text-(xs|sm|base|neutral-\\d+|danger-\\d+|warning-\\d+|success-\\d+|primary-\\d+)|font-(medium|semibold)|tabular-nums|break-(all|words)|whitespace-nowrap|line-clamp-\\d|truncate)\\b'
  const LAYOUT_MESSAGE = `Lay out with Stack / Cluster / Columns / AutoGrid and style text with Text (tone, size, weight, nums, wrap) from ${ui}.`
  const RAW_LAYOUT = [
    { selector: `JSXOpeningElement[name.name=/^[a-z]/] > JSXAttribute[name.name='className'] TemplateElement[value.raw=/${LAYOUT_TEXT}/]`, message: LAYOUT_MESSAGE },
    { selector: `JSXOpeningElement[name.name=/^[a-z]/] > JSXAttribute[name.name='className'] Literal[value=/${LAYOUT_TEXT}/]`, message: LAYOUT_MESSAGE },
  ]

  return {
    // no-restricted-syntax groups
    DATES: { kind: 'syntax', items: DATES },
    RAW_CONTROLS: { kind: 'syntax', items: RAW_CONTROLS },
    RAW_TABLES: { kind: 'syntax', items: RAW_TABLES },
    RAW_FORMS: { kind: 'syntax', items: RAW_FORMS },
    RAW_SHEETS: { kind: 'syntax', items: RAW_SHEETS },
    ROW_AND_PROMPT: { kind: 'syntax', items: ROW_AND_PROMPT },
    EDIT_VERSION: { kind: 'syntax', items: EDIT_VERSION },
    DIRECT_REFETCH: { kind: 'syntax', items: DIRECT_REFETCH },
    AD_HOC_MESSAGES: { kind: 'syntax', items: AD_HOC_MESSAGES },
    RAW_HEADINGS: { kind: 'syntax', items: RAW_HEADINGS },
    FIXED_WIDTHS: { kind: 'syntax', items: FIXED_WIDTHS },
    LIST_CELLS: { kind: 'syntax', items: LIST_CELLS },
    RAW_LAYOUT: { kind: 'syntax', items: RAW_LAYOUT },
    // no-restricted-imports groups: a pattern or a path
    // Every component comes from the library (its primitives re-export @uniops/shell); only the app shell wires the
    // shell's tabs and routes.
    SHELL: { kind: 'pattern', items: [{ group: ['@uniops/shell', '@uniops/shell/*'], message: `Import components from '${ui}' (its primitives re-export @uniops/shell).` }] },
    // Toasts are gone from pages: a result is said in the status row, where it stays in the session's history.
    NO_TOAST_IMPORT: { kind: 'path', items: [{ name: ui, importNames: ['useToast'], message: `Say it with useNotices (the status row) from ${ui}, not a toast.` }],
      patterns: [{ group: [`${ui}/primitives/toastContext`], message: `Say it with useNotices (the status row) from ${ui}, not a toast.` }] },
    // Going to another record or list (2026-11-10): useOpenRecord / useOpenView / useGoTo close the sheet they are
    // called from and ask about unsaved input; requestOpen + navigate by hand did neither.
    NO_RAW_OPEN_IMPORT: { kind: 'path', items: [{ name: ui, importNames: ['requestOpen', 'requestView'],
      message: `Use useOpenRecord / useOpenView / useGoTo from ${ui} (they close this sheet and ask about unsaved input).` }] },
    NO_RAW_SHEET_IMPORT: { kind: 'path', items: [{ name: ui, importNames: ['Sheet'], message: `A record detail is a RecordSheet (a form: FormSheet) from ${ui}, not a raw Sheet.` }] },
    // Pages act and read one way (2026-11-18): an action through ActionButton / ConfirmAction / useAction; a read
    // through useRecord / useRecordList / useLookup, shown with QueryState.
    NO_RAW_QUERY_IMPORT: { kind: 'path', items: [{ name: '@tanstack/react-query', importNames: ['useQuery', 'useQueries', 'useMutation', 'useInfiniteQuery', 'useSuspenseQuery'],
      message: `Act with ActionButton / ConfirmAction / useAction, read with useRecord / useRecordList / useLookup from ${ui}.` }] },
    NO_RAW_ERROR_VIEW_IMPORT: { kind: 'path', items: [{ name: ui, importNames: ['ErrorView'],
      message: `Show a read's loading and error with QueryState from ${ui} (or errors in the status row, the read hooks' default).` }] },
    // A dialog with a form or buttons is a FormDialog (its errors inside it); a question is a ConfirmAction.
    NO_RAW_DIALOG_IMPORT: { kind: 'path', items: [{ name: ui, importNames: ['Dialog'],
      message: `A dialog is a FormDialog (a form or buttons, errors inside it) or a ConfirmAction (a question) from ${ui}.` }] },
    // A page file stays readable (2026-11-18): at most 200 lines of code; a longer one is split by what it holds.
    MAX_LINES: { kind: 'max-lines', items: [] },
  }
}

/** The groups each kind of file carries (the first module's sets, kept). */
const SRC_WIDE_IMPORTS = ['SHELL', 'NO_TOAST_IMPORT', 'NO_RAW_SHEET_IMPORT', 'NO_RAW_OPEN_IMPORT']
const SCREEN_IMPORTS = [...SRC_WIDE_IMPORTS, 'NO_RAW_QUERY_IMPORT', 'NO_RAW_ERROR_VIEW_IMPORT', 'NO_RAW_DIALOG_IMPORT']
export const KINDS = {
  /** Route-level pages: the lighter set (dates, list cells, messages and headings are the features' business). */
  pages: [...SCREEN_IMPORTS, 'MAX_LINES', 'RAW_CONTROLS', 'FIXED_WIDTHS', 'RAW_TABLES', 'RAW_FORMS', 'RAW_SHEETS', 'DIRECT_REFETCH', 'EDIT_VERSION', 'ROW_AND_PROMPT', 'RAW_LAYOUT'],
  /** Features: everything. */
  features: [...SCREEN_IMPORTS, 'MAX_LINES', 'RAW_CONTROLS', 'FIXED_WIDTHS', 'DATES', 'LIST_CELLS', 'RAW_TABLES', 'RAW_FORMS', 'RAW_SHEETS', 'DIRECT_REFETCH', 'EDIT_VERSION', 'AD_HOC_MESSAGES', 'RAW_HEADINGS', 'ROW_AND_PROMPT', 'RAW_LAYOUT'],
  /** Every other file of the app (not the shell, not the library): imports through the library, no raw controls. */
  other: [...SRC_WIDE_IMPORTS, 'RAW_CONTROLS'],
}

/** The names of every group, BUSINESS and LIBRARY_LAYERS included (those two apply to an in-app library only). */
export const GROUP_NAMES = [...Object.keys(groupsFor('x')), 'BUSINESS', 'LIBRARY_LAYERS']

const TSX = (globs) => globs.map((g) => (g.endsWith('/**') ? `${g}/*.{ts,tsx}` : g))
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Each group is its own rule (`guardrails/raw-tables`…): ESLint's own no-restricted-syntax / no-restricted-imports /
 *  max-lines under one name per group. So a later block never replaces another group's list, an exemption is just
 *  "this rule off here", and two exemptions on one file add up. */
export const ruleId = (group) => `guardrails/${group.toLowerCase().replace(/_/g, '-')}`
const CORE = { syntax: 'no-restricted-syntax', path: 'no-restricted-imports', pattern: 'no-restricted-imports', 'max-lines': 'max-lines' }
const plugin = {
  meta: { name: 'uniops-guardrails' },
  rules: Object.fromEntries(Object.entries(groupsFor('x')).map(([n, g]) => [ruleId(n).slice('guardrails/'.length), builtinRules.get(CORE[g.kind])])
    .concat([['business', builtinRules.get('no-restricted-imports')], ['library-layers', builtinRules.get('no-restricted-imports')]])),
}

/** One group's rule setting. */
function settingOf(G, name) {
  const g = G[name]
  if (g.kind === 'syntax') return ['error', ...g.items]
  if (g.kind === 'max-lines') return ['error', { max: 200, skipBlankLines: true, skipComments: true }]
  return ['error', { paths: g.kind === 'path' ? g.items : [], patterns: [...(g.kind === 'pattern' ? g.items : []), ...(g.patterns ?? [])] }]
}
const rulesOf = (names, G) => Object.fromEntries(names.map((n) => [ruleId(n), settingOf(G, n)]))

/**
 * The guardrails as flat-config blocks.
 * @param {object} o
 * @param {string} [o.ui] the UI library's import name ('@uniops/base-ui'; an app with the library inside: '@/platform-ui')
 * @param {string[]} [o.src] every file of the app (['src/**'])
 * @param {string[]} [o.shell] the app shell: may import @uniops/shell and react-query (main.tsx, the frame)
 * @param {string[]} [o.features] feature folders: every group
 * @param {string[]} [o.pages] route-level page folders: the lighter set
 * @param {string[]} [o.tests] test files: the screen rules do not apply to them
 * @param {{dir: string, alias: string}} [o.library] a UI library kept inside the app (dir 'src/platform-ui', alias
 *   '@/platform-ui'): it never imports business code (BUSINESS), and its layers import one way (LIBRARY_LAYERS)
 * @param {{files: string[], groups: string[], why: string}[]} [o.exemptions] named groups off for named files
 */
export function guardrails(o = {}) {
  const ui = o.ui ?? '@uniops/base-ui'
  const G = groupsFor(ui)
  const src = TSX(o.src ?? ['src/**'])
  const shell = TSX(o.shell ?? [])
  const features = TSX(o.features ?? [])
  const pages = TSX(o.pages ?? [])
  const tests = o.tests ?? ['**/*.test.{ts,tsx}']
  const lib = o.library ? TSX([`${o.library.dir}/**`]) : []

  for (const e of o.exemptions ?? []) {
    const unknown = e.groups.filter((g) => !GROUP_NAMES.includes(g))
    if (unknown.length) throw new Error(`guardrails: unknown group(s) ${unknown.join(', ')}`)
    if (!e.why || !e.why.trim()) throw new Error(`guardrails: an exemption needs its reason (${e.files.join(', ')})`)
  }

  const blocks = [{ name: 'guardrails/plugin', plugins: { guardrails: plugin } }]

  // An in-app library: one-way dependency (it never imports business code through the alias), and its layers.
  if (o.library) {
    const { dir, alias } = o.library
    const root = alias.slice(0, alias.indexOf('/') + 1)  // '@/'
    const business = ['error', { patterns: [{ regex: `^${escape(root)}(?!${escape(alias.slice(root.length))}(/|$))`, message: `${dir} must not import business code.` }] }]
    // Outside the primitives the library renders no raw control either (the primitives are where they live), and
    // only the primitives re-export the shell.
    const outside = { 'guardrails/business': business, [ruleId('RAW_CONTROLS')]: settingOf(G, 'RAW_CONTROLS') }
    blocks.push(
      { name: 'guardrails/library/primitives', files: [`${dir}/primitives/**/*.{ts,tsx}`], rules: { 'guardrails/business': business,
        'guardrails/library-layers': ['error', {
          patterns: [{ regex: `^(\\.\\./(patterns|resource)|${escape(alias)}/(patterns|resource))(/|$)`,
            message: 'primitives are visual only: they import primitives, lib and @uniops/shell, never patterns or resource.' }],
          paths: [{ name: '@tanstack/react-query', message: 'primitives are visual only: no API or query code.' }] }] } },
      { name: 'guardrails/library/resource', files: [`${dir}/resource/**/*.{ts,tsx}`], rules: { ...outside, ...rulesOf(['SHELL'], G),
        'guardrails/library-layers': ['error', { patterns: [{ regex: `^(\\.\\./(patterns|primitives)|${escape(alias)}/(patterns|primitives))(/|$)`,
          message: 'resource is the API layer: it imports resource and lib only.' }] }] } },
      { name: 'guardrails/library/patterns', files: [`${dir}/patterns/**/*.{ts,tsx}`], rules: { ...outside, ...rulesOf(['SHELL'], G) } },
      // The base's identity screens (Users / Roles): built from patterns and primitives like a page, never on the shell.
      { name: 'guardrails/library/identity', files: [`${dir}/identity/**/*.{ts,tsx}`], rules: { ...outside, ...rulesOf(['SHELL'], G) } },
      // The rule and workflow components (components.md): the same as the identity screens.
      { name: 'guardrails/library/criteria', files: [`${dir}/criteria/**/*.{ts,tsx}`], rules: { ...outside, ...rulesOf(['SHELL'], G) } },
      { name: 'guardrails/library/root', files: [`${dir}/*.{ts,tsx}`, `${dir}/lib/**/*.{ts,tsx}`], rules: outside },
    )
  }

  // Every other file of the app. The shell is exempt from the imports (it wires the shell's tabs and routes) but not
  // from the raw controls.
  blocks.push({ name: 'guardrails/app', files: src, ignores: [...lib, ...shell, ...features, ...pages], rules: rulesOf(KINDS.other, G) })
  if (shell.length) blocks.push({ name: 'guardrails/shell', files: shell, rules: rulesOf(['RAW_CONTROLS'], G) })

  // Pages and features; their tests keep the import rules of any app file, not the screen rules.
  const importsOnly = KINDS.other.filter((n) => G[n].kind !== 'syntax')
  const screenTests = (globs) => globs.filter((g) => g.endsWith('*.{ts,tsx}')).map((g) => g.replace(/\*\.\{ts,tsx\}$/, '*.test.{ts,tsx}'))
  for (const [kind, globs] of [['pages', pages], ['features', features]]) {
    if (!globs.length) continue
    blocks.push({ name: `guardrails/${kind}`, files: globs, ignores: tests, rules: rulesOf(KINDS[kind], G) })
    const t = screenTests(globs)
    if (t.length) blocks.push({ name: `guardrails/${kind}/tests`, files: t, rules: rulesOf(importsOnly, G) })
  }

  // Exemptions last: the named groups off for the named files (a test too, when it is named).
  for (const e of o.exemptions ?? []) {
    blocks.push({ name: `guardrails/exemption: ${e.why}`, files: TSX(e.files),
      rules: Object.fromEntries(e.groups.map((g) => [g === 'BUSINESS' ? 'guardrails/business' : g === 'LIBRARY_LAYERS' ? 'guardrails/library-layers' : ruleId(g), 'off'])) })
  }
  return blocks
}
