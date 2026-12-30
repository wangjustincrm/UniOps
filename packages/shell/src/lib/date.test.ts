import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  displayTimeZone, formatDate, formatDateTime, formatTime, isoDateInZone, loadDisplayTimeZone,
  setDisplayTimeZone, timeZoneAbbrev, todayISO, wallClockToISO,
  addDaysISO, elapsedMs, formatAgo, formatDuration, formatTimeRange, formatWeekday, formatWhen,
  plantDaysBetween, plantDaysSince,
} from './date'

afterEach(() => {
  setDisplayTimeZone('America/Toronto')
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('format (UI-DATE-002)', () => {
  it('prints a calendar date as is, whatever the zone', () => {
    setDisplayTimeZone('Asia/Tokyo')
    expect(formatDate('2026-01-01')).toBe('2026-JAN-01')
    expect(formatDate('2026-12-31')).toBe('2026-DEC-31')
    expect(formatDateTime('2026-11-11')).toBe('2026-NOV-11 00:00')
  })

  it('shows an instant on the plant clock, not UTC', () => {
    // 02:30 UTC on 12 Nov = 21:30 EST on 11 Nov.
    expect(formatDate('2026-11-12T02:30:00Z')).toBe('2026-NOV-11')
    expect(formatDateTime('2026-11-12T02:30:00Z')).toBe('2026-NOV-11 21:30')
    expect(formatTime('2026-11-12T02:30:00Z')).toBe('21:30')
    expect(formatDateTime(new Date(Date.UTC(2026, 6, 4, 16, 5)))).toBe('2026-JUL-04 12:05')
  })

  it('follows the company zone', () => {
    setDisplayTimeZone('America/Regina')
    expect(displayTimeZone()).toBe('America/Regina')
    expect(formatDateTime('2026-11-12T02:30:00Z')).toBe('2026-NOV-11 20:30')
  })

  it('a wall-clock string without a zone is printed as written', () => {
    // NC / WMS times are already plant time; re-zoning them would shift them
    // for a reader whose browser is elsewhere (run with TZ=Asia/Shanghai).
    expect(formatDateTime('2026-11-11 14:05:00')).toBe('2026-NOV-11 14:05')
    expect(formatDateTime('2026-11-11T23:30')).toBe('2026-NOV-11 23:30')
    expect(formatDate('2026-11-11T23:30:00.123')).toBe('2026-NOV-11')
    expect(formatTime('2026-11-11 07:08:09')).toBe('07:08')
  })

  it('a string with Z or an offset is an instant', () => {
    expect(formatDateTime('2026-11-11T14:05:00Z')).toBe('2026-NOV-11 09:05')
    expect(formatDateTime('2026-11-11T14:05:00-05:00')).toBe('2026-NOV-11 14:05')
    expect(formatDateTime('2026-11-11T14:05:00+08:00')).toBe('2026-NOV-11 01:05')
  })

  it('midnight prints as 00, not 24', () => {
    expect(formatDateTime('2026-11-11T05:00:00Z')).toBe('2026-NOV-11 00:00')
  })

  it('empty and garbage give a dash', () => {
    expect(formatDate(null)).toBe('—')
    expect(formatDate('')).toBe('—')
    expect(formatDate('garbage')).toBe('—')
    expect(formatDateTime(undefined)).toBe('—')
    expect(formatDate('2026-13-01')).toBe('—')
  })

  it('ignores an offset that is not a zone name', () => {
    setDisplayTimeZone('UTC-5')
    expect(displayTimeZone()).toBe('America/Toronto')
  })

  it('zone abbreviation follows DST', () => {
    expect(timeZoneAbbrev(new Date(Date.UTC(2026, 6, 1)))).toBe('EDT')
    expect(timeZoneAbbrev(new Date(Date.UTC(2026, 11, 1)))).toBe('EST')
  })
})

describe('today', () => {
  it('is the plant date after 19:00 EST, not tomorrow', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-12T01:00:00Z'))   // 20:00 EST on 11 Nov
    expect(todayISO()).toBe('2026-11-11')
    expect(new Date().toISOString().slice(0, 10)).toBe('2026-11-12')   // the old bug
  })

  it('isoDateInZone gives the plant calendar day', () => {
    expect(isoDateInZone(new Date('2026-11-12T04:59:00Z'))).toBe('2026-11-11')
    expect(isoDateInZone(new Date('2026-11-12T05:00:00Z'))).toBe('2026-11-12')
  })
})

describe('wallClockToISO', () => {
  it('reads the time on the plant clock, whatever the browser zone', () => {
    expect(wallClockToISO('2026-11-11', '14:05')).toBe('2026-11-11T19:05:00.000Z')   // EST
    expect(wallClockToISO('2026-07-04', '09:30')).toBe('2026-07-04T13:30:00.000Z')   // EDT
  })
  it('early morning stays on the same day', () => {
    expect(wallClockToISO('2026-11-11', '02:00')).toBe('2026-11-11T07:00:00.000Z')
  })
  it('follows the zone', () => {
    setDisplayTimeZone('America/Regina')
    expect(wallClockToISO('2026-11-11', '14:05')).toBe('2026-11-11T20:05:00.000Z')
    expect(wallClockToISO('2026-11-11', '14:05', 'Asia/Shanghai')).toBe('2026-11-11T06:05:00.000Z')
  })
})

describe('loadDisplayTimeZone', () => {
  it('adopts the zone the branding endpoint returns', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ timezone: 'Europe/London' }))))
    await loadDisplayTimeZone('/api/v1/config/public/branding')
    expect(displayTimeZone()).toBe('Europe/London')
  })

  it('keeps the current zone when the request fails', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('offline') }))
    await loadDisplayTimeZone('/x')
    expect(displayTimeZone()).toBe('America/Toronto')
  })
})

