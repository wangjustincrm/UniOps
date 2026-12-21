import type { ApiEvent } from '@/services/pr'
import type { PoSignoffState, PoSignoffThreadEntry } from '@/services/po'
import type { ApprovalStep } from '@/types'

/**
 * The name on a PO's first timeline step, "Procurement Officer — <name>"
 * (product decision 18/11/2026, ISS-0273; the PR / PA / agreement timelines
 * already name their creator):
 * - a PO mirrored from NC reads "NC import" (its creator is the sync account);
 * - a PO from the PMS history import keeps the role only: its creator was
 *   reconstructed by the import, not recorded (its events are flagged
 *   `reconstructed`, or its approvals are 'imported');
 * - any other PO names the user who created it in EPMS.
 */
export function poCreatorLabel(
  creator: { name?: string | null; fromNc?: boolean } | undefined,
  events: readonly Pick<ApiEvent, 'kind' | 'reconstructed'>[],
): string | undefined {
  if (creator?.fromNc) return 'NC import'
  if (events.some((e) => e.reconstructed || e.kind === 'imported')) return undefined
  return creator?.name ?? undefined
}

/**
 * ISS-0235 (Cassie, 2026-12-04). An NC-mirrored PO never walks the PO approval
 * chain (NC-001, §3.12.8): it is signed off instead. Its timeline therefore
 * shows the sign-off steps (Purchasing Manager initials, Operations Manager
 * signs) with their state, not the PO approval steps, which used to stay grey
 * forever and read as approvals still to come.
 */
export function signoffTimelineSteps(
  state: Pick<PoSignoffState, 'status' | 'step_idx' | 'steps'>,
  created: ApprovalStep,
): ApprovalStep[] {
  const open = state.status === 'submitted' || state.status === 'in_review'
  return [created, ...state.steps.map((step, i): ApprovalStep => {
    if (step.signed_by_name) {
      return { id: `signoff-${step.id}`, role: step.label, actorName: step.signed_by_name,
               status: 'completed', completedAt: step.signed_at ?? undefined, action: 'Signed', channel: 'Web' }
    }
    const status: ApprovalStep['status'] = open && i === state.step_idx ? 'current'
      : state.status === 'returned' && i === state.step_idx ? 'returned'
      : 'pending'
    return { id: `signoff-${step.id}`, role: step.label, status,
             note: i === 0 && state.status === 'draft' ? 'Sign-off not started' : undefined }
  })]
}

/** History-tab wording of a sign-off action (the Sign-off panel's own words). */
const SIGNOFF_ACTION_WORDS: Record<string, string> = {
  submit: 'Sign-off raised',
  approve: 'Signed',
  return: 'Sign-off returned',
  cancel: 'Sign-off cancelled',
}

export interface SignoffHistoryRow {
  id: string
  at: string
  action: string
  role: string
  actorName: string | null
  note: string | null
}

/** The sign-off actions as History rows (ISS-0235). Notes added to the
 *  justification thread are conversation, not actions, and stay in the panel. */
export function signoffHistoryRows(thread: readonly PoSignoffThreadEntry[]): SignoffHistoryRow[] {
  return thread
    .filter((t) => t.action in SIGNOFF_ACTION_WORDS)
    .map((t, i) => ({
      id: `signoff-${i}-${t.at}`,
      at: t.at,
      action: SIGNOFF_ACTION_WORDS[t.action],
      role: `by ${t.actor_role.replace(/_/g, ' ')}`,
      actorName: t.actor_name,
      note: t.comment,
    }))
}
