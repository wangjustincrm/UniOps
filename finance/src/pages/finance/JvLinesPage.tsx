/**
 * JV Detail — every voucher LINE (not voucher) of the NC book, each auxiliary
 * in its own column, with a CSV export laid out the same way so finance can
 * pivot on department / income-expense item / cost centre etc. (user,
 * 2026-10-29). A row opens the shared JvDetailModal.
 *
 * The standard list parts: SortTh headers (server-sorted — the API pages the
 * list), ListPager, and a header row locked at the top of the scrolling box
 * (the table is wide, so it scrolls both ways inside the box).
 */
import { useMemo, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Download, Loader2, Search, X } from 'lucide-react'
import { SortTh, sortParams, useSort, Badge, Checkbox, Input, Select, TBody, THead, Table, Td, Tr, Button } from '@uniops/shell'
import { useAuthStore } from '@/store/auth'
import { financeApi, financeDownload } from '@/lib/api'
import { cn, currentMonthISO, formatDate } from '@/lib/utils'
import { PortalChromeLayout } from '@/components/layout/PortalChromeLayout'
import { ListPager } from '@/components/ListPager'
import { JvDetailModal } from './JvDetailModal'

const PAGE_SIZE = 50
const SUBSYSTEMS = [
  ['GL', 'General Ledger'], ['AP', 'Accounts Payable'], ['AR', 'Accounts Receivable'],
  ['FA', 'Fixed Assets'], ['CM', 'Cash Management'], ['IA', 'Inventory Accounting'],
  ['EGL', 'Exchange Gain/Loss'], ['PLCF', 'Gain/Loss Carry-Forward'], ['OT', 'OT'],
] as const

interface JvLineRow {
  jv_id: string; jv_number: string; voucher_word: string
  voucher_date: string; fiscal_period: string; nc_num: number | null
  /** Set only when NC does not hold the voucher as a normal one. */
  nc_state_label: string | null
  line_no: number; account_code: string | null; account_name: string | null
  summary: string | null; currency: string
  orig_debit: string; orig_credit: string; local_debit: string; local_credit: string
  /** dim_code -> "code/name" (the code alone when no name is known). */
  aux: Record<string, string>
}
interface JvLinesResp {
  total: number
  dim_columns: { code: string; label: string }[]
  items: JvLineRow[]
}

function money(v: string) {
  const n = Number(v)
  return n ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : ''
}
function thisMonth() { return currentMonthISO() }   // the plant's month, not UTC

