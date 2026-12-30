// Money on screen, one format for every UniOps web app (ISS-0307, Cassie
// 30/11/2026): the currency is always written BEFORE the number as a symbol
// that cannot be mistaken for another dollar —
//   CAD → "CA$1,234.00", USD → "US$1,234.00", EUR → "€1,234.00",
//   GBP → "£1,234.00", CNY / RMB → "CN¥1,234.00",
//   any other code → "JPY 1,234.00".
// No bare "$", no "CAD 553.70", no "45.20 CAD". Negative: "-CA$5.00".
// Compact (dashboards, BUDGET.md BDASH-004a): "CA$11K", "CA$1.2M"; below
// 1,000 the full amount. Server PDFs and CSV / Excel exports are not covered.

/** Currency used when a record carries none (EPMS.md: "CAD default"). */
export const DEFAULT_CURRENCY = 'CAD'

const SYMBOLS: Readonly<Record<string, string>> = {
  CAD: 'CA$',
  USD: 'US$',
  EUR: '€',
  GBP: '£',
  CNY: 'CN¥',
  RMB: 'CN¥',
}

/** The prefix written before the number: "CA$", "€", or "JPY " for other codes. */
export function currencyPrefix(currency?: string | null): string {
  const code = (currency ?? '').trim().toUpperCase() || DEFAULT_CURRENCY
  return SYMBOLS[code] ?? `${code} `
}

function digits(n: number, decimals: number): string {
  return n.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
}

/**
 * An amount with its currency, e.g. formatMoney(1234, 'CAD') → "CA$1,234.00".
 * null / undefined / '' → "—"; text that is not a number is shown as it is.
 */
export function formatMoney(
  amount: number | string | null | undefined,
  currency?: string | null,
  opts: { decimals?: number; compact?: boolean } = {},
): string {
  if (amount === null || amount === undefined || amount === '') return '—'
  const n = typeof amount === 'number' ? amount : Number(amount)
  if (!Number.isFinite(n)) return String(amount)
  const prefix = currencyPrefix(currency)
  const abs = Math.abs(n)
  const decimals = opts.decimals ?? 2

  let body: string
  if (opts.compact && abs >= 1_000_000) body = `${(abs / 1_000_000).toFixed(1)}M`
  else if (opts.compact && abs >= 1_000) body = `${(abs / 1_000).toFixed(0)}K`
  else body = digits(abs, decimals)

  // No "-CA$0.00" for an amount that rounds to zero.
  const negative = n < 0 && /[1-9]/.test(body)
  return `${negative ? '-' : ''}${prefix}${body}`
}
