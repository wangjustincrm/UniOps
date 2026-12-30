import { describe, expect, it } from 'vitest'
import { poOffersNewPa } from './paCreateScope'

describe('a PO offered for a new PA (ISS-0401)', () => {
  it('a prepaid PO whose invoices are all on a settlement is not', () => {
    expect(poOffersNewPa({ is_prepaid: true, has_unpaid_invoice: false, invoices_all_claimed: true })).toBe(false)
  })
  it('a prepaid PO with nothing claimed yet, or an unpaid invoice, is', () => {
    expect(poOffersNewPa({ is_prepaid: true, has_unpaid_invoice: false, invoices_all_claimed: false })).toBe(true)
    expect(poOffersNewPa({ is_prepaid: true, has_unpaid_invoice: false })).toBe(true)
    expect(poOffersNewPa({ is_prepaid: false, has_unpaid_invoice: true })).toBe(true)
  })
  it('a normal PO without an invoice to pay is not', () => {
    expect(poOffersNewPa({ is_prepaid: false, has_unpaid_invoice: false })).toBe(false)
  })
})
