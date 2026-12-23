#!/usr/bin/env node
/**
 * Shared-rule guard (ISS-0338): rules every module follows, so a new module
 * does not repeat a bug that was already fixed in another one.
 *
 *   node scripts/rules-guard.mjs     check: exit 1 on any hit
 *
 * Unlike ui-guard (a ratchet that lets old counts stay), these are hard rules:
 * the code is clean today, so any hit fails. The rule names are the ones
 * proposed for EPMS.md §3.20 UI Conventions (UI-BTN-001 there is the busy
 * button rule, so the button-type rule is UI-BTN-002).
 *
 *   UI-DLG-001  No browser confirm() / alert() / prompt(). Ask and tell in the
 *               page: useConfirmDialog / ConfirmDialog / ActionMessage from
 *               @uniops/shell. (ISS-0339)
 *   UI-BTN-002  Every <Button> / <button> written inside a <form> states its
 *               type. Without one it is a submit button: a click (or Enter in
 *               a field) saves, submits or cancels by accident. (ISS-0325,
 *               ISS-0326, ISS-0331, ISS-0335, ISS-0336)
 *               Also further down (08/12, 09/12): a component used inside a
 *               form may not draw a button without a type, itself or through
 *               the components it uses (at any depth), and a component that
 *               hands its props to a button (IconButton) needs a type where
 *               it is used. Components are found through the file they are
 *               imported from, so two components with one name are not mixed
 *               up. (ISS-0345)
 *   UI-DLG-002  A dialog or drawer closes on Escape (the Shell default). Only
 *               the forms and steps listed in ESCAPE_OFF may turn it off.
 *               (ISS-0345, Cassie 09/12)
 *   UI-DLG-003  A window that keeps Escape off (a form) does not close on a
 *               backdrop click either: no closeOnBackdrop on it, as the Shell
 *               Modal default. (ISS-0348, Cassie 09/12)
 *   UI-BTN-003  A button never draws its own spinner: <Button loading={busy}
 *               icon={<Icon />}> shows the spinner in place of the icon and
 *               blocks a second click (UI-BTN-001). (ISS-0350)
 *   UI-DLG-004  A window's closing row of buttons (Cancel / Save …) sits in
 *               the Shell Modal / Drawer footer, not at the end of the body,
 *               so every window has the same fixed button bar. (ISS-0350)
 *   UI-LDG-001  A module draws no spinner of its own: a page or panel shows
 *               the Shell LoadingState / Spinner, a button its loading state;
 *               no lucide Loader icon is imported in a module. (ISS-0350)
 *   UI-PAG-001  A list pages through the Shell Pagination: no module
 *               component named …Pager / …Pagination. (ISS-0350)
 *   UI-ERR-001  An error becomes text through errorText from @uniops/shell:
 *               no module helper of its own whose body is
 *               `err instanceof …Error ? err.message : fallback`. (ISS-0350)
 *   UI-ERR-002  A server `detail` becomes text through detailText from
 *               @uniops/shell: no module copy that turns a FastAPI 422 list
 *               into text, no `new Error(x.detail ?? …)` that shows a list
 *               as "[object Object]", and no JSON.stringify of a detail (raw
 *               JSON on screen). (ISS-0407, ISS-0420 B4, ISS-0452)
 *   UI-TAB-001  A route title never contains a route parameter (an id: "PR
 *               d5e31cef", "Visit visits"): an id-keyed tab is titled
 *               loadingTitle('<kind>') and the page names it with
 *               docTabTitle() once the number is known. Only the readable
 *               business keys in READABLE_TITLE_PARAMS may appear. (EPMS.md
 *               UI-TAB-001, UI-USER-001, ISS-0452)
 *   TASK-001    A backend task's document_number is a readable reference,
 *               never (a part of) an id: no `document_number=str(x.id)[:8]`.
 *               (ISS-0452)
 *   UI-BTN-004  A button or one-line field takes its height from the Shell
 *               size (xs / sm / md …): no h-[…px] / min-h-[…px] on a Button,
 *               IconButton, Select, Input or SearchInput. (ISS-0350; MRP's
 *               44 px included, Cassie 09/12)
 *   UI-MSG-001  The result of an action stays on the page, next to the
 *               action, until the user closes it: ActionMessage /
 *               useActionMessages from @uniops/shell. No pop-up (toast) of a
 *               module's own (no component or hook named …Toast / useToasts),
 *               and no result that clears itself with a timer
 *               (setTimeout(() => setSaved(false), …)). No exceptions.
 *               (ISS-0350 point 10, ISS-0354, Cassie 09/12)
 *   UI-SHL-001  What the Shell defines is not defined again in a module
 *               (Cassie 08/12): no module component that wraps the Shell
 *               Modal / Drawer / Overlay and passes its children through (one
 *               wrapper fixed Escape and the footer for every window it
 *               showed, ISS-0347), and no module component, constant or helper
 *               with the name of one the Shell exports, except the reviewed
 *               ones in SAME_NAME. (ISS-0347, ISS-0350)
 *   UI-TBL-003  A table header takes its look from the Shell (08/12): no
 *               className on a <Tr> inside <THead>, and a <THead> repeats none
 *               of what the Shell THead / Th set (sticky, top-0, z-10,
 *               background, text) and gets no class from a variable. (ISS-0337,
 *               ISS-0343)
 *   UI-HDR-001  A detail page (…Detail.tsx / …DetailPage.tsx) draws its header
 *               with DetailHeader / DocAction from @uniops/shell, not its own
 *               <h1>. (ISS-0340)
 *   UI-BTN-005  An icon-only button is the Shell <IconButton label="…">, which
 *               shows its label as hover text; no <Button> with only an icon in
 *               it. (ISS-0441, Cassie 18/12)
 *   UI-BTN-006  A disabled Shell <Button> / <DocAction> says why with
 *               disabledReason (text under the button), not with a title that
 *               depends on the state: a disabled Shell button takes no pointer
 *               events, so its title never shows. (ISS-0452 E)
 *   UI-TXT-001  Text users read is in American spelling (Cassie, ISS-0455 B5):
 *               color, center, finalize, authorize, analyze, behavior, license,
 *               gray … — not colour, centre, finalise, authorise. Checks JSX text
 *               and one-line strings with a space in them (labels, sentences);
 *               a one-word string is a key (cost_centre, 'centre') and is left.
 *               "Acknowledgement" is accepted (both are US spellings).
 *   UI-ROW-001  A button in the pinned actions cell of a list (<Td pin="end">)
 *               is <RowAction> (icon + text) or <IconButton>, never a <Button>
 *               or a text link of the page's own. (ISS-0441, Cassie 18/12)
 *   UI-TTL-001  A page title is <PageTitle> from @uniops/shell, so it has one
 *               size in every module: no own <h1>, and no text size put on a
 *               <PageTitle>. (ISS-0443, Cassie 21/12)
 *   UI-TAB-002  A create / edit form tab asks before it is closed with
 *               unsaved changes: every route in a module's src/app/routes.tsx
 *               whose path has a new / edit / create / book segment (or
 *               edit-…) sets `guardUnsaved: true` in its tab spec. (PORTAL.md
 *               UI-TAB-002, ISS-0392)
 *   UI-DATE-004 Dates and times on screen come from the Shell date helpers
 *               (packages/shell/src/lib/date.ts: formatDate / formatDateTime /
 *               formatWhen / formatTimeRange / formatDuration / formatAgo /
 *               formatWeekday / plantDaysSince / addDaysISO / todayISO), and
 *               a time field is the Shell <TimeInput> (24-hour, ISS-0448,
 *               Cassie 23/12). In a module: no toLocaleDateString /
 *               toLocaleTimeString / Intl.DateTimeFormat, no toLocaleString
 *               with date options, no toISOString().slice(…) used as a date,
 *               no <input type="time">, and no own timeAgo / relativeAge /
 *               daysSince / hoursAgo. The PRD-allowed exceptions (month-only
 *               labels, UI-DATE-002) are listed in DATE_ALLOWED.
 *   NUM-001     A backend service issues document numbers only through
 *               uniops_numbering.next_number (packages/numbering): no own
 *               numbering module, every next-number function calls it, and
 *               no number is put together by hand (`pr_number = f"PR-…"`).
 *               (ISS-0328, ISS-0332, ISS-0333, ISS-0334)
 *
 * The ui-guard metric 'thead-row-bg' (baseline 0) checks part of UI-TBL-003
 * too; this guard checks all of it.
 *
 * Limits: the checks read source text. A component reached through a
 * re-export (an index file) is matched by name when the name is unique, and
 * skipped when it is not; a number built in two steps (prefix in one
 * variable, counter in another) is not seen. The Shell form-keys guard still
 * stops Enter.
 */
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { join, relative, resolve, dirname, basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { apps } from './ui-guard.mjs'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')

/** Known, reviewed exceptions: `file` or `file:function`, with the reason. */
export const EXCEPTIONS = {
  // MRP outlook / MPS run numbers are a timestamp (FCV-/MPS-YYYYMM-MMDDHH, -N
  // on a same-hour clash), the business owner's design, not a counter. Left
  // to the administrator (Portal admin file, ISS-0338).
  'mrp-api/app/services/numbering.py': 'MRP timestamp numbers (owner design)',
  'mrp-api/app/services/numbering.py:next_timestamped_no': 'MRP timestamp numbers (owner design)',
  'mrp-api/app/api/v1/mps.py:_next_run_no': 'MRP timestamp numbers (owner design)',
  // Numbers put together by hand that are not issued here (08/12):
  'finance-api/app/services/nc_sync.py:jv_number=JV-': 'NC import keeps the voucher number NC gave',
  'finance-api/app/crud/gl.py:source_doc_number=OPEN-': 'label of the opening entry (one per date), not a counter',
  'finance-api/app/crud/gl.py:source_doc_number=CLOSE-': 'label of the year-end close (one per year), not a counter',
  // Page titles (21/12):
  'portal/src/pages/ForcePasswordChangePage.tsx:<h1': 'heading of the small sign-in card, not a page title',
  // Table headers (08/12):
  'finance/src/pages/finance/BudgetActualBreakdown.tsx:Tr=border-b-2 bg-white/95 text-sm font-semibold text-fg backdrop-blur':
    'the totals row, kept in the sticky header on purpose (white, bold)',
}

/** UI-DATE-004 (ISS-0448): the short allow-list, `file:what`, with the reason.
 *  An entry that no longer matches anything fails (remove it). */
export const DATE_ALLOWED = {
  // Month-only labels are not affected by UI-DATE-002 ("December 2026").
  'epms/src/pages/dashboard/ApClerkDashboard.tsx:toLocaleString': 'month-only dashboard label (UI-DATE-002)',
  'epms/src/pages/dashboard/FinanceBpDashboard.tsx:toLocaleString': 'month-only dashboard label (UI-DATE-002)',
  'epms/src/pages/dashboard/PaymentOfficerDashboard.tsx:toLocaleString': 'month-only dashboard label (UI-DATE-002)',
  'epms/src/pages/dashboard/WarehouseDashboard.tsx:toLocaleString': 'month-only dashboard label (UI-DATE-002)',
  // Not a date: the UTC offset next to each zone in the Time Zone picker.
  'portal/src/pages/admin/AdminPanel.tsx:Intl.DateTimeFormat': 'zone offset label ("GMT-5") in Company Settings, not a date',
}

/** UI-DLG-002 (09/12, Cassie): a dialog or drawer closes on Escape, as the
 *  Shell does by default. Only a window where Escape would throw away what
 *  was typed (a form) or break a step in progress may turn it off. The files
 *  below are those, with how many windows in each; any other closeOnEscape=
 *  {false} fails, and so does a count that went down (lower it here). */
export const ESCAPE_OFF = {
  // booking
  'booking/src/pages/admin/RoomFormModal.tsx': 1,
  'booking/src/pages/admin/RoomImportModal.tsx': 1,
  'booking/src/pages/admin/RoomsAdminPage.tsx': 1,
  // epms
  'epms/src/components/agreements/DepositPanel.tsx': 2, // Create Deposit PA, Record Deposit Refund (ISS-0348)
  'epms/src/components/dashboard/ReturnRejectDialog.tsx': 1,
  'epms/src/components/layout/Header.tsx': 1,
  'epms/src/pages/admin/AdminPanel.tsx': 1,
  'epms/src/pages/agreements/AgreementDetailPage.tsx': 1,
  'epms/src/pages/budget/BudgetCatalogPage.tsx': 2, // New/Edit L1, New/Edit Account
  'epms/src/pages/budget/BudgetPlanEditPage.tsx': 1,
  'epms/src/pages/budget/BudgetPlanListPage.tsx': 1,
  'epms/src/pages/freight/CarriersTab.tsx': 1, // Add/Edit Carrier
  'epms/src/pages/freight/ShipmentsTab.tsx': 1, // New/Edit Shipment
  'epms/src/pages/invoices/AssignMatchDialog.tsx': 1,
  'epms/src/pages/invoices/CourierInvoiceReview.tsx': 2, // courier step (reading, check): a step in progress
  'epms/src/pages/invoices/InvoiceListPage.tsx': 2,
  'epms/src/pages/invoices/PdfSplitPanel.tsx': 1, // handles Escape itself (closes the page view)
  'epms/src/pages/invoices/UnmatchDialog.tsx': 1,
  'epms/src/pages/pa/PaDetailPage.tsx': 2,
  'epms/src/pages/po/PoDetailPage.tsx': 2,
  'epms/src/pages/pr/PrDetailPage.tsx': 1,
  'epms/src/pages/vendorcredits/CreditDetailDrawer.tsx': 1,
  'epms/src/pages/vendorcredits/ManualCreditModal.tsx': 1,
  'epms/src/pages/vendorcredits/VendorCreditsPage.tsx': 1,
  'epms/src/pages/vendors/ErpVendorImportDrawer.tsx': 1,
  'epms/src/pages/vendors/VendorsPage.tsx': 1,
  // finance
  'finance/src/components/remittance/RemittanceDialog.tsx': 1,
  'finance/src/pages/finance/AccountBalancePage.tsx': 1,
  'finance/src/pages/finance/AccountsReceivablePage.tsx': 2, // New AR invoice, Record receipt
  'finance/src/pages/finance/ApDuplicateInvoicesPage.tsx': 1,
  'finance/src/pages/finance/ApLedgerHealthPage.tsx': 2, // + supplier detail: bills ticked for Dismiss (ISS-0348)
  'finance/src/pages/finance/BankSettingsPage.tsx': 1,
  'finance/src/pages/finance/BankStatementCsvPage.tsx': 2, // Import statement, New/Edit bank account (Match: Escape on)
  'finance/src/pages/finance/CoaConfigPage.tsx': 1,
  'finance/src/pages/finance/GeneralLedgerPage.tsx': 2, // Post opening balance, Year-end close (Ledger: Escape on)
  'finance/src/pages/finance/NcSyncModal.tsx': 1,
  'finance/src/pages/finance/PaymentBatchPage.tsx': 2, // batch detail: credits, bank, remittance; Reverse reason (ISS-0348)
  'finance/src/pages/finance/TaxSettingsPage.tsx': 1,
  // mrp
  'mrp/src/pages/capacity/RuleDrawer.tsx': 1,
  'mrp/src/pages/capacity/WeekExceptionsSection.tsx': 1,
  'mrp/src/pages/forecast/AddIntentProductModal.tsx': 1,
  'mrp/src/pages/forecast/BindIntentModal.tsx': 1,
  'mrp/src/pages/forecast/GenerateOutlookModal.tsx': 1,
  'mrp/src/pages/mps/AdjustDrawer.tsx': 1,
  'mrp/src/pages/mps/WeekDrawer.tsx': 1,
  'mrp/src/pages/supply/SupplyParametersPage.tsx': 1,
  'mrp/src/pages/supply/SupplyRowDrawer.tsx': 1,
  // oa
  'oa/src/components/ProcessPaymentModal.tsx': 1,
  'oa/src/components/ui/ActionModal.tsx': 1,
  // portal
  'portal/src/components/layout/TopHeader.tsx': 1,
  'portal/src/pages/admin/AdminPanel.tsx': 3,
  'portal/src/pages/admin/data-maintenance/RecordEditForm.tsx': 1,
  'portal/src/pages/admin/UnitsOfMeasure.tsx': 1,
  'portal/src/pages/mdm/staff/StaffList.tsx': 1,
  // vms
  'vms/src/components/CheckOutConfirm.tsx': 1,
  'vms/src/components/EditVisitModal.tsx': 1,
  'vms/src/components/HealthDeclForm.tsx': 1,
  'vms/src/pages/admin/ZonesPage.tsx': 1,
  'vms/src/pages/VisitDetailPage.tsx': 2,
}

/** UI-SHL-001: module definitions that share a name with a Shell export and
 *  were reviewed. Kept on purpose: a module menu built on the Shell Sidebar,
 *  and money helpers that call the Shell format but also take strings
 *  (Decimal from the API) or a compact form. The rest are the leftovers of
 *  ISS-0350 point 5: replace them with the Shell one, then remove the line
 *  (a line that no longer matches fails). */
const KEEP_SIDEBAR = 'the module menu, built on the Shell Sidebar'
const KEEP_MONEY = 'money helper over the Shell formatMoney (takes strings / compact)'
// ISS-0350 point 5 leftovers (09/12): the Shell part cannot draw these yet.
const INLINE_FIGURE = 'a figure inside a line of text or a list row, not a card: the Shell Stat does not fit (Cassie 09/12)'
const NO_TEST = 'Budget Breakdown window: not changed until it can be tested (Cassie 09/12)'
export const SAME_NAME = {
  'booking/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'epms/src/components/layout/Sidebar.tsx:Sidebar': KEEP_SIDEBAR,
  'finance/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'inventory/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'mrp/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'oa/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'vms/src/components/layout/AppLayout.tsx:Sidebar': KEEP_SIDEBAR,
  'epms/src/lib/utils.ts:formatAmount': KEEP_MONEY,
  'finance/src/lib/utils.ts:formatAmount': KEEP_MONEY,
  'inventory/src/lib/utils.ts:formatAmount': KEEP_MONEY,
  'inventory/src/lib/number.ts:formatMoney': 'Decimal strings formatted without a float, Shell currency prefix',
  'oa/src/lib/utils.ts:formatAmount': KEEP_MONEY,
  'portal/src/lib/utils.ts:formatAmount': KEEP_MONEY,
  'epms/src/pages/budget/BreakdownMatrixModal.tsx:Section': NO_TEST,
  'epms/src/pages/gr/ReceivingReportPage.tsx:Stat': INLINE_FIGURE,
  'mrp/src/pages/bom/SyncSection.tsx:Stat': INLINE_FIGURE,
}

/** Every value name the Shell exports (index.ts, following export * and
 *  export { } from). Type-only exports are left out. */
export function shellExportNames(root = ROOT) {
  const names = new Set()
  const seen = new Set()
  const visit = (file) => {
    if (seen.has(file)) return
    seen.add(file)
    const src = strip(readFileSync(file, 'utf8'))
    const res = (spec) => {
      for (const e of ['.ts', '.tsx', '/index.ts', '/index.tsx']) {
        const p = join(dirname(file), spec + e)
        if (existsSync(p)) return p
      }
      return null
    }
    for (const m of src.matchAll(/export\s*\*\s*from\s*['"]([^'"]+)['"]/g)) { const p = res(m[1]); if (p) visit(p) }
    for (const m of src.matchAll(/export\s*\{([^}]*)\}/g)) {
      for (const part of m[1].split(',')) {
        const p = part.trim()
        if (!p || /^type\s/.test(p)) continue
        const [orig, alias] = p.split(/\s+as\s+/)
        names.add((alias ?? orig).trim())
      }
    }
    for (const m of src.matchAll(/export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)/g)) names.add(m[1])
  }
  visit(join(root, 'packages/shell/src/index.ts'))
  return names
}

