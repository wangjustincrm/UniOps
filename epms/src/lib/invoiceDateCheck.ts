import { formatDate } from '@/lib/utils'

/**
 * ISS-0260 (Cassie, 2026-12-04). The AI reads the date printed on an invoice
 * and fills it in as YYYY-MM-DD. A printed "09/11/2026" can mean 9 November
 * (DD/MM) or 11 September (MM/DD); nothing tells the reader which, and the
 * system does not guess. When the read date could be either, or when it would
 * make a newly uploaded invoice already overdue, the upload form says so under
 * the date so the user checks it against the invoice. The reading itself is
 * unchanged (the extraction service is shared with OA).
 *
 * Only for a date the AI filled in: once the user changes it, it is theirs.
 */
export function invoiceDateWarnings(invoiceDate: string, dueDate: string, today: string): string[] {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(invoiceDate)
  if (!m) return []
  const [, y, mo, d] = m
  const out: string[] = []
  // Both parts can be a month and they differ: swapped, it is another real date.
  if (Number(d) <= 12 && Number(mo) <= 12 && d !== mo) {
    const swapped = `${y}-${d}-${mo}`
    out.push(`The invoice may print this date day-first or month-first: it could be ${formatDate(invoiceDate)} or ${formatDate(swapped)}. Check the invoice.`)
  }
  const due = /^\d{4}-\d{2}-\d{2}$/.test(dueDate) ? dueDate : ''
  if (due && due < today) {
    out.push(`With this date the invoice is already overdue (due ${formatDate(due)}). Check the invoice date.`)
  }
  return out
}
