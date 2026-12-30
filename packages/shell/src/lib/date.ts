import { setSystemTheme } from '../theme/theme'
// Dates and times for every UniOps web app — the one implementation; each
// app's src/lib/utils.ts re-exports it.
//
// Display format (UI-DATE-002, user decision 2026-11-11): dates YYYY-MMM-DD
// with an upper-case English month (2026-NOV-11); date-times add a 24-hour
// clock (2026-NOV-11 14:30). Mixed formats were being misread.
//
// Time zone: the plant's, from the company setting (Portal → Admin → Company
// Settings), NOT the browser's. Each app calls loadDisplayTimeZone() before
// its first render; until then (or if that fails) the last zone seen on this
// device is used, and failing that America/Toronto.
//
// Two kinds of value:
//  * a bare 'YYYY-MM-DD' string is a calendar date (due date, invoice date):
//    printed as is, never shifted by any zone;
//  * a date-time string WITHOUT a zone ('2026-11-11 14:05:00',
//    '2026-11-11T14:05') is a wall-clock reading — NC / WMS times, already on
//    the plant's clock: printed as written, never re-zoned (new Date() would
//    read it in the BROWSER's zone and shift it for a reader abroad);
//  * a string with Z / ±hh:mm, or a Date, is an instant: shown on the plant's
//    clock.
// Date inputs keep ISO values; use todayISO() / isoDateInZone() for them.

export const DEFAULT_TIME_ZONE = 'America/Toronto'
const STORAGE_KEY = 'uniops.timeZone'
const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/
// Date + clock, no zone designator after it.
const WALL_CLOCK = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/
const pad2 = (n: number) => String(n).padStart(2, '0')

function isValidTimeZone(tz: unknown): tz is string {
  if (typeof tz !== 'string' || !tz) return false
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz })
    return true
  } catch {
    return false
  }
}

function initialZone(): string {
  try {
    const saved = globalThis.localStorage?.getItem(STORAGE_KEY)
    if (isValidTimeZone(saved)) return saved
  } catch { /* storage blocked */ }
  return DEFAULT_TIME_ZONE
}

let zone = initialZone()
let partsFmt: Intl.DateTimeFormat | null = null

/** Adopt the company time zone (an IANA name). Invalid values are ignored. */
export function setDisplayTimeZone(tz: string | null | undefined): void {
  if (!isValidTimeZone(tz) || tz === zone) return
  zone = tz
  partsFmt = null
  try { globalThis.localStorage?.setItem(STORAGE_KEY, tz) } catch { /* ignore */ }
}

export function displayTimeZone(): string {
  return zone
}

/** Fetch the company time zone from the public branding endpoint (no sign-in
 *  needed) and adopt it. Never rejects; gives up after `timeoutMs` so a slow
 *  API does not hold the first paint. */
export async function loadDisplayTimeZone(brandingUrl: string, timeoutMs = 1500): Promise<void> {
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null
  const timer = setTimeout(() => ctrl?.abort(), timeoutMs)
  try {
    const res = await fetch(brandingUrl, { signal: ctrl?.signal, credentials: 'omit' })
    if (res.ok) {
      const b = await res.json()
      setDisplayTimeZone(b?.timezone)
      // Same public payload carries the admin's default theme (Shell themes).
      setSystemTheme(b?.default_theme)
    }
  } catch { /* keep the cached / default zone */ } finally {
    clearTimeout(timer)
  }
}

interface ZonedParts { year: number; month: number; day: number; hour: number; minute: number }

/** Wall-clock fields of an instant in the plant's zone. */
export function zonedParts(d: Date): ZonedParts {
  if (!partsFmt) {
    partsFmt = new Intl.DateTimeFormat('en-US', {
      timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    })
  }
  const p: Record<string, number> = {}
  for (const part of partsFmt.formatToParts(d)) {
    if (part.type !== 'literal') p[part.type] = Number(part.value)
  }
  return { year: p.year, month: p.month, day: p.day, hour: p.hour === 24 ? 0 : p.hour, minute: p.minute }
}

/** Parse for comparisons/sorting: a bare date becomes local midnight (so it
 *  never slips a day); anything else is `new Date(value)`. */
export function toLocalDate(value: Date | string): Date {
  if (typeof value !== 'string') return value
  if (!DATE_ONLY.test(value)) return new Date(value)
  const [y, m, d] = value.split('-').map(Number)
  return new Date(y, m - 1, d)
}

function calendar(y: number, m: number, d: number): string {
  return `${y}-${MONTHS[m - 1]}-${pad2(d)}`
}