// Top-level definitions: function name( / const name = (any case).
const TOP_DEF = /^(?:export[ \t]+)?(?:default[ \t]+)?(?:function[ \t]+([A-Za-z_$][\w$]*)|const[ \t]+([A-Za-z_$][\w$]*)\b)/gm

/** UI-SHL-001 hits in one module source: { line, text, fn } (fn = name for
 *  SAME_NAME). `names` = shellExportNames(). */
export function shellCopyHits(src, names) {
  const out = []
  for (const m of src.matchAll(TOP_DEF)) {
    const n = m[1] || m[2]
    if (names.has(n)) out.push({ line: lineOf(src, m.index), text: `${n} is defined here, but the Shell has one: use it from @uniops/shell`, fn: n })
  }
  const overlays = [...importsOf(src)]
    .filter(([, v]) => v.spec === '@uniops/shell' && /^(?:Modal|Drawer|Overlay)$/.test(v.name))
    .map(([local]) => local)
  if (overlays.length) {
    const defs = [...src.matchAll(COMPONENT)]
    defs.forEach((d, k) => {
      const body = src.slice(d.index, k + 1 < defs.length ? defs[k + 1].index : src.length)
      if (overlays.some((o) => new RegExp(String.raw`<${o}\b`).test(body)) && /\{\s*(?:props\.)?children\s*\}/.test(body)) {
        out.push({ line: lineOf(src, d.index), text: `${d[1] || d[2]} wraps the Shell window and passes its children: use the Shell Modal / Drawer directly, set Escape and footer per window` })
      }
    })
  }
  return out
}

