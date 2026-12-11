import { describe, expect, it } from 'vitest'
import { invoiceStatusCfg } from './invoiceStatus'

describe('invoiceStatusCfg (ISS-0383)', () => {
  it('knows Partially Paid', () => {
    expect(invoiceStatusCfg('partially_paid')).toEqual({ label: 'Partially Paid', variant: 'warning' })
  })
  it('shows an unknown status in words', () => {
    expect(invoiceStatusCfg('on_hold_now')).toEqual({ label: 'On Hold Now', variant: 'neutral' })
  })
})
