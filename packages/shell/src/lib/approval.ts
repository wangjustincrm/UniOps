/**
 * Approval decisions sent to a document's POST …/action (ISS-0079, ISS-0450).
 *
 * A decision (approve / return / reject) is for the approval step the user is
 * looking at. It must say which step that is — `expected_step`, the
 * document's approval_step_idx as the page shows it. Once the document has
 * moved past that step the approval engine refuses the decision ("has already
 * moved past the step you acted on — refresh the page"), so an Approve dialog
 * left open on an old page, a second tab or a double-click never decides the
 * NEXT step. An administrator, who may approve any step, would otherwise pass
 * a step they never saw.
 *
 * Every module's action body is typed with DocActionBody, so leaving the step
 * out of a decision is a type error, for new document types too. Actions that
 * are not decisions (submit, cancel, recall, process …) carry no step.
 */

/** The three decisions an approver takes on a step. */
export type ApprovalDecision = 'approve' | 'return' | 'reject'

export const APPROVAL_DECISIONS: readonly ApprovalDecision[] = ['approve', 'return', 'reject']

/** True for approve / return / reject. */
export function isApprovalDecision(action: string): action is ApprovalDecision {
  return (APPROVAL_DECISIONS as readonly string[]).includes(action)
}

/**
 * Body of a document action. `A` is the module's action union (e.g. PoAction);
 * `Extra` adds the module's own fields (e.g. a PA's bank_account_id).
 */
export type DocActionBody<A extends string, Extra extends object = Record<never, never>> =
  | ({ action: Extract<A, ApprovalDecision>; comment?: string | null; expected_step: number } & Extra)
  | ({ action: Exclude<A, ApprovalDecision>; comment?: string | null; expected_step?: never } & Extra)

/**
 * The step a decision on this document is for: its approval_step_idx as shown
 * on the page (0 when the document has none yet).
 */
export function stepOnScreen(doc: { approval_step_idx?: number | null } | null | undefined): number {
  return doc?.approval_step_idx ?? 0
}
