import { describe, expect, it } from 'vitest'
import { invoiceStatusCfg } from './invoiceStatus'

describe('invoiceStatusCfg', () => {
  it('labels the statuses finance-api writes into the shared invoices table', () => {
    expect(invoiceStatusCfg('partially_paid')).toEqual({ label: 'Partially Paid', variant: 'info' })
    expect(invoiceStatusCfg('paid')).toEqual({ label: 'Paid', variant: 'dark' })
    expect(invoiceStatusCfg('cancelled')).toEqual({ label: 'Cancelled', variant: 'outline' })
  })

  it('keeps the existing EPMS statuses unchanged', () => {
    expect(invoiceStatusCfg('unmatched')).toEqual({ label: 'Unmatched', variant: 'warning' })
    expect(invoiceStatusCfg('match_review')).toEqual({ label: 'Pending Review', variant: 'info' })
  })

  it('never throws on a status it does not know: shows the raw value in a neutral badge', () => {
    expect(invoiceStatusCfg('some_new_status')).toEqual({ label: 'some_new_status', variant: 'neutral' })
    expect(invoiceStatusCfg(undefined)).toEqual({ label: '—', variant: 'neutral' })
    expect(invoiceStatusCfg(null)).toEqual({ label: '—', variant: 'neutral' })
  })
})
