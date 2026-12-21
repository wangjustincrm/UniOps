import { describe, expect, it } from 'vitest'
import { fiscalYearOptions } from './fiscalYears'

// BCFG-001 / ISS-0420: no configured year means no year to pick, not a guess.
describe('fiscal year options', () => {
  it('lists the configured years newest first', () => {
    expect(fiscalYearOptions({ budget_admin_config: { available_fiscal_years: [2025, 2027, 2026] } }))
      .toEqual([2027, 2026, 2025])
  })
  it('is empty once loaded with none configured', () => {
    expect(fiscalYearOptions({ budget_admin_config: { available_fiscal_years: [] } })).toEqual([])
    expect(fiscalYearOptions({ budget_admin_config: {} })).toEqual([])
    expect(fiscalYearOptions({ budget_admin_config: null })).toEqual([])
  })
  it('offers four years around today only while the config loads', () => {
    const years = fiscalYearOptions(undefined)
    expect(years).toHaveLength(4)
    expect(years[0] - years[3]).toBe(3)
  })
})
