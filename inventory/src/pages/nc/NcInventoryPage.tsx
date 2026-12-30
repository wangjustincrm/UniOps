// Inventory → NC Inventory (design §6, §7.2): NC's three ledgers — stock (IC),
// cost (IA), general ledger (GL) — as of any date.
//
// Date, material class, tab, search and the Stock tab's own filters live in the
// URL so a view is linkable and the tab shell restores it. The date is a plain "YYYY-MM-DD" on the plant's clock
// and is sent to inventory-api exactly as picked: it never goes through
// new Date() (that would read it as UTC midnight — the previous day here).
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { AlertTriangle, BookOpen, Coins, Package, Search, X } from 'lucide-react'
import { PageTitle, PageDescription, Badge, IconButton, Input, Select, Tabs } from '@uniops/shell'
import { displayTimeZone, formatAgo, formatDate } from '@/lib/utils'
import { formatDateTimeToronto, todayToronto } from '@/lib/time'
import { MATERIAL_CLASSES, WAREHOUSE_CLASSES, ncApi, type NcMeta } from './ncApi'
import { ErrorBox } from './NcUi'
import { useUrlParams, useUrlSearch } from '@/hooks/useUrlFilters'
import { StockTab } from './StockTab'
import { CostTab } from './CostTab'
import { LedgerTab } from './LedgerTab'

const TABS = [
  { key: 'stock', label: 'Stock (IC)', icon: Package,
    hint: 'On-hand quantity by warehouse, material and batch — from NC inventory movements' },
  { key: 'cost', label: 'Cost (IA)', icon: Coins,
    hint: 'Quantity and value per material — from the NC inventory accounting ledger' },
  { key: 'ledger', label: 'Ledger (GL)', icon: BookOpen,
    hint: 'Inventory accounts by material — from NC general ledger vouchers' },
] as const

type TabKey = typeof TABS[number]['key']

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/

function IaBadge({ ia }: { ia: NcMeta['ia'] }) {
  if (ia.status === 'closed') return <Badge variant="success">IA period closed</Badge>
  if (ia.status === 'open_costed') return <Badge variant="warning">IA period open — costs calculated</Badge>
  // Short badge; the long sentence goes in IaNote below, where it can wrap
  // (a Shell badge stays on one line and was cut off, ISS-0420).
  return <Badge variant="danger">IA period open — costs incomplete</Badge>
}

function IaNote({ ia }: { ia: NcMeta['ia'] }) {
  if (ia.status === 'closed' || ia.status === 'open_costed') return null
  return (
    <p className="text-xs text-danger-fg">
      {ia.uncosted_rows.toLocaleString('en-US')} outbound rows are not yet costed, so IA amounts are incomplete.
    </p>
  )
}

function MetaStrip({ date }: { date: string }) {
  const q = useQuery({
    queryKey: ['nc', 'meta', date],
    queryFn: () => ncApi.meta(date),
    // Keeps "synced 6 min ago" honest on a screen left open.
    refetchInterval: 60_000,
  })
  if (q.isLoading) return <p className="text-xs text-fg-muted">Loading NC status…</p>
  if (q.isError) return <ErrorBox error={q.error} fallback="Could not load NC status." />
  const m = q.data!
  const age = m.sync.last_success_at ? formatAgo(m.sync.last_success_at) : null
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-fg-muted">
        <span>
          As of {formatDate(m.date)} ({displayTimeZone()}) · NC clock cutoff {formatDate(m.nc_cutoff.slice(0, 10))} {m.nc_cutoff.slice(11, 16)} ({m.nc_time_zone})
        </span>
        <IaBadge ia={m.ia} />
        <span title={m.sync.last_success_at ? formatDateTimeToronto(m.sync.last_success_at) : undefined}>
          {age ? `NC data synced ${age}` : 'NC data never synced'}
        </span>
      </div>
      <IaNote ia={m.ia} />
      {m.sync.tieout_ok === false && (
        <p role="alert" className="flex items-start gap-1.5 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            NC data does not tie out to NC ({m.sync.tieout_issue_count.toLocaleString('en-US')} issues) — see{' '}
            <Link to="/settings" className="font-medium underline">Settings</Link>
          </span>
        </p>
      )}
    </div>
  )
}

