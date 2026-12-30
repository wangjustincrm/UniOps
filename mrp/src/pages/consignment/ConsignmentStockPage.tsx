// Consignment Stock — design spec §6.6 page 4. Lightweight weekly entry
// form (product / lot number / quantity / count date) + this period's
// entries list, for the single 'MAIN' consignment (代储仓) warehouse (task
// 11 brief; backend is mrp-api's /consignment/* — app/api/v1/consignment.py).
//
// Key interaction: lot number onBlur triggers a WMS lot lookup
// (GET .../lot-lookup). A hit auto-fills production/expiry date, shown
// read-only with a "from WMS" marker; a miss shows a non-blocking notice
// ("expiry will be left blank") — the backend's own create endpoint already
// treats a WMS miss as a normal outcome (POST .../stock never requires
// expiry_date), so the page must never gate Save on the lookup result.
// The planner may also type the expiry date; that one wins (FR-CON-03).
//
// Decimal fields (qty) arrive from the API as JSON strings — see
// consignmentApi.ts header — converted with Number() at display/arithmetic
// sites, never trusted as numbers on the wire.
import { useState, type FormEvent } from 'react'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Save, CheckCircle2, HelpCircle } from 'lucide-react'
import { Button, Input, FormField, Badge, Pagination, SortTh, sortParams, useSort, type Sort, TBody, THead, Table, TableScroll, Td, Tr, cardClass, Spinner, errorText, ActionMessages, useActionMessages } from '@uniops/shell'
import { isApiError } from '@/lib/api'
import { cn, formatDate, todayISO, toLocalDate } from '@/lib/utils'
import { MaterialPicker } from './MaterialPicker'
import { LotCombo } from './LotCombo'
import { consignmentApi, type ConsignmentSortKey, type ConsignmentStock, type LotHistoryItem } from './consignmentApi'
import type { MaterialOption } from '@/lib/materials'
import { usePermissions } from '@/hooks/usePermissions'

const MAIN_WAREHOUSE = 'MAIN'
// Counts are stored in KG, like the demand and the plan they are netted against.
const QTY_UOM = 'KG'
const STALE_AFTER_DAYS = 7

function formatQty(n: number): string {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 }).format(n)
}

/** Today at the plant (company time zone), 'YYYY-MM-DD'. */
function todayIso(): string {
  return todayISO()
}

/** Whole-day difference between an ISO 'YYYY-MM-DD' date and the plant's today. */
function daysSince(isoDate: string): number {
  const [y, m, d] = isoDate.split('-').map(Number)
  const then = new Date(y, (m ?? 1) - 1, d ?? 1)
  const startOfToday = toLocalDate(todayISO())
  return Math.round((startOfToday.getTime() - then.getTime()) / 86_400_000)
}

function daysAgoLabel(n: number): string {
  if (n <= 0) return 'today'
  if (n === 1) return '1 day ago'
  return `${n} days ago`
}

type LotLookupState = 'idle' | 'loading' | 'found' | 'not-found' | 'error'

interface FormErrors {
  material?: string
  lotNo?: string
  qty?: string
  countDate?: string
}

