import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Pencil, Trash2, X } from 'lucide-react'
import { financeApi } from '@/lib/api'
import { cn, formatAmount, formatDate, formatDateTime, todayISO } from '@/lib/utils'
import { PortalChromeLayout } from '@/components/layout/PortalChromeLayout'

import { Input, Select, TBody, THead, Table, Td, Th, Tr, Button, Badge, Card, ClampText, TableActions, TableScroll, useConfirmDialog, LoadingState, Pagination } from '@uniops/shell'
/**
 * Exchange Rates — Finance's one history of FX rates (finance-api /fx).
 *
 * Bank of Canada daily averages are fetched every business day after BoC
 * publishes (~16:30 ET). A document takes the rate of its own date; a weekend
 * or holiday takes the previous business day. Push to NC uses the invoice
 * issue date. A finance manager can override a day (kept as "manual", never
 * overwritten by the fetch) — e.g. a currency BoC does not publish.
 *
 * Dates are plain YYYY-MM-DD strings end to end — never through new Date(),
 * which shifts them a day in UTC-4.
 */

interface Rate {
  id: string; from_currency: string; to_currency: string; rate: string
  effective_date: string; source: 'boc' | 'manual'; note: string | null; updated_at: string | null
}
interface RunOut {
  started_at: string; finished_at: string | null; trigger: string
  date_from: string; date_to: string; ok: boolean | null; rows_upserted: number; message: string | null
}
interface Status {
  last_run: RunOut | null; last_ok_run: RunOut | null
  currencies: { currency: string; latest_date: string; rows: number }[]
  fetch_currencies: string[]
}
/** A foreign currency posting booked at rate 1 because no rate was found (FIN-FX-05). */
interface NoRate { id: string; date: string; document: string; kind: string; currency: string; amount: string }

const PAGE_SIZE = 100
const NO_RATE_PAGE_SIZE = 50

/** Today at the plant (company time zone), YYYY-MM-DD. */
function todayLocal(): string {
  return todayISO()
}
function fmtTs(iso: string | null): string {
  return iso ? formatDateTime(iso) : '—'
}

