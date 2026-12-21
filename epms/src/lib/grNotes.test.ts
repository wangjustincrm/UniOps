import { describe, expect, it } from 'vitest'
import { collectionNotesWithLines, linesNotedAtCollection, serviceAcceptanceNotes, serviceHasIssues } from './grNotes'

describe('service Has Issues on GR Detail (ISS-0179)', () => {
  it('is read back from the acceptance notes Confirm Service Completion wrote', () => {
    const notes = serviceAcceptanceNotes('Cleaning done today ', ' cleaner missed the north corner')
    expect(notes).toBe('Cleaning done today — Issues noted: cleaner missed the north corner')
    expect(serviceHasIssues({ gr_type: 'service', collection_notes: notes })).toBe(true)
  })

  it('is not flagged for a satisfactory service or a physical GR', () => {
    const ok = serviceAcceptanceNotes('Cleaning done today', null)
    expect(ok).toBe('Cleaning done today')
    expect(serviceHasIssues({ gr_type: 'service', collection_notes: ok })).toBe(false)
    expect(serviceHasIssues({ gr_type: 'service', collection_notes: null })).toBe(false)
    expect(serviceHasIssues({ gr_type: 'physical', collection_notes: 'x — Issues noted: y' })).toBe(false)
  })
})

describe('the Service Completion Date is kept in the notes (ISS-0385)', () => {
  it('leads the notes in the YYYY-MMM-DD form', () => {
    expect(serviceAcceptanceNotes('Pump serviced and tested', null, '2026-12-10'))
      .toBe('Service completed on 2026-DEC-10. Pump serviced and tested')
  })

  it('keeps the Has Issues marker readable after the date', () => {
    const notes = serviceAcceptanceNotes('Pump serviced', 'one seal leaks', '2026-12-10')
    expect(notes).toBe('Service completed on 2026-DEC-10. Pump serviced — Issues noted: one seal leaks')
    expect(serviceHasIssues({ gr_type: 'service', collection_notes: notes })).toBe(true)
  })
})

describe('Collect Goods line conditions go into the collection notes (ISS-0185, GR-C-002)', () => {
  const good = { description: 'pump', condition: 'good' as const, notes: '', recordedCondition: 'good' as const }

  it('adds each line marked other than Good after the General Notes', () => {
    expect(collectionNotesWithLines('Picked up at dock 3', [
      { description: 'test tape', condition: 'discrepancy', notes: ' 包装破损（测试） ', recordedCondition: 'good' },
      good,
      { description: 'glue', condition: 'damaged', notes: 'crushed', recordedCondition: 'good' },
    ])).toBe('Picked up at dock 3 · Line conditions at collection: test tape: Discrepancy — 包装破损（测试）; glue: Damaged — crushed')
  })

  it('keeps General Notes alone when every line is Good, and sends nothing when both are empty', () => {
    expect(collectionNotesWithLines(' all fine ', [good])).toBe('all fine')
    expect(collectionNotesWithLines('  ', [good])).toBeUndefined()
  })

  it('notes a line marked Good that the GR recorded as damaged', () => {
    expect(collectionNotesWithLines('', [
      { description: 'pump', condition: 'good', notes: 'old note', recordedCondition: 'damaged' },
    ])).toBe('Line conditions at collection: pump: Good')
  })
})

describe('GR Detail Issues counts the lines noted at collection (ISS-0272)', () => {
  const physical = (collection_notes: string | null) => ({ gr_type: 'physical', collection_notes })

  it('counts each line the Collect Goods page noted as Discrepancy or Damaged', () => {
    const notes = collectionNotesWithLines('Picked up at dock 3', [
      { description: 'test tape', condition: 'discrepancy', notes: 'box torn; one roll short', recordedCondition: 'good' },
      { description: 'pump: 2"', condition: 'good', notes: '', recordedCondition: 'damaged' },
      { description: 'glue', condition: 'damaged', notes: '', recordedCondition: 'good' },
    ])
    expect(linesNotedAtCollection(physical(notes!))).toBe(2)
  })

  it('is 0 when nothing was noted, only Good was noted, or for a service GR', () => {
    expect(linesNotedAtCollection(physical(null))).toBe(0)
    expect(linesNotedAtCollection(physical('Damaged box at the door'))).toBe(0)
    expect(linesNotedAtCollection(physical('Line conditions at collection: pump: Good'))).toBe(0)
    expect(linesNotedAtCollection({ gr_type: 'service', collection_notes: 'Line conditions at collection: x: Damaged' })).toBe(0)
  })
})
