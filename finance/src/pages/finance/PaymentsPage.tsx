/**
 * Payments hub (Task 12) — the only place that shows every payment made,
 * single or batched, in one list. Payment Batches only shows payments that
 * went through a run; single payments (e.g. one-off cheques) were invisible
 * before this page. It is also the only place remittance advice can be sent
 * for a payment that was never part of a batch — batch remittance lives on
 * Payment Batches (Task 13).
 *
 * Read-only plus remittance: no voiding, no reversing here.
 *
 * The detail drawer is fed straight from the row already loaded by the list
 * query, not from `GET /payments/{id}` — that endpoint returns the raw
 * record without the `payee_name` / `remittance_status` enrichment the list
 * endpoint adds (see finance-api/app/api/v1/payments.py), so a claim payment
 * fetched individually would show a blank payee even though the list knew
 * the employee's name.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { Alert, Button, Checkbox, Input, MenuItem, Select, SortTh, TBody, THead, Table, Td, Th, Tr, deriveTabMeta, sortParams, useOptionalTabStoreApi, useSort, Badge, type BadgeTone, Card, ClampText, TableScroll, Pagination } from '@uniops/shell'
import { Download, Receipt, Send, X } from 'lucide-react'
import { financeRoutes } from '@/app/routes'
import { financeApi, financeDownload, isForbidden, mdmApi } from '@/lib/api'
import { paymentMethodLabel } from '@/lib/codeLabels'
import { sourceDocTypeLabel } from '@/lib/sourceDocType'
import { cn, formatAmount, formatDate } from '@/lib/utils'
import { PortalChromeLayout } from '@/components/layout/PortalChromeLayout'
import { RemittanceStatusBadge, type RemittanceStatus } from '@/components/remittance/RemittancePanel'
import { RemittanceDialog } from '@/components/remittance/RemittanceDialog'

/** GET /payments sort keys (finance-api crud/payment.PAYMENT_SORT). */
type PaymentSortKey = 'payment_date' | 'doc_number' | 'payee' | 'amount' | 'credit_applied'
  | 'bank_account' | 'source' | 'status' | 'remittance'

interface PaymentRow {
  id: string
  doc_kind: string | null
  doc_number: string | null
  payee_name: string | null
  payment_date: string
  payment_method: string
  reference: string | null
  /** Decimal-as-string. The NET cash that left the bank — a vendor credit may
   * have reduced it. Gross = Number(amount) + Number(credit_applied). */
  amount: string
  /** Decimal-as-string. Vendor credit netted off this payment; "0.00" when
   * none was (which is every payment before Phase B, and every expense-claim
   * payment). */
  credit_applied: string
  /** Which credit note(s) made up credit_applied — the vendor's own number
   * plus what THAT note contributed. A payment can net more than one; empty
   * whenever credit_applied is "0.00". */
  credit_notes: { vendor_credit_number: string; applied_amount: string }[]
  currency: string
  status: string
  batch_id: string | null
  /** Funding account label ("Operating CAD · …0128"), built by the list
   * endpoint from `bank_account_id`; null when the payment recorded no
   * funding account. This is what the table shows in the Method column's
   * old slot — see the header comment on that column. */
  bank_account_name: string | null
  /** Business-partner id for vendor payments; null for expense-claim payments.
   * The payee-identity key for the one-payee guard — stable across a vendor
   * rename, unlike the `payee_name` snapshot. */
  vendor_id: string | null
  /** 'sent' | 'not_sent' — always filled by the list endpoint. */
  remittance_status: string | null
}

interface SummaryRow { currency: string; count: number; total: string }

interface Filters {
  date_from: string
  date_to: string
  q: string
  currency: string
  payment_method: string
  // FIN-PAY-07 lists these three; the API already took them (ISS-0388).
  doc_kind: string
  status: string
  batch_id: string
  source: string
  remittance: string
  /** Business partner id — same field the backend's `PaymentFilters.vendor_id`
   * already accepts and `payment_crud.get_all` already honours; this page
   * simply hadn't had a picker to set it. */
  vendor_id: string
  /** Funding account id — likewise already honoured by
   * `PaymentFilters.bank_account_id` / `payment_crud._filtered`; the picker
   * below is what was missing. */
  bank_account_id: string
}

