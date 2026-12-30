import { errorStatus } from '../lib/errors'

// After an action the page the user is on, and every other open tab, must
// show the result at once (ISS-0452 C). Before, each page listed by hand the
// queries an action should re-read, and missed some (a Meeting Rooms room page
// after a booking, an EPMS PA's invoices after Confirm Settlement). Now the
// Shell does it: every TabQueryScope listens here and re-reads what its tab
// shows (tabs with unsaved input are skipped).
//
// Two sources feed it: every react-query mutation (TabQueryScope watches the
// shared mutation cache), and runAction() for a page that calls its API
// directly. A mutation that only reads (a pre-check, an export) opts out
// with `meta: { tabRefresh: false }`.

type Listener = () => void
const listeners = new Set<Listener>()

/** Statuses that mean "refused because of the record's current state": the
 *  page re-reads, so it shows that state next to the reason. */
const REFUSAL_STATUSES = new Set([404, 409, 422])

export function isRefusal(e: unknown): boolean {
  const s = errorStatus(e)
  return s !== undefined && REFUSAL_STATUSES.has(s)
}

/** Tell the open tabs an action has finished (succeeded or was refused). */
export function notifyActionDone(): void {
  for (const fn of [...listeners]) fn()
}

/** Subscribe to finished actions; returns the unsubscribe. */
export function onActionDone(fn: Listener): () => void {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

/**
 * Run an action that calls the server directly (not through useMutation) so
 * the open tabs re-read afterwards, as they do after a mutation. The result or
 * the error is passed through unchanged.
 *
 *   await runAction(() => mpsApi.setActive(run.id))
 */
export async function runAction<T>(fn: () => Promise<T>): Promise<T> {
  try {
    const out = await fn()
    notifyActionDone()
    return out
  } catch (e) {
    if (isRefusal(e)) notifyActionDone()
    throw e
  }
}
