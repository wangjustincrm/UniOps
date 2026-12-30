import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'
import {
  currentMonthISO, displayTimeZone, formatDate, formatDateTime, formatTime, isoDateInZone,
  setDisplayTimeZone, timeZoneAbbrev, toLocalDate, todayISO, wallClockToISO, zonedParts,
  formatWhen, formatTimeRange, formatDuration, elapsedMs, formatAgo, formatWeekday,
  plantDaysBetween, plantDaysSince, addDaysISO,
  formatMoney,
} from '@uniops/shell'

// Dates and times have ONE implementation, in @uniops/shell (lib/date.ts):
// display format YYYY-MMM-DD / YYYY-MMM-DD HH:mm (UI-DATE-002), instants on
// the plant's time zone from Company Settings, bare dates never shifted;
// "… ago", lengths of time and plant calendar day counts too (ISS-0448).
export {
  currentMonthISO, displayTimeZone, formatDate, formatDateTime, formatTime, isoDateInZone,
  setDisplayTimeZone, timeZoneAbbrev, toLocalDate, todayISO, wallClockToISO, zonedParts,
  formatWhen, formatTimeRange, formatDuration, elapsedMs, formatAgo, formatWeekday,
  plantDaysBetween, plantDaysSince, addDaysISO,
}

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** An amount with its currency before it, "CA$1,234.00" (shell formatMoney,
 *  ISS-0307). en-CA Intl printed a bare "$" for CAD. */
export function formatAmount(amount: number | string, currency = 'CAD'): string {
  const n = typeof amount === 'string' ? parseFloat(amount) : amount
  if (isNaN(n)) return '—'
  return formatMoney(n, currency)
}
