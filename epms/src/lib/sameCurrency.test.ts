import { describe, expect, it } from 'vitest'
import { sameCurrency } from './currencies'

describe('sameCurrency (ISS-0376)', () => {
  it('RMB on an invoice is CNY on a PO', () => expect(sameCurrency('RMB', 'CNY')).toBe(true))
  it('no currency means CAD', () => expect(sameCurrency(undefined, 'CAD')).toBe(true))
  it('USD is not CAD', () => expect(sameCurrency('USD', 'CAD')).toBe(false))
})
