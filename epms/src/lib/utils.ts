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

// Money on screen has ONE format for every UniOps app, in @uniops/shell
// (formatMoney, ISS-0307): the currency as a symbol BEFORE the number —
// "CA$1,234.00", "US$1,234.00", "€", "£", "CN¥" (CNY and RMB), any other code
// "JPY 1,234.00". These helpers keep their names so the call sites stay as
// they are; they only pick the decimals. Printed PDFs and exports are not
// covered (they keep their own format).

/** A CAD amount, "CA$1,234.00" (was en-CA, which printed a bare "$"). */
export function formatCAD(amount: number): string {
  return formatMoney(amount, 'CAD')
}

/** How many decimals a unit price may show — matches the NUMERIC(15,5) columns. */
const PRICE_DP = 5

/** Unit prices carry five decimals; every other amount is money at two.
 *
 * The ERP quotes purchase prices to five decimal places, and a price rounded
 * to cents no longer multiplies out to the line total printed beside it — 319
 * of 4,944 mirrored NC lines disagreed with the ERP, by 43,256 in total, the
 * worst line by 2,000. So this shows at least two decimals (a money-looking
 * figure must not print as "10") and at most five, trimming only padding.
 *
 * Use it for UNIT PRICES ONLY. Line totals, subtotals and grand totals stay on
 * formatAmount: those are payable currency amounts, and extra digits there are
 * not more accurate, only unpayable.
 */
export function formatUnitPrice(amount: number, currency: string): string {
  // The same formatMoney as formatAmount below, differing only in the number
  // of decimals — so the two agree about the symbol in adjacent columns of the
  // same table ("CA$100.00" beside "CA$0.944").
  const n = Number(amount)
  const frac = Number.isFinite(n) ? Math.abs(n).toFixed(PRICE_DP).split('.')[1].replace(/0+$/, '') : ''
  return formatMoney(amount, currency, { decimals: Math.max(2, frac.length) })
}

/** Any amount with its currency, two decimals: "CA$1,234.00", "US$5.00". */
export function formatAmount(amount: number, currency: string): string {
  return formatMoney(amount, currency)
}

/** Today at the plant, YYYY-MM-DD (was the UTC date: tomorrow after 19:00/20:00). */
export function todayISODate(): string {
  return todayISO()
}

/** A CAD amount in the dashboards' short form: "CA$11K", "CA$1.2M"; below
 *  1,000 the full amount (BUDGET.md BDASH-004a). */
export function formatCADCompact(amount: number): string {
  return formatMoney(amount, 'CAD', { compact: true })
}

/** A quantity as entered: the NUMERIC(15,4) columns come back as "3.0000";
 *  show "3" (or "2.5") — trailing zeros dropped, real decimals kept. */
export function formatQty(qty: number | string | null | undefined): string {
  if (qty === null || qty === undefined || qty === '') return '—'
  const n = Number(qty)
  return Number.isFinite(n) ? String(n) : String(qty)
}

/** Human-readable file size, e.g. "512 B", "3.4 KB", "1.2 MB". */
export function formatBytes(b: number): string {
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  return `${(b / (1024 * 1024)).toFixed(1)} MB`
}

/** A dashboard KPI value as the server writes an amount, "CAD 1,234.56"
 *  (epms-api crud/dashboard.py _fmt), shown in the screen money format
 *  ("CA$1,234.56", ISS-0307). Any other value — a count, "—", "Healthy" —
 *  comes back unchanged. */
export function kpiValueText(value: string | number): string | number {
  if (typeof value !== 'string') return value
  const m = /^([A-Z]{3}) (-?[\d,]+(?:\.\d+)?)$/.exec(value.trim())
  return m ? formatMoney(m[2].replace(/,/g, ''), m[1]) : value
}

// ── Printed documents and emails ─────────────────────────────────────────────
// The PO / PR PDFs made in the browser (lib/po-document.ts, pr-document.ts)
// and the vendor order e-mail (lib/email-template.ts) keep the format they
// had before the screen money rule (ISS-0307 covers screens only; PDFs and
// e-mails are not changed): Intl en-US currency style, "CA$1,234.00",
// "$1,234.00" for USD, "¥ 1,234.00" for RMB, "XYZ 1,234.00" for other codes.

export function formatUnitPriceForPrint(amount: number, currency: string): string {
  if (currency === 'RMB') {
    return '¥ ' + new Intl.NumberFormat('zh-CN', {
      minimumFractionDigits: 2, maximumFractionDigits: PRICE_DP,
    }).format(amount)
  }
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: PRICE_DP,
    }).format(amount)
  } catch {
    const num = new Intl.NumberFormat('en-US', {
      minimumFractionDigits: 2, maximumFractionDigits: PRICE_DP,
    }).format(amount)
    return `${currency} ${num}`
  }
}

export function formatAmountForPrint(amount: number, currency: string): string {
  if (currency === 'RMB') {
    return '¥\u00A0' + new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount)
  }
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
    }).format(amount)
  } catch {
    const num = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount)
    return `${currency}\u00A0${num}`
  }
}
