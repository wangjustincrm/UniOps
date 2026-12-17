import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { inProgress, liveText, matchesRule, useLiveInterval } from './patterns/liveInterval'
import type { LiveSettings } from './resource/listMeta'

// The live interval (table settings): polls only while rows on screen are in progress, stops after the quiet minutes,
// starts again when something new enters, and never stops with no limit.

type Row = { id: number; status: string; version: number; note?: string | null }
const LIVE: LiveSettings = { in_progress: [{ field: 'status', op: 'in', value: ['Queued'] }], every_seconds: 5, stop_after_quiet_minutes: 3 }
const row = (id: number, status: string, version = 1): Row => ({ id, status, version })

function hook(live: LiveSettings | null) {
  const t = { now: 1_000_000 }
  const { result } = renderHook(() => useLiveInterval<Row>(live, () => t.now))
  return { live: result.current, t }
}

describe('useLiveInterval', () => {
  it('polls only while rows match', () => {
    const { live } = hook(LIVE)
    expect(live([row(1, 'Ready'), row(2, 'Sent')])).toBe(false)
    expect(live([row(1, 'Queued'), row(2, 'Sent')])).toBe(5000)
    expect(live.status([row(1, 'Queued'), row(2, 'Queued')])).toEqual({ kind: 'polling', count: 2 })
    expect(live([])).toBe(false)
    expect(hook(null).live([row(1, 'Queued')])).toBe(false)  // a list with nothing live
  })

  it('stops after the quiet minutes, and says so', () => {
    const { live, t } = hook(LIVE)
    const rows = [row(1, 'Queued')]
    expect(live(rows)).toBe(5000)
    t.now += 2 * 60_000
    expect(live(rows)).toBe(5000)
    t.now += 60_000
    expect(live(rows)).toBe(false)
    expect(live.status(rows)).toEqual({ kind: 'quiet', count: 1 })
    expect(liveText(live.status(rows))).toBe('Still in progress')
    live.reset()  // a Refresh, or coming back to the page
    expect(live(rows)).toBe(5000)
  })

  it('restarts when a new row enters in progress or one moves', () => {
    const { live, t } = hook(LIVE)
    expect(live([row(1, 'Queued')])).toBe(5000)
    t.now += 4 * 60_000
    expect(live([row(1, 'Queued')])).toBe(false)
    expect(live([row(1, 'Queued'), row(2, 'Queued')])).toBe(5000)        // a new one: the clock starts again
    t.now += 4 * 60_000
    expect(live([row(1, 'Queued'), row(2, 'Queued')])).toBe(false)
    expect(live([row(1, 'Queued'), row(2, 'Queued', 2)])).toBe(5000)     // one changed (its version)
    expect(liveText(live.status([row(1, 'Queued'), row(2, 'Queued', 2)]))).toBe('2 in progress · refreshing')
  })

  it('null means no cap', () => {
    const { live, t } = hook({ ...LIVE, stop_after_quiet_minutes: null })
    const rows = [row(1, 'Queued')]
    expect(live(rows)).toBe(5000)
    t.now += 10 * 60 * 60_000
    expect(live(rows)).toBe(5000)
  })

  it('reads the grammar: any rule (OR); eq, in, is_null, not_null', () => {
    const r: Row = { id: 1, status: 'Queued', version: 1, note: null }
    expect(matchesRule(r, { field: 'status', op: 'eq', value: 'Queued' })).toBe(true)
    expect(matchesRule(r, { field: 'status', op: 'in', value: ['Sent'] })).toBe(false)
    expect(matchesRule(r, { field: 'note', op: 'is_null', value: null })).toBe(true)
    expect(matchesRule(r, { field: 'note', op: 'not_null', value: null })).toBe(false)
    // the server keeps a rule's values as text; a row's are typed: a flag or a number still matches (admit), and
    // a different value or a missing one does not (deny)
    expect(matchesRule({ active: false }, { field: 'active', op: 'eq', value: 'false' })).toBe(true)
    expect(matchesRule({ active: true }, { field: 'active', op: 'eq', value: 'false' })).toBe(false)
    expect(matchesRule({ n: 3 }, { field: 'n', op: 'in', value: ['2', '3'] })).toBe(true)
    expect(matchesRule({ n: null }, { field: 'n', op: 'eq', value: 'null' })).toBe(false)
    const either: LiveSettings = { ...LIVE, in_progress: [{ field: 'status', op: 'eq', value: 'Sent' }, { field: 'note', op: 'not_null', value: null }] }
    expect(inProgress([r, { ...r, id: 2, status: 'Sent' }, { ...r, id: 3, note: 'x' }], either).map((x) => x.id)).toEqual([2, 3])
  })
})
