import { acronymCase, docRef, humanizeCode, labelOf } from './labels'

describe('humanizeCode / labelOf / docRef (ISS-0452)', () => {
  it('turns a code into words, acronyms in capitals', () => {
    expect(humanizeCode('pending_ack')).toBe('Pending Ack')
    expect(humanizeCode('pa_number')).toBe('PA Number')
    expect(humanizeCode('nc_milk')).toBe('NC Milk')
    expect(acronymCase('View Pr')).toBe('View PR')
  })

  it('labelOf gives the table label, or the key as words with one warning', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const MAP = { no_show: 'No Show' }
    expect(labelOf(MAP, 'no_show')).toBe('No Show')
    expect(labelOf(MAP, 'series_fully_started', 'reason')).toBe('Series Fully Started')
    expect(labelOf(MAP, 'series_fully_started', 'reason')).toBe('Series Fully Started')
    expect(labelOf(MAP, 'toString')).toBe('ToString')
    expect(labelOf(MAP, null)).toBe('')
    expect(warn.mock.calls.filter((c) => String(c[0]).includes('series_fully_started'))).toHaveLength(1)
    warn.mockRestore()
  })

  it('docRef shows the number, never an id', () => {
    expect(docRef('PR-20261218-0003')).toBe('PR-20261218-0003')
    expect(docRef(null)).toBe('(no number)')
    expect(docRef('  ', 'PA')).toBe('PA (no number)')
  })
})