export default function JvLinesPage() {
  const { user } = useAuthStore()
  const [periodFrom, setPeriodFrom] = useState(thisMonth())
  const [periodTo, setPeriodTo] = useState(thisMonth())
  const [subsystem, setSubsystem] = useState('')
  const [account, setAccount] = useState('')
  const [currency, setCurrency] = useState('')
  const [auxCode, setAuxCode] = useState('')
  const [auxValue, setAuxValue] = useState('')
  const [qInput, setQInput] = useState('')
  const [q, setQ] = useState('')
  const [includeDeleted, setIncludeDeleted] = useState(false)
  const [page, setPage] = useState(0)
  const [detailId, setDetailId] = useState<string | null>(null)
  const [exporting, setExporting] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  // Keys are the API's sort whitelist; an auxiliary column sorts as `aux:<code>`.
  const [sort, onSort] = useSort<string>(null, () => setPage(0))

  const { data: perms } = useQuery({
    queryKey: ['jv-permissions'],
    queryFn: () => financeApi.get<{ can_act: boolean }>('/journal-vouchers/permissions'),
  })
  const { data: opts } = useQuery({
    queryKey: ['jv-filter-options'],
    queryFn: () => financeApi.get<{ aux_codes: string[] }>('/journal-vouchers/filter-options'),
  })
  const { data: auxValues } = useQuery({
    queryKey: ['jv-aux-values', auxCode],
    enabled: !!auxCode,
    queryFn: () => financeApi.get<{ items: string[] }>(
      `/journal-vouchers/aux-values?dim_code=${encodeURIComponent(auxCode)}`),
  })

  // The same filters drive the page and the export, so the file is exactly
  // what the screen shows, all pages of it.
  const filters = useMemo(() => {
    const p = new URLSearchParams()
    if (periodFrom) p.set('period_from', periodFrom)
    if (periodTo) p.set('period_to', periodTo)
    if (subsystem) p.set('source_subsystem', subsystem)
    if (account) p.set('account_code', account)
    if (currency) p.set('currency', currency)
    if (auxCode) {
      p.set('aux_code', auxCode)
      if (auxValue) p.set('aux_value', auxValue)
    }
    if (q) p.set('q', q)
    if (includeDeleted) p.set('include_deleted', 'true')
    // The export follows the screen's order too.
    const { sort: sortKey, dir } = sortParams(sort)
    if (sortKey && dir) { p.set('sort', sortKey); p.set('dir', dir) }
    return p
  }, [periodFrom, periodTo, subsystem, account, currency, auxCode, auxValue, q, includeDeleted, sort])

  const list = useQuery({
    queryKey: ['jv-lines', filters.toString(), page],
    queryFn: () => {
      const p = new URLSearchParams(filters)
      p.set('limit', String(PAGE_SIZE)); p.set('offset', String(page * PAGE_SIZE))
      return financeApi.get<JvLinesResp>(`/journal-vouchers/lines?${p}`)
    },
  })
  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const dimCols = list.data?.dim_columns ?? []
  const dimLabel = (code: string) => dimCols.find((c) => c.code === code)?.label ?? code
  const reset = () => setPage(0)

  const exportCsv = async () => {
    setExporting(true); setErr(null)
    try {
      const name = `jv-detail-${periodFrom || 'start'}_${periodTo || 'end'}.csv`
      await financeDownload(`/journal-vouchers/lines/export?${filters}`, name)
    } catch (e) { setErr((e as Error).message) } finally { setExporting(false) }
  }

  if (!user) return <Navigate to="/login" replace />

  return (
    <PortalChromeLayout
      activeKey="portal:/finance/jv-lines"
      title="JV Detail"
      subtitle="Every NC voucher line, one column per auxiliary — filter and export to CSV"
      headerActions={(
        <Button variant="secondary" size="md" onClick={exportCsv} disabled={exporting || total === 0} 
                title="All lines matching the filters, auxiliaries one column each">
          {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
          Export CSV
        </Button>
      )}
    >
      <div className="mx-auto max-w-[110rem]">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1">
            <Input type="month" value={periodFrom} aria-label="Period from"
                   onChange={(e) => { setPeriodFrom(e.target.value); reset() }}
                   className="w-36" />
            <span className="text-sm text-fg-muted">–</span>
            <Input type="month" value={periodTo} aria-label="Period to"
                   onChange={(e) => { setPeriodTo(e.target.value); reset() }}
                   className="w-36" />
          </div>
          <Select value={subsystem} onChange={(e) => { setSubsystem(e.target.value); reset() }}>
            <option value="">All systems</option>
            {SUBSYSTEMS.map(([c, n]) => <option key={c} value={c}>{n}</option>)}
          </Select>
          <Input value={account} placeholder="Account code" aria-label="Account code"
                 onChange={(e) => { setAccount(e.target.value.trim()); reset() }}
                 className="w-36" />
          <Input value={currency} placeholder="Currency" aria-label="Currency"
                 onChange={(e) => { setCurrency(e.target.value.trim().toUpperCase()); reset() }}
                 className="w-24" />
          <Select value={auxCode} aria-label="Auxiliary"
                  onChange={(e) => { setAuxCode(e.target.value); setAuxValue(''); reset() }}
                 >
            <option value="">Any auxiliary</option>
            {(opts?.aux_codes ?? []).map((c) => <option key={c} value={c}>{dimLabel(c)}</option>)}
          </Select>
          <Input list="jv-lines-aux-values" value={auxValue} disabled={!auxCode}
                 placeholder="Auxiliary code" aria-label="Auxiliary code"
                 onChange={(e) => { setAuxValue(e.target.value); reset() }}
                 className="w-40" />
          <datalist id="jv-lines-aux-values">
            {(auxValues?.items ?? []).map((v) => <option key={v} value={v} />)}
          </datalist>
          <form className="flex items-center gap-1" onSubmit={(e) => { e.preventDefault(); setQ(qInput.trim()); reset() }}>
            <Input value={qInput} onChange={(e) => setQInput(e.target.value)}
                   placeholder="Voucher no. / line summary…" className="w-60" />
            <Button variant="secondary" size="md" type="submit"><Search className="h-4 w-4" /></Button>
          </form>
          <label className="flex items-center gap-1.5 text-sm text-fg-secondary"
                 title="Vouchers removed in NC after they were synced. They are marked on screen and in the export.">
            <Checkbox checked={includeDeleted}
                      onChange={(e) => { setIncludeDeleted(e.target.checked); reset() }} />
            Show deleted in NC
          </label>
          {(subsystem || account || currency || auxCode || q || includeDeleted) && (
            <Button variant="subtle" size="xs" type="button"
                    onClick={() => { setSubsystem(''); setAccount(''); setCurrency(''); setAuxCode(''); setAuxValue(''); setQ(''); setQInput(''); setIncludeDeleted(false); reset() }}
                    className="text-sm">
              <X className="h-3.5 w-3.5" /> Clear
            </Button>
          )}
        </div>

        {err && <div className="mb-3 rounded-md bg-danger-soft px-3 py-2 text-sm text-danger-fg">{err}</div>}

        {list.isFetching && !list.data ? (
          <div className="py-10 text-center"><Loader2 className="mx-auto h-5 w-5 animate-spin text-fg-muted" /></div>
        ) : (
          <>
            <div className="max-h-[calc(100vh-15rem)] min-h-[16rem] overflow-auto rounded-lg border border-line">
              <Table density="compact">
                <THead>
                  <Tr>
                    <SortTh label="Date" sortKey="voucher_date" sort={sort} onSort={onSort} className="px-3 py-2 whitespace-nowrap" />
                    <SortTh label="Voucher No." sortKey="jv_number" sort={sort} onSort={onSort} className="px-3 py-2 whitespace-nowrap" />
                    <SortTh label="#" sortKey="line_no" sort={sort} onSort={onSort} className="px-3 py-2 whitespace-nowrap" title="Sort by line number" />
                    <SortTh label="Account" sortKey="account_code" sort={sort} onSort={onSort} className="px-3 py-2 whitespace-nowrap" />
                    <SortTh label="Summary" sortKey="summary" sort={sort} onSort={onSort} className="px-3 py-2 min-w-[16rem]" />
                    <SortTh label="Currency" sortKey="currency" sort={sort} onSort={onSort} className="px-3 py-2 whitespace-nowrap" />
                    <SortTh label="Debit (CAD)" sortKey="local_debit" sort={sort} onSort={onSort} align="right" className="px-3 py-2 whitespace-nowrap" />
                    <SortTh label="Credit (CAD)" sortKey="local_credit" sort={sort} onSort={onSort} align="right" className="px-3 py-2 whitespace-nowrap" />
                    {dimCols.map((c) => (
                      <SortTh key={c.code} label={c.label} sortKey={`aux:${c.code}`} sort={sort} onSort={onSort}
                              className="px-3 py-2 whitespace-nowrap" />
                    ))}
                  </Tr>
                </THead>
                <TBody>
                  {items.length === 0 && (
                    <Tr><Td align="center" colSpan={8 + dimCols.length} className="text-fg-muted">No voucher lines match the filters.</Td></Tr>
                  )}
                  {items.map((l, i) => (
                    <Tr key={`${l.jv_id}-${l.line_no}`} onClick={() => setDetailId(l.jv_id)}
                        title="Open the voucher"
                        className={cn('cursor-pointer border-t border-line-subtle align-top hover:bg-primary-50/40', i % 2 && 'bg-surface-subtle/40')}>
                      <Td className="font-mono text-xs text-fg-secondary whitespace-nowrap">{formatDate(l.voucher_date)}</Td>
                      <Td className="font-mono text-xs whitespace-nowrap">
                        {l.jv_number}
                        {l.nc_state_label && <Badge size="sm" variant="danger" className="ml-1.5">{l.nc_state_label}</Badge>}
                      </Td>
                      <Td className="font-mono text-xs text-fg-muted">{l.line_no}</Td>
                      <Td className="whitespace-nowrap">
                        <span className="font-mono text-xs">{l.account_code ?? '—'}</span>
                        {l.account_name && <span className="ml-1 text-xs text-fg-secondary">{l.account_name}</span>}
                      </Td>
                      <Td className="text-fg-secondary break-words">{l.summary || '—'}</Td>
                      <Td className="text-xs text-fg-secondary">{l.currency}</Td>
                      <Td align="right" className="font-mono whitespace-nowrap">{money(l.local_debit)}</Td>
                      <Td align="right" className="font-mono whitespace-nowrap">{money(l.local_credit)}</Td>
                      {dimCols.map((c) => (
                        <Td key={c.code} className="text-xs text-fg-secondary whitespace-nowrap">{l.aux[c.code] ?? ''}</Td>
                      ))}
                    </Tr>
                  ))}
                </TBody>
              </Table>
            </div>

            <ListPager page={page + 1} pageSize={PAGE_SIZE} total={total} noun={total === 1 ? 'line' : 'lines'}
                       onPage={(n) => setPage(n - 1)} />
          </>
        )}
      </div>

      {detailId && (
        <JvDetailModal jvId={detailId} canAct={perms?.can_act ?? false} onClose={() => setDetailId(null)} />
      )}
    </PortalChromeLayout>
  )
}
