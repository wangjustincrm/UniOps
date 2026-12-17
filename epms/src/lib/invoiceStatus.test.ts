import { describe, expect, it } from 'vitest'
import { invoiceStatusCfg } from './invoiceStatus'

describe('invoiceStatusCfg (ISS-0383)', () => {
  it('labels the statuses finance-api writes into the shared invoices table', () => {
    expect(invoiceStatusCfg('partially_paid')).toEqual({ label: 'Partially Paid', variant: 'warning' })
    expect(invoiceStatusCfg('paid')).toEqual({ label: 'Paid', variant: 'dark' })
    expect(invoiceStatusCfg('cancelled')).toEqual({ label: 'Cancelled', variant: 'outline' })
  })
  it('keeps the existing EPMS statuses unchanged', () => {
    expect(invoiceStatusCfg('unmatched')).toEqual({ label: 'Unmatched', variant: 'warning' })
    expect(invoiceStatusCfg('match_review')).toEqual({ label: 'Pending Review', variant: 'info' })
  })
  it('shows an unknown status in words and never throws on a missing one', () => {
    expect(invoiceStatusCfg('on_hold_now')).toEqual({ label: 'On Hold Now', variant: 'neutral' })
    expect(invoiceStatusCfg(undefined)).toEqual({ label: '—', variant: 'neutral' })
    expect(invoiceStatusCfg(null)).toEqual({ label: '—', variant: 'neutral' })
  })
})
