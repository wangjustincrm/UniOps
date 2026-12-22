/**
 * What happened to the documents already awaiting approval when the approval
 * routing was saved (PUT /config/approval-routing → `routing_resync`), in one
 * message for the page (ISS-0364).
 */
export interface RoutingResync {
  /** Documents moved to their new approver. */
  resynced?: number
  /** Documents that could not be re-routed. */
  errors?: number
  /** Documents whose current step has no approver under the new setting. */
  unassigned?: number
  /** The whole re-routing failed (technical text, never shown). */
  error?: string
}

const docs = (n: number) => `${n} ${n === 1 ? 'document' : 'documents'} awaiting approval`

/**
 * A user save's `routing_resync` (epms-api PATCH /users/{id}: "ok: 3
 * document(s) re-synced" or "failed: …"), as one message for the users list
 * (PORTAL.md ROLE-004, ISS-0420). Null when the save re-routed nothing because
 * no routing field changed.
 */
export function userResyncMessage(r?: string | null): { tone: 'success' | 'warning'; text: string } | null {
  if (!r) return null
  const ok = /^ok: (\d+) /.exec(r)
  if (ok) return { tone: 'success', text: `User saved. ${ok[1]} document(s) awaiting approval were re-routed.` }
  return {
    tone: 'warning',
    text: 'User saved, but documents already awaiting approval could not be re-routed. Please contact IT.',
  }
}

export function routingSavedMessage(r?: RoutingResync): { tone: 'success' | 'warning'; text: string } {
  // An older service sends no result: say only what is known.
  if (!r) return { tone: 'success', text: 'Approval routing saved.' }
  if (r.error) {
    return {
      tone: 'warning',
      text: 'Approval routing saved, but documents already awaiting approval could not be re-routed. Please contact IT.',
    }
  }
  const moved = r.resynced ?? 0
  const errors = r.errors ?? 0
  const unassigned = r.unassigned ?? 0
  const parts = [
    moved > 0
      ? `Approval routing saved. ${docs(moved)} ${moved === 1 ? 'was' : 'were'} re-routed.`
      : 'Approval routing saved. No document awaiting approval had to be re-routed.',
  ]
  if (unassigned > 0) {
    parts.push(`${docs(unassigned)} ${unassigned === 1 ? 'has' : 'have'} no approver for the current step. Please check who holds the approving role.`)
  }
  if (errors > 0) parts.push(`${docs(errors)} could not be re-routed. Please contact IT.`)
  return { tone: errors > 0 || unassigned > 0 ? 'warning' : 'success', text: parts.join(' ') }
}
