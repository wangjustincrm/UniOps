import { describe, expect, it } from 'vitest'
import { invoiceDateWarnings } from './invoiceDateCheck'

// ISS-0260: "09/11/2026" on a courier invoice was read as 11 September.
describe('invoice date check on upload (ISS-0260)', () => {
  const today = '2026-11-09'

  it('flags a date whose day and month could be swapped', () => {
    const [w] = invoiceDateWarnings('2026-09-11', '2026-12-09', today)
    expect(w).toContain('2026-SEP-11')
    expect(w).toContain('2026-NOV-09')
  })

  it('also flags it when that date makes the new invoice already overdue', () => {
    const w = invoiceDateWarnings('2026-09-11', '2026-10-11', today)
    expect(w).toHaveLength(2)
    expect(w[1]).toContain('already overdue (due 2026-OCT-11)')
  })

  it('says nothing when only one reading is possible', () => {
    expect(invoiceDateWarnings('2026-11-25', '2026-12-25', today)).toEqual([])
    expect(invoiceDateWarnings('2026-11-11', '2026-12-11', today)).toEqual([])   // same either way
  })

  it('flags an overdue due date even when the date is unambiguous', () => {
    expect(invoiceDateWarnings('2026-08-25', '2026-09-24', today)).toEqual([
      'With this date the invoice is already overdue (due 2026-SEP-24). Check the invoice date.',
    ])
  })

  it('ignores an empty or partial date', () => {
    expect(invoiceDateWarnings('', '', today)).toEqual([])
    expect(invoiceDateWarnings('2026-09', '', today)).toEqual([])
  })
})
