/**
 * General Ledger workbench (Phase f UI)
 *
 * Tabs over the posting spine: Trial Balance · Balance Sheet · Income Statement
 * · Journal. Trial-balance rows drill into an account ledger (running balance).
 * Actions: post opening balances (NC65 cut-over) and run the year-end close
 * (sweep P&L → Retained Earnings).
 *
 * Styling follows the Portal convention (CoaConfigPage): neutral palette,
 * zebra rows, #085E5E primary.
 */
import { useMemo, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpen, CalendarClock, Check, Lock, Plus, Scale, Trash2 } from 'lucide-react'
import { useAuthStore } from '@/store/auth'
import { financeApi } from '@/lib/api'
import { cn, currentMonthISO, formatAmount, formatDate, todayISO } from '@/lib/utils'
import { PortalChromeLayout } from '@/components/layout/PortalChromeLayout'

import { ActionMessage, Checkbox, Input, Select, TBody, TFoot, THead, Table, Td, Th, Tr, Button, IconButton , Modal, Badge, ClampText, TableScroll, LoadingState, Alert } from '@uniops/shell'

interface TBRow {
  account_code: string; account_name: string; account_type: string | null
  opening: string; period_debit: string; period_credit: string; closing: string
}
interface TrialBalance {
  period: string; rows: TBRow[]
  totals: { opening: string; period_debit: string; period_credit: string; closing: string }
  balanced: boolean
}
interface StatementRow { account_code: string; account_name: string; amount: string }
interface BalanceSheet {
  assets: StatementRow[]; liabilities: StatementRow[]; equity: StatementRow[]
  assets_total: string; liabilities_total: string; equity_total: string
  liabilities_and_equity_total: string; balanced: boolean
  unmapped?: UnmappedRow[]; unmapped_total?: string
}
/** FIN-RL-02 (ISS-0402): posted accounts the chart of accounts does not know,
 *  left out of the statement — listed instead of dropped silently. */
interface UnmappedRow { account_code: string; amount: string }

function UnmappedNote({ rows, total }: { rows?: UnmappedRow[]; total?: string }) {
  if (!rows || rows.length === 0) return null
  return (
    <Alert tone="warning" className="mb-3" title="Accounts not in the chart of accounts — left out of this statement">
      {rows.map((r) => `${r.account_code}: ${money(r.amount)}`).join('\n')}
      {total !== undefined && `\nTotal left out: ${money(total)}`}
    </Alert>
  )
}
interface IncomeStatement {
  revenue: StatementRow[]; expense: StatementRow[]
  revenue_total: string; expense_total: string; net_income: string; basis: string
  unmapped?: UnmappedRow[]; unmapped_total?: string
}
interface Account { code: string; name: string; is_postable: boolean }

type Tab = 'tb' | 'bs' | 'is' | 'journal'

function num(v: string) { return Number(v) }
// "CA$1,234.00": the currency before the number (ISS-0307); default = book currency.
function money(v: string, ccy?: string | null) {
  return formatAmount(num(v), ccy || 'CAD')
}
/** debit-positive signed value → debit column (or blank) */
function drCol(signed: string) { return num(signed) > 0 ? money(signed) : '' }
function crCol(signed: string) { return num(signed) < 0 ? money(String(-num(signed))) : '' }

function thisMonth() { return currentMonthISO() }   // the plant's month, not UTC

