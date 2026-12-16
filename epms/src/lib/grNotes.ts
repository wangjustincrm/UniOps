import type { GrLineCondition } from '@/services/gr'
import { formatDate } from '@/lib/utils'

// ─── Notes the GR pages write into collection_notes ───────────────────────────
//
// The GR has one free-text collection_notes field (shown on GR Detail as
// Acceptance Notes / Collection Notes). Two pages put more than the user's own
// notes into it, because the PRD stores nothing separately for them.

// Confirm Service Completion → Has Issues: "<acceptance notes> — Issues noted:
// <details>". The marker is how GR Detail tells that the service had issues
// (ISS-0179).
const ISSUES_MARKER = ' — Issues noted: '

// The Service Completion Date has no column of its own, so it leads the notes:
// "Service completed on 2026-DEC-10. <notes>" (ISS-0385, owner decision 11/12/2026).
export function serviceAcceptanceNotes(
  acceptanceNotes: string, issueDetails: string | null, completionDate?: string | null,
): string {
  const lead = completionDate ? `Service completed on ${formatDate(completionDate)}. ` : ''
  const notes = `${lead}${acceptanceNotes.trim()}`
  return issueDetails ? `${notes}${ISSUES_MARKER}${issueDetails.trim()}` : notes
}

export function serviceHasIssues(gr: { gr_type: string; collection_notes?: string | null }): boolean {
  return gr.gr_type === 'service' && !!gr.collection_notes?.includes(ISSUES_MARKER)
}

// Collect Goods: the per-line conditions are not stored separately (GR-C-002),
// so each line marked other than Good — or marked Good where the GR recorded
// it damaged / with a discrepancy — is added to the collection notes after
// the General Notes, as "Line conditions at collection: <item>: Discrepancy — <details>; …"
// (ISS-0185). Nobody is notified and no task is raised.
const CONDITION_LABELS: Record<GrLineCondition, string> = {
  good: 'Good',
  discrepancy: 'Discrepancy',
  damaged: 'Damaged',
}

export interface CollectedLine {
  description: string
  condition: GrLineCondition
  notes: string
  /** What the GR recorded for the line on receipt. */
  recordedCondition: GrLineCondition
}

const LINES_MARKER = 'Line conditions at collection: '

// GR Detail → Value Summary → Issues: how many lines the Collect Goods page
// noted as Discrepancy or Damaged, read back from the collection notes, so a
// GR collected with a noted problem does not read "None" (ISS-0272).
export function linesNotedAtCollection(gr: { gr_type: string; collection_notes?: string | null }): number {
  if (gr.gr_type !== 'physical' || !gr.collection_notes) return 0
  const at = gr.collection_notes.indexOf(LINES_MARKER)
  if (at < 0) return 0
  const tail = gr.collection_notes.slice(at + LINES_MARKER.length)
  return tail.match(/: (?:Discrepancy|Damaged)(?= — |; |$)/g)?.length ?? 0
}

export function collectionNotesWithLines(generalNotes: string, lines: CollectedLine[]): string | undefined {
  const marked = lines
    .filter((l) => l.condition !== 'good' || l.condition !== l.recordedCondition)
    .map((l) => {
      const notes = l.condition !== 'good' ? l.notes.trim() : ''
      return `${l.description}: ${CONDITION_LABELS[l.condition]}${notes ? ` — ${notes}` : ''}`
    })
  const parts = [
    generalNotes.trim(),
    marked.length ? `${LINES_MARKER}${marked.join('; ')}` : '',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : undefined
}