export default function NcInventoryPage() {
  const [searchParams, setParams] = useUrlParams()
  const today = todayToronto()

  const rawDate = searchParams.get('date')
  const date = rawDate && DATE_ONLY.test(rawDate) && rawDate <= today ? rawDate : today
  const rawTab = searchParams.get('tab')
  const tab: TabKey = TABS.some((t) => t.key === rawTab) ? (rawTab as TabKey) : 'stock'
  const rawClass = searchParams.get('class') ?? ''
  const classCode = MATERIAL_CLASSES.some((c) => c.code === rawClass) ? rawClass : ''

  const group = searchParams.get('group') === 'material' ? 'material' : 'batch'
  const inUrl = (searchParams.get('wh') ?? '').split(',')
  const warehouseClasses = WAREHOUSE_CLASSES.map((c) => c.key).filter((key) => inUrl.includes(key))
  const { input: searchInput, setInput: setSearchInput, search } = useUrlSearch()

  const filters = { date, classCode, search }

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <PageTitle>NC Inventory</PageTitle>
          <PageDescription>{TABS.find((t) => t.key === tab)?.hint}</PageDescription>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-fg-secondary">
            Date
            <Input
              type="date"
              value={date}
              max={today}
              onChange={(e) => {
                const v = e.target.value
                // Keep the URL clean on "today" so a bookmark keeps meaning today.
                if (v && DATE_ONLY.test(v) && v <= today) setParams({ date: v === today ? '' : v })
              }}
            />
          </label>
          <label className="flex items-center gap-2 text-xs text-fg-secondary">
            Material class
            <Select value={classCode} onChange={(e) => setParams({ class: e.target.value })}>
              <option value="">All</option>
              {MATERIAL_CLASSES.map((c) => (
                <option key={c.code} value={c.code}>{c.code} {c.label}</option>
              ))}
            </Select>
          </label>
          <div className="flex h-9 w-64 items-center gap-2 rounded-lg border border-line-strong bg-surface px-3 transition-colors duration-150 focus-within:border-accent focus-within:shadow-focus">
            <Search aria-hidden className="h-4 w-4 shrink-0 text-fg-muted" />
            <Input bare
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder={tab === 'ledger' ? 'Material, name or account…' : tab === 'stock'
                ? 'Material, name or batch…' : 'Material or name…'}
              aria-label="Search"
              maxLength={100}
              className="w-full"
            />
            {searchInput && (
              <IconButton variant="subtle" size="icon-xs" type="button" onClick={() => setSearchInput('')} label="Clear search"
                className="shrink-0"
                icon={<X className="h-4 w-4" />} />
            )}
          </div>
        </div>
      </header>

      <MetaStrip date={date} />

      <Tabs<TabKey>
        items={TABS.map(({ key, label, icon: Icon }) => ({
          key, label: <span className="inline-flex items-center gap-1.5"><Icon aria-hidden className="h-4 w-4" />{label}</span>,
        }))}
        value={tab}
        onChange={(key) => setParams({ tab: key === 'stock' ? '' : key })}
      />

      {tab === 'stock' && (
        <StockTab
          {...filters}
          group={group}
          onGroup={(g) => setParams({ group: g === 'material' ? g : '' })}
          classes={warehouseClasses}
          onClasses={(keys) => setParams({ wh: keys.join(',') })}
        />
      )}
      {tab === 'cost' && <CostTab {...filters} />}
      {tab === 'ledger' && (
        <LedgerTab
          {...filters}
          includeUnposted={searchParams.get('unposted') !== '0'}
          onIncludeUnposted={(v) => setParams({ unposted: v ? '' : '0' })}
        />
      )}
    </div>
  )
}