export default function GeneralLedgerPage() {
  const { user } = useAuthStore()
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab>('tb')
  const [period, setPeriod] = useState(thisMonth())
  const [ytd, setYtd] = useState(true)
  const [banner, setBanner] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)
  const [ledgerCode, setLedgerCode] = useState<string | null>(null)
  const [showOpening, setShowOpening] = useState(false)
  const [showClose, setShowClose] = useState(false)

  const { data: perms } = useQuery({
    queryKey: ['coa-permissions'],
    queryFn: () => financeApi.get<{ can_manage: boolean }>('/coa/permissions'),
  })
  const canManage = perms?.can_manage ?? false

  const tb = useQuery({
    queryKey: ['gl-tb', period],
    queryFn: () => financeApi.get<TrialBalance>(`/gl/trial-balance?period=${period}`),
    enabled: tab === 'tb',
  })
  const bs = useQuery({
    queryKey: ['gl-bs', period],
    queryFn: () => financeApi.get<BalanceSheet>(`/gl/balance-sheet?period=${period}`),
    enabled: tab === 'bs',
  })
  const is = useQuery({
    queryKey: ['gl-is', period, ytd],
    queryFn: () => financeApi.get<IncomeStatement>(`/gl/income-statement?period=${period}&ytd=${ytd}`),
    enabled: tab === 'is',
  })
  const journal = useQuery({
    queryKey: ['gl-journal', period],
    queryFn: () => financeApi.get<any[]>(`/gl/journal?period=${period}`),
    enabled: tab === 'journal',
  })

  const flash = (kind: 'ok' | 'err', text: string) => { setBanner({ kind, text }) }
  const refreshAll = () => qc.invalidateQueries({ queryKey: ['gl-tb'] })

  if (!user) return <Navigate to="/login" replace />

  const TABS: [Tab, string][] = [
    ['tb', 'Trial Balance'], ['bs', 'Balance Sheet'], ['is', 'Income Statement'], ['journal', 'Journal'],
  ]

  return (
    <PortalChromeLayout
      activeKey="portal:/finance/gl"
      title="General Ledger"
      subtitle="Trial balance, financial statements, and period close over posted journal vouchers"
    >
      <div className="mx-auto max-w-7xl">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          {TABS.map(([t, label]) => (
            <Button key={t} onClick={() => setTab(t)}
                    variant={tab === t ? 'primary' : 'secondary'} size="md" aria-pressed={tab === t}>
              {label}
            </Button>
          ))}
          <div className="ml-auto flex items-center gap-2">
            <Input type="month" value={period} onChange={(e) => setPeriod(e.target.value)}
                   className="w-40" />
            {canManage && (
              <>
                <Button variant="secondary" size="md" onClick={() => setShowOpening(true)}>
                  <Plus className="h-4 w-4" /> Opening
                </Button>
                <Button variant="secondary" size="md" onClick={() => setShowClose(true)}>
                  <Lock className="h-4 w-4" /> Year-End Close
                </Button>
              </>
            )}
          </div>
        </div>

        {banner && (
          <ActionMessage tone={banner.kind === 'err' ? 'error' : 'success'} onDismiss={() => setBanner(null)} className="mb-3">
            {banner.text}
          </ActionMessage>
        )}

        {tab === 'tb' && <TrialBalanceTab q={tb} onDrill={setLedgerCode} />}
        {tab === 'bs' && <BalanceSheetTab q={bs} />}
        {tab === 'is' && <IncomeStatementTab q={is} ytd={ytd} setYtd={setYtd} />}
        {tab === 'journal' && <JournalTab q={journal} />}
      </div>

      {ledgerCode && (
        <AccountLedgerModal code={ledgerCode} period={period} onClose={() => setLedgerCode(null)} />
      )}
      {showOpening && (
        <OpeningModal onClose={() => setShowOpening(false)}
          onSaved={() => { setShowOpening(false); refreshAll(); flash('ok', 'Opening balance posted') }}
          onError={(m) => flash('err', m)} />
      )}
      {showClose && (
        <CloseYearModal onClose={() => setShowClose(false)}
          onDone={(net) => { setShowClose(false); refreshAll(); flash('ok', `Year closed — net income ${money(net)} swept to Retained Earnings`) }}
          onError={(m) => flash('err', m)} />
      )}
    </PortalChromeLayout>
  )
}

function Balanced({ ok }: { ok: boolean }) {
  return (
    <Badge variant={ok ? 'success' : 'danger'}>
      <Scale className="h-3 w-3" /> {ok ? 'Balanced' : 'Out of balance'}
    </Badge>
  )
}