/** Plant wall-clock fields of any accepted value, or null if unusable. */
function fields(date: string | Date): ZonedParts | null {
  if (typeof date === 'string') {
    if (DATE_ONLY.test(date)) {
      const [y, m, d] = date.split('-').map(Number)
      return m >= 1 && m <= 12 ? { year: y, month: m, day: d, hour: 0, minute: 0 } : null
    }
    const w = WALL_CLOCK.exec(date)
    if (w) {
      const [y, m, d, h, mi] = w.slice(1, 6).map(Number)
      return m >= 1 && m <= 12 ? { year: y, month: m, day: d, hour: h, minute: mi } : null
    }
  }
  const inst = typeof date === 'string' ? new Date(date) : date
  return isNaN(inst.getTime()) ? null : zonedParts(inst)
}

/** '2026-NOV-11'. '—' for empty or unparseable input. */
export function formatDate(date: string | Date | null | undefined): string {
  const p = date ? fields(date) : null
  return p ? calendar(p.year, p.month, p.day) : '—'
}

/** '2026-NOV-11 14:30' on the plant's clock. A bare date gets 00:00. */
export function formatDateTime(date: string | Date | null | undefined): string {
  const p = date ? fields(date) : null
  return p ? `${calendar(p.year, p.month, p.day)} ${pad2(p.hour)}:${pad2(p.minute)}` : '—'
}

/** '14:30' on the plant's clock. */
export function formatTime(date: string | Date | null | undefined): string {
  const p = date ? fields(date) : null
  return p ? `${pad2(p.hour)}:${pad2(p.minute)}` : '—'
}

/** 'EST' / 'EDT' (the plant zone's abbreviation at that instant). */
export function timeZoneAbbrev(date: Date = new Date()): string {
  try {
    return new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'short' })
      .formatToParts(date).find((p) => p.type === 'timeZoneName')?.value ?? ''
  } catch {
    return ''
  }
}

/** A date + 'HH:MM' typed on the plant's wall clock → the instant, as a UTC
 *  ISO string. `new Date(`${d}T${t}`)` would read it in the BROWSER's zone.
 *  No date library: take the naive UTC reading, see what wall clock that shows
 *  in the zone, subtract the difference, then re-check once (DST gap). The
 *  difference is taken on date + time, so early-morning times do not slip a day. */
export function wallClockToISO(dateStr: string, timeStr: string, tz: string = zone): string {
  const naiveMs = Date.parse(`${dateStr}T${timeStr.slice(0, 5)}:00Z`)
  const fmt = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  const apparentMs = (ms: number): number => {
    const p: Record<string, number> = {}
    for (const part of fmt.formatToParts(new Date(ms))) {
      if (part.type !== 'literal') p[part.type] = Number(part.value)
    }
    return Date.UTC(p.year, p.month - 1, p.day, p.hour === 24 ? 0 : p.hour, p.minute)
  }
  const adjusted = naiveMs - (apparentMs(naiveMs) - naiveMs)
  return new Date(adjusted - (apparentMs(adjusted) - naiveMs)).toISOString()
}

/** The plant's calendar date of an instant, as 'YYYY-MM-DD' (input values,
 *  comparisons with due dates, query parameters). */
export function isoDateInZone(d: Date): string {
  const p = zonedParts(d)
  return `${p.year}-${pad2(p.month)}-${pad2(p.day)}`
}

/** Today at the plant, 'YYYY-MM-DD'. Not `toISOString().slice(0, 10)`, which
 *  is the UTC date and turns into tomorrow at 19:00/20:00 in Toronto. */
export function todayISO(): string {
  return isoDateInZone(new Date())
}

/** Current plant month, 'YYYY-MM'. */
export function currentMonthISO(): string {
  return todayISO().slice(0, 7)
}

// ── Moments, lengths of time and day counts (ISS-0448) ──────────────────────
// One implementation for every module: "Next meeting", "Valid until", "… ago",
// stay durations and "days waiting" / "N days ago" / overdue counts. Pages do
// not write their own timeAgo / relativeAge / daysSince (rules-guard UI-DATE-004).

const DAY_MS = 86_400_000
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

/** Day number of a calendar date, for differences in whole days (Date.UTC
 *  has no daylight saving, so a 23- or 25-hour day still counts as one). */
function dayIndex(p: { year: number; month: number; day: number }): number {
  return Date.UTC(p.year, p.month - 1, p.day) / DAY_MS
}

/** The instant (ms) of any accepted value. A wall-clock string (no zone) is a
 *  plant reading, so it is placed on the plant clock, not the browser's. A bare
 *  date is plant midnight. NaN when unusable. */
function instantMs(value: string | Date): number {
  if (typeof value !== 'string') return value.getTime()
  if (DATE_ONLY.test(value)) return Date.parse(wallClockToISO(value, '00:00'))
  const w = WALL_CLOCK.exec(value)
  if (w) return Date.parse(wallClockToISO(`${w[1]}-${w[2]}-${w[3]}`, `${w[4]}:${w[5]}`))
  return new Date(value).getTime()
}

/** Whole PLANT CALENDAR days from `from` to `to` (default now) — UI-DATE-003:
 *  a step that started yesterday at 17:00 is 1 today, one that started today
 *  is 0, whatever the hour. Negative when `from` is later. null for empty or
 *  unparseable input. Used for days waiting, overdue / due counts and
 *  "N days ago"; the services count the same way. */
