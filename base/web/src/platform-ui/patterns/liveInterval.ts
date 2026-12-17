import { useRef } from 'react'
import type { LiveSettings, LiveRule } from '../resource/listMeta'

// A list that follows its own work (the table settings design): while rows on screen are "in progress" (the
// list's table settings, `/meta` table_settings.live), it reads itself again quietly every few seconds — TanStack's
// interval, gated like any page's polling (only while its page is shown, never in a hidden browser tab) — and stops
// once the work ends. When nothing in progress has changed for `stop_after_quiet_minutes`, it stops too (null: never)
// and says so; a new row entering in progress, a change of one, a Refresh or coming back to the page starts it again.

export type LiveStatus = { kind: 'off' } | { kind: 'polling' | 'quiet'; count: number }

export interface LiveInterval<R> {
  /** TanStack's refetchInterval over the rows on screen: ms, or false. */
  (rows: R[]): number | false
  /** What the status row says about it, for these rows. */
  status: (rows: R[]) => LiveStatus
  /** Starts the quiet clock again (a Refresh, coming back to the page). */
  reset: () => void
}

// A rule's values are kept as text (the filter grammar's: "false", "3"); a row's are typed (false, 3): compared as text.
const asText = (x: unknown) => (x === null || x === undefined ? null : String(x))

/** Whether a row matches one rule (the view filter grammar, the ops a table setting allows). */
export function matchesRule(row: unknown, rule: LiveRule): boolean {
  const v = (row as Record<string, unknown> | null | undefined)?.[rule.field]
  const t = asText(v)
  switch (rule.op) {
    case 'eq': return t !== null && t === asText(rule.value)
    case 'in': return t !== null && Array.isArray(rule.value) && rule.value.map(asText).includes(t)
    case 'is_null': return v === null || v === undefined || v === ''
    case 'not_null': return !(v === null || v === undefined || v === '')
    default: return false
  }
}

/** The rows in progress: any rule matches (OR). */
export function inProgress<R>(rows: R[], live: LiveSettings | null | undefined): R[] {
  if (!live?.in_progress.length) return []
  return rows.filter((r) => live.in_progress.some((rule) => matchesRule(r, rule)))
}

// A row's part of the quiet clock's key: its id and what can move (its version, else the fields the rules read).
const rowKey = (row: unknown, live: LiveSettings) => {
  const r = row as Record<string, unknown>
  return `${String(r.id)}:${r.version !== undefined ? String(r.version) : live.in_progress.map((x) => String(r[x.field])).join('|')}`
}

/** THE live interval of a list or a record (ListPage, useRecord): see the top of this file. `now` for tests. */
export function useLiveInterval<R>(live: LiveSettings | null | undefined, now: () => number = Date.now): LiveInterval<R> {
  const clock = useRef<{ key: string; since: number }>({ key: '', since: 0 })
  const evaluate = (rows: R[]): LiveStatus & { ms?: number } => {
    const busy = inProgress(rows, live)
    if (!live || busy.length === 0) {
      clock.current = { key: '', since: now() }
      return { kind: 'off' }
    }
    const key = busy.map((r) => rowKey(r, live)).sort().join(',')
    if (key !== clock.current.key) clock.current = { key, since: now() }  // something entered, left or moved
    const quiet = live.stop_after_quiet_minutes
    if (quiet !== null && now() - clock.current.since >= quiet * 60_000) return { kind: 'quiet', count: busy.length }
    return { kind: 'polling', count: busy.length, ms: live.every_seconds * 1000 }
  }
  const fn = ((rows: R[]) => evaluate(rows).ms ?? false) as LiveInterval<R>
  fn.status = (rows) => {
    const s = evaluate(rows)
    return s.kind === 'off' ? s : { kind: s.kind, count: s.count }
  }
  fn.reset = () => { clock.current = { ...clock.current, since: now() } }
  return fn
}

/** How the status row says it. */
export function liveText(s: LiveStatus): string | null {
  if (s.kind === 'polling') return `${s.count} in progress · refreshing`
  if (s.kind === 'quiet') return 'Still in progress'
  return null
}
