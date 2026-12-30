import type { QueryClient } from '@tanstack/react-query'
import { isRefusal } from '@uniops/shell'

/**
 * What a plan action (submit / approve / return / reject) makes stale.
 *
 * The plan page shows Approve / Return / Reject only to the holder of the open
 * approve_budget_plan task (BUDGET.md BPAPR-006), read from the task list. The
 * action changed the tasks too, but only the plan was refetched, so the
 * buttons stayed (or stayed missing) until the header's one-minute task poll
 * — clicking Approve again then failed with "Not authorized" (ISS-0403).
 */
export function refreshAfterPlanAction(qc: QueryClient, planId: string): void {
  qc.invalidateQueries({ queryKey: ['budget', 'plans'] })
  qc.invalidateQueries({ queryKey: ['budget', 'plan', planId] })
  qc.invalidateQueries({ queryKey: ['tasks'] })
}

/**
 * A refused plan action (404 / 409 / 422: the plan moved on in another tab)
 * re-reads the same things, so the page shows where the plan is now next to
 * the reason (ISS-0460). Other approval pages get this from the Shell's tab
 * refresh; the plan page is an editor grid and is left out of that list. A
 * server or network failure re-reads nothing.
 */
export function refreshAfterPlanRefusal(qc: QueryClient, planId: string, e: unknown): void {
  if (isRefusal(e)) refreshAfterPlanAction(qc, planId)
}
