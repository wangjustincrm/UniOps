import { describe, expect, it } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { httpError } from '@uniops/shell'
import { refreshAfterPlanAction, refreshAfterPlanRefusal } from './budgetPlanActionRefresh'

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

// ISS-0460: approving from an old page is refused (ISS-0450); the page must
// then show where the plan is now, not keep the old step and buttons.
describe('after a refused budget plan action', () => {
  it('re-reads the plan and tasks on a refusal', () => {
    const qc = new QueryClient()
    qc.setQueryData(['budget', 'plan', 'p1'], {})
    qc.setQueryData(['tasks'], { items: [] })
    refreshAfterPlanRefusal(qc, 'p1', httpError(422, 'This budget plan has already moved past the step', 'Action failed'))
    expect(qc.getQueryState(['budget', 'plan', 'p1'])?.isInvalidated).toBe(true)
    expect(qc.getQueryState(['tasks'])?.isInvalidated).toBe(true)
  })

  it('re-reads nothing when the server failed', () => {
    const qc = new QueryClient()
    qc.setQueryData(['budget', 'plan', 'p1'], {})
    refreshAfterPlanRefusal(qc, 'p1', httpError(500, '', 'Action failed'))
    refreshAfterPlanRefusal(qc, 'p1', new Error('network'))
    expect(qc.getQueryState(['budget', 'plan', 'p1'])?.isInvalidated).toBe(false)
  })
})
