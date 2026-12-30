import { describe, expect, it } from 'vitest'
import { billedBeforeLabel, shipmentInvoices } from './shipmentInvoices'

// ISS-0294: a shipment billed on more than one finalised invoice shows them all.
describe('shipmentInvoices', () => {
  it('lists every invoice that billed the shipment, oldest first', () => {
    expect(shipmentInvoices({
      invoice_id: 'y', invoice_number: 'INV-Y',
      billed_invoices: [{ id: 'x', invoice_number: 'INV-X' }, { id: 'y', invoice_number: 'INV-Y' }],
    })).toEqual([{ id: 'x', label: 'INV-X' }, { id: 'y', label: 'INV-Y' }])
  })

  it('one invoice (the common case) gives one link', () => {
    expect(shipmentInvoices({
      invoice_id: 'x', invoice_number: 'INV-X', billed_invoices: [{ id: 'x', invoice_number: 'INV-X' }],
    })).toEqual([{ id: 'x', label: 'INV-X' }])
  })

  it('not billed: nothing', () => {
    expect(shipmentInvoices({ invoice_id: null, invoice_number: null, billed_invoices: [] })).toEqual([])
  })

  it('an invoice with no number still links, labelled Invoice', () => {
    expect(shipmentInvoices({
      invoice_id: 'x', invoice_number: null, billed_invoices: [{ id: 'x', invoice_number: null }],
    })).toEqual([{ id: 'x', label: 'Invoice' }])
  })

  it('without the list (older API) falls back to the latest invoice', () => {
    expect(shipmentInvoices({ invoice_id: 'y', invoice_number: 'INV-Y' })).toEqual([{ id: 'y', label: 'INV-Y' }])
  })
})

// ISS-0294 (comment 27/11): the courier invoice line's "Billed before" badge
// shows the server's text unchanged; before, it was formatted as a date.
describe('billedBeforeLabel', () => {
  it('shows the earlier invoice and the total unchanged', () => {
    expect(billedBeforeLabel('XA-D43CB8 ($13.00)')).toBe('Billed before on XA-D43CB8 ($13.00)')
  })

  it('a number that looks like a year is not turned into a date', () => {
    expect(billedBeforeLabel('INV-2026-001 ($13.00)')).toBe('Billed before on INV-2026-001 ($13.00)')
    expect(billedBeforeLabel('12345 ($10.00)')).toBe('Billed before on 12345 ($10.00)')
  })

  it('two earlier invoices: both names and the total', () => {
    expect(billedBeforeLabel('ONE-11X, ONE-11Z ($15.00)')).toBe('Billed before on ONE-11X, ONE-11Z ($15.00)')
  })

  it('no text from the server: just Billed before', () => {
    expect(billedBeforeLabel(null)).toBe('Billed before')
    expect(billedBeforeLabel(undefined)).toBe('Billed before')
  })
})
