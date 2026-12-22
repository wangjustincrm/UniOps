import { describe, expect, it } from 'vitest'
import { overInvoiceAmount } from './overInvoice'

describe('overInvoiceAmount (ISS-0374)', () => {
  it('names the amount above the invoices', () => {
    expect(overInvoiceAmount(2260, [{ total_amount: '1130.00' }])).toBe(1130)
  })
  it('equal, lower or one cent off: nothing to say', () => {
    expect(overInvoiceAmount(1130, [{ total_amount: '1130.00' }])).toBe(0)
    expect(overInvoiceAmount(500, [{ total_amount: '1130.00' }])).toBe(0)
    expect(overInvoiceAmount(100, [{ total_amount: '99.99' }])).toBe(0)
  })
  it('no invoice: nothing to compare with', () => {
    expect(overInvoiceAmount(500, [])).toBe(0)
  })
})