describe('moments, durations and day counts (ISS-0448)', () => {
  // 2026-DEC-22 16:30 EST
  const now = new Date('2026-12-22T21:30:00Z')

  it('formatWhen: time only today, date and time on another day', () => {
    expect(formatWhen('2026-12-22T19:00:00Z', now)).toBe('14:00')
    expect(formatWhen('2026-12-25T19:00:00Z', now)).toBe('2026-DEC-25 14:00')
    // 01:00 UTC on 23 Dec is still 22 Dec 20:00 at the plant
    expect(formatWhen('2026-12-23T01:00:00Z', now)).toBe('20:00')
    expect(formatWhen('2026-12-21T19:00:00Z', now)).toBe('2026-DEC-21 14:00')
    expect(formatWhen('2026-12-25', now)).toBe('2026-DEC-25')
    expect(formatWhen(null, now)).toBe('—')
  })

  it('formatTimeRange adds the end date only when the end is another day', () => {
    expect(formatTimeRange('2026-12-22T19:00:00Z', '2026-12-22T20:30:00Z', now)).toBe('14:00–15:30')
    expect(formatTimeRange('2026-12-25T19:00:00Z', '2026-12-25T20:30:00Z', now)).toBe('2026-DEC-25 14:00–15:30')
    expect(formatTimeRange('2026-12-25T03:00:00Z', '2026-12-25T07:00:00Z', now)).toBe('2026-DEC-24 22:00–2026-DEC-25 02:00')
  })

  it('formatDuration is a length of time, never a date', () => {
    expect(formatDuration(45 * 60_000)).toBe('45 min')
    expect(formatDuration(0)).toBe('0 min')
    expect(formatDuration((3 * 60 + 20) * 60_000)).toBe('3 h 20 min')
    expect(formatDuration(3 * 3_600_000)).toBe('3 h')
    expect(formatDuration((2 * 24 + 4) * 3_600_000 + 59 * 60_000)).toBe('2 d 4 h')
    expect(formatDuration(54 * 86_400_000)).toBe('54 d')
    expect(formatDuration(-1)).toBe('—')
    expect(formatDuration(null)).toBe('—')
    expect(formatDuration(NaN)).toBe('—')
    expect(formatDuration(elapsedMs('2026-12-22T19:10:00Z', now))).toBe('2 h 20 min')
  })

  it('counts plant calendar days, not 24-hour periods (UI-DATE-003)', () => {
    // started yesterday 17:00 EST → 1 today at 16:30, though under 24 h
    expect(plantDaysSince('2026-12-21T22:00:00Z', now)).toBe(1)
    // started today 00:05 → 0
    expect(plantDaysSince('2026-12-22T05:05:00Z', now)).toBe(0)
    // 03:00 UTC on 22 Dec is 21 Dec 22:00 at the plant → 1
    expect(plantDaysSince('2026-12-22T03:00:00Z', now)).toBe(1)
    expect(plantDaysSince('2026-12-12', now)).toBe(10)
    expect(plantDaysSince('2026-12-30', now)).toBe(0)
    expect(plantDaysBetween('2026-12-30', now)).toBe(-8)
    expect(plantDaysSince(null, now)).toBeNull()
    // across the DST change a calendar day is still one day
    expect(plantDaysBetween('2026-11-01', '2026-11-02')).toBe(1)
  })

  it('formatAgo has one style', () => {
    expect(formatAgo('2026-12-22T21:29:40Z', now)).toBe('just now')
    expect(formatAgo('2026-12-22T21:31:00Z', now)).toBe('just now')
    expect(formatAgo('2026-12-22T21:24:00Z', now)).toBe('6 min ago')
    expect(formatAgo('2026-12-22T18:00:00Z', now)).toBe('3 h ago')
    expect(formatAgo('2026-12-21T22:00:00Z', now)).toBe('23 h ago')
    expect(formatAgo('2026-12-21T21:00:00Z', now)).toBe('1 day ago')
    expect(formatAgo('2026-12-20T01:00:00Z', now)).toBe('3 days ago')   // 19 Dec 20:00 plant
    expect(formatAgo('2025-12-22T21:30:00Z', now)).toBe('365 days ago')
    expect(formatAgo('2026-12-22', now)).toBe('today')
    expect(formatAgo('2026-12-21', now)).toBe('1 day ago')
    expect(formatAgo('2026-12-22 14:00:00', now)).toBe('2 h ago')       // plant wall clock
    expect(formatAgo('', now)).toBe('—')
    expect(formatAgo('garbage', now)).toBe('—')
  })

  it('formatWeekday is the plant day', () => {
    expect(formatWeekday('2026-12-25')).toBe('Friday')
    expect(formatWeekday('2026-12-26T03:00:00Z')).toBe('Friday')   // 25 Dec 22:00 EST
    expect(formatWeekday(null)).toBe('')
  })

  it('addDaysISO is calendar arithmetic', () => {
    expect(addDaysISO('2026-10-19', 30)).toBe('2026-11-18')
    expect(addDaysISO('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDaysISO('2026-03-01', -1)).toBe('2026-02-28')
    expect(addDaysISO('2026-11-01', 1)).toBe('2026-11-02')
    expect(addDaysISO('', 3)).toBe('')
  })
})
