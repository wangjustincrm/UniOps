/**
 * The management dashboard.
 *
 * Round 9 (q9-other) set the order, in HSE's words: "5 boxes across the top —
 * days since last medical incident, total medical incidents recorded for the
 * year, total first aid, total medical aid, total lost time"; "move the
 * injuries this year graphic down below the 5 boxes"; "leave the recordable
 * incident rate, lost time hours, incident cost after the injuries this year
 * box"; near misses "on its own later down the dashboard"; and in separate
 * boxes the monthly scorecards and a chart by supervisor. Round 10 settled
 * that the colours and the chart styles are HSE's, set once for everybody
 * under Settings → Dashboard.
 *
 * Kept from before:
 *
 *   **Days since the last medical incident counts injuries only.** Counting
 *   everything meant reporting a good catch reset it to zero, which punishes
 *   the reporting it exists to encourage.
 *
 *   **A missing figure says what is missing.** A zero injury rate reads like a
 *   good year rather than like a missing divisor; a cost that only some
 *   incidents carry says how many.
 *
 *   **Every number that is a count opens the records it counted**, through the
 *   register's own filters and its own access rules.
 *
 * Charts are divs and plain SVG (components/dashboard/charts.tsx): no charting
 * library, and these print.
 */
import TabLink from '@/components/TabLink'
import { DashboardTitles, MonthChange } from '@/components/dashboard/MonthChange'
import { INVESTIGATIONS_NOTE, Outstanding, Tile } from '@/components/dashboard/Tile'
import { Fragment, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { TrendingUp } from 'lucide-react'
import { api } from '@/lib/api'
import { formatAreaPath } from '@/lib/areaPath'
import { SectionTitle } from '@/components/ui'
import { formatDate } from '@/lib/formatDate'
import { usePermissions } from '@/hooks/usePermissions'
import {
  Bars, BodyMap, Donut, Legend, MONTH_NAMES, MonthColumns, StackedColumns,
  type CountRow,
} from '@/components/dashboard/charts'

interface Headline {
  year: number; incidents: number; injuries: number; first_aid: number; medical: number
  lost_time: number; recordable: number; rir: number | null
  lost_time_rate: number | null; dart_rate: number | null
  days_since_last_incident: number | null
  cost_total: number; cost_average: number | null; cost_known_count: number
  lost_time_hours: number; rir_note: string | null
  /** UAT 19 (SF-15): lost-time injuries with no hours entered; what the cost still needs. */
  lost_time_hours_missing?: number; cost_note?: string | null
  /** UAT 22: the counts behind the rates, and the closure rate in DART's place. */
  dart?: number; hours_worked?: number | null
  capa_total?: number; capa_closed?: number; capa_closure_rate?: number | null
}
interface MonthRow { month: string; first_aid: number; medical_aid: number; lost_time: number }
interface NearMissRow { month: string; this_year: number; last_year: number; closed?: number }
interface BodyRow extends CountRow { region?: string | null }
interface ResolutionRow {
  month: string; reported: number; closed: number; average_days: number | null; still_open: number
  /** UAT 20: this month's colour under HSE's numbers. */
  tone?: Tone
}
interface CapaRow { month: string; created: number; resolved: number }
interface AssessmentRow { month: string; count: number; capa_resolved: number }
interface HazardMonthRow { month: string; created: number; eliminated: number }
type Tone = 'good' | 'warn' | 'bad' | null
interface MonthChangeData {
  month: string; previous: string
  this: Record<string, number>; last: Record<string, number>
}
interface Dashboard {
  headline: Headline
  month_change: MonthChangeData
  medical_events: MonthRow[]
  near_misses: NearMissRow[]
  body_parts: BodyRow[]
  body_map: { regions: Record<string, number>; off_picture: BodyRow[] }
  injured_departments: CountRow[]
  /** Round 12 / UAT 21: by the plant area of kind Department. */
  injured_plant_departments?: CountRow[]
  injured_locations: CountRow[]
  /** UAT 21: the Food Safety dashboard's investigations, for every other incident. */
  investigations?: { open: number; under_investigation: number; closed: number }
  resolution: ResolutionRow[]
  capa: CapaRow[]
  /** UAT 20: corrective actions not closed (nor cancelled) today, any year. */
  capa_outstanding?: number
  assessments: AssessmentRow[]
  /** UAT 22: hazards of the year by "judged on"; created and eliminated each
   *  month; every one not eliminated, any year. */
  hazards_judged_on?: CountRow[]
  hazards_by_month?: HazardMonthRow[]
  hazards_not_eliminated?: number
  jhsc: {
    available: boolean
    reason: string | null
    months?: { id: string; month: string; held_on: string | null; present: number; invited: number }[]
    members?: number
  }
  tones: Record<string, Tone>
  chart_styles: Record<string, string>
}
interface Settings {
  thresholds: Record<string, { good: number; bad: number }>
  metrics: { key: string; label: string; higher_is_better: boolean }[]
  regions: { key: string; label: string }[]
}
interface SupervisorRecord { id: string; ref: string | null; title: string | null; at: string | null; path: string }
interface SupervisorColumn {
  supervisor_id: string | null; name: string
  near_miss: number; hazard_assessment: number; toolbox_talk: number
  /** UAT 20: somebody with no supervisor, under their own name. */
  own?: boolean
}

/** Severity light to dark, so the serious end of every bar is the same colour
 *  and the same side throughout the page. */
const SEVERITY = [
  { key: 'first_aid', label: 'First aid', cls: 'bg-primary-300' },
  { key: 'medical_aid', label: 'Medical aid', cls: 'bg-warning-400' },
  { key: 'lost_time', label: 'Lost time', cls: 'bg-danger-500' },
] as const

/* What a tone looks like. The word travels with the colour (in the title and
   for screen readers), so the box does not rely on colour alone. */
const TONE_STYLE: Record<string, { box: string; value: string; word: string }> = {
  good: { box: 'border-success-300 bg-success-50', value: 'text-success-800', word: 'On target' },
  warn: { box: 'border-warning-300 bg-warning-50', value: 'text-warning-800', word: 'Watch' },
  bad: { box: 'border-danger-300 bg-danger-50', value: 'text-danger-700', word: 'Off target' },
}
const NO_TONE = { box: 'border-neutral-200 bg-white', value: 'text-neutral-900', word: '' }
/* ★ UAT 20: a bar in the colour its own value earns. */
const TONE_BAR: Record<string, string> = {
  good: 'bg-success-500', warn: 'bg-warning-400', bad: 'bg-danger-500',
}

/**
 * A link from a figure to the records it was counted from.
 *
 * ★ The parameters are the server's own, and they say the same thing the
 * figure's own query says — same year boundary, same definition of
 * "recordable", same null department. A drill-down that lands on a list
 * filtered by something merely *near* the number is worse than none.
 */
function drillTo(year: number, via: string, params: Record<string, string | string[] | undefined>): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    for (const one of Array.isArray(v) ? v : [v]) if (one) q.append(k, one)
  }
  q.set('occurred_from', `${year}-01-01`)
  q.set('occurred_to', `${year}-12-31`)
  // ★ UAT 19: drafts out, as every figure here counts them.
  q.set('sent_only', 'true')
  q.set('via', via)
  return `/incidents?${q.toString()}`
}

