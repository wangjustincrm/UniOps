// Unit price rules of the line-item table shared by New / Edit PR and PO
// (ISS-0387, ISS-0400). Kept out of PrLineItems.tsx, which exports components.
import type { PrLineItem } from '@/types'

export interface LineErrors {
  description?: string
  qty?: string
  unitPrice?: string
}

/** The typed price: an empty or unreadable box is NaN — "no price", which
 *  validateLineItems refuses — not 0, which is a real price (ISS-0387). */
export function parsePrice(text: string): number {
  return text.trim() === '' ? NaN : parseFloat(text)
}

export const PRICE_REQUIRED = 'Enter a unit price (0 is allowed)'
/** Submit refuses a PR whose lines total 0; said under the first price and
 *  under the table (ISS-0400). */
export const NO_PRICE_AT_ALL = 'At least one line must have a price'

/** A draft keeps lines without a description out, but a described line is
 *  saved and the server needs its price (ISS-0387): refused here, on the line. */
export function draftLineErrors(items: PrLineItem[]): Record<string, LineErrors> {
  const errs: Record<string, LineErrors> = {}
  items.forEach((item, i) => {
    if (item.description.trim() && !Number.isFinite(item.unitPrice)) {
      errs[String(i)] = { unitPrice: PRICE_REQUIRED }
    }
  })
  return errs
}

/** The sentence under the line table for the errors on it. */
export function lineErrorsSummary(errors: Record<string, LineErrors>): string | null {
  const all = Object.values(errors)
  if (all.length === 0) return null
  if (all.some((e) => e.unitPrice === NO_PRICE_AT_ALL)) return `${NO_PRICE_AT_ALL}.`
  return 'Please fix the errors in the line items above.'
}
