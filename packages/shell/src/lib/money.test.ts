import { describe, expect, it } from 'vitest'
import { currencyPrefix, formatMoney } from './money'

describe('formatMoney (ISS-0307 money rule)', () => {
  it('writes the currency symbol before the number', () => {
    expect(formatMoney(1234, 'CAD')).toBe('CA$1,234.00')
    expect(formatMoney(1234, 'USD')).toBe('US$1,234.00')
    expect(formatMoney(1234, 'EUR')).toBe('€1,234.00')
    expect(formatMoney(1234, 'GBP')).toBe('£1,234.00')
    expect(formatMoney(1234, 'CNY')).toBe('CN¥1,234.00')
    expect(formatMoney(1234, 'RMB')).toBe('CN¥1,234.00')
  })

  it('other codes go before the number with a space', () => {
    expect(formatMoney(1234, 'JPY')).toBe('JPY 1,234.00')
    expect(formatMoney(1234.5, 'MXN')).toBe('MXN 1,234.50')
  })

  it('defaults to CAD and ignores case and spaces in the code', () => {
    expect(formatMoney(553.7)).toBe('CA$553.70')
    expect(formatMoney(553.7, null)).toBe('CA$553.70')
    expect(formatMoney(553.7, '')).toBe('CA$553.70')
    expect(formatMoney(45.2, ' usd ')).toBe('US$45.20')
  })

  it('accepts numeric strings from the API', () => {
    expect(formatMoney('2583', 'CAD')).toBe('CA$2,583.00')
    expect(formatMoney('1234567.891', 'CAD')).toBe('CA$1,234,567.89')
  })

  it('puts the minus before the symbol, never "-CA$0.00"', () => {
    expect(formatMoney(-5, 'CAD')).toBe('-CA$5.00')
    expect(formatMoney(-5, 'JPY')).toBe('-JPY 5.00')
    expect(formatMoney(-0.001, 'CAD')).toBe('CA$0.00')
    expect(formatMoney(0, 'CAD')).toBe('CA$0.00')
  })

  it('no amount → "—"; text that is not a number stays as it is', () => {
    expect(formatMoney(null)).toBe('—')
    expect(formatMoney(undefined, 'USD')).toBe('—')
    expect(formatMoney('', 'CAD')).toBe('—')
    expect(formatMoney('n/a', 'CAD')).toBe('n/a')
  })

  it('decimals option', () => {
    expect(formatMoney(1234.5678, 'CAD', { decimals: 4 })).toBe('CA$1,234.5678')
    expect(formatMoney(1234.5, 'CAD', { decimals: 0 })).toBe('CA$1,235')
  })

  it('compact like BUDGET.md BDASH-004a: CA$11K, CA$1.2M', () => {
    expect(formatMoney(11_098.75, 'CAD', { compact: true })).toBe('CA$11K')
    expect(formatMoney(1_234_567, 'CAD', { compact: true })).toBe('CA$1.2M')
    expect(formatMoney(-12_000, 'CAD', { compact: true })).toBe('-CA$12K')
    expect(formatMoney(950, 'CAD', { compact: true })).toBe('CA$950.00')
    expect(formatMoney(0, 'CAD', { compact: true })).toBe('CA$0.00')
    expect(formatMoney(25_000, 'USD', { compact: true })).toBe('US$25K')
  })

  it('currencyPrefix', () => {
    expect(currencyPrefix('CAD')).toBe('CA$')
    expect(currencyPrefix(undefined)).toBe('CA$')
    expect(currencyPrefix('chf')).toBe('CHF ')
  })
})