export function plantDaysBetween(
  from: string | Date | null | undefined,
  to: string | Date = new Date(),
): number | null {
  const a = from ? fields(from) : null
  const b = fields(to)
  return a && b ? dayIndex(b) - dayIndex(a) : null
}

/** plantDaysBetween(value, now), never below 0 (a clock a little ahead of the
 *  server must not show "-1d"). null for empty or unparseable input. */
export function plantDaysSince(value: string | Date | null | undefined, now: Date = new Date()): number | null {
  const n = plantDaysBetween(value, now)
  return n === null ? null : Math.max(0, n)
}

/** 'YYYY-MM-DD' + n calendar days → 'YYYY-MM-DD' ('2026-10-19' + 30 →
 *  '2026-11-18'). Calendar arithmetic only, no clock and no zone (not
 *  `toISOString().slice(0, 10)`). '' for input that is not a date. */
export function addDaysISO(isoDate: string | null | undefined, days: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((isoDate ?? '').slice(0, 10))
  if (!m) return ''
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + days))
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`
}

/** 'Monday' … 'Sunday' of the plant calendar day of a value; '' if unusable. */
export function formatWeekday(date: string | Date | null | undefined): string {
  const p = date ? fields(date) : null
  return p ? WEEKDAYS[new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay()] : ''
}

/** A moment, as short as it can be without being misread: only the time
 *  ('14:00') when it falls today on the plant calendar, otherwise date and
 *  time ('2026-DEC-25 14:00', UI-DATE-002). A bare date prints as a date.
 *  For "Next meeting", a badge's "Valid until", slot lists. */
export function formatWhen(date: string | Date | null | undefined, now: Date = new Date()): string {
  if (!date) return '—'
  if (typeof date === 'string' && DATE_ONLY.test(date)) return formatDate(date)
  return plantDaysBetween(date, now) === 0 ? formatTime(date) : formatDateTime(date)
}

/** 'start–end': the start as formatWhen, the end as a time only when it is
 *  on the start's plant day, otherwise with its date (the rule BOOKING.md
 *  gives for email times). '14:00–15:30', '2026-DEC-25 14:00–15:30',
 *  '2026-DEC-25 22:00–2026-DEC-26 02:00'. */
export function formatTimeRange(
  start: string | Date | null | undefined,
  end: string | Date | null | undefined,
  now: Date = new Date(),
): string {
  if (!start || !end) return start ? formatWhen(start, now) : '—'
  const sameDay = plantDaysBetween(start, end) === 0
  return `${formatWhen(start, now)}–${sameDay ? formatTime(end) : formatDateTime(end)}`
}

/** A length of time, never a date: '45 min', '3 h 20 min', '2 d 4 h'
 *  ('3 h', '2 d' when the smaller part is 0). '—' for a negative, empty or
 *  unusable value. `ms` is in milliseconds. */
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '—'
  const totalMin = Math.floor(ms / 60_000)
  if (totalMin < 60) return `${totalMin} min`
  const totalH = Math.floor(totalMin / 60)
  if (totalH < 24) {
    const m = totalMin % 60
    return m ? `${totalH} h ${m} min` : `${totalH} h`
  }
  const d = Math.floor(totalH / 24)
  const h = totalH % 24
  return h ? `${d} d ${h} h` : `${d} d`
}

/** Milliseconds from `from` to `to` (default now); NaN when unusable. For
 *  formatDuration: formatDuration(elapsedMs(visit.actual_arrival)). */
export function elapsedMs(from: string | Date | null | undefined, to: string | Date = new Date()): number {
  if (!from) return NaN
  return instantMs(to) - instantMs(from)
}

/** How long ago, one style for every module: 'just now', '6 min ago',
 *  '3 h ago' (under 24 hours), then PLANT CALENDAR days: '1 day ago',
 *  '12 days ago' (plantDaysBetween, so it agrees with days-waiting counts).
 *  A bare date counts days only: 'today', '1 day ago'. A moment a little in
 *  the future (clock skew) is 'just now'. '—' for empty or unusable input. */
export function formatAgo(date: string | Date | null | undefined, now: Date = new Date()): string {
  if (!date) return '—'
  const days = plantDaysBetween(date, now)
  if (days === null) return '—'
  const dayText = (n: number) => `${n} day${n === 1 ? '' : 's'} ago`
  if (typeof date === 'string' && DATE_ONLY.test(date)) return days <= 0 ? 'today' : dayText(days)
  const ms = now.getTime() - instantMs(date)
  if (!Number.isFinite(ms)) return '—'
  if (ms < 60_000) return 'just now'
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)} min ago`
  if (ms < DAY_MS) return `${Math.floor(ms / 3_600_000)} h ago`
  return dayText(Math.max(1, days))
}