export default function ExchangeRatesPage() {
  const qc = useQueryClient()
  const dlg = useConfirmDialog()
  const [currency, setCurrency] = useState('USD')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [page, setPage] = useState(0)
  const [banner, setBanner] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)
  const [fetchFrom, setFetchFrom] = useState(todayLocal())
  const [fetching, setFetching] = useState(false)
  const [edit, setEdit] = useState<{ from_currency: string; effective_date: string; rate: string; note: string } | null>(null)
  const [saving, setSaving] = useState(false)
  const [probe, setProbe] = useState({ currency: 'USD', on: todayLocal() })

  const { data: status } = useQuery({ queryKey: ['fx-status'], queryFn: () => financeApi.get<Status>('/fx/status') })
  const { data: perms } = useQuery({
    queryKey: ['coa-permissions'],
    queryFn: () => financeApi.get<{ can_manage: boolean }>('/coa/permissions'),
  })
  const canManage = !!perms?.can_manage
  const { data, isFetching } = useQuery({
    queryKey: ['fx-rates', currency, dateFrom, dateTo, page],
    queryFn: () => {
      const qs = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) })
      if (currency) qs.set('currency', currency)
      if (dateFrom) qs.set('date_from', dateFrom)
      if (dateTo) qs.set('date_to', dateTo)
      return financeApi.get<{ total: number; items: Rate[] }>(`/fx/rates?${qs.toString()}`)
    },
  })
  const { data: probeHit, isFetching: probing } = useQuery({
    queryKey: ['fx-rate', probe.currency, probe.on],
    queryFn: () => financeApi.get<{ rate: string | null; effective_date: string | null; source: string | null }>(
      `/fx/rate?currency=${encodeURIComponent(probe.currency)}&on=${probe.on}`),
    enabled: !!probe.currency && /^\d{4}-\d{2}-\d{2}$/.test(probe.on),
  })
  const [noRatePage, setNoRatePage] = useState(0)
  const { data: noRate, error: noRateError } = useQuery({
    queryKey: ['fx-no-rate', noRatePage],
    queryFn: () => financeApi.get<{ total: number; items: NoRate[] }>(
      `/fx/postings-without-rate?limit=${NO_RATE_PAGE_SIZE}&offset=${noRatePage * NO_RATE_PAGE_SIZE}`),
  })
  const rows = data?.items ?? []
  const total = data?.total ?? 0
  const currencies = Array.from(new Set([...(status?.fetch_currencies ?? []),
                                         ...(status?.currencies ?? []).map((c) => c.currency)])).sort()

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['fx-rates'] })
    qc.invalidateQueries({ queryKey: ['fx-status'] })
    qc.invalidateQueries({ queryKey: ['fx-rate'] })
  }

  const runFetch = async () => {
    if (fetching) return
    setFetching(true); setBanner(null)
    try {
      const r = await financeApi.post<RunOut>('/fx/fetch', { date_from: fetchFrom })
      setBanner(r.ok
        ? { kind: 'ok', text: `Fetched from Bank of Canada: ${r.rows_upserted} rate(s) ${formatDate(r.date_from)} → ${formatDate(r.date_to)}.` }
        : { kind: 'err', text: `Fetch finished with problems: ${r.message ?? 'unknown'}` })
      refresh()
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message })
    } finally { setFetching(false) }
  }

  const saveOverride = async () => {
    if (!edit || saving) return
    setSaving(true); setBanner(null)
    try {
      // The server keeps RMB as CNY (FIN-FX-01): name the currency it saved.
      const saved = await financeApi.put<Rate>('/fx/rates', edit)
      setBanner({ kind: 'ok', text: `Saved ${saved.from_currency} ${formatDate(edit.effective_date)} = ${edit.rate} (manual).`
        + (saved.from_currency === edit.from_currency.trim() ? '' : ` ${edit.from_currency.trim()} rates are kept as ${saved.from_currency}.`) })
      setEdit(null)
      refresh()
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message })
    } finally { setSaving(false) }
  }

  // A failure stays in the dialog (ISS-0339: was window.confirm()).
  const removeOverride = (r: Rate) => dlg.ask({
    title: 'Remove manual rate', tone: 'danger',
    message: `Remove the manual ${r.from_currency} rate of ${formatDate(r.effective_date)}? The next fetch brings the Bank of Canada rate back.`,
    confirmLabel: 'Remove',
    failureFallback: 'Could not remove the rate',
    onConfirm: async () => {
      await financeApi.delete(`/fx/rates/${r.id}`)
      refresh()
    },
  })

  const last = status?.last_run
  return (
    <PortalChromeLayout activeKey="portal:/finance/fx-rates" title="Exchange Rates"
                        subtitle="Bank of Canada daily rates — a document takes its own date's rate; a weekend or holiday takes the previous business day">
      <div className="mx-auto max-w-7xl space-y-4">
        {dlg.dialog}
        <div className="grid gap-3 md:grid-cols-3">
          <Card inset className="p-3 text-sm">
            <div className="text-xs font-medium text-fg-muted">Last fetch</div>
            {last ? (
              <div className="mt-1">
                <Badge variant={last.ok ? 'success' : 'danger'}>
                  {last.ok ? 'OK' : 'Problem'}</Badge>
                <span className="ml-2 text-fg-secondary">{fmtTs(last.started_at)} · {last.trigger}</span>
                {last.message && <div className="mt-1 text-xs text-danger-fg">{last.message}</div>}
              </div>
            ) : <div className="mt-1 text-fg-muted">Never</div>}
          </Card>
          <Card inset className="p-3 text-sm">
            <div className="text-xs font-medium text-fg-muted">Latest rate per currency</div>
            <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
              {(status?.currencies ?? []).map((c) => (
                <span key={c.currency} className="text-fg-secondary"><b>{c.currency}</b> {formatDate(c.latest_date)}</span>
              ))}
              {(status?.currencies ?? []).length === 0 && <span className="text-fg-muted">No rates yet</span>}
            </div>
          </Card>
          <Card inset className="p-3 text-sm">
            <div className="text-xs font-medium text-fg-muted">Rate for a document dated</div>
            <div className="mt-1 flex items-center gap-2">
              <Select value={probe.currency} onChange={(e) => setProbe({ ...probe, currency: e.target.value })}
                      className="w-24" selectSize="sm">
                {currencies.map((c) => <option key={c}>{c}</option>)}
              </Select>
              <Input type="date" value={probe.on} onChange={(e) => setProbe({ ...probe, on: e.target.value })}
                     inputSize="sm" className="w-40" />
            </div>
            <div className="mt-1 font-mono text-fg">
              {probing ? '…' : probeHit?.rate
                ? <>{probeHit.rate} <span className="text-xs text-fg-muted">({formatDate(probeHit.effective_date)}, {probeHit.source})</span></>
                : <span className="text-danger-fg">No rate — Push to NC would refuse</span>}
            </div>
          </Card>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Select value={currency} onChange={(e) => { setCurrency(e.target.value); setPage(0) }} className="w-32">
            <option value="">All currencies</option>
            {currencies.map((c) => <option key={c}>{c}</option>)}
          </Select>
          <Input type="date" value={dateFrom} onChange={(e) => { setDateFrom(e.target.value); setPage(0) }} className="w-40" />
          <span className="text-fg-muted">→</span>
          <Input type="date" value={dateTo} onChange={(e) => { setDateTo(e.target.value); setPage(0) }} className="w-40" />
          <div className="ml-auto flex items-center gap-2">
            <span className="text-sm text-fg-secondary">Fetch from</span>
            <Input type="date" value={fetchFrom} onChange={(e) => setFetchFrom(e.target.value)} className="w-40" />
            <Button variant="secondary" size="md" onClick={runFetch} disabled={fetching || !fetchFrom}
                    title="Bring in Bank of Canada rates from this date to today" loading={fetching} icon={<RefreshCw className="h-4 w-4" />}>
              Fetch from Bank of Canada
            </Button>
            {canManage && (
              <Button size="md" onClick={() => setEdit({ from_currency: currency || 'USD', effective_date: todayLocal(), rate: '', note: '' })}
                     >
                <Pencil className="h-4 w-4" /> Set a rate
              </Button>
            )}
          </div>
        </div>

        {banner && (
          <div className={cn('rounded-md px-3 py-2 text-sm',
            banner.kind === 'err' ? 'bg-danger-soft text-danger-fg' : 'bg-success-soft text-success-fg')}>{banner.text}</div>
        )}

        {edit && (
          <Card inset className="p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="text-sm font-medium text-fg">Set a rate by hand (kept as manual; the daily fetch will not overwrite it)</div>
              <Button aria-label="Close" variant="subtle" size="icon-xs" onClick={() => setEdit(null)}><X className="h-4 w-4" /></Button>
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <label className="text-xs text-fg-muted">Currency
                <Input value={edit.from_currency} onChange={(e) => setEdit({ ...edit, from_currency: e.target.value.toUpperCase() })}
                       className="mt-1 block w-24" /></label>
              <label className="text-xs text-fg-muted">Date
                <Input type="date" value={edit.effective_date} onChange={(e) => setEdit({ ...edit, effective_date: e.target.value })}
                       className="mt-1 block w-40" /></label>
              <label className="text-xs text-fg-muted">CAD per 1 unit
                <Input value={edit.rate} onChange={(e) => setEdit({ ...edit, rate: e.target.value })} inputMode="decimal"
                       className="mt-1 block w-32 font-mono" /></label>
              <label className="flex-1 text-xs text-fg-muted">Note (required)
                <Input value={edit.note} onChange={(e) => setEdit({ ...edit, note: e.target.value })}
                       placeholder="Why this rate" className="mt-1 block" /></label>
              <Button size="md" onClick={saveOverride}
                      disabled={saving || !edit.rate || !(Number(edit.rate) > 0) || !edit.note.trim() || !edit.effective_date} loading={saving}>
                Save
              </Button>
            </div>
          </Card>
        )}

        {/* ISS-0322: scrolls sideways only on a narrow window; the actions stay pinned */}
        <TableScroll scroll="x" bare className="rounded-lg border border-line">
          <Table density="compact" fit>
            <THead>
              <Tr>
                <Th className="w-32">Date</Th>
                <Th className="w-28">Currency</Th>
                <Th align="right" className="w-36 ">CAD per unit</Th>
                <Th className="w-40">Source</Th>
                <Th>Note</Th>
                <Th pin="end" className="w-16" />
              </Tr>
            </THead>
            <TBody>
              {isFetching && (
                <Tr><Td align="center" colSpan={6} className="text-fg-muted"><LoadingState className="py-0" /></Td></Tr>
              )}
              {!isFetching && rows.length === 0 && (
                <Tr><Td align="center" colSpan={6} className="text-fg-muted">No rates. Use “Fetch from Bank of Canada”.</Td></Tr>
              )}
              {!isFetching && rows.map((r, i) => (
                <Tr key={r.id} className={cn('border-t border-line-subtle', i % 2 && 'bg-surface-subtle/40')}>
                  <Td className="font-mono text-xs whitespace-nowrap">{formatDate(r.effective_date)}</Td>
                  <Td className="whitespace-nowrap">{r.from_currency} → {r.to_currency}</Td>
                  <Td align="right" className="font-mono whitespace-nowrap">{Number(r.rate).toFixed(4)}</Td>
                  <Td>
                    <Badge variant={r.source === 'manual' ? 'warning' : 'blue'}>
                      {r.source === 'manual' ? 'Manual' : 'Bank of Canada'}</Badge>
                  </Td>
                  <Td className="text-xs text-fg-secondary"><ClampText>{r.note ?? ''}</ClampText></Td>
                  <Td align="right" pin="end" className={cn(i % 2 && 'bg-surface-subtle')}>
                    {canManage && (
                      <TableActions align="end">
                        <Button aria-label="Set this day by hand" variant="subtle" size="icon-xs" title="Set this day by hand" onClick={() => setEdit({ from_currency: r.from_currency, effective_date: r.effective_date, rate: r.rate, note: r.note ?? '' })}
                               ><Pencil className="h-3.5 w-3.5" /></Button>
                        {r.source === 'manual' && (
                          <Button variant="danger-ghost" size="icon-xs" aria-label="Remove" title="Remove the manual rate" onClick={() => removeOverride(r)}
                                 ><Trash2 className="h-3.5 w-3.5" /></Button>
                        )}
                      </TableActions>
                    )}
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
        <Pagination page={page + 1} pageSize={PAGE_SIZE} total={total} noun={total === 1 ? 'rate' : 'rates'}
                    onPageChange={(p) => setPage(p - 1)} className="" />

        {/* ISS-0377: the list FIN-FX-05 refers to, read from the posting lines */}
        <div className="pt-4">
          <h2 className="text-sm font-medium text-fg">Postings without a rate</h2>
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-fg-muted">
            Payments and invoices in a foreign currency that were posted at rate 1 because no rate was found
            for their date, so their CAD amount in UniOps is not right. Setting a rate now does not change them.
          </p>
          <TableScroll scroll="x" bare className="mt-3 rounded-lg border border-line">
            <Table density="compact" fit>
              <THead>
                <Tr>
                  <Th className="w-32">Date</Th>
                  <Th>Document</Th>
                  <Th className="w-48">Type</Th>
                  <Th className="w-28">Currency</Th>
                  <Th align="right" className="w-40">Amount</Th>
                </Tr>
              </THead>
              <TBody>
                {noRateError ? (
                  <Tr><Td align="center" colSpan={5} className="text-danger-fg">
                    Could not load this list: {(noRateError as Error).message}
                  </Td></Tr>
                ) : !noRate ? (
                  <Tr><Td align="center" colSpan={5}><LoadingState className="py-0" /></Td></Tr>
                ) : noRate.items.length === 0 ? (
                  <Tr><Td align="center" colSpan={5} className="text-fg-muted">
                    None. Every posting in a foreign currency has a rate.
                  </Td></Tr>
                ) : noRate.items.map((r) => (
                  <Tr key={r.id} className="border-t border-line-subtle">
                    <Td className="whitespace-nowrap font-mono text-xs">{formatDate(r.date)}</Td>
                    <Td className="whitespace-nowrap font-mono text-xs">{r.document}</Td>
                    <Td className="whitespace-nowrap">{r.kind}</Td>
                    <Td className="whitespace-nowrap">{r.currency}</Td>
                    <Td align="right" className="whitespace-nowrap font-mono tabular-nums">{formatAmount(r.amount, r.currency)}</Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          </TableScroll>
          <Pagination page={noRatePage + 1} pageSize={NO_RATE_PAGE_SIZE} total={noRate?.total ?? 0}
                      noun={noRate?.total === 1 ? 'posting' : 'postings'}
                      onPageChange={(p) => setNoRatePage(p - 1)} className="mt-3" />
        </div>
      </div>
    </PortalChromeLayout>
  )
}
