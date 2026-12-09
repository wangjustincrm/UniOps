/**
 * A figure in a box that opens the records it counted — the Food Safety
 * dashboard's tiles, and (UAT 21) the investigations panel copied from it to
 * HSE 360.
 */
import type { ReactNode } from 'react'
import TabLink from '@/components/TabLink'

export const tileCls = 'flex min-h-[92px] flex-col justify-between rounded-xl border border-neutral-200 bg-white p-4 hover:border-primary-300'

export function Tile({ value, label, to, aside, sub }: {
  value: ReactNode; label: string; to?: string; aside?: ReactNode; sub?: ReactNode
}) {
  const body = (
    <>
      <span className="flex items-start justify-between gap-2">
        <span className="text-3xl font-bold tabular-nums leading-none text-neutral-900">{value}</span>
        {aside}
      </span>
      <span className="mt-2 text-[11px] font-semibold uppercase tracking-wide text-neutral-600">{label}</span>
      {sub && <span className="mt-0.5 text-[11px] text-neutral-500">{sub}</span>}
    </>
  )
  return to
    ? <TabLink to={to} className={tileCls} title={`${label} — open these`}>{body}</TabLink>
    : <div className={tileCls.replace(' hover:border-primary-300', '')}>{body}</div>
}

/** ★ UAT 21: the small number in a box's top right corner, with the look of
 *  the month's count on HSE 360's "Injuries by month" — without an arrow,
 *  because it is a count, not a change. */
export function CornerCount({ value, words }: { value: number; words: string }) {
  return (
    <span className="inline-flex items-center font-bold leading-none tabular-nums text-neutral-800 text-[17px]"
          title={words}>
      <span className="sr-only">{words}</span>
      <span aria-hidden>{value}</span>
    </span>
  )
}

/** ★ UAT 15, question J: an investigation is open until signed, under
 *  investigation while signed and not closed, then closed. */
export const INVESTIGATIONS_NOTE =
  'Open: reported, the investigation not yet signed. Investigation completed: signed, and not closed while its corrective actions are completed and verified. Closed: closed.'

/**
 * ★ UAT 20 / UAT 22: the bottom right corner of a month-by-month chart — how
 * many are still outstanding today, whenever they were raised, opening
 * exactly those. First on "Corrective actions raised and implemented"; HSE
 * asked for "the same" on the near misses and the hazard assessments.
 */
export function Outstanding({ value, to, words, what = 'outstanding' }: {
  value: number; to: string
  /** "raised and not closed, any year" */
  words: string
  what?: string
}) {
  return (
    <p className="mt-1.5 text-right text-xs text-neutral-600">
      {value > 0 ? (
        <TabLink to={to}
                 title={`${value} ${what} — ${words}: open these`}
                 className="rounded-sm font-semibold text-neutral-900 underline decoration-transparent underline-offset-2 transition-colors hover:decoration-current focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
          <span className="text-base tabular-nums">{value}</span> {what}
        </TabLink>
      ) : <><span className="text-base font-semibold tabular-nums">0</span> {what}</>}
      <span className="text-neutral-400"> — {words}</span>
    </p>
  )
}
