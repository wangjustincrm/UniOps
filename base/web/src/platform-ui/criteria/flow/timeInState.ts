import { formatDateTime } from '../../primitives/format'
import type { WorkflowMeta } from '../../resource/listMeta'
import type { AuditEntry } from '../../resource/ResourceClient'
import { statusSteps } from './StatusHistory'

const DAY = 86_400_000

/** Whole calendar days on the reader's own calendar, so "since yesterday evening" is 1 day. */
function days(from: number, now: number): number {
  const day = (ms: number) => { const d = new Date(ms); return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) }
  return Math.max(0, Math.round((day(now) - day(from)) / DAY))
}
const forDays = (n: number) => `${n} ${n === 1 ? 'day' : 'days'}`

/** How long a record has been in its state, from its audit history (newest first): "for 12 days", or "since today".
 *  Where the history does not hold the move into this state (it starts later, or was cut) it says only what is sure: "for at
 *  least 40 days"; with nothing to go by, or a history that ends in another state, that it is not known. */
export function timeInState(workflow: WorkflowMeta, state: string, entries: AuditEntry[], now: number): { words: string; title?: string } {
  const last = statusSteps(workflow, entries)[0]
  if (last) {
    if (last.to !== state) return { words: 'since when is not recorded' }
    const n = days(new Date(last.at).getTime(), now)
    return { words: n === 0 ? 'since today' : `for ${forDays(n)}`, title: `Since ${formatDateTime(last.at)}` }
  }
  const oldest = entries.at(-1)
  const n = oldest ? days(new Date(oldest.at).getTime(), now) : 0
  // a change whose fields are kept from this person might be the move itself
  if (!oldest || n === 0 || entries.some((e) => e.withheld)) return { words: 'since when is not recorded' }
  return { words: `for at least ${forDays(n)}`, title: `Its history starts on ${formatDateTime(oldest.at)}, when it was already so` }
}
