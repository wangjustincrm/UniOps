import { describe, expect, it } from 'vitest'
import { defaultPrepaymentApplied, isAppliedAbovePrepaid, isSettlementOverpaid } from './settlementApplied'

describe('defaultPrepaymentApplied', () => {
  it('applies the whole prepaid total when the final value is larger', () => {
    expect(defaultPrepaymentApplied(100, 450)).toBe(100)
  })

  it('applies the prepaid total on an exact match', () => {
    expect(defaultPrepaymentApplied(113, 113)).toBe(113)
  })

  it('caps at the final value when prepaid more (ISS-0237: 226 prepaid, 113 invoiced)', () => {
    expect(defaultPrepaymentApplied(226, 113)).toBe(113)
    expect(defaultPrepaymentApplied(90.4, 67.8)).toBe(67.8)
  })

  it('shows the prepaid total while the final value is not known yet', () => {
    expect(defaultPrepaymentApplied(226, 0)).toBe(226)
  })
})

describe('isSettlementOverpaid', () => {
  it('is true only when prepaid exceeds the final value', () => {
    expect(isSettlementOverpaid(226, 113)).toBe(true)
    expect(isSettlementOverpaid(113, 113)).toBe(false)
    expect(isSettlementOverpaid(100, 450)).toBe(false)
    expect(isSettlementOverpaid(226, 0)).toBe(false)
  })
})

describe('isAppliedAbovePrepaid (ISS-0430, PP-012)', () => {
  it('refuses more than was prepaid (339 prepaid: 340 and 500)', () => {
    expect(isAppliedAbovePrepaid(340, 339)).toBe(true)
    expect(isAppliedAbovePrepaid(500, 339)).toBe(true)
    expect(isAppliedAbovePrepaid(339.01, 339)).toBe(true)
  })

  it('accepts up to the prepaid total', () => {
    expect(isAppliedAbovePrepaid(339, 339)).toBe(false)
    expect(isAppliedAbovePrepaid(338.99, 339)).toBe(false)
    expect(isAppliedAbovePrepaid(0, 339)).toBe(false)
  })

  it('is not fooled by floating-point sums of staged prepayments', () => {
    expect(isAppliedAbovePrepaid(0.3, 0.1 + 0.2)).toBe(false)
  })
})
