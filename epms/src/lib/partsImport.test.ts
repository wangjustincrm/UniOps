import { describe, expect, it } from 'vitest'
import { importSummary } from './partsImport'

describe('Parts CSV import result (ISS-0385)', () => {
  it('says how many were imported', () => {
    expect(importSummary({ created: 2, updated: 1, errors: [] })).toEqual({
      tone: 'success', text: 'Imported 3 parts (2 new, 1 updated).', rows: [] })
  })

  it('names every refused row', () => {
    const errors = ['Row 3 (P-2): Unit Price must be 0 or more, got "-5".']
    expect(importSummary({ created: 1, updated: 0, errors })).toEqual({
      tone: 'warning', text: 'Imported 1 part (1 new, 0 updated). 1 row was not imported:', rows: errors })
  })

  it('is an error when nothing was imported', () => {
    expect(importSummary({ created: 0, updated: 0, errors: ['a', 'b'] }).tone).toBe('error')
    expect(importSummary({ created: 0, updated: 0, errors: ['a', 'b'] }).text)
      .toBe('Imported 0 parts (0 new, 0 updated). 2 rows were not imported:')
  })
})