export default function ConsignmentStockPage() {
  const queryClient = useQueryClient()
  const msgs = useActionMessages()
  // FR-ACC-02: a count is written with mrp.demand.write (system_admin passes
  // every check). A read-only account saw the form and was refused only on
  // Save (ISS-0420 A41).
  const permsQuery = usePermissions()
  const canWrite = !!(permsQuery.data?.permissions['mrp.demand.write'] || permsQuery.data?.roles.includes('system_admin'))

  // ── Entry form state ────────────────────────────────────────────────────
  const [materialCode, setMaterialCode] = useState('')
  const [materialLabel, setMaterialLabel] = useState('')
  const [lotNo, setLotNo] = useState('')
  const [qty, setQty] = useState('')
  const [expiryDate, setExpiryDate] = useState('')
  // Persisted across submissions (not reset with the rest of the form) —
  // a weekly count session is many lots entered against the *same* date, so
  // re-picking the date for every single lot would be pure friction.
  const [countDate, setCountDate] = useState(todayIso())
  const [fieldErrors, setFieldErrors] = useState<FormErrors>({})
  const [createError, setCreateError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  // ── Lot lookup state (driven by the lot-number field's onBlur) ─────────
  const [lookupState, setLookupState] = useState<LotLookupState>('idle')
  const [lookupDates, setLookupDates] = useState<{ production_date: string | null; expiry_date: string | null } | null>(null)

  function resetLookup() {
    setLookupState('idle')
    setLookupDates(null)
  }

  function handleMaterialSelect(m: MaterialOption) {
    setMaterialCode(m.code)
    setMaterialLabel(m.name ? `${m.code} — ${m.name}` : m.code)
    setFieldErrors((e) => ({ ...e, material: undefined }))
    resetLookup() // a lookup already run was keyed to the previous product
  }

  function handleMaterialClear() {
    setMaterialCode('')
    setMaterialLabel('')
    resetLookup()
  }

  function handleLotChange(v: string) {
    setLotNo(v)
    setFieldErrors((e) => ({ ...e, lotNo: undefined }))
    if (lookupState !== 'idle') resetLookup() // stale result for a now-edited lot number
  }

  function handleLotPick(item: LotHistoryItem) {
    // Chosen from the WMS history combo — we already hold its dates, so show
    // the "found in WMS" state directly instead of firing another lookup.
    setLotNo(item.lot_no)
    setFieldErrors((e) => ({ ...e, lotNo: undefined }))
    setLookupDates({ production_date: item.production_date, expiry_date: item.expiry_date })
    setLookupState('found')
  }

  async function handleLotBlur() {
    const lot = lotNo.trim()
    // Nothing to look up without both halves of the (material, lot) key the
    // backend's lot-lookup endpoint requires — silently wait for the other
    // field rather than erroring on an incomplete form.
    if (!materialCode || !lot) return
    setLookupState('loading')
    try {
      const res = await consignmentApi.lotLookup(lot, materialCode)
      if (res.found) {
        setLookupDates({ production_date: res.production_date, expiry_date: res.expiry_date })
        setLookupState('found')
      } else {
        setLookupDates(null)
        setLookupState('not-found')
      }
    } catch {
      // A lookup failure (WMS/network hiccup) must never block data entry —
      // matches lookup_lot()'s own contract of never raising. Leave expiry
      // unresolved; POST .../stock will simply attempt its own lookup again.
      setLookupDates(null)
      setLookupState('error')
    }
  }

  function validate(): FormErrors {
    const errs: FormErrors = {}
    if (!materialCode) errs.material = 'Select a product.'
    if (!lotNo.trim()) errs.lotNo = 'Enter a lot number.'
    const qtyNum = Number(qty)
    if (qty.trim() === '' || !Number.isFinite(qtyNum) || qtyNum < 0) {
      errs.qty = 'Enter a quantity of 0 or more.'
    }
    if (!countDate) errs.countDate = 'Select a count date.'
    return errs
  }

  function resetEntryFields() {
    setMaterialCode('')
    setMaterialLabel('')
    setLotNo('')
    setQty('')
    setExpiryDate('')
    resetLookup()
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const errs = validate()
    setFieldErrors(errs)
    if (Object.keys(errs).length > 0) return

    setSubmitting(true)
    setCreateError(null)
    try {
      const res = await consignmentApi.createStock({
        material_code: materialCode,
        lot_no: lotNo.trim(),
        qty: Number(qty),
        count_date: countDate,
        ...(expiryDate ? { expiry_date: expiryDate } : {}),
      })
      msgs.success(`Saved ${res.material_code} · lot ${res.lot_no} · ${formatQty(Number(res.qty))} ${res.uom}.`)
      resetEntryFields()
      await queryClient.invalidateQueries({ queryKey: ['consignment-stock'] })
    } catch (err) {
      // Duplicate (warehouse, material, lot, count_date) comes back as a 409
      // whose `detail` is already a readable sentence (see consignment.py) —
      // ApiError.message carries that through as-is, so this one path
      // covers both the 409 case the brief calls out and any other create
      // failure, without special-casing the status code.
      setCreateError(errorText(err, 'Could not save this entry — please retry.', isApiError))
    } finally {
      setSubmitting(false)
    }
  }

  // ── This period's entries ───────────────────────────────────────────────
  // Paged and sorted by the API, over every entry. A new sort goes back to
  // page 1; the ['consignment-stock'] prefix still matches for invalidation.
  const [stockPage, setStockPage] = useState(1)
  const [stockPageSize, setStockPageSize] = useState(50)
  const [stockSort, onStockSort] = useSort<ConsignmentSortKey>(null, () => setStockPage(1))
  const stockQuery = useQuery({
    queryKey: ['consignment-stock', stockPage, stockPageSize, stockSort],
    queryFn: () => consignmentApi.listStock(stockPage, stockPageSize, sortParams(stockSort)),
    placeholderData: keepPreviousData,
  })
  const stockTotal = stockQuery.data?.total ?? 0
  // Deleting/filtering can leave you past the last page: step back.
  const stockLastPage = Math.max(1, Math.ceil(stockTotal / stockPageSize))
  if (stockQuery.data && stockPage > stockLastPage) setStockPage(stockLastPage)

  const latestCountDate = stockQuery.data?.latest_count_dates[MAIN_WAREHOUSE] ?? null
  const staleDays = latestCountDate ? daysSince(latestCountDate) : null
  const isStale = staleDays !== null && staleDays > STALE_AFTER_DAYS

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold text-fg">Consignment Stock</h1>

      {/* ── Entry form ─────────────────────────────────────────────────── */}
      {canWrite && (
      <form onSubmit={handleSubmit} className={cn(cardClass({ inset: true }), 'flex flex-col gap-4 p-4')}>
        <h2 className="text-sm font-semibold text-fg">New Count Entry</h2>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <FormField label="Product" required error={fieldErrors.material}>
            <MaterialPicker
              value={materialLabel}
              onSelect={handleMaterialSelect}
              onClear={handleMaterialClear}
              hasError={!!fieldErrors.material}
              disabled={submitting}
            />
          </FormField>

          <FormField label="Lot Number" required error={fieldErrors.lotNo}>
            <LotCombo
              materialCode={materialCode}
              value={lotNo}
              onChange={handleLotChange}
              onPick={handleLotPick}
              onBlur={handleLotBlur}
              hasError={!!fieldErrors.lotNo}
              disabled={submitting}
            />
          </FormField>

          <FormField label={`Quantity (${QTY_UOM})`} required htmlFor="qty" error={fieldErrors.qty}>
            <Input
              id="qty"
              type="number"
              min="0"
              step="any"
              inputMode="decimal"
              value={qty}
              onChange={(e) => { setQty(e.target.value); setFieldErrors((er) => ({ ...er, qty: undefined })) }}
              placeholder="0"
              disabled={submitting}
              error={!!fieldErrors.qty}
            />
          </FormField>

          <FormField label="Count Date" required htmlFor="count-date" error={fieldErrors.countDate}>
            <Input
              id="count-date"
              type="date"
              value={countDate}
              onChange={(e) => { setCountDate(e.target.value); setFieldErrors((er) => ({ ...er, countDate: undefined })) }}
              disabled={submitting}
              error={!!fieldErrors.countDate}
            />
          </FormField>

          <FormField label="Expiry Date" htmlFor="expiry-date" hint="Leave blank to use the date in WMS.">
            <Input
              id="expiry-date"
              type="date"
              value={expiryDate}
              onChange={(e) => setExpiryDate(e.target.value)}
              disabled={submitting}
            />
          </FormField>
        </div>

        {/* Lot lookup feedback — role="status" (polite, non-interrupting):
            these are informational outcomes of a lookup the user triggered
            by leaving the field, not form errors, and per the design spec
            a WMS miss must read as "here's what happens next", not a
            failure. `lookupState === 'error'` is the one case that *is*
            a genuine failure (network/WMS unreachable) and gets role="alert"
            instead, below. */}
        {lookupState === 'loading' && (
          <p role="status" className="flex items-center gap-1.5 text-xs text-fg-muted">
            <Spinner className="h-3.5 w-3.5" /> Checking WMS for this lot…
          </p>
        )}
        {lookupState === 'found' && lookupDates && (
          <div role="status" className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-success-line bg-success-soft px-3 py-2 text-xs text-success-fg">
            <span className="flex items-center gap-1.5 font-medium">
              <CheckCircle2 className="h-3.5 w-3.5" /> Lot found in WMS
              <Badge variant="success">from WMS</Badge>
            </span>
            <span>Production date: <strong>{lookupDates.production_date ? formatDate(lookupDates.production_date) : '—'}</strong></span>
            <span>Expiry date: <strong>{lookupDates.expiry_date ? formatDate(lookupDates.expiry_date) : '—'}</strong></span>
            {expiryDate && <span>The expiry date you entered will be saved instead.</span>}
          </div>
        )}
        {lookupState === 'not-found' && (
          <p role="status" className="flex items-center gap-1.5 rounded-md border border-line bg-surface-subtle px-3 py-2 text-xs text-fg-secondary">
            <HelpCircle className="h-3.5 w-3.5 shrink-0" />
            Lot not found in WMS — {expiryDate
              ? 'the expiry date you entered will be saved.'
              : 'enter the expiry date, or it will be left blank. You can still save this entry.'}
          </p>
        )}
        {lookupState === 'error' && (
          <p role="alert" className="flex items-center gap-1.5 rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-xs text-warning-fg">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            Could not reach the WMS lot lookup — {expiryDate
              ? 'the expiry date you entered will be saved.'
              : 'enter the expiry date, or it will be left blank. You can still save this entry.'}
          </p>
        )}

        {createError && (
          <p role="alert" className="flex items-center gap-1.5 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
            <AlertTriangle className="h-4 w-4 shrink-0" /> {createError}
          </p>
        )}

        <div className="flex justify-end">
          <Button type="submit" size="sm" disabled={submitting} loading={submitting} icon={<Save className="h-3.5 w-3.5" />}>
            Save Entry
          </Button>
        </div>
        <ActionMessages {...msgs.props} />
      </form>
      )}

      {/* ── This period's entries ─────────────────────────────────────── */}
      <div className="flex flex-col gap-2">
        {latestCountDate && (
          <div
            className={cn(
              'flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm',
              isStale ? 'border-warning-line bg-warning-soft text-warning-fg' : 'border-line bg-surface-subtle text-fg-secondary',
            )}
          >
            {isStale && <AlertTriangle className="h-4 w-4 shrink-0" />}
            <span>
              Last counted: <strong>{formatDate(latestCountDate)}</strong> ({daysAgoLabel(staleDays ?? 0)})
            </span>
          </div>
        )}

        {stockQuery.isError && (
          <p role="alert" className="rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
            {errorText(stockQuery.error, 'Could not load consignment stock entries.', isApiError)}
          </p>
        )}

        {stockQuery.isLoading ? (
          <p role="status" className="py-10 text-center text-sm text-fg-muted">Loading entries…</p>
        ) : (
          <>
            <ConsignmentEntriesTable items={stockQuery.data?.items ?? []} sort={stockSort} onSort={onStockSort} />
            {stockTotal > 0 && (
              <Pagination page={stockPage} pageSize={stockPageSize} total={stockTotal}
                onPageChange={setStockPage} onPageSizeChange={setStockPageSize} />
            )}
          </>
        )}
      </div>

    </div>
  )
}

