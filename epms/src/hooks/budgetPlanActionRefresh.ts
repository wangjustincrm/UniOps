import type { QueryClient } from '@tanstack/react-query'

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
