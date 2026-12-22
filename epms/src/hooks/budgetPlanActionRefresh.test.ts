import { describe, expect, it } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { refreshAfterPlanAction } from './budgetPlanActionRefresh'

// ISS-0403 point 1 / BPAPR-006: the approval buttons follow the task list, so a
// plan action must refresh the tasks as well as the plan.
describe('after a budget plan action', () => {
  it('marks the plan and the task list stale', () => {
    const qc = new QueryClient()
    qc.setQueryData(['tasks', { is_completed: false }], { items: [] })
    qc.setQueryData(['budget', 'plan', 'p1'], {})
    qc.setQueryData(['budget', 'plan', 'other'], {})
    refreshAfterPlanAction(qc, 'p1')
    expect(qc.getQueryState(['tasks', { is_completed: false }])?.isInvalidated).toBe(true)
    expect(qc.getQueryState(['budget', 'plan', 'p1'])?.isInvalidated).toBe(true)
    expect(qc.getQueryState(['budget', 'plan', 'other'])?.isInvalidated).toBe(false)
  })
})