const EMPTY_FILTERS: Filters = {
  date_from: '', date_to: '', q: '',
  currency: '', payment_method: '', doc_kind: '', status: '', batch_id: '',
  source: '', remittance: '', vendor_id: '',
  bank_account_id: '',
}

/** payment_records.doc_kind values (finance-api app/models/payment.py). */
const DOC_KINDS = ['pa', 'pa_dir', 'expense_claim']
/** payment_records.status: pending | completed | cancelled (a reversal). */
const PAYMENT_STATUSES: [string, string][] = [
  ['completed', 'Completed'], ['pending', 'Pending'], ['cancelled', 'Cancelled'],
]

const PAGE_SIZE = 50
const CURRENCIES = ['CAD', 'USD', 'CNY', 'EUR']

interface VendorOption { id: string; name: string; code: string }

/** A row of `GET /finance/v1/bank/accounts` — banks AND credit cards, which
 * that table has held in one place since migration 0016. */
interface BankAccountOption {
  id: string
  name: string
  account_masked: string | null
  currency: string
  kind: string            // bank | credit_card
  is_active: boolean
}

/**
 * Deliberately mirrors the server's `_bank_label` (finance-api
 * app/api/v1/payments.py), which builds the label shown in the Bank Account
 * COLUMN — so a filter option and the rows it selects read identically. Keep
 * the two in step; if they drift, the operator picks "RBC USD · …6280 · Card"
 * from the dropdown and the matching rows appear to say something else.
 *
 * The inactive suffix has no server-side counterpart on purpose: it describes
 * the account today, which only matters while choosing one. Inactive accounts
 * stay in the list — they still fund historical payments, and dropping them
 * would make exactly those payments unfilterable.
 */
function bankLabel(a: BankAccountOption): string {
  let label = a.account_masked ? `${a.name} · …${a.account_masked}` : a.name
  if (a.kind === 'credit_card') label += ' · Card'
  if (!a.is_active) label += ' (inactive)'
  return label
}

function toQuery(f: object): string {
  const p = new URLSearchParams()
  Object.entries(f).forEach(([k, v]) => { if (v) p.set(k, String(v)) })
  return p.toString()
}

// "CA$1,234.00": currency before the number (ISS-0307).
function fmtMoney(v: string, ccy: string): string {
  return formatAmount(Number(v), ccy || 'CAD')
}

const PAYMENT_STATUS_TONE: Record<string, BadgeTone> = {
  pending: 'warning',
  completed: 'success',
  cancelled: 'outline',
}

/** Local badge for the payment lifecycle (pending/completed/cancelled),
 * following JvStatusBadge's convention (JvDetailModal.tsx) — there is no
 * shared `StatusBadge` in `@uniops/shell`. */
function PaymentStatusBadge({ status }: { status: string }) {
  return (
    <Badge variant={PAYMENT_STATUS_TONE[status] ?? 'neutral'} className="capitalize">
      {status}
    </Badge>
  )
}

/**
 * The list only ever reports the binary 'sent' / 'not_sent' for this column
 * (see `_remittance_status` in payments.py — a pure existence check on
 * notification history, not a sendability check). 'not_sent' must map to its
 * own distinct status, NOT 'ready': 'ready' in `RemittancePanel` means the
 * live preview confirmed the payee has an email / invoice number and can
 * actually be sent to (`readinessOf`'s `block_reasons.length === 0` branch).
 * A payment with no notification history reads identically whether its
 * payee is perfectly sendable or missing an email entirely — collapsing
 * that into 'ready' would tell the operator "nothing to fix" about exactly
 * the stuck rows this page exists to surface. Open the drawer for the real
 * answer.
 */
function remittanceColumnStatus(v: string | null): RemittanceStatus {
  return v === 'sent' ? 'sent' : 'not_sent'
}

/**
 * Vendor typeahead for the filter bar. Vendors can number in the hundreds,
 * so this hits `GET /mdm/v1/partners?role=supplier&search=...` (debounced,
 * same 300ms as the hub's own search box) rather than loading a giant
 * static `<select>`.
 *
 * The dropdown is `createPortal`ed to `document.body` and positioned
 * `fixed` off the trigger's own bounding rect (per this app's overlay
 * convention — a plain absolutely-positioned dropdown gets clipped by any
 * ancestor `overflow` and this filter bar sits inside several). Click-outside
 * excludes both the trigger and the portaled overlay via two refs, not just
 * one, since the overlay is not a DOM descendant of the trigger once
 * portaled.
 */