function TrialBalanceTab({ q, onDrill }: { q: any; onDrill: (c: string) => void }) {
  if (q.isFetching && !q.data) return <LoadingState className="py-10" />
  const tb: TrialBalance | undefined = q.data
  if (!tb) return null
  return (
    <>
      <div className="mb-2 flex justify-end"><Balanced ok={tb.balanced} /></div>
      {/* ISS-0322: scrolls sideways only on a narrow window */}
      <TableScroll scroll="x" bare className="rounded-lg border border-line">
        <Table density="compact" fit>
          <THead>
            <Tr>
              <Th className="w-20">Code</Th>
              <Th>Account</Th>
              <Th align="right" className="w-28 ">Opening</Th>
              <Th align="right" className="w-28 ">Period Dr</Th>
              <Th align="right" className="w-28 ">Period Cr</Th>
              <Th align="right" className="w-28 ">Closing Dr</Th>
              <Th align="right" className="w-28 ">Closing Cr</Th>
            </Tr>
          </THead>
          <TBody>
            {tb.rows.length === 0 && (
              <Tr><Td align="center" colSpan={7} className="text-fg-muted">No activity in {tb.period}.</Td></Tr>
            )}
            {tb.rows.map((r, i) => (
              <Tr key={r.account_code} onClick={() => onDrill(r.account_code)}
                  className={cn('cursor-pointer border-t border-line-subtle hover:bg-primary-50/40', i % 2 && 'bg-surface-subtle/40')}>
                <Td className="font-mono text-xs whitespace-nowrap">{r.account_code}</Td>
                <Td><ClampText>{r.account_name}</ClampText></Td>
                <Td align="right" className="font-mono text-fg-muted whitespace-nowrap">{r.opening !== '0.00' ? money(r.opening) : '—'}</Td>
                <Td align="right" className="font-mono whitespace-nowrap">{r.period_debit !== '0.00' ? money(r.period_debit) : ''}</Td>
                <Td align="right" className="font-mono whitespace-nowrap">{r.period_credit !== '0.00' ? money(r.period_credit) : ''}</Td>
                <Td align="right" className="font-mono whitespace-nowrap">{drCol(r.closing)}</Td>
                <Td align="right" className="font-mono whitespace-nowrap">{crCol(r.closing)}</Td>
              </Tr>
            ))}
          </TBody>
          <TFoot>
            <Tr className="border-t-2 bg-surface-subtle font-semibold">
              <Td colSpan={3}>Totals</Td>
              <Td align="right" className="font-mono whitespace-nowrap">{money(tb.totals.period_debit)}</Td>
              <Td align="right" className="font-mono whitespace-nowrap">{money(tb.totals.period_credit)}</Td>
              <Td align="right" className="font-mono whitespace-nowrap" colSpan={2}>
                {tb.balanced ? 'debits = credits' : 'imbalance!'}
              </Td>
            </Tr>
          </TFoot>
        </Table>
      </TableScroll>
      <p className="mt-2 text-xs text-fg-muted">Click a row to open its account ledger.</p>
    </>
  )
}

function StatementTable({ title, rows, total }: { title: string; rows: StatementRow[]; total: string }) {
  return (
    <div className="mb-4">
      <h3 className="mb-1 text-sm font-semibold text-fg-secondary">{title}</h3>
      <TableScroll scroll="x" bare className="rounded-lg border border-line">
        <Table density="compact" fit>
          <TBody>
            {rows.length === 0 && <Tr><Td className="text-fg-muted">—</Td></Tr>}
            {rows.map((r) => (
              <Tr key={r.account_code + r.account_name} className="first:border-t-0">
                <Td className="w-20 font-mono text-xs text-fg-muted whitespace-nowrap">{r.account_code}</Td>
                <Td><ClampText>{r.account_name}</ClampText></Td>
                <Td align="right" className="font-mono whitespace-nowrap">{money(r.amount)}</Td>
              </Tr>
            ))}
            <Tr className="border-t-2 bg-surface-subtle font-semibold">
              <Td colSpan={2}>Total {title}</Td>
              <Td align="right" className="font-mono whitespace-nowrap">{money(total)}</Td>
            </Tr>
          </TBody>
        </Table>
      </TableScroll>
    </div>
  )
}

