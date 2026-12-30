import { describe, expect, it } from 'vitest'
import { validateLineItems } from './PrLineItems'
import { NO_PRICE_AT_ALL, PRICE_REQUIRED, draftLineErrors, lineErrorsSummary, parsePrice } from './linePrice'
import type { PrLineItem } from '@/types'

const line = (unitPrice: number, description = 'Pump'): PrLineItem => ({
  id: 'x', description, materialId: '', supplierItemId: '', qty: 1, unit: 'pcs',
  unitPrice, lineTotal: Number.isFinite(unitPrice) ? unitPrice : 0, notes: '',
})

describe('an empty unit price (ISS-0387)', () => {
  it('is no price, not 0', () => {
    expect(parsePrice('')).toBeNaN()
    expect(parsePrice('  ')).toBeNaN()
    expect(parsePrice('0')).toBe(0)
    expect(parsePrice('-5.5')).toBe(-5.5)
  })
  it('is refused on submit; 0 and negative are not', () => {
    expect(validateLineItems([line(NaN)])).toEqual({ 0: { unitPrice: PRICE_REQUIRED } })
    expect(validateLineItems([line(0), line(-5)])).toEqual({})
  })
  it('is refused on a draft for a line that will be saved', () => {
    expect(draftLineErrors([line(NaN), line(NaN, ''), line(0)])).toEqual({ 0: { unitPrice: PRICE_REQUIRED } })
  })
})

describe('the sentence under the line table (ISS-0400)', () => {
  it('names the missing price when the lines total 0', () => {
    expect(lineErrorsSummary({ 0: { unitPrice: NO_PRICE_AT_ALL } })).toBe(`${NO_PRICE_AT_ALL}.`)
    expect(lineErrorsSummary({ 1: { qty: 'Must be > 0' } })).toBe('Please fix the errors in the line items above.')
    expect(lineErrorsSummary({})).toBeNull()
  })
})
