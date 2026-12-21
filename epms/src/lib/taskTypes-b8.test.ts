import { describe, expect, it } from 'vitest'
import { showsTaskDescription } from './taskTypes'

describe('task card description (ISS-0400)', () => {
  it('shows where to collect the goods', () => {
    expect(showsTaskDescription({ type: 'collect_goods', title: 'Collect Goods — GR-1' })).toBe(true)
  })
  it('still shows it for a retitled task and not for engine boilerplate', () => {
    expect(showsTaskDescription({ type: 'resolve_exception', title: 'Awaiting Credit Note — INV-1' })).toBe(true)
    expect(showsTaskDescription({ type: 'approve_pr', title: 'Approve PR — PR-1' })).toBe(false)
    expect(showsTaskDescription({ type: 'acknowledge_gr', title: 'Acknowledge Goods Receipt — GR-1' })).toBe(false)
  })
})
