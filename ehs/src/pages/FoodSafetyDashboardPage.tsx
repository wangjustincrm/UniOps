/**
 * ★ UAT 14: the Food Safety dashboard, beside the HSE one.
 *
 * Kirk's list, in his order: the food safety near misses recorded this year;
 * this month's, with the change on last month as a percentage and an arrow;
 * the risk ratings (Low, Medium, High, Critical); the investigations open,
 * pending and closed; only the food safety corrective actions — created,
 * completed and outstanding; the near misses month by month; and the average
 * days to resolve them, worked out as for every incident. Every figure opens
 * the records it counted.
 *
 * ★ UAT 21: the risk rating box renamed "Risk Rating of all Food Safety Near
 * Misses", with the open ones counted in each band's corner; and the near
 * misses by plant department, each band its own colour and number.
 */
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import TabLink from '@/components/TabLink'
import { SectionTitle } from '@/components/ui'
import { MONTH_NAMES, MonthColumns, StackedBars } from '@/components/dashboard/charts'
import { CornerCount, INVESTIGATIONS_NOTE, Outstanding, Tile, tileCls } from '@/components/dashboard/Tile'
import { DashboardTitles, MonthChange } from '@/components/dashboard/MonthChange'
import { BandBadge, useFoodSafetyScales } from '@/components/FoodSafetyRisk'

interface FoodSafety {
  year: number; total: number
  /** UAT 22: not closed today, any year. */
  outstanding?: number
  month: { month: string; count: number; previous: string; previous_count: number; change_percent: number | null }
  bands: Record<string, number>; not_assessed: number
  /** UAT 21: of each band, those not closed. */
  bands_open?: Record<string, number>
  /** UAT 21: by plant department, a count per band. `id` null: not in a department. */
  by_department?: ({ id: string | null; label: string } & Record<'critical' | 'high' | 'medium' | 'low', number>)[]
  investigations: { open: number; under_investigation: number; closed: number }
  capa: { created: number; completed: number; outstanding: number }
  by_month: { month: string; count: number }[]
  average_days: number | null; resolved: number
}

const pad = (n: number) => String(n).padStart(2, '0')
/** The bands' colours, strong enough to read as a bar; the darkest is the worst. */
const BAND_PARTS = [
  { key: 'critical', label: 'Critical', cls: 'bg-danger-600 text-white' },
  { key: 'high', label: 'High', cls: 'bg-orange-500 text-white' },
  { key: 'medium', label: 'Medium', cls: 'bg-warning-300 text-warning-900' },
  { key: 'low', label: 'Low', cls: 'bg-success-700 text-white' },
] as const
/** Every status but closed (and draft, which the register's food-safety filter leaves out). */
const NOT_CLOSED = ['submitted', 'under_investigation', 'investigated', 'pending_closure']

/** The register, narrowed to food safety near misses and a period — the same
 *  rule and the same period the figure was counted with. */
function incidents(via: string, from: string, to: string, params: Record<string, string | string[]> = {}): string {
  const q = new URLSearchParams({ food_safety: 'true' })
  for (const [k, v] of Object.entries(params)) for (const one of [v].flat()) q.append(k, one)
  q.set('occurred_from', from)
  q.set('occurred_to', to)
  q.set('via', via)
  return `/incidents?${q.toString()}`
}
function monthRange(ym: string): [string, string] {
  const [y, m] = ym.split('-').map(Number)
  return [`${y}-${pad(m)}-01`, `${y}-${pad(m)}-${pad(new Date(y, m, 0).getDate())}`]
}

function Section({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-neutral-200 bg-neutral-50/60 p-4">
      <SectionTitle className="mb-3">{title}</SectionTitle>
      {children}
      {note && <p className="mt-2.5 text-[11px] leading-relaxed text-neutral-500">{note}</p>}
    </section>
  )
}

