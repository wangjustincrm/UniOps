import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'
import {
  currentMonthISO, displayTimeZone, formatDate, formatDateTime, formatTime, isoDateInZone,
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

/** Today's date as YYYY-MM-DD in the browser's (the plant's) time zone.
 *  `new Date().toISOString().slice(0, 10)` is the UTC date, which rolls over
 *  at 20:00 EDT / 19:00 EST — "Today's Visits" then showed tomorrow and New
 *  Visit defaulted to tomorrow's date. */
export function localToday(d: Date = new Date()): string {
  return isoDateInZone(d)   // the plant's date (company time zone)
}