function VendorFilter({ vendorId, vendorName, onChange }: {
  vendorId: string
  vendorName: string
  onChange: (vendor: { id: string; name: string } | null) => void
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState(vendorName)
  const [debouncedQuery, setDebouncedQuery] = useState(vendorName)
  const [rect, setRect] = useState<{ top: number; left: number; width: number } | null>(null)
  const triggerRef = useRef<HTMLDivElement>(null)
  const overlayRef = useRef<HTMLDivElement>(null)

  // Keep the input text in sync when the selection is cleared/changed from
  // outside this component (e.g. the filter bar's own "All" reset), not just
  // in response to a pick made here.
  useEffect(() => { setQuery(vendorName) }, [vendorName])

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300)
    return () => clearTimeout(t)
  }, [query])

  const { data } = useQuery({
    queryKey: ['vendor-typeahead', debouncedQuery],
    queryFn: () => mdmApi.get<{ items: VendorOption[] }>(
      `/partners?role=supplier&search=${encodeURIComponent(debouncedQuery)}&page_size=50`),
    enabled: open,
  })
  const options = data?.items ?? []

  useEffect(() => {
    function onDocMouseDown(e: MouseEvent) {
      const target = e.target as Node
      if (triggerRef.current?.contains(target)) return
      if (overlayRef.current?.contains(target)) return
      setOpen(false)
    }
    document.addEventListener('mousedown', onDocMouseDown)
    return () => document.removeEventListener('mousedown', onDocMouseDown)
  }, [])

  function openDropdown() {
    const r = triggerRef.current?.getBoundingClientRect()
    if (r) setRect({ top: r.bottom + 4, left: r.left, width: Math.max(r.width, 240) })
    setOpen(true)
  }

  return (
    <div ref={triggerRef} className="relative">
      <Input
        value={query}
        placeholder="All vendors"
        className="block w-48 pr-6"
        onFocus={openDropdown}
        onChange={(e) => {
          setQuery(e.target.value)
          if (vendorId) onChange(null)
          openDropdown()
        }}
      />
      {/* Placed without a translate (ISS-0388): the Shell Button's pressed
          state sets its own translate, which dropped a -50% one and moved
          the X from under the pointer, so the click never landed. */}
      {vendorId && (
        <Button aria-label="Clear vendor filter" variant="subtle" size="icon-xs" type="button" title="Clear vendor filter"
                className="absolute right-1.5 top-1.5"
                onClick={() => { onChange(null); setQuery(''); setOpen(false) }}>
          <X className="h-3.5 w-3.5" />
        </Button>
      )}
      {open && createPortal(
        <div ref={overlayRef}
             style={{ position: 'fixed', top: rect?.top, left: rect?.left, width: rect?.width, zIndex: 60 }}
             className="max-h-64 overflow-y-auto rounded-lg border border-line bg-surface py-1 shadow-lg">
          {options.length === 0 && (
            <div className="px-3 py-2 text-xs text-fg-muted">No vendors found</div>
          )}
          {options.map((v) => (
            <MenuItem key={v.id} className="py-1.5"
                    onClick={() => { onChange({ id: v.id, name: v.name }); setQuery(v.name); setOpen(false) }}>
              {v.name} <span className="text-xs text-fg-muted">({v.code})</span>
            </MenuItem>
          ))}
        </div>,
        document.body,
      )}
    </div>
  )
}