/** The same, for one month. Day 0 of the next month is this month's last. */
function monthDrill(year: number, monthIndex: number, via: string,
                    params: Record<string, string | string[] | undefined>): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  const last = new Date(year, monthIndex + 1, 0).getDate()
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    for (const one of Array.isArray(v) ? v : [v]) if (one) q.append(k, one)
  }
  q.set('occurred_from', `${year}-${pad(monthIndex + 1)}-01`)
  q.set('occurred_to', `${year}-${pad(monthIndex + 1)}-${pad(last)}`)
  q.set('sent_only', 'true')
  q.set('via', `${via} ${year}`)
  return `/incidents?${q.toString()}`
}

const pad2 = (n: number) => String(n).padStart(2, '0')

/**
 * ★ UAT 19: a bar that counts something other than incidents opens Reports,
 * narrowed to the same month the bar is — grouped in plant time there as it
 * is here — with the records listed. `filters` are the engine's own
 * `dimension:value`.
 */
function reportDrill(entity: string, year: number, monthIndex: number, via: string,
                     filters: string[] = []): string {
  const q = new URLSearchParams({ entity })
  q.append('filter', `month:${year}-${pad2(monthIndex + 1)}`)
  for (const f of filters) q.append('filter', f)
  q.set('records', '1')
  q.set('via', `${via} ${MONTH_NAMES[monthIndex]} ${year}`)
  return `/reports?${q.toString()}`
}

/** ★ UAT 19: the hazards recorded in a month, eliminated ones included — what
 *  the hazard assessments chart counts. */
function hazardDrill(year: number, monthIndex: number): string {
  const last = new Date(year, monthIndex + 1, 0).getDate()
  const q = new URLSearchParams({
    recorded_from: `${year}-${pad2(monthIndex + 1)}-01`,
    recorded_to: `${year}-${pad2(monthIndex + 1)}-${pad2(last)}`,
    eliminated: 'include',
    via: `hazard assessments recorded in ${MONTH_NAMES[monthIndex]} ${year}`,
  })
  return `/hazards?${q.toString()}`
}

/** ★ UAT 22: the hazards eliminated in a month — the chart's green bar. */
function eliminatedDrill(year: number, monthIndex: number): string {
  const last = new Date(year, monthIndex + 1, 0).getDate()
  const q = new URLSearchParams({
    eliminated_from: `${year}-${pad2(monthIndex + 1)}-01`,
    eliminated_to: `${year}-${pad2(monthIndex + 1)}-${pad2(last)}`,
    eliminated: 'include',
    via: `hazards eliminated in ${MONTH_NAMES[monthIndex]} ${year}`,
  })
  return `/hazards?${q.toString()}`
}

/** ★ UAT 22: a whole year in Reports, with the records listed. */
function yearReport(entity: string, year: number, via: string, filters: string[] = []): string {
  const q = new URLSearchParams({ entity })
  q.append('filter', `year:${year}`)
  for (const f of filters) q.append('filter', f)
  q.set('records', '1')
  q.set('via', via)
  return `/reports?${q.toString()}`
}

/** What "still open" means in the register: sent, and not closed. */
const OPEN_STATUSES = ['submitted', 'under_investigation', 'investigated', 'pending_closure']

function DrillLink({ to, children, className = '' }: {
  to: string; children: React.ReactNode; className?: string
}) {
  return (
    <TabLink to={to}
          className={`rounded-sm underline decoration-transparent underline-offset-2 transition-colors hover:decoration-current focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 ${className}`}>
      {children}
    </TabLink>
  )
}

function Panel({ title, children, note, className = '', aside }: {
  title: string; children: React.ReactNode; note?: string; className?: string; aside?: React.ReactNode
}) {
  return (
    <section className={`rounded-xl border border-neutral-200 bg-white p-4 ${className}`}>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <SectionTitle className="mb-0">{title}</SectionTitle>
        {aside}
      </div>
      {children}
      {note && <p className="mt-2.5 text-[11px] leading-relaxed text-neutral-400">{note}</p>}
    </section>
  )
}

/** "Green above 15, red below 5" — what the colour on a box means, in words. */
function thresholdWords(key: string, settings: Settings | undefined): string | null {
  const pair = settings?.thresholds[key]
  const metric = settings?.metrics.find((m) => m.key === key)
  if (!pair || !metric) return null
  return metric.higher_is_better
    ? `Green above ${pair.good}, red below ${pair.bad}, yellow between.`
    : `Green below ${pair.good}, red above ${pair.bad}, yellow between.`
}

function Box({ value, label, tone, to, explain, empty, change }: {
  value: number | null; label: string; tone: Tone; to?: string
  explain: string | null
  /** Said instead of a number when there is none. */
  empty?: string
  /** UAT 14: this month's count and its arrow, top right. */
  change?: React.ReactNode
}) {
  const t = tone ? TONE_STYLE[tone] : NO_TONE
  return (
    <div className={`relative flex min-h-[104px] flex-col justify-between rounded-xl border p-4 ${t.box}`}
         title={[t.word, explain].filter(Boolean).join(' — ') || undefined}>
      {change && <div className="absolute right-3 top-2.5">{change}</div>}
      <p className={`text-4xl font-bold tabular-nums leading-none ${t.value}`}>
        {value === null ? (
          <span className="text-base font-semibold text-neutral-600">{empty ?? '—'}</span>
        ) : to ? <DrillLink to={to}>{value}</DrillLink> : value}
      </p>
      <p className="mt-2 text-[11px] font-semibold uppercase tracking-wide text-neutral-600">
        {label}
        {t.word && <span className="sr-only"> — {t.word}</span>}
      </p>
    </div>
  )
}

