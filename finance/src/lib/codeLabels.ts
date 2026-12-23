// Stored codes as words for the screen (ISS-0307 did the same in Portal Data
// Maintenance, portal/src/lib/labels.ts). Display only: filters, the API and
// the CSV keep the codes.

const PAYMENT_METHOD: Record<string, string> = {
  bank_transfer: 'Bank Transfer', eft: 'EFT', cheque: 'Cheque', wire: 'Wire',
  credit_card: 'Credit Card', card: 'Card', cash: 'Cash', other: 'Other',
}

/** "bank_transfer" → "Bank Transfer"; an unknown code in words, never raw. */
export function paymentMethodLabel(code: string | null | undefined): string {
  if (!code) return '—'
  return PAYMENT_METHOD[code] ?? titleWords(code)
}

/** "partially_paid" → "Partially Paid". */
export function titleWords(code: string): string {
  return code.replace(/_/g, ' ').trim().replace(/(^|\s)([a-z])/g, (_, sp: string, c: string) => sp + c.toUpperCase())
}
