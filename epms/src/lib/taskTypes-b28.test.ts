import { describe, expect, it } from 'vitest'
import { isRetitledTask, taskCardLabel, taskGroupType } from './taskTypes'

// ISS-0272: epms-api titles now read "Label — number[ — context]" in Title Case.
// Retitled tasks must still be recognised with the new titles, and old rows
// (sentence case, written before the change) must keep working.
describe('retitled tasks with the one title pattern (ISS-0272)', () => {
  it('recognises the new Awaiting Credit Note title', () => {
    const t = { type: 'resolve_exception', title: 'Awaiting Credit Note — INV-2026-0899' }
    expect(isRetitledTask(t)).toBe(true)
    expect(taskCardLabel(t)).toBe('Awaiting Credit Note — INV-2026-0899')
  })

  it('still recognises an old sentence-case Awaiting credit note row', () => {
    const t = { type: 'resolve_exception', title: 'Awaiting credit note — INV-2026-0898' }
    expect(isRetitledTask(t)).toBe(true)
    expect(taskCardLabel(t)).toBe('Awaiting credit note — INV-2026-0898')
  })

  it('recognises the new Re-match Invoice title', () => {
    const t = { type: 'match_invoice', title: 'Re-match Invoice — INV-2026-0901' }
    expect(isRetitledTask(t)).toBe(true)
    expect(taskCardLabel(t)).toBe('Re-match Invoice — INV-2026-0901')
  })

  it('groups a new-format service GR task with Confirm Service Receipt', () => {
    const t = { type: 'acknowledge_gr', title: 'Confirm Service Completion — GR-20261118-0002 — Cleaning' }
    expect(taskGroupType(t)).toBe('confirm_service_gr')
    expect(taskGroupType({ type: 'acknowledge_gr', title: 'Acknowledge Goods Receipt — GR-20261118-0003 — Tape' }))
      .toBe('acknowledge_gr')
  })

  it('keeps the type label for first-time titles in the new pattern', () => {
    expect(taskCardLabel({ type: 'match_invoice', title: 'Match Invoice — INV-2026-0802' })).toBe('Match Invoice')
    expect(taskCardLabel({ type: 'resolve_exception', title: 'Resolve Match Exception — INV-2026-0868' }))
      .toBe('Resolve Match Exception')
  })
})