function BalanceSheetTab({ q }: { q: any }) {
  if (q.isFetching && !q.data) return <LoadingState className="py-10" />
  const bs: BalanceSheet | undefined = q.data
  if (!bs) return null
  return (
    <>
      <div className="mb-2 flex justify-end"><Balanced ok={bs.balanced} /></div>
      <UnmappedNote rows={bs.unmapped} total={bs.unmapped_total} />
      <StatementTable title="Assets" rows={bs.assets} total={bs.assets_total} />
      <StatementTable title="Liabilities" rows={bs.liabilities} total={bs.liabilities_total} />
      <StatementTable title="Equity" rows={bs.equity} total={bs.equity_total} />
      <div className="flex justify-end gap-8 rounded-lg bg-surface-subtle px-4 py-3 text-sm font-semibold">
        <span>Assets: <span className="font-mono">{money(bs.assets_total)}</span></span>
        <span>Liabilities + Equity: <span className="font-mono">{money(bs.liabilities_and_equity_total)}</span></span>
      </div>
    </>
  )
}

function IncomeStatementTab({ q, ytd, setYtd }: { q: any; ytd: boolean; setYtd: (v: boolean) => void }) {
  const s: IncomeStatement | undefined = q.data
  return (
    <>
      <div className="mb-2 flex items-center justify-end gap-2 text-sm">
        <label className="flex items-center gap-1.5 text-fg-secondary">
          <Checkbox checked={ytd} onChange={(e) => setYtd(e.target.checked)} /> Year-to-date
        </label>
      </div>
      {q.isFetching && !s ? <LoadingState className="py-10" /> : s && (
        <>
          <UnmappedNote rows={s.unmapped} total={s.unmapped_total} />
          <StatementTable title="Revenue" rows={s.revenue} total={s.revenue_total} />
          <StatementTable title="Expenses" rows={s.expense} total={s.expense_total} />
          <div className="flex justify-end rounded-lg bg-surface-subtle px-4 py-3 text-base font-semibold">
            Net income: <span className={cn('ml-2 font-mono', num(s.net_income) >= 0 ? 'text-success-fg' : 'text-danger-fg')}>
              {money(s.net_income)}</span>
          </div>
        </>
      )}
    </>
  )
}