function Stat({ value, label, sub, subTo, note }: {
  value: string | number; label: string; sub?: React.ReactNode; subTo?: string
  /** ★ UAT 22: what the figure counts, in words, under it. */
  note?: string
}) {
  return (
    <div>
      <p className="text-xl font-bold tabular-nums leading-none text-neutral-900">{value}</p>
      <p className="mt-1 text-[11px] font-medium uppercase tracking-wide text-neutral-500">{label}</p>
      {sub && (
        <p className="mt-0.5 text-[11px] text-neutral-400">
          {subTo ? <DrillLink to={subTo}>{sub}</DrillLink> : sub}
        </p>
      )}
      {note && <p className="mt-0.5 text-[11px] leading-snug text-neutral-400">{note}</p>}
    </div>
  )
}

function EmptyNote({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-lg border border-dashed border-neutral-200 px-3 py-6 text-center text-sm text-neutral-500">
      {children}
    </p>
  )
}

const SUPERVISOR_PARTS = [
  { key: 'near_miss', label: 'Near misses', cls: 'bg-warning-400' },
  { key: 'hazard_assessment', label: 'Hazard assessments', cls: 'bg-primary-300' },
  { key: 'toolbox_talk', label: 'Toolbox talks', cls: 'bg-primary-700' },
]

/** Round 9: "a stacked column graph … grouped by supervisor for the current
 *  month. create a button on the graph to see last months data." HSE only. */
