import { describe, expect, it } from 'vitest'
import {
  formatAmount, formatAmountForPrint, formatCAD, formatCADCompact, formatUnitPrice,
  formatUnitPriceForPrint, kpiValueText,
} from './utils'

// ISS-0307 (Cassie, 30/11/2026): on screen every amount carries its currency
// as a symbol before the number — no bare "$", no "CAD 553.70".

describe('money on EPMS screens', () => {
  it('CAD is CA$ everywhere, also through formatCAD (was en-CA "$")', () => {
    expect(formatCAD(80)).toBe('CA$80.00')
    expect(formatAmount(1234.5, 'CAD')).toBe('CA$1,234.50')
  })

  it('other currencies get their own unmistakable prefix', () => {
    expect(formatAmount(2583, 'USD')).toBe('US$2,583.00')
    expect(formatAmount(10, 'EUR')).toBe('€10.00')
    expect(formatAmount(10, 'GBP')).toBe('£10.00')
    expect(formatAmount(10, 'RMB')).toBe('CN¥10.00')
    expect(formatAmount(10, 'CNY')).toBe('CN¥10.00')
    expect(formatAmount(10, 'JPY')).toBe('JPY 10.00')
  })

  it('unit prices use the same prefix with up to five decimals', () => {
    expect(formatUnitPrice(0.944, 'USD')).toBe('US$0.944')
    expect(formatUnitPrice(10, 'RMB')).toBe('CN¥10.00')
  })

  it('compact dashboard figures keep K / M with the prefix', () => {
    expect(formatCADCompact(11_098.75)).toBe('CA$11K')
    expect(formatCADCompact(1_200_000)).toBe('CA$1.2M')
    expect(formatCADCompact(553.7)).toBe('CA$553.70')
  })

  it('a KPI amount from the server ("CAD 553.70") is shown as CA$553.70', () => {
    expect(kpiValueText('CAD 553.70')).toBe('CA$553.70')
    expect(kpiValueText('CAD 12,345.00')).toBe('CA$12,345.00')
    expect(kpiValueText('USD 5.00')).toBe('US$5.00')
  })

  it('a KPI that is not an amount is left alone', () => {
    expect(kpiValueText(7)).toBe(7)
    expect(kpiValueText('12')).toBe('12')
    expect(kpiValueText('—')).toBe('—')
    expect(kpiValueText('Healthy')).toBe('Healthy')
    expect(kpiValueText('68%')).toBe('68%')
  })
})

describe('printed PO / PR PDFs and the vendor e-mail keep their format', () => {
  it('is the old Intl en-US form, not the screen rule', () => {
    expect(formatAmountForPrint(80, 'CAD')).toBe('CA$80.00')
    expect(formatAmountForPrint(2583, 'USD')).toBe('$2,583.00')
    expect(formatAmountForPrint(10, 'RMB')).toBe('¥\u00A010.00')
    expect(formatUnitPriceForPrint(0.944, 'USD')).toBe('$0.944')
    expect(formatUnitPriceForPrint(10, 'RMB')).toBe('¥\u00A010.00')
  })
})