export default function FoodSafetyDashboardPage() {
  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['dashboard', 'food-safety'],
    queryFn: () => api.get<FoodSafety>('/api/v1/dashboard/food-safety'),
  })
  const scales = useFoodSafetyScales()
  const bands = scales.data?.bands ?? []

  if (isLoading) return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  if (isError || !data) {
    return (
      <div className="p-4">
        <div className="mb-4"><DashboardTitles current="food" /></div>
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-danger-200 bg-danger-50 px-3 py-2.5">
          <p className="min-w-0 flex-1 text-sm text-danger-800">Could not load the Food Safety dashboard.</p>
          <button type="button" onClick={() => refetch()} disabled={isFetching}
                  className="min-h-[36px] rounded-md bg-white px-3 text-sm font-semibold text-danger-800 ring-1 ring-danger-300 hover:bg-danger-100 disabled:opacity-50">
            {isFetching ? 'Trying…' : 'Try again'}
          </button>
        </div>
      </div>
    )
  }

  const y = data.year
  const yearFrom = `${y}-01-01`
  const yearTo = `${y}-12-31`
  const [mFrom, mTo] = monthRange(data.month.month)
  const monthName = MONTH_NAMES[Number(data.month.month.slice(5)) - 1]
  const order = ['critical', 'high', 'medium', 'low']

  return (
    <div className="p-4">
      <header className="mb-4 flex flex-wrap items-baseline gap-x-3">
        <DashboardTitles current="food" />
        <span className="text-sm text-neutral-500">{y}</span>
      </header>

      <div className="mb-3 grid gap-3 sm:grid-cols-3">
        <Tile value={data.total} label={`Food safety near misses in ${y}`}
              to={incidents(`food safety near misses in ${y}`, yearFrom, yearTo)} />
        <Tile value={data.month.count} label={`Food safety near misses in ${monthName}`}
              to={incidents(`food safety near misses in ${monthName} ${y}`, mFrom, mTo)}
              aside={<MonthChange now={data.month.count} before={data.month.previous_count}
                                  month={data.month.month} previous={data.month.previous}
                                  percent={data.month.change_percent} size="tile" upIsGood />}
              sub={`${data.month.previous_count} last month`} />
        <Tile value={data.average_days ?? '—'} label="Average days to resolve"
              to={incidents(`food safety near misses closed in ${y}`, yearFrom, yearTo, { status: 'closed' })}
              sub={`Over the ${data.resolved} closed; from the report being sent to its close.`} />
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <Section title="Risk Rating of all Food Safety Near Misses"
                 note={`By each near miss's latest Food Safety Risk Assessment. The small number in each box's corner is how many of them are still open (not closed); pressing it opens only those. ${data.not_assessed} not assessed yet. This month's figures are the month so far.`}>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {order.map((code) => {
              const open = data.bands_open?.[code] ?? 0
              const q = new URLSearchParams({ band: code, occurred_from: yearFrom, occurred_to: yearTo })
              // ★ UAT 22 (c22-cornerlink): "the corner number on any graph
              // that has it, should only open those specific records." The
              // box opens all of its rating; the corner, only the open ones.
              // Two links side by side, not one inside the other.
              return (
                <div key={code} className="relative">
                  <TabLink to={`/food-safety?${q.toString()}`}
                           className={`${tileCls} h-full`}
                           title="Open these in the Food Safety Risk Register">
                    <span className="text-3xl font-bold tabular-nums leading-none text-neutral-900">{data.bands[code] ?? 0}</span>
                    <span className="mt-2"><BandBadge band={code} bands={bands} /></span>
                  </TabLink>
                  {data.bands_open && (
                    <span className="absolute right-4 top-4">
                      {open > 0 ? (
                        <TabLink to={`/food-safety?${q.toString()}&open_only=true`}
                                 title={`${open} still open — open only these`}
                                 className="rounded-sm underline decoration-transparent underline-offset-2 hover:decoration-current focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
                          <CornerCount value={open} words={`${open} still open`} />
                        </TabLink>
                      ) : <CornerCount value={open} words={`${open} still open`} />}
                    </span>
                  )}
                </div>
              )
            })}
          </div>
        </Section>

        <Section title="Investigations" note={INVESTIGATIONS_NOTE}>
          <div className="grid grid-cols-3 gap-2">
            <Tile value={data.investigations.open} label="Open"
                  to={incidents(`food safety near misses open in ${y} — investigation not yet signed`, yearFrom, yearTo,
                                { status: NOT_CLOSED, investigation_signed: 'false' })} />
            <Tile value={data.investigations.under_investigation} label="Investigation completed"
                  to={incidents(`food safety near misses with the investigation completed in ${y} — signed, not yet closed`, yearFrom, yearTo,
                                { status: NOT_CLOSED, investigation_signed: 'true' })} />
            <Tile value={data.investigations.closed} label="Closed"
                  to={incidents(`food safety investigations closed in ${y}`, yearFrom, yearTo, { status: 'closed' })} />
          </div>
        </Section>

        {/* ★ UAT 22 (c22-other): "rename the 'Corrective actions' graph to be
            'Food Safety Corrective actions raised and implemented' and change
            the completed to be implemented." Implemented means closed. */}
        <Section title="Food Safety Corrective actions raised and implemented"
                 note="Only those raised on a food safety near miss. Implemented means closed. Each opens the near misses they were raised on.">
          <div className="grid grid-cols-3 gap-2">
            <Tile value={data.capa.created} label="Created"
                  to={incidents(`food safety near misses with a corrective action in ${y}`, yearFrom, yearTo,
                                { has_actions: 'true' })} />
            <Tile value={data.capa.completed} label="Implemented"
                  to={incidents(`food safety near misses with a corrective action implemented in ${y}`, yearFrom, yearTo,
                                { actions_state: 'completed' })} />
            <Tile value={data.capa.outstanding} label="Outstanding"
                  to={incidents(`food safety near misses with a corrective action outstanding in ${y}`, yearFrom, yearTo,
                                { actions_state: 'outstanding' })} />
          </div>
        </Section>

        <Section title={`Food safety near misses by month — ${data.total}`}>
          <MonthColumns rows={data.by_month}
                        series={[{ key: 'count', label: 'Near misses', cls: 'bg-primary-500' }]}
                        linkFor={(_, i) => {
                          const [f, t] = monthRange(`${y}-${pad(i + 1)}`)
                          return incidents(`food safety near misses in ${MONTH_NAMES[i]} ${y}`, f, t)
                        }} />
          {/* ★ UAT 22 (c22-other): "add outstanding near misses that are
              raised and not closed, any year … the same as the Corrective
              actions raised and closed graphic". */}
          {data.outstanding !== undefined && (
            <Outstanding value={data.outstanding} words="raised and not closed, any year"
                         to={`/incidents?${new URLSearchParams([
                           ['food_safety', 'true'], ...NOT_CLOSED.map((st) => ['status', st]),
                           ['via', 'food safety near misses not closed, any year']]).toString()}`} />
          )}
        </Section>

        {/* ★ UAT 21: "create a graph of food safety near misses by department.
            colour code it and show the risk rating by department … make each
            number in the graph clickable." */}
        <Section title="Food safety near misses by department"
                 note={`The plant department where each happened (the area of kind Department under Settings → Plant areas), by its latest Food Safety Risk Assessment. ${data.not_assessed} not assessed yet are not shown. Each number opens those near misses in the Food Safety Risk Register.`}>
          {(data.by_department ?? []).length === 0 ? (
            <p className="rounded-lg border border-dashed border-neutral-200 px-3 py-6 text-center text-sm text-neutral-500">
              No food safety near miss has been assessed this year.
            </p>
          ) : (
            <StackedBars
              rows={(data.by_department ?? []).map((r) => ({
                key: r.id ?? '', label: r.label,
                values: { critical: r.critical, high: r.high, medium: r.medium, low: r.low } }))}
              parts={BAND_PARTS.map((p) => ({ ...p, label: bands.find((b) => b.code === p.key)?.label ?? p.label }))}
              linkFor={(dept, band) => {
                const q = new URLSearchParams({ band, occurred_from: yearFrom, occurred_to: yearTo })
                if (dept) q.set('plant_department_id', dept)
                else q.set('no_plant_department', 'true')
                const name = (data.by_department ?? []).find((r) => (r.id ?? '') === dept)?.label
                if (name) q.set('department_name', name)
                return `/food-safety?${q.toString()}`
              }} />
          )}
        </Section>
      </div>
    </div>
  )
}
