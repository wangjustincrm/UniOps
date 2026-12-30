import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'
import {
  currentMonthISO, displayTimeZone, formatDate, formatDateTime, formatMoney, formatTime, isoDateInZone,
  setDisplayTimeZone, timeZoneAbbrev, toLocalDate, todayISO, wallClockToISO, zonedParts,
  formatWhen, formatTimeRange, formatDuration, elapsedMs, formatAgo, formatWeekday,
  plantDaysBetween, plantDaysSince, addDaysISO,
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

// Money on screen has ONE format, in @uniops/shell (formatMoney): the currency
// as a symbol before the number — "CA$1,234.00", "US$1,234.00", "€", "£",
// "CN¥", any other code "XYZ 1,234.00" (ISS-0307). Exports and PDFs keep
// their own formats.
export function formatAmount(
  amount: number | string,
  currency = 'CAD',
  opts?: { decimals?: number; compact?: boolean },
): string {
  const n = typeof amount === 'string' ? parseFloat(amount) : amount
  if (isNaN(n)) return '—'
  return formatMoney(n, currency || 'CAD', opts)
}