function expirySourceBadge(source: ConsignmentStock['expiry_source']) {
  if (source === 'wms') return <Badge variant="success">from WMS</Badge>
  if (source === 'manual') return <Badge variant="neutral">manual</Badge>
  return <span className="text-fg-faint">—</span>
}

const entryTh = 'border-b border-line py-2 text-left text-2xs font-semibold text-fg-secondary'

function ConsignmentEntriesTable({ items, sort, onSort }: {
  items: ConsignmentStock[]
  sort: Sort<ConsignmentSortKey> | null
  onSort: (k: ConsignmentSortKey) => void
}) {
  if (items.length === 0) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-line-strong py-12 text-center">
        <p className="text-sm text-fg-muted">No consignment stock entries yet.</p>
      </div>
    )
  }

  return (
    <TableScroll scroll="x" bare className="rounded-lg border border-line">
      <Table fit density="compact" className="min-w-full">
        <THead>
          <Tr>
            <SortTh label="Product" sortKey="material_code" sort={sort} onSort={onSort} className={entryTh} />
            <SortTh label="Lot No." sortKey="lot_no" sort={sort} onSort={onSort} className={entryTh} />
            <SortTh label="Qty" sortKey="qty" sort={sort} onSort={onSort} align="right"
              className="border-b border-line py-2 text-2xs font-semibold text-fg-secondary" />
            <SortTh label="Count Date" sortKey="count_date" sort={sort} onSort={onSort} className={entryTh} />
            <SortTh label="Expiry Date" sortKey="expiry_date" sort={sort} onSort={onSort} className={entryTh} />
            <SortTh label="Source" sortKey="expiry_source" sort={sort} onSort={onSort} className={entryTh} />
          </Tr>
        </THead>
        <TBody>
          {items.map((row) => (
            <Tr key={row.id} className="odd:bg-surface even:bg-surface-subtle/50">
              <Td className="whitespace-nowrap font-mono text-xs text-fg">{row.material_code}</Td>
              <Td className="whitespace-nowrap font-mono text-xs text-fg-secondary">{row.lot_no}</Td>
              <Td align="right" className="whitespace-nowrap font-mono text-xs text-fg">{formatQty(Number(row.qty))} {row.uom}</Td>
              <Td className="whitespace-nowrap text-xs text-fg-secondary">{formatDate(row.count_date)}</Td>
              <Td className="whitespace-nowrap text-xs text-fg-secondary">{row.expiry_date ? formatDate(row.expiry_date) : '—'}</Td>
              <Td>{expirySourceBadge(row.expiry_source)}</Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </TableScroll>
  )
}
