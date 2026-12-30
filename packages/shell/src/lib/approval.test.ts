import { describe, expect, it } from 'vitest'
import { isApprovalDecision, stepOnScreen, type DocActionBody } from './approval'

describe('approval decisions (ISS-0450)', () => {
  it('knows the three decisions', () => {
    expect(isApprovalDecision('approve')).toBe(true)
    expect(isApprovalDecision('return')).toBe(true)
    expect(isApprovalDecision('reject')).toBe(true)
    expect(isApprovalDecision('submit')).toBe(false)
    expect(isApprovalDecision('cancel')).toBe(false)
  })

  it('takes the step shown on the page', () => {
    expect(stepOnScreen({ approval_step_idx: 2 })).toBe(2)
    expect(stepOnScreen({ approval_step_idx: null })).toBe(0)
    expect(stepOnScreen(undefined)).toBe(0)
  })

  it('makes the step part of a decision body (type check)', () => {
    type Body = DocActionBody<'submit' | 'approve' | 'reject' | 'cancel'>
    const decision: Body = { action: 'approve', expected_step: 1 }
    const other: Body = { action: 'submit' }
    // @ts-expect-error a decision without the step on screen is refused by the types
    const missing: Body = { action: 'reject' }
    // @ts-expect-error a non-decision never carries a step
    const extra: Body = { action: 'cancel', expected_step: 0 }
    expect([decision, other, missing, extra]).toHaveLength(4)
  })
})