function JournalTab({ q }: { q: any }) {
  if (q.isFetching && !q.data) return <LoadingState className="py-10" />
  const entries: any[] = q.data ?? []
  if (entries.length === 0) return <div className="rounded-lg border border-dashed border-line-strong p-10 text-center text-sm text-fg-muted">No posted journal vouchers this period.</div>
  return (
    <div className="space-y-3">
      {entries.map((e) => (
        <div key={e.jv_id} className="overflow-hidden rounded-lg border border-line">
          <div className="flex items-center justify-between bg-surface-subtle px-3 py-2 text-sm">
            <span className="font-mono text-xs">{formatDate(e.date)} · {e.source}</span>
            <Badge variant="outline" className="bg-surface font-mono">{e.jv_number}</Badge>
          </div>
          <TableScroll scroll="x" bare>
          <Table density="compact" fit>
            <TBody>
              {e.lines.map((l: any, i: number) => (
                <Tr key={i}>
                  <Td className="w-20 font-mono text-xs text-fg-muted whitespace-nowrap">{l.account_code ?? '—'}</Td>
                  <Td><ClampText>{l.partner_name || l.summary || '—'}</ClampText></Td>
                  <Td align="right" className="w-28 font-mono whitespace-nowrap">{num(l.debit) ? money(l.debit) : ''}</Td>
                  <Td align="right" className="w-28 font-mono whitespace-nowrap">{num(l.credit) ? money(l.credit) : ''}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
          </TableScroll>
        </div>
      ))}
    </div>
  )
}

// ── account ledger drilldown ────────────────────────────────────────────────────
function AccountLedgerModal({ code, period, onClose }: { code: string; period: string; onClose: () => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ['gl-ledger', code, period],
    queryFn: () => financeApi.get<any>(`/gl/account/${code}?period=${period}`),
  })
  return (
    // Read-only: closes on Escape (ISS-0347).
    <Modal open onClose={onClose} title={`Ledger — ${code} ${data?.account_name ?? ''} · ${period}`}
      icon={<BookOpen className="h-4 w-4" />} size="full" className="max-w-3xl">
      {isLoading ? <LoadingState className="py-10" /> : data && (
        <>
          <div className="mb-2 flex justify-between text-sm text-fg-secondary">
            <span>Opening: <span className="font-mono">{money(data.opening)}</span></span>
            <span>Closing: <span className="font-mono font-semibold">{money(data.closing)}</span></span>
          </div>
          <TableScroll bare maxHeight="max-h-96" className="rounded-lg border border-line">
            <Table density="compact" fit>
              <THead>
                <Tr>
                  <Th className="w-24">Date</Th>
                  <Th>Source</Th>
                  <Th align="right" className="w-24 ">Debit</Th>
                  <Th align="right" className="w-24 ">Credit</Th>
                  <Th align="right" className="w-28 ">Balance</Th>
                </Tr>
              </THead>
              <TBody>
                {data.entries.length === 0 && (
                  <Tr><Td align="center" colSpan={5} className="text-fg-muted">No movement this period.</Td></Tr>
                )}
                {data.entries.map((en: any, i: number) => (
                  <Tr key={i}>
                    <Td className="whitespace-nowrap font-mono text-xs text-fg-secondary">{formatDate(en.date)}</Td>
                    <Td>
                      <ClampText title={en.partner_name ? `${en.source} · ${en.partner_name}` : en.source}>
                        <span className="font-mono text-xs">{en.source}</span>
                        {en.partner_name && <span className="ml-1 text-fg-muted">· {en.partner_name}</span>}
                      </ClampText>
                    </Td>
                    <Td align="right" className="font-mono whitespace-nowrap">{num(en.debit) ? money(en.debit) : ''}</Td>
                    <Td align="right" className="font-mono whitespace-nowrap">{num(en.credit) ? money(en.credit) : ''}</Td>
                    <Td align="right" className="font-mono whitespace-nowrap">{money(en.balance)}</Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          </TableScroll>
        </>
      )}
    </Modal>
  )
}

// ── opening balance modal ───────────────────────────────────────────────────────
interface OpenLine { account_code: string; side: 'debit' | 'credit'; amount: string }

function OpeningModal({ onClose, onSaved, onError }: {
  onClose: () => void; onSaved: () => void; onError: (m: string) => void
}) {
  const [asOf, setAsOf] = useState(todayISO())
  const [lines, setLines] = useState<OpenLine[]>([{ account_code: '', side: 'debit', amount: '' }])
  const [busy, setBusy] = useState(false)

  const { data: accounts = [] } = useQuery({
    queryKey: ['coa-postable'],
    queryFn: () => financeApi.get<Account[]>('/coa?postable_only=true'),
  })

  const totals = useMemo(() => {
    let dr = 0, cr = 0
    for (const l of lines) {
      const a = Number(l.amount) || 0
      if (l.side === 'debit') dr += a; else cr += a
    }
    return { dr, cr, balanced: dr === cr && dr > 0 }
  }, [lines])

  const setLine = (i: number, patch: Partial<OpenLine>) =>
    setLines((p) => p.map((l, idx) => idx === i ? { ...l, ...patch } : l))

  const save = async () => {
    const clean = lines.filter((l) => l.account_code && Number(l.amount) > 0)
    if (clean.length === 0) return onError('Add at least one line')
    if (!totals.balanced) return onError('Debits must equal credits')
    setBusy(true)
    try {
      await financeApi.post('/gl/opening-balance', {
        as_of: asOf,
        lines: clean.map((l) => ({
          account_code: l.account_code,
          debit: l.side === 'debit' ? Number(l.amount).toFixed(2) : '0',
          credit: l.side === 'credit' ? Number(l.amount).toFixed(2) : '0',
        })),
      })
      onSaved()
    } catch (e) { onError((e as Error).message) } finally { setBusy(false) }
  }

  return (
    // A form: closes by its buttons only, no backdrop, no Escape (ISS-0348).
    <Modal open onClose={onClose} title="Post opening balance" closeOnEscape={false}
      icon={<BookOpen className="h-4 w-4" />} size="full" className="max-w-3xl"
      footer={<>
        <Button type="button" variant="secondary" size="md" onClick={onClose}>Cancel</Button>
        <Button type="button" size="md" onClick={save} disabled={busy || !totals.balanced} loading={busy} icon={<Check className="h-4 w-4" />}>
          Post
        </Button>
      </>}>
      <p className="mb-3 text-xs text-fg-muted">
        Enter the migrated (NC65) trial balance as one balanced opening journal at cut-over.
      </p>
      <label className="mb-3 flex w-48 flex-col gap-1 text-sm">
        <span className="text-fg-secondary">As-of date</span>
        <Input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
      </label>
      <div className="space-y-2">
        {lines.map((l, i) => (
          <div key={i} className="grid grid-cols-[1fr_7rem_8rem_auto] items-center gap-2">
            <Select value={l.account_code} onChange={(e) => setLine(i, { account_code: e.target.value })}>
              <option value="">Select account…</option>
              {accounts.map((a) => <option key={a.code} value={a.code}>{a.code} · {a.name}</option>)}
            </Select>
            <Select value={l.side} onChange={(e) => setLine(i, { side: e.target.value as 'debit' | 'credit' })}>
              <option value="debit">Debit</option>
              <option value="credit">Credit</option>
            </Select>
            <Input type="number" step="0.01" value={l.amount} placeholder="0.00"
                   onChange={(e) => setLine(i, { amount: e.target.value })}
                   className="text-right font-mono" />
            <IconButton variant="danger-ghost" size="icon-sm" label="Remove" onClick={() => setLines((p) => p.filter((_, idx) => idx !== i))} icon={<Trash2 className="h-4 w-4" />}
                   />
          </div>
        ))}
      </div>
      <Button variant="secondary" size="md" onClick={() => setLines((p) => [...p, { account_code: '', side: 'debit', amount: '' }])}
              className={cn('mt-2')}>
        <Plus className="h-4 w-4" /> Add line
      </Button>

      <div className="mt-4 flex items-center justify-end gap-6 border-t border-line-subtle pt-3 text-sm">
        <span>Debits: <span className="font-mono">{money(String(totals.dr))}</span></span>
        <span>Credits: <span className="font-mono">{money(String(totals.cr))}</span></span>
        <Balanced ok={totals.balanced} />
      </div>
    </Modal>
  )
}

// ── year-end close modal ─────────────────────────────────────────────────────────
function CloseYearModal({ onClose, onDone, onError }: {
  onClose: () => void; onDone: (net: string) => void; onError: (m: string) => void
}) {
  const [year, setYear] = useState(() => Number(todayISO().slice(0, 4)))
  const [busy, setBusy] = useState(false)

  const run = async () => {
    setBusy(true)
    try {
      const r = await financeApi.post<{ net_income: string; already_closed: boolean }>(
        '/gl/close-year', { fiscal_year: year })
      if (r.already_closed) return onError(`Fiscal year ${year} is already closed`)
      onDone(r.net_income)
    } catch (e) { onError((e as Error).message) } finally { setBusy(false) }
  }

  return (
    // A form: closes by its buttons only, no backdrop, no Escape (ISS-0348).
    <Modal open onClose={onClose} title="Year-end close" closeOnEscape={false}
      icon={<BookOpen className="h-4 w-4" />} size="full" className="max-w-md"
      footer={<>
        <Button type="button" variant="secondary" size="md" onClick={onClose}>Cancel</Button>
        <Button type="button" size="md" onClick={run} disabled={busy} loading={busy} icon={<CalendarClock className="h-4 w-4" />}>
          Run Close
        </Button>
      </>}>
      <p className="mb-3 text-sm text-fg-secondary">
        Sweep all revenue and expense balances for the fiscal year into Retained Earnings (3100),
        zeroing the P&L for the new year. This posts one balanced closing journal dated Dec 31.
      </p>
      <label className="flex w-40 flex-col gap-1 text-sm">
        <span className="text-fg-secondary">Fiscal year</span>
        <Input type="number" value={year} onChange={(e) => setYear(Number(e.target.value))}
               className="font-mono" />
      </label>
    </Modal>
  )
}
