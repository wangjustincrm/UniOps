import { describe, expect, it } from 'vitest'
import { planGridCols } from './planGridCols'
import { formatAmount } from '@/lib/utils'

describe('planGridCols (ISS-0447 A4)', () => {
  it('keeps the old widths for short amounts', () => {
    expect(planGridCols({ month: 0, quarter: 0, year: 0 }))
      .toBe('280px repeat(12, minmax(90px, 1fr)) repeat(4, 100px) 110px')
  })
  it('a locked month holding CA$185.50 is wide enough for the figure beside the lock', () => {
    const chars = formatAmount(185.5, 'CAD').length
    const month = Number(planGridCols({ month: chars, quarter: 0, year: 0 }).match(/minmax\((\d+)px/)![1])
    // 44 px of button padding, lock and gap + 7.5 px per mono character
    expect(month).toBeGreaterThanOrEqual(Math.ceil(chars * 7.5) + 44)
  })
  it('a million-dollar year widens the year column', () => {
    const chars = formatAmount(12345678.9, 'CAD').length
    const cols = planGridCols({ month: 0, quarter: 0, year: chars })
    expect(cols.endsWith(`${Math.ceil(chars * 7.5 + 20)}px`)).toBe(true)
  })
})
