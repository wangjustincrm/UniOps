import { describe, expect, it } from 'vitest'
import { afterPoRemoved } from './paEditAmounts'

const base = {
  remainingPoIds: ['po1'], removedLineIds: ['l2'], removedGrIds: ['g2'],
  invoices: [
    { id: 'i1', po_id: 'po1' },
    { id: 'i2', po_id: 'po2' },
    { id: 'split', po_id: 'po2', allocations: [{ po_id: 'po2' }, { po_id: 'po1' }] },
  ],
  selectedInvoiceIds: new Set(['i1', 'i2']), selectedLineIds: new Set(['l1', 'l2']),
  selectedGrIds: new Set(['g1', 'g2']),
}

describe('afterPoRemoved (ISS-0374)', () => {
  it("drops the removed PO's invoice, line and receipt, and the amounts follow the invoices", () => {
    const r = afterPoRemoved(base)
    expect([...r.invoiceIds]).toEqual(['i1'])
    expect([...r.lineIds]).toEqual(['l1'])
    expect([...r.grIds]).toEqual(['g1'])
    expect(r.amountsFollow).toBe('invoices')
  })
  it('keeps an invoice that is also allocated to a PO that stays', () => {
    expect([...afterPoRemoved({ ...base, selectedInvoiceIds: new Set(['split']) }).invoiceIds]).toEqual(['split'])
  })
  it('the last invoice leaving still counts: the old total must not stay', () => {
    const r = afterPoRemoved({ ...base, selectedInvoiceIds: new Set(['i2']) })
    expect(r.invoiceIds.size).toBe(0)
    expect(r.amountsFollow).toBe('invoices')
  })
  it('with no invoice on the PA the PO lines decide', () => {
    expect(afterPoRemoved({ ...base, selectedInvoiceIds: new Set() }).amountsFollow).toBe('lines')
  })
})