/** UI-BTN-003 hits in one source: a <Button> whose content draws Loader2. */
export function spinnerHits(src) {
  const out = []
  for (const m of src.matchAll(new RegExp(String.raw`<Button\b${TAG}>`, 'g'))) {
    if (m[0].endsWith('/>')) continue
    const start = m.index + m[0].length
    const end = src.indexOf('</Button>', start)
    if (end < 0) continue
    const inner = src.slice(start, end)
    if (/<Loader2\b/.test(inner) && !/<Button\b/.test(inner)) {
      out.push({ line: lineOf(src, m.index), text: 'the button draws its own spinner: use loading={…} with icon={…}' })
    }
  }
  return out
}

/** UI-LDG-001 hits in one source: a lucide Loader icon imported in a module. */
export function loaderHits(src) {
  const out = []
  for (const m of src.matchAll(/import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*['"]lucide-react['"]/g)) {
    if (/\b(?:Loader2|Loader|LoaderCircle|LoaderPinwheel|Loader2Icon|LoaderIcon)\b/.test(m[1])) {
      out.push({ line: lineOf(src, m.index), text: 'draws its own spinner: use the Shell LoadingState / Spinner, or Button loading' })
    }
  }
  return out
}

/** UI-PAG-001 hits in one source: a pager component of the module's own.
 *  (A Prev / Next written inline is not seen: page buttons of a PDF viewer
 *  look the same.) */
export function pagerHits(src) {
  const out = []
  for (const m of src.matchAll(COMPONENT)) {
    const name = m[1] || m[2]
    if (/(?:Pager|Pagination)$/.test(name)) out.push({ line: lineOf(src, m.index), text: `own pager "${name}": use the Shell Pagination` })
  }
  return out
}

/** UI-ERR-001 hits in one source: a helper that turns an error into text. */
const ERR_HELPER = /(?:function[ \t]+([A-Za-z_$][\w$]*)[ \t]*\([^)]*\)[^{\n]*\{|const[ \t]+([A-Za-z_$][\w$]*)[ \t]*=[ \t]*\([^)]*\)[^=\n]*=>[ \t]*\{?)\s*(?:return[ \t]+)?\(?[ \t]*[A-Za-z_$][\w$]*[ \t]+instanceof[ \t]+\w*Error\b[^;\n?]*\?[ \t]*[A-Za-z_$][\w$]*\.message\b/g
export function errorHelperHits(src) {
  const out = []
  for (const m of src.matchAll(ERR_HELPER)) {
    out.push({ line: lineOf(src, m.index), text: `own error-to-text helper "${m[1] || m[2]}": use errorText from @uniops/shell` })
  }
  return out
}

/** UI-ERR-002 hits in one source: a server detail turned into text by hand. */
const RAW_DETAIL = /new[ \t]+Error\(\s*[\w$.]*\bdetail[ \t]*\?\?/g
const OWN_DETAIL = /Array\.isArray\(\s*(?:[\w$]+\.)*detail\s*\)[\s\S]{0,400}?\.msg\b/g
const JSON_DETAIL = /JSON\.stringify\(\s*(?:[\w$]+\??\.)*detail\b/g
export function detailHits(src) {
  const out = []
  for (const m of src.matchAll(JSON_DETAIL)) {
    out.push({ line: lineOf(src, m.index), text: 'server detail shown as JSON: use detailText from @uniops/shell' })
  }
  for (const m of src.matchAll(RAW_DETAIL)) {
    out.push({ line: lineOf(src, m.index), text: 'server detail put straight into an Error (a 422 list shows "[object Object]"): use detailText from @uniops/shell' })
  }
  for (const m of src.matchAll(OWN_DETAIL)) {
    out.push({ line: lineOf(src, m.index), text: 'own copy that turns a FastAPI 422 list into text: use detailText from @uniops/shell' })
  }
  return out
}

/** UI-MSG-001 hits in one source: a pop-up of the module's own, or a result
 *  that clears itself with a timer. `fn` is the state setter. */
const TOAST_DEF = /^(?:export[ \t]+)?(?:default[ \t]+)?(?:function[ \t]+(\w*Toasts?\w*|use\w*Toasts?)\b|const[ \t]+(\w*Toasts?\w*|use\w*Toasts?)[ \t]*(?::[^=\n]+)?=)/gm
const AUTO_CLEAR = /setTimeout\(\s*\(\)\s*=>\s*(set\w*(?:Toast|Banner|Msg|Message|Result|Error|Saved|Success|Notice|Flash|Done|Status)\w*)\(\s*(?:null|false|undefined|''|"")\s*\)/g
export function messageHits(src) {
  const out = []
  for (const m of src.matchAll(TOAST_DEF)) {
    out.push({ line: lineOf(src, m.index), text: `own pop-up message "${m[1] || m[2]}": show the result with ActionMessage / useActionMessages` })
  }
  for (const m of src.matchAll(AUTO_CLEAR)) {
    out.push({ line: lineOf(src, m.index), fn: m[1], text: `result cleared by a timer (${m[1]}): it stays until the user closes it` })
  }
  return out
}

/** UI-ROW-001 hits in one source: a page's own button in a pinned actions cell. */
export function rowActionHits(src) {
  const out = []
  for (const cell of src.matchAll(new RegExp(String.raw`<Td\b(?=${TAG}\bpin="end")${TAG}(?<!/)>[\s\S]*?</Td>`, 'g'))) {
    for (const b of cell[0].matchAll(/<(Button|Link)\b/g)) {
      out.push({ line: lineOf(src, cell.index + b.index), text: `<${b[1]}> in an actions cell: use <RowAction action="…">` })
    }
  }
  return out
}

/** UI-BTN-005 hits in one source: a <Button> that shows nothing but an icon. */
export function iconOnlyHits(src) {
  const out = []
  const icon = String.raw`<(?!CompactAmount\b)[A-Z]\w*\b${TAG}/>`
  const re = new RegExp(String.raw`<Button\b(${TAG})(?:/>|(?<!/)>\s*(?:${icon}|\{[^{}<>]*\?\s*${icon}\s*:\s*${icon}\s*\})\s*</Button>)`, 'g')
  for (const m of src.matchAll(re)) {
    if (/\bchildren=/.test(m[1])) continue
    out.push({ line: lineOf(src, m.index), text: 'icon-only <Button>: use <IconButton label="…" icon={…}>' })
  }
  for (const m of src.matchAll(new RegExp(String.raw`<Button\b${TAG}>`, 'g'))) {
    if (/\bsize="icon/.test(m[0])) out.push({ line: lineOf(src, m.index), text: '<Button size="icon…">: use <IconButton label="…" icon={…}>' })
  }
  return out
}

/** UI-BTN-006 hits in one source: a disabled Shell button whose reason is a
 *  conditional title (`disabled={x} title={x ? 'why' : …}`), which never shows. */
export function disabledTitleHits(src) {
  const out = []
  for (const m of src.matchAll(new RegExp(String.raw`<(?:Button|DocAction)\b(${TAG})>`, 'g'))) {
    const attrs = m[1]
    if (!/(?:^|\s)disabled(?=[\s=]|$)/.test(attrs)) continue
    if (/\btitle=\{[^{}]*\?/.test(attrs)) {
      out.push({ line: lineOf(src, m.index), text: 'reason in a title on a disabled button (never shown): use disabledReason="…"' })
    }
  }
  return out
}

/** UI-TXT-001: British spellings and their American form, in text users read. */
const BRITISH = new RegExp(String.raw`(?<![\w-])(?:colour(?:s|ed|ing)?|centres?|centred|(?:un)?finalis(?:e|ed|es|ing|ation)|(?:un)?authoris(?:e|ed|es|ing|ation)|organis(?:e|ed|es|ing|ation|ations|er|ers)|(?:un)?recognis(?:e|ed|es|ing)|customis(?:e|ed|es|ing|able|ation)|initialis(?:e|ed|es|ing|ation)|behaviours?|favour(?:s|ed|ite|ites)?|labour|licences?|catalogues?|analys(?:e|ed|ing)|prioritis(?:e|ed|es|ing|ation)|summaris(?:e|ed|es|ing)|normalis(?:e|ed|es|ing|ation)|utilis(?:e|ed|es|ing|ation)|apologis(?:e|es)|travell(?:ed|ing|er|ers)|modell(?:ed|ing)|cheques?|programmes?|honour(?:s|ed|ing)?|neighbour(?:s|ing|hood)?|grey(?:s|ed|ing)?|judgements?|aluminium|defence)(?![\w-])`, 'gi')
// Strings are read in order (so a closing quote never opens the next one);
// JSX text between tags too. Only text with a space counts: a one-word string
// is a key.
const USER_TEXT = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`|(?<=>)[^<>{}=;'"`]+(?=[<{])/g
export function spellingHits(src) {
  const out = []
  for (const m of src.matchAll(USER_TEXT)) {
    if (!/\s/.test(m[0].trim())) continue
    for (const b of m[0].matchAll(BRITISH)) {
      out.push({ line: lineOf(src, m.index), text: `British spelling "${b[0]}" in text users read: use the American spelling` })
    }
  }
  return out
}

/** UI-BTN-004 hits in one source: a fixed pixel height on a Shell button or one-line field. */
export function heightHits(src) {
  const out = []
  for (const m of src.matchAll(new RegExp(String.raw`<(?:Button|IconButton|Select|Input|SearchInput)\b${TAG}>`, 'g'))) {
    // h-[44px] and the Tailwind step h-11 (44px) are the same thing.
    if (/(?<![\w-])(?:min-)?h-(?:\[\d+px\]|11)(?![\w-])/.test(m[0])) {
      out.push({ line: lineOf(src, m.index), text: 'sets its own height: the Shell size sets it (size="sm" / "md" …)' })
    }
  }
  return out
}

/** UI-DLG-004 hits in one source: a Shell Modal / Drawer whose body ends with
 *  a row of buttons (a <div> laid out to the end holding <Button>s) instead of
 *  passing them as `footer`. Only the last thing in the body counts, so tool
 *  buttons in the middle (Add row, Upload) are fine. */
export function footerHits(src) {
  const out = []
  const names = [...importsOf(src)]
    .filter(([, v]) => v.spec === '@uniops/shell' && /^(?:Modal|Drawer)$/.test(v.name))
    .map(([local]) => local)
  for (const n of names) {
    for (const m of src.matchAll(new RegExp(String.raw`<${n}\b${TAG}>`, 'g'))) {
      if (m[0].endsWith('/>')) continue
      const open = new RegExp(String.raw`<${n}\b${TAG}>|</${n}>`, 'g')
      open.lastIndex = m.index + m[0].length
      let depth = 1, end = -1, x
      while ((x = open.exec(src))) {
        if (x[0].startsWith('</')) { if (--depth === 0) { end = x.index; break } }
        else if (!x[0].endsWith('/>')) depth++
      }
      if (end < 0) continue
      const body = src.slice(m.index + m[0].length, end)
      for (const r of body.matchAll(/<div\b[^>]*className=["{`][^>]*\bjustify-(?:end|between)\b[^>]*>((?:(?!<div\b)[\s\S])*?)<\/div>/g)) {
        if (!/<Button\b/.test(r[1])) continue
        // a warning box that offers its own action (Save anyway) is body content
        if (/\brole="alert"/.test(r[0].slice(0, r[0].indexOf('>') + 1))) continue
        // what follows the row: only closing tags, the page's dialogs and the
        // ends of conditionals → the row is the last thing in the window
        const tail = body.slice(r.index + r[0].length)
          .replace(/<\/(?:div|form|>)?>|<\/>/g, '')
          .replace(/\{\s*[\w.]+\.dialog\s*\}/g, '')
          .replace(/[\s)}]/g, '')
        if (!tail) out.push({ line: lineOf(src, m.index + m[0].length + r.index), text: `the window's last row of buttons is in the body: pass it as footer={…} of <${n}>` })
      }
    }
  }
  return out
}

/** UI-DLG-002 hits in one source, against the number of windows allowed. */
export function escapeHits(src, allowed = 0) {
  const at = [...src.matchAll(/closeOnEscape=\{false\}/g)].map((m) => lineOf(src, m.index))
  if (at.length > allowed) {
    return [{ rule: 'UI-DLG-002', line: at[allowed], text: `closeOnEscape={false} ${at.length}× (allowed ${allowed}): only a form or a step in progress may turn Escape off (ESCAPE_OFF)` }]
  }
  if (at.length < allowed) {
    return [{ rule: 'UI-DLG-002', line: 0, text: `ESCAPE_OFF allows ${allowed} but the file has ${at.length}: lower it` }]
  }
  return []
}

/** UI-DLG-003 hits in one source: a window keeping Escape off (a form) that
 *  still closes on a backdrop click. Needs TAG, so it is defined after it. */
export function backdropHits(src) {
  const hits = []
  for (const m of src.matchAll(new RegExp(String.raw`<[A-Z][\w.]*\b${TAG}>`, 'g'))) {
    if (/closeOnEscape=\{false\}/.test(m[0]) && /\bcloseOnBackdrop\b(?!=\{false\})/.test(m[0])) {
      hits.push({ rule: 'UI-DLG-003', line: lineOf(src, m.index), text: 'a form window (Escape off) closes on a backdrop click: remove closeOnBackdrop' })
    }
  }
  return hits
}

// One JSX opening tag: attribute text, with {…} values up to three levels deep
// (so the ">" of "=>" inside onClick={() => …} does not end the tag).
const TAG = String.raw`(?:[^<>{}]|\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})*`

export const RULES = {
  // confirm( / alert( / prompt( / window.confirm( … — not dlg.confirm(, not
  // prose such as "a Teams alert (for …)".
  'UI-DLG-001': /(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\(/g,
  'UI-BTN-002': new RegExp(String.raw`<(?:Button|button)\b${TAG}>`, 'g'),
  'UI-HDR-001': /<(?:h1|PageTitle)\b/g,
  'UI-TTL-001': /<h1\b|<PageTitle\b[^>]*\btext-(?:xs|sm|base|lg|\d?xl)\b/g,
  // def _next_number / next_jv_number / _next_batch_number / _next_run_no …
  'NUM-001': /^([ \t]*)(?:async[ \t]+)?def[ \t]+(_?(?:next|new|gen|generate|make|alloc|allocate)_\w*?(?:number|_no))[ \t]*\(/gm,
}

/** A number field given an f-string that starts with a code: jv_number=f"JV-…",
 *  "po_number": f"PO-…". Group 1 = field, group 2 = the code. */
const HAND_NUMBER = /\b([a-z_]*(?:number|_no))["']?\s*[=:]\s*f["']([A-Z]{2,}[-_]?)/g
/** document_number=str(visit.id)[:8] (ISS-0452: "Open bdfc7b5e" in task emails). */
const TASK_ID_NUMBER = /\bdocument_number\s*=\s*str\(\s*[\w.]*\bid\s*\)\s*\[/g

// Component definitions: function Name( / const Name = forwardRef(( …
const COMPONENT = /^(?:export[ \t]+)?(?:default[ \t]+)?(?:function[ \t]+([A-Z]\w*)[ \t]*[(<]|const[ \t]+([A-Z]\w*)[ \t]*(?::[^=\n]+)?=)/gm
const FORM = /<form\b[\s\S]*?<\/form>/g
const hasType = (tag) => /\btype\s*=/.test(tag)
/** Classes the Shell THead / Th already set: a page may not repeat them on a THead. */
const SHELL_HEAD = /^(?:sticky|top-0|z-10|bg-.*|text-.*|font-.*|border-.*|backdrop-.*|shadow.*)$/

/** UI-TBL-003 hits in one source: { line, text, fn } (fn = exception key part). */
export function headHits(src) {
  const out = []
  for (const head of src.matchAll(/<THead\b[\s\S]*?<\/THead>/g)) {
    const tag = head[0].match(new RegExp(String.raw`^<THead\b${TAG}>`))?.[0] ?? ''
    const line = lineOf(src, head.index)
    if (/className=\{/.test(tag)) out.push({ line, text: '<THead> gets its classes from a variable', fn: 'THead={}' })
    const cls = tag.match(/className="([^"]*)"/)?.[1].split(/\s+/).filter((c) => SHELL_HEAD.test(c)) ?? []
    if (cls.length) out.push({ line, text: `<THead> repeats Shell classes: ${cls.join(' ')}`, fn: `THead=${cls.join(' ')}` })
    const body = head[0].slice(tag.length)
    for (const tr of body.matchAll(new RegExp(String.raw`<Tr\b${TAG}>`, 'g'))) {
      const c = tr[0].match(/className=(?:"([^"]*)"|\{)/)
      if (!c) continue
      out.push({ line: lineOf(src, head.index + tag.length + tr.index), text: `header row with its own classes: ${c[1] ?? '{…}'}`, fn: `Tr=${c[1] ?? '{}'}` })
    }
  }
  return out
}

/** Imports of one source: local name → { spec, name } (name 'default' for a
 *  default import). Type-only imports and namespace imports are skipped. */
export function importsOf(src) {
  const out = new Map()
  for (const m of src.matchAll(/import\s+(?!type\b)([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/g)) {
    const clause = m[1].trim()
    const spec = m[2]
    const def = clause.match(/^([A-Za-z_$][\w$]*)\s*(?:,|$)/)
    if (def) out.set(def[1], { spec, name: 'default' })
    const named = clause.match(/\{([\s\S]*)\}/)
    if (named) {
      for (const part of named[1].split(',')) {
        const p = part.trim().replace(/^type\s+/, '')
        if (!p) continue
        const [orig, alias] = p.split(/\s+as\s+/)
        out.set((alias ?? orig).trim(), { spec, name: orig.trim() })
      }
    }
  }
  return out
}

/** The file an import points at, among the known sources (null: a package
 *  other than the Shell, or not found). '@/' is the module's own src folder. */
function resolveSpec(spec, from, known) {
  let base
  if (spec === '@uniops/shell') return 'SHELL'
  if (spec.startsWith('@/')) {
    const parts = from.split(/[\/]/)
    const i = parts.lastIndexOf('src')
    if (i < 0) return null
    base = join(parts.slice(0, i + 1).join('/'), spec.slice(2))
  } else if (spec.startsWith('.')) {
    base = join(dirname(from), spec)
  } else return null
  for (const ext of ['.tsx', '.ts', '/index.tsx', '/index.ts', '']) {
    const p = (base + ext).replace(/\\/g, '/')
    if (known.has(p)) return p
  }
  return null
}

/** What each component draws, followed through the components it uses (in
 *  the file it is imported from, not just by name):
 *    fixed  = it (or a component it uses, at any depth) draws a button
 *             without a type: a submit button wherever it lands;
 *    passes = it hands its props to a button (IconButton): then the caller
 *             must give the type.
 *  Buttons inside the component's own <form> are checked there already.
 *  Returns { lookup(file, name) → entry | undefined }, also usable as
 *  `.get(name)` (by name only, when the name is unique). */
export function componentButtons(sources) {
  const norm = (f) => f.replace(/\\/g, '/')
  const files = new Map(sources.map(([f, s]) => [norm(f), s]))
  const defs = new Map()     // key file#Name → { file, name, body }
  const byName = new Map()   // Name → [keys]
  const defaults = new Map() // file → Name of its default export
  const imports = new Map()  // file → importsOf
  for (const [file, src] of files) {
    imports.set(file, importsOf(src))
    const d = src.match(/export\s+default\s+(?:function\s+)?([A-Z]\w*)/)
    if (d) defaults.set(file, d[1])
    const list = [...src.matchAll(COMPONENT)].map((m) => ({ name: m[1] || m[2], i: m.index }))
    list.forEach((c, k) => {
      const body = src.slice(c.i, k + 1 < list.length ? list[k + 1].i : src.length).replace(FORM, blank)
      const key = `${file}#${c.name}`
      defs.set(key, { file, name: c.name, src, start: c.i, body })
      byName.set(c.name, [...(byName.get(c.name) ?? []), key])
    })
  }
  const keyFor = (file, name, own) => {
    if (defs.has(`${file}#${name}`)) return `${file}#${name}`
    const imp = (imports.get(file) ?? own)?.get(name)
    if (imp) {
      const target = resolveSpec(imp.spec, file, files)
      if (target === 'SHELL') {
        const shell = (byName.get(imp.name) ?? []).filter((k) => k.includes('packages/shell/'))
        return shell.length === 1 ? shell[0] : undefined
      }
      if (target) {
        const n = imp.name === 'default' ? defaults.get(target) : imp.name
        if (n && defs.has(`${target}#${n}`)) return `${target}#${n}`
      }
      if (target === null && !imp.spec.startsWith('.') && !imp.spec.startsWith('@/')) return undefined
    }
    // not found through the imports (a re-export, or a test): by name, if unique
    const all = byName.get(name) ?? []
    return all.length === 1 ? all[0] : undefined
  }
  const memo = new Map()
  const entryOf = (key, seen = new Set()) => {
    if (memo.has(key)) return memo.get(key)
    if (seen.has(key)) return { fixed: [], passes: false }
    seen.add(key)
    const d = defs.get(key)
    const entry = { fixed: [], passes: false }
    for (const b of d.body.matchAll(RULES['UI-BTN-002'])) {
      if (hasType(b[0])) continue
      if (/\{\s*\.\.\.\w+\s*\}/.test(b[0])) entry.passes = true
      else entry.fixed.push(`${rel(d.file)}:${lineOf(d.src, d.start + b.index)}`)
    }
    if (!entry.fixed.length) {
      for (const t of d.body.matchAll(new RegExp(String.raw`<([A-Z]\w*)\b${TAG}>`, 'g'))) {
        if (t[1] === 'Button' || t[1] === d.name) continue
        const k = keyFor(d.file, t[1])
        if (!k) continue
        const inner = entryOf(k, seen)
        if (inner.fixed.length) { entry.fixed.push(`through <${t[1]}>, ${inner.fixed[0].replace(/^through <[^>]+>, /, '')}`); break }
        if (inner.passes && !hasType(t[0])) { entry.fixed.push(`through <${t[1]}>, ${rel(defs.get(k).file)}`); break }
      }
    }
    memo.set(key, entry)
    return entry
  }
  return {
    lookup: (file, name, src) => { const k = keyFor(norm(file), name, src === undefined ? undefined : importsOf(src)); return k ? entryOf(k) : undefined },
    get: (name) => { const all = byName.get(name) ?? []; return all.length === 1 ? entryOf(all[0]) : undefined },
  }
}

function walk(dir, test, out = []) {
  if (!existsSync(dir)) return out
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '_retired' || name === 'dist' || name.startsWith('.')) continue
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, test, out)
    else if (test(name)) out.push(p)
  }
  return out
}

/** ui-guard's comment stripping, but a removed comment keeps its line breaks,
 *  so a hit reports the line it is really on. */
const blank = (s) => s.replace(/[^\n]/g, '')
export function strip(src) {
  return src
    .replace(/(^|[\s{(,;=])\/\*[\s\S]*?\*\//g, (m, p) => p + blank(m.slice(p.length)))
    .replace(/(^|[^:"'`\\])\/\/[^\n]*/g, '$1')
    .replace(/\{\s*\/\*[\s\S]*?\*\/\s*\}/g, blank)
}

const rel = (p) => relative(ROOT, p).split('\\').join('/')
const lineOf = (src, i) => src.slice(0, i).split('\n').length
const isTest = (name) => /\.(test|spec|stories)\.[jt]sx?$/.test(name)

/** Hits in one front-end source text (comments already stripped). */
export function frontendHits(src, file, components = new Map()) {
  const out = []
  const name = basename(file)
  for (const m of src.matchAll(RULES['UI-DLG-001'])) {
    out.push({ rule: 'UI-DLG-001', line: lineOf(src, m.index), text: m[0] })
  }
  if (!name.endsWith('.tsx')) return out
  for (const form of src.matchAll(FORM)) {
    for (const b of form[0].matchAll(RULES['UI-BTN-002'])) {
      if (!hasType(b[0])) {
        out.push({ rule: 'UI-BTN-002', line: lineOf(src, form.index + b.index), text: b[0].replace(/\s+/g, ' ').slice(0, 80) })
      }
    }
    for (const t of form[0].matchAll(new RegExp(String.raw`<([A-Z]\w*)\b${TAG}>`, 'g'))) {
      if (t[1] === 'Button') continue
      const c = components.lookup ? components.lookup(file, t[1], src) : components.get(t[1])
      if (!c) continue
      const line = lineOf(src, form.index + t.index)
      if (c.fixed.length) out.push({ rule: 'UI-BTN-002', line, text: `<${t[1]}> draws a button without a type (${c.fixed[0]})` })
      else if (c.passes && !hasType(t[0])) out.push({ rule: 'UI-BTN-002', line, text: `<${t[1]}> needs a type here (it hands its props to a button)` })
    }
  }
  for (const h of headHits(src)) out.push({ rule: 'UI-TBL-003', ...h })
  if (/Detail(?:Page)?\.tsx$/.test(name)) {
    for (const m of src.matchAll(RULES['UI-HDR-001'])) {
      out.push({ rule: 'UI-HDR-001', line: lineOf(src, m.index), text: m[0] })
    }
  } else if (!/packages[\\/]shell[\\/]/.test(file)) {
    for (const m of src.matchAll(RULES['UI-TTL-001'])) {
      const text = m[0].replace(/\s+/g, ' ')
      out.push({ rule: 'UI-TTL-001', line: lineOf(src, m.index), text, fn: text })
    }
  }
  return out
}

/** Hits in one backend Python file. */
export function backendHits(src, file) {
  const out = []
  if (/numbering/i.test(basename(file))) {
    out.push({ rule: 'NUM-001', line: 1, text: 'own numbering module' })
  }
  const lines = src.split('\n')
  for (const m of src.matchAll(RULES['NUM-001'])) {
    const indent = m[1].length
    const start = lineOf(src, m.index)
    // the function body: following lines indented deeper than the def
    let body = ''
    for (let i = start; i < lines.length; i++) {
      const l = lines[i]
      if (l.trim() && l.length - l.trimStart().length <= indent && !/^\s*[)\]]/.test(l)) break
      body += l + '\n'
    }
    if (!/\bnext_number\s*\(/.test(body)) {
      out.push({ rule: 'NUM-001', line: start, text: `def ${m[2]} does not call uniops_numbering.next_number`, fn: m[2] })
    }
  }
  for (const m of src.matchAll(TASK_ID_NUMBER)) {
    out.push({ rule: 'TASK-001', line: lineOf(src, m.index), text: 'task document_number made from an id: use a readable reference (the number, or a name and date)' })
  }
  for (const m of src.matchAll(HAND_NUMBER)) {
    const fn = `${m[1]}=${m[2]}`
    out.push({ rule: 'NUM-001', line: lineOf(src, m.index), text: `${m[1]} put together by hand (f"${m[2]}…"): use uniops_numbering.next_number`, fn })
  }
  return out
}

// UI-TAB-001 (ISS-0452): a route title is put together before the document is
// read, so a parameter in it is an id. A material code is the business key the
// user picked (Finance cost analysis, Inventory trace), not an id.
export const READABLE_TITLE_PARAMS = {
  material: 'a material code (the key users type and see), not an id',
}
const TITLE_FN = /\btitle:\s*\(\s*([A-Za-z_$][\w$]*)\s*\)\s*=>\s*(`[^`]*`|[^,}\n]+)/g
export function routeTitleHits(src) {
  const out = []
  for (const m of src.matchAll(TITLE_FN)) {
    const used = [...m[2].matchAll(new RegExp(String.raw`\b${m[1]}\.([A-Za-z_$][\w$]*)`, 'g'))].map((u) => u[1])
    for (const p of used) {
      if (READABLE_TITLE_PARAMS[p]) continue
      out.push({ rule: 'UI-TAB-001', line: lineOf(src, m.index), text: `route title uses the parameter "${p}": use loadingTitle('<kind>') and docTabTitle() in the page` })
    }
  }
  return out
}

// UI-TAB-002 (ISS-0392): a form route without guardUnsaved loses what was
// typed when its tab is closed. One route per line, as every routes.tsx has it.
const FORM_SEGMENT = /\/(?:new|create|book|edit(?:-[\w-]+)?)(?:\/|$)/
export function routeGuardHits(src) {
  const out = []
  src.split('\n').forEach((l, i) => {
    const m = l.match(/\bpath:\s*['"]([^'"]+)['"]/)
    if (!m || !/\btab:\s*\{/.test(l) || !FORM_SEGMENT.test(m[1])) return
    if (!/\bguardUnsaved:\s*true\b/.test(l)) {
      out.push({ rule: 'UI-TAB-002', line: i + 1, text: `form route ${m[1]} has no guardUnsaved: true (closing its tab would lose unsaved changes)` })
    }
  })
  return out
}

// UI-DATE-004 (ISS-0448): dates and times through the Shell date helpers.
const DATE_RULES = [
  [/\.toLocaleDateString\s*\(/g, 'toLocaleDateString', 'use formatDate / formatWeekday from @uniops/shell'],
  [/\.toLocaleTimeString\s*\(/g, 'toLocaleTimeString', 'use formatTime / formatWhen from @uniops/shell'],
  [/\bIntl\.DateTimeFormat\b/g, 'Intl.DateTimeFormat', 'use the Shell date helpers (plant time zone)'],
  // toLocaleString with date options (numbers keep theirs)
  [/\.toLocaleString\s*\([^)]*\{[^}]*\b(?:month|weekday|year|day|hour|minute|timeZone)\s*:/g, 'toLocaleString', 'use the Shell date helpers (plant time zone)'],
  [/\.toISOString\s*\(\s*\)\s*\.(?:slice|substring|substr|split)\s*\(/g, 'toISOString', 'the UTC date: use todayISO / isoDateInZone / addDaysISO from @uniops/shell'],
  [/<(?:Input|input)\b[^>]*\btype\s*=\s*(?:\{\s*)?['"]time['"]/g, 'type=time', "the browser's time field can be 12-hour: use <TimeInput> from @uniops/shell"],
  [/(?:\bfunction\s+|\b(?:const|let)\s+)(timeAgo|relativeAge|daysSince|hoursAgo)\b/g, 'helper', 'use formatAgo / plantDaysSince / elapsedMs from @uniops/shell'],
]
export function dateHits(src) {
  const out = []
  for (const [re, what, fix] of DATE_RULES) {
    for (const m of src.matchAll(re)) {
      out.push({ rule: 'UI-DATE-004', line: lineOf(src, m.index), text: `${what === 'helper' ? m[1] : what}: ${fix}`, fn: what === 'helper' ? m[1] : what })
    }
  }
  return out
}

export function check() {
  const hits = []
  const front = [...apps().map((a) => join(ROOT, a, 'src')), join(ROOT, 'packages/shell/src')]
  const sources = new Map()
  for (const dir of front) {
    for (const f of walk(dir, (n) => /\.tsx?$/.test(n) && !n.endsWith('.d.ts') && !isTest(n))) {
      sources.set(f, strip(readFileSync(f, 'utf8')))
    }
  }
  const components = componentButtons([...sources].filter(([f]) => f.endsWith('.tsx')))
  const shellNames = shellExportNames()
  const used = new Set()
  const usedSame = new Set()
  const usedDate = new Set()
  for (const [f, src] of sources) {
    for (const h of frontendHits(src, f, components)) {
      const key = h.fn ? `${rel(f)}:${h.fn}` : null
      if (key && EXCEPTIONS[key]) { used.add(key); continue }
      hits.push({ file: rel(f), ...h })
    }
    if (!rel(f).startsWith('packages/shell/')) {
      for (const h of dateHits(src)) {
        const key = `${rel(f)}:${h.fn}`
        if (DATE_ALLOWED[key]) { usedDate.add(key); continue }
        hits.push({ file: rel(f), ...h })
      }
      for (const h of escapeHits(src, ESCAPE_OFF[rel(f)] ?? 0)) hits.push({ file: rel(f), ...h })
      for (const h of backdropHits(src)) hits.push({ file: rel(f), ...h })
      if (f.endsWith('.tsx')) {
        for (const h of spinnerHits(src)) hits.push({ rule: 'UI-BTN-003', file: rel(f), ...h })
        for (const h of footerHits(src)) hits.push({ rule: 'UI-DLG-004', file: rel(f), ...h })
        for (const h of loaderHits(src)) hits.push({ rule: 'UI-LDG-001', file: rel(f), ...h })
        if (rel(f) !== 'epms/src/pages/admin/AdminPanel.tsx') { // no longer shown: its sections moved to Portal
          for (const h of iconOnlyHits(src)) hits.push({ rule: 'UI-BTN-005', file: rel(f), ...h })
          for (const h of disabledTitleHits(src)) hits.push({ rule: 'UI-BTN-006', file: rel(f), ...h })
          for (const h of rowActionHits(src)) hits.push({ rule: 'UI-ROW-001', file: rel(f), ...h })
        }
        for (const h of heightHits(src)) hits.push({ rule: 'UI-BTN-004', file: rel(f), ...h })
      }
      for (const h of pagerHits(src)) hits.push({ rule: 'UI-PAG-001', file: rel(f), ...h })
      for (const h of errorHelperHits(src)) hits.push({ rule: 'UI-ERR-001', file: rel(f), ...h })
      for (const h of detailHits(src)) hits.push({ rule: 'UI-ERR-002', file: rel(f), ...h })
      for (const h of messageHits(src)) hits.push({ rule: 'UI-MSG-001', file: rel(f), ...h })
      // verify.ts files are developer self-checks, not screens.
      if (!f.endsWith('verify.ts')) {
        for (const h of spellingHits(src)) hits.push({ rule: 'UI-TXT-001', file: rel(f), ...h })
      }
      for (const h of shellCopyHits(src, shellNames)) {
        const key = h.fn ? `${rel(f)}:${h.fn}` : null
        if (key && SAME_NAME[key]) { usedSame.add(key); continue }
        hits.push({ rule: 'UI-SHL-001', file: rel(f), ...h })
      }
    }
  }
  for (const app of apps()) {
    const f = join(ROOT, app, 'src/app/routes.tsx')
    if (!existsSync(f)) continue
    for (const h of routeGuardHits(readFileSync(f, 'utf8'))) hits.push({ file: rel(f), ...h })
    for (const h of routeTitleHits(readFileSync(f, 'utf8'))) hits.push({ file: rel(f), ...h })
  }
  for (const file of Object.keys(ESCAPE_OFF)) {
    if (![...sources.keys()].some((f) => rel(f) === file)) hits.push({ rule: 'UI-DLG-002', file, line: 0, text: 'file is gone: remove it from ESCAPE_OFF' })
  }
  const services = readdirSync(ROOT).filter((d) => d.endsWith('-api') && existsSync(join(ROOT, d, 'app')))
  for (const svc of services) {
    for (const f of walk(join(ROOT, svc, 'app'), (n) => n.endsWith('.py'))) {
      for (const h of backendHits(readFileSync(f, 'utf8'), f)) {
        const file = rel(f)
        const key = h.fn ? `${file}:${h.fn}` : file
        if (EXCEPTIONS[key]) { used.add(key); continue }
        hits.push({ file, ...h })
      }
    }
  }
  for (const key of Object.keys(DATE_ALLOWED)) {
    if (!usedDate.has(key)) hits.push({ rule: 'UI-DATE-004', file: key.split(':')[0], line: 0, text: `DATE_ALLOWED "${key}" no longer needed: remove it` })
  }
  for (const key of Object.keys(SAME_NAME)) {
    if (!usedSame.has(key)) hits.push({ rule: 'UI-SHL-001', file: key.split(':')[0], line: 0, text: `SAME_NAME "${key}" no longer needed: remove it` })
  }
  // An exception that no longer matches anything must be removed from the list.
  for (const key of Object.keys(EXCEPTIONS)) {
    if (!used.has(key)) hits.push({ rule: 'EXCEPTION', file: key.split(':')[0], line: 0, text: `exception "${key}" no longer needed: remove it from EXCEPTIONS` })
  }
  return hits
}

function main() {
  const hits = check()
  if (!hits.length) {
    console.log('rules-guard: OK (UI-DLG-001, UI-DLG-002, UI-DLG-003, UI-DLG-004, UI-SHL-001, UI-BTN-002, UI-BTN-003, UI-BTN-004, UI-BTN-005, UI-ROW-001, UI-LDG-001, UI-PAG-001, UI-ERR-001, UI-ERR-002, UI-MSG-001, UI-TBL-003, UI-HDR-001, UI-TTL-001, UI-TAB-001, UI-TAB-002, UI-DATE-004, NUM-001, TASK-001, UI-BTN-006, UI-TXT-001)')
    return 0
  }
  console.error('rules-guard: shared rules broken (see the header of scripts/rules-guard.mjs):\n')
  for (const h of hits) console.error(`  ${h.rule}  ${h.file}:${h.line}  ${h.text}`)
  return 1
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main())
}