export default function PaymentsPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  // Search text only, debounced: `filters.q` drives the input itself (so
  // typing feels instant) while `debouncedQ` drives the queries below, so a
  // fast typist doesn't re-run the list/summary query on every keystroke.
  // Page-reset-on-filter-change is unaffected — `setFilter` resets `page`
  // synchronously on every keystroke, same as any other filter, regardless
  // of when the debounced query actually fires.
  const [debouncedQ, setDebouncedQ] = useState(filters.q)
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(filters.q), 300)
    return () => clearTimeout(t)
  }, [filters.q])

  const [page, setPage] = useState(1)
  // Paged by the API, so sorted by the API; a new sort goes back to page 1.
  const [sort, onSort] = useSort<PaymentSortKey>(null, () => setPage(1))
  const [openRow, setOpenRow] = useState<PaymentRow | null>(null)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)

  // Display name for the selected vendor filter — `filters.vendor_id` alone
  // (what's actually sent to the server) has no name to show back in the
  // typeahead's input once selected.
  const [vendorName, setVendorName] = useState('')

  // Row multi-select for the "send one remittance for several payments"
  // action. Selection is page-scoped only: it is cleared whenever the
  // filtered set or the page changes (below), not carried across pages —
  // there is no cross-page persistence here, by design (see report).
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  // The ids the selection dialog is open for — captured once, at the moment
  // "Send remittance" is clicked, and independent of `selectedIds` from then
  // on. This deliberately does NOT read `selectedIds` live: a successful
  // send clears the table's checkboxes (below) so the operator returns to a
  // clean page, but the dialog must keep showing the SAME scope it was
  // opened with while it does — if it re-derived `paymentIds` from
  // `selectedIds` on every render, clearing the checkboxes mid-dialog would
  // shrink the scope to `[]` and the panel would flip to "no payees to
  // email" right under the send result it just produced. `null` = closed.
  const [selectionScopeIds, setSelectionScopeIds] = useState<string[] | null>(null)

  // The filters actually sent to the server: same as `filters`, except `q`
  // is the debounced value. Everything downstream (qs/list/summary/export)
  // reads this, never raw `filters`, so search stays debounced everywhere.
  const queryFilters = useMemo<Filters>(() => ({ ...filters, q: debouncedQ }), [filters, debouncedQ])

  // Filters only — page/page_size deliberately excluded so /summary and
  // /export (both page-independent) share this exact query string with the
  // list, and changing page never re-triggers them.
  const qs = useMemo(() => toQuery(queryFilters), [queryFilters])

  const setFilter = (patch: Partial<Filters>) => {
    setPage(1)
    setFilters((f) => ({ ...f, ...patch }))
  }

  const { data: list, isLoading, error: listError } = useQuery({
    queryKey: ['payments', qs, page, sort],
    queryFn: () => financeApi.get<{ items: PaymentRow[]; total: number }>(
      `/payments?${toQuery({ ...queryFilters, page: String(page), page_size: String(PAGE_SIZE),
                             ...sortParams(sort) })}`),
  })
  const rows = list?.items ?? []
  const total = list?.total ?? 0

  // The filtered set or the visible page changed — the checked ids may no
  // longer even be on screen, so drop the selection rather than carry stale
  // ids forward silently.
  useEffect(() => { setSelectedIds(new Set()) }, [qs, page, sort])

  const selectedRows = rows.filter((r) => selectedIds.has(r.id))
  // Payee identity for the one-payee guard is `vendor_id`, not `payee_name`:
  // the backend groups remittance by vendor_id, and vendor_name is a per-payment
  // snapshot that diverges across a vendor rename — comparing names would wrongly
  // block the exact "one vendor paid across several payments" case this feature
  // exists for. Expense-claim rows have no vendor_id; fall back to their
  // employee payee_name for those. A genuinely payee-less row keys as ""
  // (harmless — it shows blocked in the panel and cannot be sent anyway).
  const selectedPayeeKeys = new Set(
    selectedRows.map((r) => r.vendor_id ?? r.payee_name ?? ''),
  )
  const singlePayee = selectedPayeeKeys.size <= 1

  // Header context for the (possibly already-cleared, see above) selection
  // dialog — derived from the frozen `selectionScopeIds`, not from live
  // `selectedIds`/`selectedRows`.
  const dialogPayeeName = selectionScopeIds
    ? rows.find((r) => selectionScopeIds.includes(r.id))?.payee_name ?? null
    : null

  // Every account, not just the active ones (see bankLabel) — a flat list of
  // ~a dozen rows, so a plain <select> rather than the vendor typeahead.
  // `GET /bank/accounts` needs only an authenticated user, so it cannot 403
  // for anyone already allowed to read this page.
  const { data: bankAccounts = [] } = useQuery({
    queryKey: ['bank-accounts'],
    queryFn: () => financeApi.get<BankAccountOption[]>('/bank/accounts'),
  })

  // Totals over the WHOLE filtered set, not the visible page — wired to the
  // filters only, never to `page`.
  const { data: summary = [], error: summaryError } = useQuery({
    queryKey: ['payments-summary', qs],
    queryFn: () => financeApi.get<SummaryRow[]>(`/payments/summary?${qs}`),
  })
  // A role without finance read access gets 403 on every read here; say so
  // instead of "No payments match" (F1 — whether a role may see payments is
  // Access Control's business, not this page's).
  const noAccess = isForbidden(listError) || isForbidden(summaryError)

  // Method options are the values payments are stored with (ISS-0388: the old
  // fixed EFT / Cheque / Wire / Other matched none of them).
  const { data: methods = [] } = useQuery({
    queryKey: ['payment-methods'],
    queryFn: () => financeApi.get<string[]>('/payments/methods'),
    enabled: !noAccess,
  })
  // Batch filter options: the most recent runs, newest first.
  const { data: batchList } = useQuery({
    queryKey: ['payment-batches-filter'],
    queryFn: () => financeApi.get<{ items: { id: string; batch_number: string }[] }>(
      '/payments/batches?limit=200'),
    enabled: !noAccess,
  })
  const batchOptions = batchList?.items ?? []

  async function handleExport() {
    setExporting(true)
    setExportError(null)
    try {
      // Filters applied, pagination ignored — matches /payments/export.
      await financeDownload(`/payments/export?${qs}`, 'payments.csv')
    } catch (e) {
      setExportError((e as Error).message)
    } finally {
      setExporting(false)
    }
  }

  function toggleRow(id: string, checked: boolean) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (checked) next.add(id)
      else next.delete(id)
      return next
    })
  }

  // Header checkbox selects/clears the CURRENT PAGE only — selection does
  // not persist across pages (see the `useEffect` above), so "select all"
  // only ever means "all rows visible right now".
  const allOnPageSelected = rows.length > 0 && rows.every((r) => selectedIds.has(r.id))
  function toggleAllOnPage(checked: boolean) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      for (const r of rows) {
        if (checked) next.add(r.id)
        else next.delete(r.id)
      }
      return next
    })
  }

  return (
    <PortalChromeLayout
      activeKey="portal:/finance/payments"
      title="Payments"
      subtitle="Every payment made, single or batched — send remittance advice for the ones a batch never covered"
      headerActions={noAccess ? undefined : (
        <Button variant="secondary" size="md" type="button" onClick={() => void handleExport()} disabled={exporting}>
          <Download className="h-4 w-4" />
          {exporting ? 'Exporting…' : 'Export CSV'}
        </Button>
      )}
    >
      {noAccess ? (
        <div className="mx-auto max-w-7xl">
          <Alert tone="warning" title="You do not have permission to view payments.">
            Payments are shown to finance roles. Ask a System Admin if you need access.
          </Alert>
        </div>
      ) : (
      <div className="mx-auto max-w-7xl">
        <AwaitingClaimsBanner />
        <div className="mb-4 flex flex-wrap gap-4">
          {summary.map((s) => (
            <Card inset className="px-5 py-4" key={s.currency}>
              {/* FIN-PAY-07 "money already paid": a reversed (cancelled)
                  payment is not counted unless the Status filter asks for it
                  (ISS-0388). */}
              <p className="text-xs text-fg-muted">
                {filters.status === 'cancelled' ? 'Total Cancelled' : 'Total Paid'} ({s.currency})
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold text-fg">
                {fmtMoney(s.total, s.currency)}
              </p>
              <p className="text-xs text-fg-muted">
                {s.count} payment{s.count === 1 ? '' : 's'}
                {!filters.status && ' · cancelled not counted'}
              </p>
            </Card>
          ))}
          {summary.length === 0 && (
            <div className="rounded-lg border border-dashed border-line px-5 py-4 text-sm text-fg-muted">
              No payments match the current filters.
            </div>
          )}
        </div>

        <div className="mb-3 flex flex-wrap items-end gap-3">
          <label className="text-xs text-fg-secondary">
            From
            <Input type="date" value={filters.date_from} className="block"
                   onChange={(e) => setFilter({ date_from: e.target.value })} />
          </label>
          <label className="text-xs text-fg-secondary">
            To
            <Input type="date" value={filters.date_to} className="block"
                   onChange={(e) => setFilter({ date_to: e.target.value })} />
          </label>
          <label className="text-xs text-fg-secondary">
            Search
            <Input value={filters.q} placeholder="Document, payee, reference" className="block w-56"
                   onChange={(e) => setFilter({ q: e.target.value })} />
          </label>
          <label className="text-xs text-fg-secondary">
            Currency
            <Select value={filters.currency} className="block w-24"
                    onChange={(e) => setFilter({ currency: e.target.value })}>
              <option value="">All</option>
              {CURRENCIES.map((c) => <option key={c}>{c}</option>)}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Method
            <Select value={filters.payment_method} className="block w-28"
                    onChange={(e) => setFilter({ payment_method: e.target.value })}>
              <option value="">All</option>
              {methods.map((m) => <option key={m} value={m}>{paymentMethodLabel(m)}</option>)}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Document
            <Select value={filters.doc_kind} className="block w-32"
                    onChange={(e) => setFilter({ doc_kind: e.target.value })}>
              <option value="">All</option>
              {DOC_KINDS.map((k) => <option key={k} value={k}>{sourceDocTypeLabel(k)}</option>)}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Status
            <Select value={filters.status} className="block w-28"
                    onChange={(e) => setFilter({ status: e.target.value })}>
              <option value="">All</option>
              {PAYMENT_STATUSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Batch
            <Select value={filters.batch_id} className="block w-36"
                    onChange={(e) => setFilter({ batch_id: e.target.value })}>
              <option value="">All</option>
              {batchOptions.map((b) => <option key={b.id} value={b.id}>{b.batch_number}</option>)}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Bank Account
            <Select value={filters.bank_account_id} className="block w-56"
                    onChange={(e) => setFilter({ bank_account_id: e.target.value })}>
              <option value="">All</option>
              {bankAccounts.map((a) => (
                <option key={a.id} value={a.id}>{bankLabel(a)}</option>
              ))}
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Source
            <Select value={filters.source} className="block w-24"
                    onChange={(e) => setFilter({ source: e.target.value })}>
              <option value="">All</option>
              <option value="batch">Batch</option>
              <option value="single">Single</option>
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Remittance
            <Select value={filters.remittance} className="block w-28"
                    onChange={(e) => setFilter({ remittance: e.target.value })}>
              <option value="">All</option>
              <option value="sent">Sent</option>
              <option value="not_sent">Not sent</option>
            </Select>
          </label>
          <label className="text-xs text-fg-secondary">
            Vendor
            <VendorFilter
              vendorId={filters.vendor_id}
              vendorName={vendorName}
              onChange={(v) => {
                setVendorName(v?.name ?? '')
                setFilter({ vendor_id: v?.id ?? '' })
              }}
            />
          </label>
        </div>

        {exportError && <div className="mb-3 rounded-md bg-danger-soft px-3 py-2 text-sm text-danger-fg">{exportError}</div>}

        {selectedIds.size > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-3 rounded-lg border border-primary-200 bg-primary-50 px-4 py-2">
            <span className="text-sm font-medium text-fg">
              {selectedIds.size} payment{selectedIds.size === 1 ? '' : 's'} selected
            </span>
            {!singlePayee && (
              <span className="text-xs text-warning-fg">
                Selected payments must all be for the same payee to send one remittance advice — narrow the selection or filter by vendor first.
              </span>
            )}
            <div className="ml-auto flex items-center gap-2">
              <Button variant="secondary" size="md" type="button" onClick={() => setSelectedIds(new Set())}>
                Clear
              </Button>
              <Button size="md" type="button"  disabled={!singlePayee}
                      onClick={() => setSelectionScopeIds([...selectedIds])}>
                <Send className="h-4 w-4" />
                Send remittance
              </Button>
            </div>
          </div>
        )}

        {/* ISS-0322: scrolls sideways only on a narrow window */}
        <TableScroll scroll="x" bare className="rounded-lg border border-line">
          <Table density="compact" fit>
            <THead>
              <Tr>
                <Th className="w-8">
                  <Checkbox checked={allOnPageSelected}
                         onChange={(e) => toggleAllOnPage(e.target.checked)}
                         aria-label="Select all payments on this page" />
                </Th>
                <SortTh label="Date" sortKey="payment_date" sort={sort} onSort={onSort} className="px-3 py-2" />
                <SortTh label="Document" sortKey="doc_number" sort={sort} onSort={onSort} className="px-3 py-2" />
                <SortTh label="Payee" sortKey="payee" sort={sort} onSort={onSort} className="px-3 py-2" />
                <SortTh label="Amount" sortKey="amount" sort={sort} onSort={onSort} align="right" title="Cash that left the bank, net of any vendor credit" className="px-3 py-2" />
                <SortTh label="Credit" sortKey="credit_applied" sort={sort} onSort={onSort} align="right" title="Vendor credit netted off this payment. Gross = Amount + Credit." className="px-3 py-2" />
                {/* Bank account, NOT payment method: the method is one of four
                    near-constant values and is still both filterable (above)
                    and exported, whereas "which account did this money leave
                    from" was previously unanswerable anywhere in the list. The
                    method stays visible per payment in the row drawer. */}
                <SortTh label="Bank Account" sortKey="bank_account" sort={sort} onSort={onSort} title="The account the money was paid from" className="px-3 py-2" />
                <SortTh label="Source" sortKey="source" sort={sort} onSort={onSort} className="px-3 py-2" />
                <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} className="px-3 py-2" />
                <SortTh label="Remittance" sortKey="remittance" sort={sort} onSort={onSort} title="Send history only — open a row to check whether it can actually be sent" className="px-3 py-2" />
              </Tr>
            </THead>
            <TBody>
              {isLoading && (
                <Tr><Td align="center" colSpan={10} className="text-fg-muted">Loading…</Td></Tr>
              )}
              {!isLoading && rows.length === 0 && (
                <Tr><Td align="center" colSpan={10} className="text-fg-muted">No payments match the current filters.</Td></Tr>
              )}
              {rows.map((r, i) => (
                <Tr key={r.id} className={cn('cursor-pointer border-t border-line-subtle hover:bg-surface-subtle', i % 2 && 'bg-surface-subtle/40')}
                    onClick={() => setOpenRow(r)}>
                  <Td onClick={(e) => e.stopPropagation()}>
                    <Checkbox checked={selectedIds.has(r.id)}
                           onChange={(e) => toggleRow(r.id, e.target.checked)}
                           aria-label={`Select payment ${r.doc_number ?? r.id}`} />
                  </Td>
                  <Td className="whitespace-nowrap text-xs text-fg-secondary">{formatDate(r.payment_date)}</Td>
                  <Td className="whitespace-nowrap font-mono text-xs">{r.doc_number ?? '—'}</Td>
                  <Td><ClampText className="min-w-32">{r.payee_name ?? '—'}</ClampText></Td>
                  <Td align="right" className="font-mono whitespace-nowrap">{fmtMoney(r.amount, r.currency)}</Td>
                  {/* Without this the short payment has no explanation inside
                      the app at all — `amount` is already net. Dash rather
                      than "0.00" so a genuinely netted row stands out. */}
                  <Td align="right" className="font-mono text-xs text-fg-muted whitespace-nowrap">
                    {Number(r.credit_applied ?? 0) > 0 ? fmtMoney(r.credit_applied, r.currency) : '—'}
                  </Td>
                  <Td className="text-xs text-fg-secondary"><ClampText>{r.bank_account_name ?? '—'}</ClampText></Td>
                  <Td className="text-xs text-fg-muted">{r.batch_id ? 'Batch' : 'Single'}</Td>
                  <Td><PaymentStatusBadge status={r.status} /></Td>
                  <Td><RemittanceStatusBadge status={remittanceColumnStatus(r.remittance_status)} /></Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>

        <Pagination page={page} pageSize={PAGE_SIZE} total={total} noun={total === 1 ? 'payment' : 'payments'}
                    onPageChange={setPage} className="mt-3" />
      </div>
      )}

      {openRow && <PaymentDetailModal row={openRow} onClose={() => setOpenRow(null)} />}

      {selectionScopeIds && (
        <RemittanceDialog
          open
          onClose={() => setSelectionScopeIds(null)}
          // A successful send only clears the underlying table selection
          // (so the operator returns to unchecked rows) — it must NOT touch
          // `selectionScopeIds` itself, or the dialog still open above it
          // would suddenly be scoped to an empty selection (see that state's
          // docstring).
          onSent={() => setSelectedIds(new Set())}
          scope={{ kind: 'selection', paymentIds: selectionScopeIds }}
          title="Send Remittance Advice"
          description={<>
            {selectionScopeIds.length} payment{selectionScopeIds.length === 1 ? '' : 's'}
            {dialogPayeeName && <> · {dialogPayeeName}</>}
          </>}
        />
      )}
    </PortalChromeLayout>
  )
}

/**
 * Uses `RemittanceDialog` with a payment-specific title and description,
 * rather than a second copy of that dialog.
 */
function PaymentDetailModal({ row, onClose }: { row: PaymentRow; onClose: () => void }) {
  return (
    <RemittanceDialog
      open
      onClose={onClose}
      scope={{ kind: 'payment', id: row.id }}
      title={
        <span className="inline-flex items-center gap-2">
          {row.doc_number ?? 'Payment'}
          <PaymentStatusBadge status={row.status} />
        </span>
      }
      description={
        <div>
          <p>
            {row.payee_name ?? '—'} · <span className="font-mono">{fmtMoney(row.amount, row.currency)}</span>
            {Number(row.credit_applied ?? 0) > 0 && (
              <span className="text-fg-muted">
                {' '}(gross <span className="font-mono">{fmtMoney(String(Number(row.amount) + Number(row.credit_applied)), row.currency)}</span>
                {' '}less <span className="font-mono">{fmtMoney(row.credit_applied, row.currency)}</span> vendor credit)
              </span>
            )} · {formatDate(row.payment_date)}
            {/* The list column now shows the bank account instead of the
                method, so this drawer is the only place left that states the
                method per payment — keep both here. */}
            <span> · {paymentMethodLabel(row.payment_method)}</span>
            {row.bank_account_name && <> · from {row.bank_account_name}</>}
            {row.batch_id && <span className="ml-1 text-fg-muted">· part of a batch</span>}
          </p>
          {/* The table column stays a single netted figure; this is the one
              place that names which credit note(s) made it up — never just
              the total, since a payment can net more than one. */}
          {row.credit_notes && row.credit_notes.length > 0 && (
            <ul className="mt-1 space-y-0.5 text-sm text-fg-muted">
              {row.credit_notes.map((cn, i) => (
                <li key={i}>
                  Vendor credit <span className="font-mono">{cn.vendor_credit_number}</span>
                  {' '}<span className="font-mono">{fmtMoney(cn.applied_amount, row.currency)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      }
    />
  )
}


interface DueRow { doc_kind: string; amount: string; currency: string }

/**
 * This page lists money already paid, so an approved expense claim is
 * invisible here until someone pays it — and on Payment Batches it sits among
 * hundreds of PAs. Surface approved-but-unpaid claims (per currency) with a
 * link straight to the claims-only due list. Same read authority as the page
 * (`/payments/due` uses `_authorize_read`); Travel Applications are excluded
 * server-side.
 */
function AwaitingClaimsBanner() {
  const tabs = useOptionalTabStoreApi()
  const { data: due = [] } = useQuery({
    queryKey: ['payments-due', 'all-currencies'],
    queryFn: () => financeApi.get<DueRow[]>('/payments/due'),
  })
  const byCurrency = useMemo(() => {
    const m = new Map<string, { count: number; total: number }>()
    for (const d of due) {
      if (d.doc_kind !== 'expense_claim') continue
      const cur = m.get(d.currency) ?? { count: 0, total: 0 }
      cur.count += 1
      cur.total += Number(d.amount)
      m.set(d.currency, cur)
    }
    return [...m.entries()]
  }, [due])
  if (byCurrency.length === 0) return null

  // Payment Batches is a static-key tab: if it is already open, the shell only
  // focuses it and keeps its old ?query — point it at this link first.
  const retarget = (href: string) => {
    if (!tabs) return
    const q = href.indexOf('?')
    const meta = deriveTabMeta(financeRoutes, href.slice(0, q), href.slice(q))
    if (meta && tabs.getState().tabs.some((t) => t.key === meta.key)) {
      tabs.getState().setTabPath(meta.key, meta.path!)
    }
  }

  return (
    <div className="mb-4 flex flex-col gap-2">
      {byCurrency.map(([ccy, { count, total }]) => {
        const href = `/finance/payment-batches?type=claim&currency=${ccy}`
        return (
          <div key={ccy} className="flex flex-wrap items-center gap-3 rounded-lg border border-warning-line bg-warning-soft px-4 py-3 text-sm text-warning-fg">
            <Receipt className="h-4 w-4 shrink-0" />
            <span>
              <span className="font-semibold">{count} expense claim{count === 1 ? '' : 's'}</span> approved and awaiting payment
              {' · '}
              <span className="font-mono">
                {formatAmount(total, ccy)}
              </span>
            </span>
            <Link to={href} onClick={() => retarget(href)}
                  className="ml-auto whitespace-nowrap font-medium text-primary-700 underline hover:text-primary-800">
              View in Payment Batches →
            </Link>
          </div>
        )
      })}
    </div>
  )
}
