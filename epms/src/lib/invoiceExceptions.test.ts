import { describe, expect, it } from 'vitest'
import { exceptionVariance, mayResolveException } from './invoiceExceptions'

describe('exceptionVariance (ISS-0401)', () => {
  it('shows the cumulative figure of the invoice page', () => {
    expect(exceptionVariance({ variance: -60, variance_pct: -60, cumulative_variance: 20, cumulative_variance_pct: 20 }))
      .toEqual({ amount: 20, pct: 20 })
  })
  it('reads Decimal strings', () => {
    expect(exceptionVariance({ variance: null, variance_pct: null,
      cumulative_variance: '5.00', cumulative_variance_pct: '10.0000' }))
      .toEqual({ amount: 5, pct: 10 })
  })
  it('keeps the own figure when there is no cumulative one', () => {
    expect(exceptionVariance({ variance: 7, variance_pct: 7, cumulative_variance: null, cumulative_variance_pct: null }))
      .toEqual({ amount: 7, pct: 7 })
    expect(exceptionVariance({ variance: null, variance_pct: null })).toEqual({ amount: null, pct: null })
  })
})

describe('mayResolveException (E2)', () => {
  it('follows epms.invoice.match', () => {
    expect(mayResolveException('ap_clerk', { 'epms.invoice.match': true })).toBe(true)
    expect(mayResolveException('requester', { 'epms.invoice.match': false })).toBe(false)
    expect(mayResolveException('requester', undefined)).toBe(false)
    expect(mayResolveException('system_admin', {})).toBe(true)
  })
})