function SupervisorPanel({ className = 'lg:col-span-2' }: { className?: string }) {
  const [ago, setAgo] = useState<0 | 1>(0)
  // ★ UAT 19: a part of a column picked, and the records it counted.
  const [picked, setPicked] = useState<{ column: string; part: string } | null>(null)
  const now = new Date()
  const at = new Date(now.getFullYear(), now.getMonth() - ago, 1)
  const month = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}`
  const q = useQuery({
    queryKey: ['dashboard', 'supervisor-activity', month],
    queryFn: () => api.get<{ month: string; rows: SupervisorColumn[]; unassigned: SupervisorColumn | null }>(
      `/api/v1/dashboard/supervisor-activity?month=${month}`),
  })
  const records = useQuery({
    queryKey: ['dashboard', 'supervisor-activity', month, picked],
    queryFn: () => api.get<SupervisorRecord[]>(
      `/api/v1/dashboard/supervisor-activity/records?month=${month}&part=${picked!.part}&supervisor=${picked!.column}`),
    enabled: picked !== null,
  })
  const columns = [...(q.data?.rows ?? []), ...(q.data?.unassigned ? [q.data.unassigned] : [])]
    .map((c) => ({ key: c.supervisor_id ?? 'none', name: c.name,
                   values: { near_miss: c.near_miss, hazard_assessment: c.hazard_assessment,
                             toolbox_talk: c.toolbox_talk } }))
  return (
    <Panel title={`By supervisor — ${MONTH_NAMES[at.getMonth()]} ${at.getFullYear()}`}
           className={className}
           note={'Counted for the person each record\'s author reports to now (Portal → Admin → Users); '
                 + 'a supervisor\'s own records in their own column. A hazard recorded by somebody with no '
                 + 'supervisor counts for its owner when the owner is a supervisor. Anybody else with no supervisor '
                 + 'is shown under their own name. A toolbox talk counts for the supervisor who held it. '
                 + 'Anonymous near misses are under "No supervisor set". Only HSE sees this chart.'}
           aside={
             <div className="flex gap-1" role="group" aria-label="Which month">
               {([0, 1] as const).map((n) => (
                 <button key={n} type="button" onClick={() => { setAgo(n); setPicked(null) }} aria-pressed={ago === n}
                         className={`min-h-[32px] rounded-md px-2.5 text-xs font-semibold ${ago === n
                           ? 'bg-primary-600 text-white' : 'text-neutral-600 hover:bg-neutral-100'}`}>
                   {n === 0 ? 'This month' : 'Last month'}
                 </button>
               ))}
             </div>
           }>
      {q.isPending ? <p className="text-sm text-neutral-500">Loading…</p>
        : q.isError ? <EmptyNote>Could not load this chart.</EmptyNote>
          : (
            <StackedColumns columns={columns} parts={SUPERVISOR_PARTS}
                            empty={<EmptyNote>Nothing recorded for this month yet.</EmptyNote>}
                            picked={picked}
                            onPick={(column, part) => setPicked(
                              picked?.column === column && picked?.part === part ? null : { column, part })} />
          )}
      {picked && (
        <div className="mt-3 border-t border-neutral-100 pt-3">
          <div className="mb-1.5 flex items-baseline justify-between gap-2">
            <SectionTitle className="mb-0">
              {SUPERVISOR_PARTS.find((p) => p.key === picked.part)?.label}
              {' — '}{columns.find((c) => c.key === picked.column)?.name}
              {records.data ? ` (${records.data.length})` : ''}
            </SectionTitle>
            <button type="button" onClick={() => setPicked(null)}
                    className="text-xs font-semibold text-neutral-500 hover:text-neutral-900">Close</button>
          </div>
          {records.isError && <EmptyNote>Could not load these records.</EmptyNote>}
          <ul className="flex flex-col divide-y divide-neutral-100">
            {records.data?.map((r) => (
              <li key={r.id}>
                <TabLink to={r.path} className="flex items-center gap-3 py-1.5 hover:bg-neutral-50">
                  <span className="w-28 shrink-0 font-mono text-xs text-neutral-500">{r.ref}</span>
                  <span className="min-w-0 flex-1 truncate text-sm text-neutral-800">{r.title}</span>
                  <span className="shrink-0 text-xs tabular-nums text-neutral-500">{r.at ? formatDate(r.at) : ''}</span>
                </TabLink>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  )
}

export default function DashboardPage() {
  const [hours, setHours] = useState('')
  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['dashboard', hours],
    queryFn: () => api.get<Dashboard>(
      `/api/v1/dashboard${hours ? `?hours_worked=${hours}` : ''}`),
  })
  const settings = useQuery({
    queryKey: ['dashboard', 'settings'],
    queryFn: () => api.get<Settings>('/api/v1/dashboard/settings'),
  })
  const { can } = usePermissions()
  const isHse = can('ehs.settings.manage')

  // Which panels this person wants, and in what order. The library lives on
  // the server so a panel added later appears in everybody's chooser.
  const queryClient = useQueryClient()
  const layout = useQuery({
    queryKey: ['dashboard-layout'],
    queryFn: () => api.get<{ panels: string[]; available: { key: string; label: string }[] }>(
      '/api/v1/dashboard/layout'),
  })
  // ★ How much area work nobody has been named for.
  const unowned = useQuery({
    queryKey: ['unattributed'],
    queryFn: () => api.get<{ count: number; examples: string[]; no_area?: number }>(
      '/api/v1/actions/unattributed'),
  })
  const [choosing, setChoosing] = useState(false)
  // The chart by supervisor is HSE's; for anybody else it is not on offer.
  const offered = (key: string) => key !== 'supervisor_activity' || isHse
  const order = (layout.data?.panels ?? []).filter(offered)
  // ★ UAT 22 (c22-other): "make the 'injuries by month', and the 'by
  // supervisor' the same size and side by side." With both on, the chart by
  // supervisor is drawn beside Injuries by month, wherever that is placed.
  const paired = order.includes('injuries_by_month') && order.includes('supervisor_activity')
  const saveLayout = useMutation({
    mutationFn: (panels: string[]) =>
      api.put('/api/v1/dashboard/layout', { panels }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['dashboard-layout'] }),
  })

  // ★ Every hook above the two early returns below.
  if (isLoading) return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  // ★ A failure is said, not drawn as an empty page — an empty dashboard and
  // one that never arrived look the same otherwise.
  if (isError || !data) {
    return (
      <div className="p-4">
        <div className="mb-4"><DashboardTitles current="hse" /></div>
        <div role="alert" className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-danger-200 bg-danger-50 px-3 py-2.5">
          <p className="min-w-0 flex-1 text-sm text-danger-800">Could not load the dashboard.</p>
          <button type="button" onClick={() => refetch()} disabled={isFetching}
                  className="min-h-[36px] rounded-md bg-white px-3 text-sm font-semibold text-danger-800 ring-1 ring-danger-300 hover:bg-danger-100 disabled:opacity-50">
            {isFetching ? 'Trying…' : 'Try again'}
          </button>
        </div>
      </div>
    )
  }

  const h = data.headline
  const year = h.year
  // ★ UAT 14: this month's count against last month's, on each figure.
  const mc = data.month_change
  // UAT 15, I and UAT 16, O: "more someone was hurt, or equipment was involved
  // incidents is worse, more near misses recorded and more hazard assessments
  // are good. more corrective actions is good."
  // UAT 22: hazard assessments, "up is more and a good thing".
  const UP_IS_GOOD = new Set(['near_misses', 'assessments', 'capa_raised'])
  // ★ UAT 22 (c22-cornerlink): each corner number opens this month's records,
  // counted as the number counts them (services/dashboard._month_counts).
  const [mcYear, mcMonth] = mc.month.split('-').map(Number)
  const mi = mcMonth - 1
  const cornerTo: Record<string, string> = {
    injuries: monthDrill(mcYear, mi, `injuries in ${MONTH_NAMES[mi]}`, { injured_only: 'true' }),
    first_aid: monthDrill(mcYear, mi, `first aid injuries in ${MONTH_NAMES[mi]}`, { injury_class: 'first_aid' }),
    medical_aid: monthDrill(mcYear, mi, `medical aid injuries in ${MONTH_NAMES[mi]}`, { injury_class: 'medical_aid' }),
    lost_time: monthDrill(mcYear, mi, `lost time injuries in ${MONTH_NAMES[mi]}`, { injury_class: 'lost_time' }),
    near_misses: monthDrill(mcYear, mi, `near misses in ${MONTH_NAMES[mi]}`, { form_kind: 'near_miss' }),
    capa_raised: reportDrill('action', mcYear, mi, 'corrective actions raised in'),
    assessments: hazardDrill(mcYear, mi),
  }
  const change = (key: string, size: 'box' | 'tile' = 'box') => (
    <MonthChange now={mc.this[key] ?? 0} before={mc.last[key] ?? 0} month={mc.month} previous={mc.previous}
                 upIsGood={UP_IS_GOOD.has(key)} size={size} to={cornerTo[key]} />)
  const nearThis = data.near_misses.reduce((n, r) => n + r.this_year, 0)
  const nearLast = data.near_misses.reduce((n, r) => n + r.last_year, 0)
  const thisMonth = new Date().getFullYear() === year ? new Date().getMonth() : 11
  const resolutionNow = data.resolution[thisMonth]
  const regionNames = Object.fromEntries((settings.data?.regions ?? []).map((r) => [r.key, r.label]))

  const injuryDrill = (r: CountRow, by: 'location_id' | 'department_id') => drillTo(
    year, `injuries in ${r.label}`,
    r.id ? { injured_only: 'true', [by]: r.id }
      : by === 'department_id' ? { injured_only: 'true', no_department: 'true' } : { injured_only: 'true' })
  const categorical = (rows: CountRow[], style: string | undefined, linkFor: (r: CountRow) => string) =>
    style === 'circle' ? <Donut rows={rows} linkFor={linkFor} /> : <Bars rows={rows} linkFor={linkFor} />

  const panels: Record<string, React.ReactNode> = {
    injuries_by_month: (
      <Panel title="Injuries by month" className={paired ? '' : 'lg:col-span-2'} aside={change('injuries', 'tile')}>
        <MonthColumns
          rows={data.medical_events.map((r) => ({ ...r }))}
          series={[{ key: 'first_aid', label: 'First aid', cls: 'bg-primary-300' },
                   { key: 'medical_aid', label: 'Medical aid', cls: 'bg-warning-400' },
                   { key: 'lost_time', label: 'Lost time', cls: 'bg-danger-500' }]}
          height="h-32" stacked
          seriesLinkFor={(_, i, key) => monthDrill(year, i,
            `${SEVERITY.find((x) => x.key === key)?.label.toLowerCase()} injuries in ${MONTH_NAMES[i]}`,
            { injury_class: key })}
          linkFor={(_, i) => monthDrill(year, i, `injuries in ${MONTH_NAMES[i]}`, { injured_only: 'true' })} />
      </Panel>
    ),
    // ★ UAT 22 (c22-other): "look like the Corrective actions raised and
    // closed graph with 2 columns, 1 created yellow bar, and 1 closed green
    // bar for each month and keep the number and arrow in the top right".
    near_misses: (
      <Panel title={`Near misses recorded — ${nearThis}`}
             aside={<span className="flex items-baseline gap-3">
               {nearLast > 0 && (
                 <DrillLink to={drillTo(year - 1, `near misses in ${year - 1}`, { form_kind: 'near_miss' })}
                            className="text-xs text-neutral-500">{nearLast} last year</DrillLink>
               )}
               {change('near_misses', 'tile')}
             </span>}
             note={'Created: near misses and good catches that happened in the month. Closed: closed in the month '
                   + '(the last close, if reopened). More reported is good — it means people are reporting what nearly happened.'}>
        <MonthColumns
          rows={data.near_misses.map((r) => ({ ...r, closed: r.closed ?? 0 }))}
          series={[{ key: 'this_year', label: 'Created', cls: 'bg-warning-400' },
                   { key: 'closed', label: 'Closed', cls: 'bg-success-500' }]}
          seriesLinkFor={(_, i, key) => key === 'closed'
            ? reportDrill('near_miss_closed', year, i, 'near misses closed in')
            : monthDrill(year, i, `near misses in ${MONTH_NAMES[i]}`, { form_kind: 'near_miss' })} />
      </Panel>
    ),
    resolution: (
      <Panel title="Average days to resolve incidents"
             // ★ UAT 22 (c22-other): "make the 'still Open' number and 'still
             // open' wording black and the same size as the top right numbers
             // that are on the Injuries by month graph and put this
             // information in the top right corner of the graph."
             aside={resolutionNow.still_open > 0 ? (
               <DrillLink to={monthDrill(year, thisMonth, `incidents still open from ${MONTH_NAMES[thisMonth]}`,
                                         { status: OPEN_STATUSES })}
                          className="text-[17px] font-bold leading-none tabular-nums text-neutral-800">
                {resolutionNow.still_open} still open
              </DrillLink>
             ) : (
               <span className="text-[17px] font-bold leading-none tabular-nums text-neutral-800">0 still open</span>
             )}
             note={'Days from the report being sent to the incident being closed (the last close, if it was '
                   + 'reopened), averaged over the incidents that happened that month and are closed. '
                   + 'Ones still open are counted beside it, not as zero days. '
                   + (thresholdWords('resolution_days', settings.data) ?? '')}>
        <div className="mb-3 flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <p className={`text-3xl font-bold tabular-nums leading-none ${
            data.tones.resolution_days ? TONE_STYLE[data.tones.resolution_days].value : 'text-neutral-900'}`}
             title={thresholdWords('resolution_days', settings.data) ?? undefined}>
            {resolutionNow.average_days ?? '—'}
          </p>
          <p className="text-xs text-neutral-600">
            days, {MONTH_NAMES[thisMonth]} · {resolutionNow.closed} closed
          </p>
        </div>
        <MonthColumns
          rows={data.resolution.map((r) => ({ ...r, days: r.average_days ?? 0 }))}
          series={[{ key: 'days', label: 'Average days', cls: 'bg-primary-500' }]}
          // ★ UAT 20: "all three of these bar graphs are green and should be
          // in their respective colour" — each bar its own month's colour.
          clsFor={(r) => (r.tone ? TONE_BAR[r.tone] : null)}
          titleFor={(r, i) => `${MONTH_NAMES[i]}: ${r.average_days ?? 'none closed'}${
            r.average_days !== null ? ' days' : ''}${r.tone ? ` (${TONE_STYLE[r.tone].word})` : ''} · ${
            r.closed} closed, ${r.still_open} still open`}
          // ★ UAT 19: the average is over the incidents of the month that
          // are closed, so the bar opens those.
          seriesLinkFor={(_, i) => monthDrill(year, i, `incidents of ${MONTH_NAMES[i]} that are closed`,
                                              { status: 'closed' })} />
      </Panel>
    ),
    capa: (
      // ★ UAT 22 (c22-other): "change the word closed to implemented.
      // Corrective actions raised and implemented." Implemented is what the
      // register calls closed: done, and verified where that is asked for.
      <Panel title="Corrective actions raised and implemented" aside={change('capa_raised', 'tile')}
             note={'Raised in the month, and implemented in the month — implemented means closed, not just marked done. '
                   + 'Outstanding counts every one not implemented today, whenever raised; cancelled ones are not outstanding.'}>
        <MonthColumns
          rows={data.capa}
          series={[{ key: 'created', label: 'Raised', cls: 'bg-warning-400' },
                   { key: 'resolved', label: 'Implemented', cls: 'bg-success-500' }]}
          seriesLinkFor={(_, i, key) => key === 'created'
            ? reportDrill('action', year, i, 'corrective actions raised in')
            : reportDrill('action_closed', year, i, 'corrective actions implemented in')} />
        {/* ★ UAT 20: "in the bottom right corner, add a number of Corrective
            actions that are raised and not closed". Today's, any year. */}
        {data.capa_outstanding !== undefined && (
          <Outstanding value={data.capa_outstanding} words="raised and not implemented, any year"
                       to={`/reports?${new URLSearchParams({
                         entity: 'action_open', records: '1', via: 'corrective actions not implemented' }).toString()}`} />
        )}
      </Panel>
    ),
    assessments: (
      <Panel title={`Hazard assessments completed — ${data.assessments.reduce((n, r) => n + r.count, 0)}`}
             aside={change('assessments', 'tile')}>
        <MonthColumns
          rows={data.assessments}
          // ★ UAT 14: "add an additional bar for the number of hazard capa's
          // resolved just like the corrective actions."
          series={[{ key: 'count', label: 'Assessments', cls: 'bg-primary-500' },
                   { key: 'capa_resolved', label: 'Hazard corrective actions closed', cls: 'bg-success-500' }]}
          seriesLinkFor={(_, i, key) => key === 'count'
            ? hazardDrill(year, i)
            : reportDrill('action_closed', year, i, 'hazard corrective actions closed in', ['source:hazard'])} />
      </Panel>
    ),
    // ★ UAT 22: beside "Injuries by month", the same size, when both are on.
    supervisor_activity: isHse ? <SupervisorPanel className={paired ? '' : 'lg:col-span-2'} /> : null,
    // ★ UAT 22 (c22-other): "a circle graph displaying the hazard assessments
    // created for the year and graphed based on the 'judged on' category."
    hazards_judged_on: (
      <Panel title={`Hazard assessments by what they were judged on — ${
        (data.hazards_judged_on ?? []).reduce((n, r) => n + r.count, 0)}`}
             note={'Hazards recorded this year, by what their current risk assessment was judged on '
                   + '("Judged on", Settings → Lists). Each slice opens those hazards.'}>
        {(data.hazards_judged_on ?? []).length === 0 ? <EmptyNote>No hazard recorded this year.</EmptyNote>
          : <Donut rows={data.hazards_judged_on ?? []}
                   linkFor={(r) => `/hazards?${new URLSearchParams({
                     judged_on: r.id ?? 'none', recorded_from: `${year}-01-01`, recorded_to: `${year}-12-31`,
                     eliminated: 'include', via: `hazards recorded in ${year} judged on ${r.label}`,
                   }).toString()}`} />}
      </Panel>
    ),
    // ★ UAT 22 (c22-other): "a bar graph displaying the Hazard assessment
    // created and eliminated each month like the 'Corrective actions raised
    // and closed' with the number created in the top right corner, arrow down
    // or up, up is more and a good thing … and the number created and not
    // eliminated, any year in the bottom right corner."
    hazards_by_month: (
      <Panel title={`Hazard assessments created and eliminated — ${
        (data.hazards_by_month ?? []).reduce((n, r) => n + r.created, 0)}`}
             aside={change('assessments', 'tile')}
             note={'Created: hazards recorded in the month. Eliminated: marked eliminated in the month, and still '
                   + 'eliminated. Not eliminated counts every hazard on the register today that is not eliminated — '
                   + 'open, controlled or closed — whenever recorded.'}>
        <MonthColumns
          rows={data.hazards_by_month ?? []}
          series={[{ key: 'created', label: 'Created', cls: 'bg-warning-400' },
                   { key: 'eliminated', label: 'Eliminated', cls: 'bg-success-500' }]}
          seriesLinkFor={(_, i, key) => key === 'created' ? hazardDrill(year, i) : eliminatedDrill(year, i)} />
        {data.hazards_not_eliminated !== undefined && (
          <Outstanding value={data.hazards_not_eliminated} what="not eliminated"
                       words="created and not eliminated, any year"
                       to={`/hazards?${new URLSearchParams({
                         not_eliminated: 'true', eliminated: 'include',
                         via: 'hazards not eliminated, any year' }).toString()}`} />
        )}
      </Panel>
    ),
    injured_locations: (
      <Panel title="Where injuries are happening">
        {data.injured_locations.length === 0 ? <EmptyNote>No injuries recorded this year.</EmptyNote>
          : categorical(
            data.injured_locations.map((r) => ({ ...r, label: formatAreaPath(r.label) ?? r.label })),
            data.chart_styles.injured_locations, (r) => injuryDrill(r, 'location_id'))}
      </Panel>
    ),
    // ★ UAT 21: "52 injuries that a department is not recorded … all have
    // departments listed in the 'where it happened'." This one is the
    // department on the hurt person's staff record, and says so; the plant
    // department of where it happened is the next panel (round 12's request).
    injured_departments: (
      <Panel title="Injured by department (staff record)"
             note={'The department on the hurt person\'s staff record. Not recorded: a contractor or visitor, '
                   + 'nobody named as hurt, or a staff record with no department when it was reported.'}>
        {data.injured_departments.length === 0 ? <EmptyNote>No injuries recorded this year.</EmptyNote>
          : categorical(data.injured_departments, data.chart_styles.injured_departments,
                        (r) => injuryDrill(r, 'department_id'))}
      </Panel>
    ),
    injured_plant_departments: (
      <Panel title="Injured by department (plant area)"
             note={'The plant department where it happened: the area of kind Department under Settings → '
                   + 'Plant areas, at or above "Where did this happen". Not in a department: no place given, '
                   + 'or a place above or outside every department.'}>
        {(data.injured_plant_departments ?? []).length === 0 ? <EmptyNote>No injuries recorded this year.</EmptyNote>
          : categorical(data.injured_plant_departments ?? [], data.chart_styles.injured_plant_departments,
                        (r) => drillTo(year, `injuries in ${r.label}`, r.id
                          ? { injured_only: 'true', plant_department_id: r.id }
                          : { injured_only: 'true', no_plant_department: 'true' }))}
      </Panel>
    ),
    // ★ UAT 21: "copy the food safety investigations graph to the HSE 360
    // dashboard and use the same math for all incidents that are not
    // classified as 'near miss - food safety'".
    investigations: data.investigations ? (
      <Panel title="Investigations" note={`Every incident but the food safety near misses. ${INVESTIGATIONS_NOTE}`}>
        <div className="grid grid-cols-3 gap-2">
          <Tile value={data.investigations.open} label="Open"
                to={drillTo(year, `incidents open in ${year} — investigation not yet signed (not food safety)`,
                            { not_food_safety: 'true', status: OPEN_STATUSES, investigation_signed: 'false' })} />
          <Tile value={data.investigations.under_investigation} label="Investigation completed"
                to={drillTo(year, `incidents with the investigation completed in ${year} — signed, not yet closed (not food safety)`,
                            { not_food_safety: 'true', status: OPEN_STATUSES, investigation_signed: 'true' })} />
          <Tile value={data.investigations.closed} label="Closed"
                to={drillTo(year, `investigations closed in ${year} (not food safety)`,
                            { not_food_safety: 'true', status: 'closed' })} />
        </div>
      </Panel>
    ) : null,
    body_parts: (
      <Panel title="Part of the body affected">
        {data.body_parts.length === 0 ? (
          <EmptyNote>No body parts recorded. These are entered in Section B of an injury report.</EmptyNote>
        ) : (() => {
          const linkFor = (r: CountRow) => drillTo(year, `injuries to the ${r.label.toLowerCase()}`,
                                                   { body_part_label: r.label })
          const style = data.chart_styles.body_parts
          return style === 'body'
            ? <BodyMap regions={data.body_map.regions} names={regionNames} rows={data.body_parts}
                       offPicture={data.body_map.off_picture} linkFor={linkFor} />
            : categorical(data.body_parts, style, linkFor)
        })()}
      </Panel>
    ),
    jhsc_attendance: (
      <Panel title="JHSC meeting attendance" className="lg:col-span-2"
             note="OHSA s.9 wants the committee meeting and a record of who was there.">
        {data.jhsc.available && (data.jhsc.months?.length ?? 0) > 0 ? (
          <ul className="flex flex-col gap-2">
            {data.jhsc.months!.map((m) => {
              const invited = Math.max(m.invited, 1)
              const pct = Math.round((m.present / invited) * 100)
              return (
                // ★ The meeting, not the month: two in one month are two rows.
                <li key={m.id} className="flex items-center gap-2">
                  <span className="w-24 shrink-0 text-right text-xs text-neutral-600">
                    {MONTH_NAMES[Number(m.month) - 1] ?? m.month}
                    {m.held_on && (
                      <span className="block text-[11px] text-neutral-400">{formatDate(m.held_on)}</span>
                    )}
                  </span>
                  {/* ★ UAT 19: the bar opens the meeting, where who was there is. */}
                  <TabLink to={`/jhsc/meetings/${m.id}`}
                           title={`${m.present} of ${m.invited} attended — open the meeting`}
                           className="flex h-4 flex-1 overflow-hidden rounded-sm bg-neutral-100 hover:opacity-80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
                    <span className={pct >= 50 ? 'bg-success-500' : 'bg-warning-400'}
                          style={{ width: `${(m.present / invited) * 100}%` }} />
                  </TabLink>
                  <span className="w-16 text-xs font-semibold tabular-nums text-neutral-800">
                    {m.present}/{m.invited}
                  </span>
                </li>
              )
            })}
          </ul>
        ) : (
          <div className="flex items-start gap-2.5 rounded-lg border border-dashed border-neutral-300 p-4">
            <TrendingUp className="mt-0.5 h-4 w-4 shrink-0 text-neutral-400" aria-hidden />
            <p className="text-sm text-neutral-600">
              {data.jhsc.reason ?? 'No meeting has been recorded yet this year.'}
            </p>
          </div>
        )}
      </Panel>
    ),
  }

  const tones = data.tones
  return (
    <div className="p-4">
      <header className="mb-4 flex flex-wrap items-baseline gap-x-3">
        <DashboardTitles current="hse" />
        <span className="text-sm text-neutral-500">{year}</span>
      </header>

      {/* ── The five boxes ─────────────────────────────────────────────────── */}
      <div className="mb-3 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <div className="col-span-2 sm:col-span-1">
          {/* Opens the injuries newest first, so the one this count runs from is
              the row at the top. The figure is a distance, not a record. */}
          <Box value={h.days_since_last_incident} label="Days since the last medical incident"
               tone={tones.days_since} explain={thresholdWords('days_since', settings.data)}
               empty="No injuries recorded"
               to={drillTo(year, `injuries in ${year}, newest first`, { injured_only: 'true' })} />
        </div>
        <Box value={h.injuries} label={`Medical incidents in ${year}`} tone={tones.injuries}
             change={change('injuries')}
             explain={thresholdWords('injuries', settings.data)}
             to={drillTo(year, `injuries in ${year}`, { injured_only: 'true' })} />
        <Box value={h.first_aid} label="First aid injuries" tone={tones.first_aid}
             change={change('first_aid')}
             explain={thresholdWords('first_aid', settings.data)}
             to={drillTo(year, `first aid injuries in ${year}`, { injury_class: 'first_aid' })} />
        <Box value={h.medical} label="Medical aid injuries" tone={tones.medical_aid}
             change={change('medical_aid')}
             explain={thresholdWords('medical_aid', settings.data)}
             to={drillTo(year, `medical aid injuries in ${year}`, { injury_class: 'medical_aid' })} />
        <Box value={h.lost_time} label="Lost time injuries" tone={tones.lost_time}
             change={change('lost_time')}
             explain={thresholdWords('lost_time', settings.data)}
             to={drillTo(year, `lost time injuries in ${year}`, { injury_class: 'lost_time' })} />
      </div>

      {/* ── Injuries this year, as one bar: it is a composition ───────────── */}
      <div className="mb-3 rounded-xl border border-neutral-200 bg-white p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-neutral-500">Injuries this year</p>
        {h.injuries > 0 ? (
          <>
            <div className="mt-2 flex h-6 overflow-hidden rounded-md">
              {SEVERITY.map(({ key, cls, label }) => {
                const n = h[key === 'medical_aid' ? 'medical' : key] as number
                return n > 0 && (
                  <TabLink key={key}
                        to={drillTo(year, `${label.toLowerCase()} injuries in ${year}`, { injury_class: key })}
                        className={`${cls} flex items-center justify-center`}
                        style={{ width: `${(n / h.injuries) * 100}%` }}
                        title={`${label}: ${n} — open these`}>
                    <span className="text-[11px] font-bold text-white">{n}</span>
                  </TabLink>
                )
              })}
            </div>
            <Legend items={SEVERITY} />
          </>
        ) : (
          <p className="mt-2 text-sm text-neutral-500">No injuries recorded this year.</p>
        )}

        {/* Rates, hours and cost, after the injuries — and the rates moved here
            from Reports, worked out by the same function. */}
        <div className="mt-4 grid grid-cols-2 gap-3 border-t border-neutral-100 pt-4 sm:grid-cols-3 lg:grid-cols-5">
          <div title={thresholdWords('trir', settings.data) ?? undefined}>
            <Stat value={h.rir ?? '—'} label="Recordable incident rate"
                  sub={h.rir === null ? 'needs hours worked' : `${h.recordable} recordable`}
                  subTo={h.recordable > 0
                    ? drillTo(year, `the ${h.recordable} recordable incidents of ${year}`, { recordable_only: 'true' })
                    : undefined} />
          </div>
          <Stat value={h.lost_time_rate ?? '—'} label="Lost time rate"
                sub={h.lost_time_rate === null ? 'needs hours worked' : 'per 200,000 hours'} />
          {/* ★ UAT 22 (c22-other): "remove the DART rate and replace it with
              Annual Corrective Action Closure Rate which is calculated by
              (corrective Actions closed ÷ total corrective actions) × 100".
              DART is still worked out, under Settings → Rules. */}
          <Stat value={h.capa_closure_rate != null ? `${h.capa_closure_rate}%` : '—'}
                label="Annual Corrective Action Closure Rate"
                sub={(h.capa_total ?? 0) > 0 ? (
                  <>
                    <DrillLink to={yearReport('action_counted', year, `corrective actions raised in ${year} and closed`,
                                              ['status:closed'])}>{h.capa_closed} closed</DrillLink>
                    {' of '}
                    <DrillLink to={yearReport('action_counted', year,
                                              `corrective actions raised in ${year}, cancelled ones left out`)}>
                      {h.capa_total}</DrillLink>
                  </>
                ) : `none raised in ${year}`}
                note={`Corrective actions raised in ${year}, cancelled ones left out; closed means closed today.`} />
          {/* ★ UAT 19 (SF-15): HSE's hours entered on each lost-time injury,
              and how many have none yet — a short total must not read as the whole. */}
          <Stat value={h.lost_time_hours || '—'} label="Lost time hours"
                sub={(h.lost_time_hours_missing ?? 0) > 0
                  ? `${h.lost_time_hours_missing} lost time ${h.lost_time_hours_missing === 1 ? 'injury has' : 'injuries have'} no hours yet`
                  : h.lost_time > 0 ? `from ${h.lost_time} lost time ${h.lost_time === 1 ? 'injury' : 'injuries'}` : undefined}
                subTo={h.lost_time > 0
                  ? drillTo(year, `lost time injuries in ${year}`, { injury_class: 'lost_time' }) : undefined} />
          <Stat value={h.cost_total ? `$${h.cost_total.toLocaleString()}` : '—'}
                // ★ UAT 18: "on the dashboard, rename 'incident cost' to be
                // 'Estimated Incident Cost'". The figure is unchanged.
                label="Estimated Incident Cost"
                // ★ Only what has been entered, and how much of the year that
                // is — a partial sum must not read as the whole cost.
                sub={h.cost_note ?? `${h.cost_known_count} of ${h.incidents} incidents have a cost`} />
        </div>
        {tones.trir && (
          <p className={`mt-2 text-[11px] font-semibold ${TONE_STYLE[tones.trir].value}`}>
            Recordable rate: {TONE_STYLE[tones.trir].word}
          </p>
        )}
      </div>

      {(unowned.data?.count ?? 0) > 0 && (
        <TabLink to="/settings/areas"
              className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-warning-50 px-3 py-2 transition-colors hover:bg-warning-100">
          <p className="min-w-0 flex-1 text-xs text-warning-800">
            {/* ★ UAT 20: a scheduled round with no plant area is not "a part of
                the plant nobody is responsible for"; say which is which. */}
            <span className="font-bold tabular-nums">{unowned.data!.count}</span>{' '}
            {unowned.data!.count === 1 ? 'task is' : 'tasks are'} on your list rather than a
            supervisor's
            {(() => {
              const none = unowned.data!.no_area ?? 0
              const rest = unowned.data!.count - none
              if (none === 0) return ': nobody is responsible for their part of the plant.'
              if (rest === 0) return ': their schedule names no plant area.'
              return `: ${none} name no plant area, ${rest} are in areas nobody is responsible for.`
            })()}
          </p>
          <span className="shrink-0 text-xs font-semibold text-warning-800 underline">
            See which on Plant areas
          </span>
        </TabLink>
      )}

      {h.rir_note && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-warning-50 px-3 py-2">
          <p className="min-w-0 flex-1 text-xs text-warning-700">{h.rir_note}</p>
          <input value={hours} inputMode="numeric" aria-label="Hours worked this year"
                 onChange={(e) => setHours(e.target.value.replace(/[^0-9]/g, ''))}
                 placeholder="hours worked"
                 className="min-h-[36px] w-32 rounded-lg border border-warning-200 bg-white px-2.5 text-sm focus:outline-none" />
        </div>
      )}

      {settings.isError && (
        <p className="mb-2 text-[11px] text-neutral-500">
          The colour rules could not be loaded, so the boxes do not say what their colours mean.
        </p>
      )}

      <div className="mb-2 flex flex-wrap items-center justify-end gap-3">
        {isHse && (
          <TabLink to="/settings/dashboard"
                   className="min-h-[32px] rounded-md px-1.5 py-1.5 text-xs font-semibold text-neutral-500 hover:bg-neutral-50 hover:text-neutral-900">
            Colours and chart styles
          </TabLink>
        )}
        <button type="button" onClick={() => setChoosing(!choosing)}
                aria-expanded={choosing}
                className="min-h-[32px] rounded-md px-1.5 text-xs font-semibold text-neutral-500 hover:bg-neutral-50 hover:text-neutral-900">
          {choosing ? 'Done' : 'Choose what is on this page'}
        </button>
      </div>

      {choosing && (
        <div className="mb-3 rounded-xl border border-neutral-200 bg-white p-3.5">
          <p className="mb-2 max-w-[68ch] text-xs text-neutral-600">
            Yours only — everybody keeps their own. Use the arrows to put the
            one you look at first at the top.
          </p>
          <ul className="flex flex-col gap-1">
            {layout.data?.available.filter((p) => offered(p.key)).map((panel) => {
              const at = order.indexOf(panel.key)
              const on = at !== -1
              // ★ Saved against the server's own list, so a panel this person
              // cannot see (by supervisor) keeps whatever place it had.
              const full = layout.data!.panels
              const move = (from: number, to: number) => {
                const next = [...order]
                ;[next[from], next[to]] = [next[to], next[from]]
                saveLayout.mutate([...next, ...full.filter((k) => !offered(k))])
              }
              return (
                <li key={panel.key} className="flex items-center gap-2 text-sm">
                  <label className="flex min-h-[32px] min-w-0 flex-1 items-center gap-2 text-neutral-800">
                    <input type="checkbox" checked={on}
                           onChange={() => saveLayout.mutate(on
                             ? full.filter((k) => k !== panel.key)
                             : [...full, panel.key])} />
                    {panel.label}
                  </label>
                  {on && paired && panel.key === 'supervisor_activity' && (
                    <span className="text-[11px] text-neutral-400">beside Injuries by month</span>
                  )}
                  {on && !(paired && panel.key === 'supervisor_activity') && (
                    <>
                      <button type="button" aria-label={`Move ${panel.label} up`}
                              disabled={at === 0 || saveLayout.isPending}
                              onClick={() => move(at, at - 1)}
                              className="min-h-[32px] px-1.5 text-neutral-400 hover:text-neutral-800 disabled:opacity-30">
                        ↑
                      </button>
                      <button type="button" aria-label={`Move ${panel.label} down`}
                              disabled={at === order.length - 1 || saveLayout.isPending}
                              onClick={() => move(at, at + 1)}
                              className="min-h-[32px] px-1.5 text-neutral-400 hover:text-neutral-800 disabled:opacity-30">
                        ↓
                      </button>
                    </>
                  )}
                </li>
              )
            })}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {order.map((key) => {
          if (paired && key === 'supervisor_activity') return null
          if (paired && key === 'injuries_by_month') {
            // One full-width row of two equal halves, so they stay side by
            // side whatever comes before them.
            return (
              <div key={key} className="grid grid-cols-1 gap-3 lg:col-span-2 lg:grid-cols-2">
                {panels.injuries_by_month}
                {panels.supervisor_activity}
              </div>
            )
          }
          return <Fragment key={key}>{panels[key]}</Fragment>
        })}
      </div>
    </div>
  )
}
