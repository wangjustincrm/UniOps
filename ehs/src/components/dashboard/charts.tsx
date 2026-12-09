/**
 * The dashboard's drawings.
 *
 * Still no charting library: everything here is a bar, a ring or a handful of
 * shapes, and these have to print. Each drawing has the same rule as the
 * figures above it — a mark that can be opened opens the records it counted,
 * and a mark that cannot says so by not being a link.
 */
import type { CSSProperties, ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import TabLink from '@/components/TabLink'
import { useRetargetTab } from '@/hooks/useRetargetTab'

export interface CountRow { label: string; count: number; id?: string | null }

export const MONTHS = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D']
export const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December']

export function Legend({ items }: { items: readonly { label: string; cls: string }[] }) {
  return (
    <ul className="mt-2.5 flex flex-wrap gap-x-3 gap-y-1">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5 text-[11px] text-neutral-600">
          <span className={`h-2 w-2 rounded-sm ${i.cls}`} aria-hidden />{i.label}
        </li>
      ))}
    </ul>
  )
}

const markLink =
  'rounded-sm hover:bg-neutral-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500'

/** Ranked horizontal bars — the shape of the answer to "which is worst". */
export function Bars({ rows, linkFor }: {
  rows: CountRow[]
  linkFor?: (row: CountRow) => string
}) {
  const max = Math.max(1, ...rows.map((r) => r.count))
  return (
    <ul className="flex flex-col gap-1.5">
      {rows.map((r) => {
        const bar = (
          <>
            <span className="w-28 shrink-0 truncate text-right text-xs text-neutral-600" title={r.label}>
              {r.label}
            </span>
            {/* The bar's track takes what is left after the label and the
                number, so a long label on a phone cannot push it past the edge. */}
            <span className="flex min-w-0 flex-1 items-center gap-2">
              <span className="h-4 rounded-sm bg-primary-500"
                    style={{ width: `${Math.max(3, (r.count / max) * 85)}%` }} />
              <span className="text-xs font-semibold tabular-nums text-neutral-800">{r.count}</span>
            </span>
          </>
        )
        return (
          <li key={r.label}>
            {linkFor ? (
              <TabLink to={linkFor(r)} className={`flex items-center gap-2 py-0.5 ${markLink}`}
                       title={`${r.label}: ${r.count} — open these`}>
                {bar}
              </TabLink>
            ) : (
              <span className="flex items-center gap-2 py-0.5">{bar}</span>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/* Ring segments, in an order that keeps neighbours distinguishable. Past the
   sixth the rest are one grey "Everything else", because a ring of twenty
   slivers answers nothing. */
const RING = [
  { stroke: 'stroke-primary-600', bg: 'bg-primary-600' },
  { stroke: 'stroke-warning-400', bg: 'bg-warning-400' },
  { stroke: 'stroke-danger-500', bg: 'bg-danger-500' },
  { stroke: 'stroke-primary-300', bg: 'bg-primary-300' },
  { stroke: 'stroke-success-500', bg: 'bg-success-500' },
  { stroke: 'stroke-primary-800', bg: 'bg-primary-800' },
]
const RING_REST = { stroke: 'stroke-neutral-300', bg: 'bg-neutral-300' }

/** The circle Kirk asked for in place of bars. */
export function Donut({ rows, linkFor }: {
  rows: CountRow[]
  linkFor?: (row: CountRow) => string
}) {
  const shown = rows.slice(0, RING.length)
  const rest = rows.slice(RING.length)
  const restCount = rest.reduce((n, r) => n + r.count, 0)
  const total = rows.reduce((n, r) => n + r.count, 0)
  const R = 40
  const C = 2 * Math.PI * R
  // ★ UAT 22: "clickable slices" — a slice opens what its line in the key
  // opens. The key's lines stay the links a keyboard or a screen reader uses;
  // the ring is the same thing for a pointer.
  const navigate = useNavigate()
  const retarget = useRetargetTab()
  const follow = (to: string) => { retarget(to); navigate(to) }
  let at = 0
  const segments = [
    ...shown.map((r, i) => ({ row: r as CountRow | null, n: r.count, ...RING[i] })),
    ...(restCount ? [{ row: null, n: restCount, ...RING_REST }] : []),
  ]
  return (
    <div className="flex flex-wrap items-center gap-4">
      <svg viewBox="0 0 100 100" className="h-32 w-32 shrink-0 -rotate-90" role="img"
           aria-label={segments.map((s) => `${s.row?.label ?? 'Everything else'} ${s.n}`).join(', ')}>
        <circle cx="50" cy="50" r={R} fill="none" strokeWidth="16" className="stroke-neutral-100" />
        {segments.map((s, i) => {
          const len = (s.n / Math.max(total, 1)) * C
          const to = s.row && linkFor ? linkFor(s.row) : null
          const el = (
            <circle key={i} cx="50" cy="50" r={R} fill="none" strokeWidth="16"
                    className={`${s.stroke}${to ? ' cursor-pointer transition-opacity hover:opacity-80' : ''}`}
                    strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-at}
                    onClick={to ? () => follow(to) : undefined}>
              <title>{`${s.row?.label ?? 'Everything else'}: ${s.n}${to ? ' — open these' : ''}`}</title>
            </circle>
          )
          at += len
          return el
        })}
      </svg>
      <ul className="flex min-w-0 flex-1 flex-col gap-1">
        {segments.map((s, i) => {
          const body = (
            <>
              <span className={`h-2.5 w-2.5 shrink-0 rounded-sm ${s.bg}`} aria-hidden />
              <span className="min-w-0 flex-1 truncate">{s.row?.label ?? `Everything else (${rest.length})`}</span>
              <span className="font-semibold tabular-nums text-neutral-800">{s.n}</span>
              <span className="w-9 text-right tabular-nums text-neutral-400">
                {Math.round((s.n / Math.max(total, 1)) * 100)}%
              </span>
            </>
          )
          return (
            <li key={i} className="text-xs text-neutral-700">
              {s.row && linkFor ? (
                <TabLink to={linkFor(s.row)} className={`flex items-center gap-2 py-0.5 ${markLink}`}
                         title={`${s.row.label}: ${s.n} — open these`}>{body}</TabLink>
              ) : <span className="flex items-center gap-2 py-0.5">{body}</span>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/* ── The body picture ──────────────────────────────────────────────────────
   Front and back, built from plain shapes so every region is its own element
   with its own count. Region keys are the server's (services/body_map.py). */

type Shape =
  | { k: 'e'; cx: number; cy: number; rx: number; ry: number }
  | { k: 'r'; x: number; y: number; w: number; h: number; r?: number }

const both = (s: Shape[]): Shape[] =>
  s.flatMap((x) => [x, x.k === 'e' ? { ...x, cx: 120 - x.cx } : { ...x, x: 120 - x.x - x.w }])

const LIMBS: Record<string, Shape[]> = {
  shoulder: both([{ k: 'e', cx: 37, cy: 60, rx: 10, ry: 8 }]),
  arm: both([{ k: 'r', x: 26, y: 66, w: 12, h: 32, r: 5 }, { k: 'r', x: 27, y: 108, w: 10, h: 28, r: 4 }]),
  elbow: both([{ k: 'e', cx: 32, cy: 103, rx: 6, ry: 6 }]),
  wrist: both([{ k: 'r', x: 27, y: 137, w: 10, h: 6, r: 2 }]),
  hand: both([{ k: 'e', cx: 32, cy: 152, rx: 7, ry: 10 }]),
  leg: both([{ k: 'r', x: 44, y: 136, w: 15, h: 44, r: 6 }, { k: 'r', x: 45, y: 193, w: 13, h: 38, r: 5 }]),
  knee: both([{ k: 'e', cx: 51.5, cy: 186, rx: 7, ry: 7 }]),
  ankle: both([{ k: 'r', x: 46, y: 232, w: 11, h: 6, r: 2 }]),
  foot: both([{ k: 'e', cx: 51, cy: 244, rx: 9, ry: 5 }]),
  neck: [{ k: 'r', x: 54, y: 42, w: 12, h: 11, r: 3 }],
  head: [{ k: 'e', cx: 60, cy: 24, rx: 16, ry: 19 }],
}
const FRONT: Record<string, Shape[]> = {
  ...LIMBS,
  chest: [{ k: 'r', x: 43, y: 53, w: 34, h: 33, r: 6 }],
  abdomen: [{ k: 'r', x: 45, y: 87, w: 30, h: 29, r: 5 }],
  hip: [{ k: 'r', x: 43, y: 117, w: 34, h: 18, r: 6 }],
  face: [{ k: 'e', cx: 60, cy: 27, rx: 11, ry: 13 }],
  ear: both([{ k: 'e', cx: 43.5, cy: 26, rx: 2.6, ry: 5 }]),
  eye: both([{ k: 'e', cx: 55, cy: 23, rx: 3, ry: 2 }]),
  mouth: [{ k: 'r', x: 55, y: 32, w: 10, h: 3.5, r: 1.5 }],
}
const BACK: Record<string, Shape[]> = {
  ...LIMBS,
  back: [{ k: 'r', x: 43, y: 53, w: 34, h: 63, r: 6 }],
  hip: [{ k: 'r', x: 43, y: 117, w: 34, h: 18, r: 6 }],
  ear: both([{ k: 'e', cx: 43.5, cy: 26, rx: 2.6, ry: 5 }]),
}
// Small features last, so they sit on top of what they are part of.
const ORDER = ['head', 'face', 'ear', 'eye', 'mouth', 'neck', 'shoulder', 'chest', 'abdomen',
  'back', 'hip', 'arm', 'elbow', 'wrist', 'hand', 'leg', 'knee', 'ankle', 'foot']

/* ★ Round 11, TC-08: "the body part with the greatest count, red, the least
   count yellow. all other numbers in between should be shades of red to
   yellow." A part nobody hurt stays neutral, so yellow still means "some". */
const LEAST = [250, 204, 21]
const MOST = [220, 38, 38]

export function heatColour(n: number, min: number, max: number): string | null {
  if (n <= 0) return null
  const t = max > min ? (n - min) / (max - min) : 1
  return `rgb(${LEAST.map((c, i) => Math.round(c + (MOST[i] - c) * t)).join(' ')})`
}

function Figure({ shapes, counts, min, max, names, title }: {
  shapes: Record<string, Shape[]>
  counts: Record<string, number>
  min: number
  max: number
  names: Record<string, string>
  title: string
}) {
  return (
    <figure className="flex flex-col items-center">
      <svg viewBox="0 0 120 252" className="h-56 w-auto" role="img"
           aria-label={`${title}: ${ORDER.filter((r) => shapes[r] && counts[r])
             .map((r) => `${names[r] ?? r} ${counts[r]}`).join(', ') || 'no injuries'}`}>
        {ORDER.filter((r) => shapes[r]).map((region) => {
          const n = counts[region] ?? 0
          const colour = heatColour(n, min, max)
          return (
            <g key={region} className={`${colour ? '' : 'fill-neutral-100'} stroke-neutral-400`}
               style={colour ? { fill: colour } : undefined} strokeWidth="0.8">
              <title>{`${names[region] ?? region}: ${n}`}</title>
              {shapes[region].map((s, i) => s.k === 'e'
                ? <ellipse key={i} cx={s.cx} cy={s.cy} rx={s.rx} ry={s.ry} />
                : <rect key={i} x={s.x} y={s.y} width={s.w} height={s.h} rx={s.r ?? 0} />)}
            </g>
          )
        })}
      </svg>
      <figcaption className="mt-1 text-[11px] font-medium uppercase tracking-wide text-neutral-500">
        {title}
      </figcaption>
    </figure>
  )
}

export function BodyMap({ regions, names, rows, offPicture, linkFor }: {
  regions: Record<string, number>
  names: Record<string, string>
  rows: CountRow[]
  offPicture: CountRow[]
  linkFor: (row: CountRow) => string
}) {
  const hurt = Object.values(regions).filter((n) => n > 0)
  const max = Math.max(1, ...hurt)
  const min = hurt.length ? Math.min(...hurt) : 1
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-center gap-6">
        <Figure shapes={FRONT} counts={regions} min={min} max={max} names={names} title="Front" />
        <Figure shapes={BACK} counts={regions} min={min} max={max} names={names} title="Back" />
      </div>
      {/* No key with nothing coloured: every injury may sit off the picture. */}
      {hurt.length > 0 && (
        <ul className="flex items-center justify-center gap-1 text-[11px] text-neutral-500" aria-label="Shading key">
          <li className="h-2.5 w-5 rounded-sm border border-neutral-200 bg-neutral-100" />
          <li className="mr-2">None</li>
          <li>Fewest ({min})</li>
          <li className="h-2.5 w-20 rounded-sm"
              style={{ background: `linear-gradient(to right, rgb(${LEAST.join(' ')}), rgb(${MOST.join(' ')}))` }} />
          <li>Most ({max})</li>
        </ul>
      )}
      {/* The list stays: the picture shows where, the list is what opens. */}
      <Bars rows={rows} linkFor={linkFor} />
      {offPicture.length > 0 && (
        <p className="text-[11px] leading-relaxed text-neutral-500">
          Not on the picture: {offPicture.map((r) => `${r.label} (${r.count})`).join(', ')}.
          HSE can place a list entry on the picture under Settings → Lists → Body Part.
        </p>
      )}
    </div>
  )
}

/* ── Month by month ────────────────────────────────────────────────────── */

export interface Series<T> { key: keyof T & string; label: string; cls: string }

/** Twelve months, one or two series side by side. */
export function MonthColumns<T extends { month: string }>({
  rows, series, linkFor, seriesLinkFor, height = 'h-28', titleFor, stacked = false, clsFor,
}: {
  rows: T[]
  series: Series<T>[]
  /** The whole month's column opens one list. With `seriesLinkFor` as well,
   *  this is what the month's letter under the column opens. */
  linkFor?: (row: T, index: number) => string
  /** ★ UAT 19: "every bar on the bar graphs on the dashboard should be
   *  clickable to allow for us to click on the data and see the records."
   *  Each bar — each series, each part of a stacked column — opens the
   *  records it counts. Bars with nothing in them open nothing. */
  seriesLinkFor?: (row: T, index: number, key: Series<T>['key']) => string
  height?: string
  titleFor?: (row: T, index: number) => string
  /** One column of parts — for a composition (injuries by severity), where
   *  the month's total is the point. Side by side otherwise. */
  stacked?: boolean
  /** ★ UAT 20: one bar's own colour, where the bar earns one (HSE's
   *  thresholds); the series colour when it returns nothing. */
  clsFor?: (row: T, index: number, key: Series<T>['key']) => string | null | undefined
}) {
  const value = (r: T, k: keyof T) => Number(r[k] ?? 0)
  const total = (r: T) => series.reduce((n, s) => n + value(r, s.key), 0)
  const max = Math.max(1, ...rows.flatMap((r) => stacked ? [total(r)] : series.map((s) => value(r, s.key))))
  /** One bar or one part: a link to its records when it has any. */
  const bar = (r: T, i: number, s: Series<T>, cls: string, style: CSSProperties) => {
    const n = value(r, s.key)
    if (!seriesLinkFor || n <= 0) return <div key={s.key} className={cls} style={style} />
    return (
      <TabLink key={s.key} to={seriesLinkFor(r, i, s.key)} style={style}
               title={`${MONTH_NAMES[i]}, ${s.label}: ${n} — open these`}
               aria-label={`${MONTH_NAMES[i]}, ${s.label}: ${n}`}
               className={`${cls} block transition-opacity hover:opacity-80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500`} />
    )
  }
  return (
    <>
      {/* items-stretch: percentage heights need a parent with a definite one. */}
      <div className={`flex ${height} items-stretch gap-1.5`}>
        {rows.map((r, i) => {
          const letter = <span className="text-[11px] text-neutral-400">{MONTHS[i]}</span>
          const inner = (
            <>
              {stacked ? (
                <div className="flex w-full flex-1 flex-col justify-end">
                  <div className="flex w-full flex-col-reverse overflow-hidden rounded-sm"
                       style={{ height: `${(total(r) / max) * 100}%` }}>
                    {series.map((s) => value(r, s.key) > 0 && bar(r, i, s, clsFor?.(r, i, s.key) || s.cls,
                      { height: `${(value(r, s.key) / Math.max(total(r), 1)) * 100}%` }))}
                  </div>
                </div>
              ) : (
                <div className="flex w-full flex-1 items-end gap-px">
                  {series.map((s) => bar(r, i, s, `flex-1 rounded-sm ${clsFor?.(r, i, s.key) || s.cls}`,
                    { height: `${(value(r, s.key) / max) * 100}%` }))}
                </div>
              )}
              {seriesLinkFor && linkFor ? (
                <TabLink to={linkFor(r, i)} className={`px-0.5 ${markLink}`}
                         title={`${MONTH_NAMES[i]} — open all of them`}>{letter}</TabLink>
              ) : letter}
            </>
          )
          const title = titleFor?.(r, i) ?? `${MONTH_NAMES[i]}: ${series
            .map((s) => `${s.label} ${value(r, s.key)}`).join(', ')}`
          if (seriesLinkFor) {
            return (
              <div key={r.month} title={title} className="flex flex-1 flex-col items-center gap-1.5">{inner}</div>
            )
          }
          return linkFor ? (
            <TabLink key={r.month} to={linkFor(r, i)} title={`${title} — open these`}
                     className={`flex flex-1 flex-col items-center gap-1.5 ${markLink}`}>{inner}</TabLink>
          ) : (
            <div key={r.month} title={title} className="flex flex-1 flex-col items-center gap-1.5">{inner}</div>
          )
        })}
      </div>
      {series.length > 1 && <Legend items={series} />}
    </>
  )
}

/** Columns of stacked parts, one per supervisor. */
export function StackedColumns({ columns, parts, empty, onPick, picked }: {
  columns: { key: string; name: string; values: Record<string, number> }[]
  parts: { key: string; label: string; cls: string }[]
  empty: ReactNode
  /** ★ UAT 19: a part of a column, picked to see the records it counts. */
  onPick?: (column: string, part: string) => void
  picked?: { column: string; part: string } | null
}) {
  const totals = columns.map((c) => parts.reduce((n, p) => n + (c.values[p.key] ?? 0), 0))
  const max = Math.max(1, ...totals)
  if (columns.length === 0) return <>{empty}</>
  return (
    <>
      <div className="overflow-x-auto">
        {/* Wide enough for every column, scrolling inside the panel past that;
            a column never wider than a label needs, however few there are. */}
        <div className="flex h-40 min-w-full items-stretch justify-center gap-3"
             style={{ width: `${columns.length * 64}px` }}>
          {columns.map((c, i) => (
            <div key={c.key} className="flex w-12 max-w-[104px] flex-1 flex-col items-center gap-1"
                 title={`${c.name}: ${parts.map((p) => `${p.label} ${c.values[p.key] ?? 0}`).join(', ')}`}>
              <span className="text-[11px] font-semibold tabular-nums text-neutral-700">{totals[i]}</span>
              <div className="flex w-full flex-1 flex-col justify-end">
                <div className="flex w-full flex-col-reverse overflow-hidden rounded-sm"
                     style={{ height: `${(totals[i] / max) * 100}%` }}>
                  {parts.map((p) => {
                    const n = c.values[p.key] ?? 0
                    if (n <= 0) return null
                    const style = { height: `${(n / Math.max(totals[i], 1)) * 100}%` }
                    if (!onPick) return <div key={p.key} className={p.cls} style={style} />
                    const on = picked?.column === c.key && picked?.part === p.key
                    return (
                      <button key={p.key} type="button" style={style} aria-pressed={on}
                              aria-label={`${c.name}, ${p.label}: ${n}`}
                              title={`${c.name}, ${p.label}: ${n} — show these`}
                              onClick={() => onPick(c.key, p.key)}
                              className={`${p.cls} block w-full transition-opacity hover:opacity-80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 ${
                                on ? 'ring-2 ring-inset ring-neutral-900' : ''}`} />
                    )
                  })}
                </div>
              </div>
              <span className="w-full truncate text-center text-[11px] text-neutral-500">{c.name}</span>
            </div>
          ))}
        </div>
      </div>
      <Legend items={parts} />
    </>
  )
}

/**
 * ★ UAT 21: ranked horizontal bars made of parts — food safety near misses by
 * department, each part a risk band. "Make each number in the graph
 * clickable": every part carries its count and opens the records it counts.
 */
export function StackedBars({ rows, parts, linkFor }: {
  rows: { key: string; label: string; values: Record<string, number> }[]
  parts: readonly { key: string; label: string; cls: string }[]
  linkFor?: (rowKey: string, part: string) => string
}) {
  const totals = rows.map((r) => parts.reduce((n, p) => n + (r.values[p.key] ?? 0), 0))
  const max = Math.max(1, ...totals)
  return (
    <>
      <ul className="flex flex-col gap-1.5">
        {rows.map((r, i) => (
          <li key={r.key} className="flex items-center gap-2 py-0.5"
              title={`${r.label}: ${parts.map((p) => `${p.label} ${r.values[p.key] ?? 0}`).join(', ')}`}>
            <span className="w-28 shrink-0 truncate text-right text-xs text-neutral-600">{r.label}</span>
            <span className="flex min-w-0 flex-1 items-center gap-2">
              <span className="flex h-5 overflow-hidden rounded-sm"
                    style={{ width: `${Math.max(6, (totals[i] / max) * 85)}%` }}>
                {parts.map((p) => {
                  const n = r.values[p.key] ?? 0
                  if (n <= 0) return null
                  const cls = `flex min-w-[1.5rem] items-center justify-center text-[11px] font-semibold tabular-nums ${p.cls}`
                  const style = { flexGrow: n, flexBasis: 0 }
                  return linkFor ? (
                    <TabLink key={p.key} to={linkFor(r.key, p.key)} style={style}
                             aria-label={`${r.label}, ${p.label}: ${n}`}
                             title={`${r.label}, ${p.label}: ${n} — open these`}
                             className={`${cls} transition-opacity hover:opacity-80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500`}>
                      {n}
                    </TabLink>
                  ) : <span key={p.key} style={style} className={cls}>{n}</span>
                })}
              </span>
              <span className="text-xs font-semibold tabular-nums text-neutral-800">{totals[i]}</span>
            </span>
          </li>
        ))}
      </ul>
      <Legend items={parts} />
    </>
  )
}
