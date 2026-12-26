import { formatDateTime } from '../../primitives/format'
import { Hint } from '../../primitives/Text'
import { Timeline, type TimelineItem } from '../../primitives/Timeline'
import type { WorkflowMeta } from '../../resource/listMeta'
import type { AuditEntry } from '../../resource/ResourceClient'

export interface StatusStep { id: number; at: string; who: string; transition: string | null; label: string; from: string | null
  to: string; reason: string | null }

/** The audit rows that moved the workflow's field, in words (newest first, as the server gives them). A transition's
 *  audit reason is "<label>: <why>" (workflow.py); a row the workflow did not write (an import, an edit) is "Changed". */
export function statusSteps(workflow: WorkflowMeta, entries: AuditEntry[]): StatusStep[] {
  const f = workflow.field
  const out: StatusStep[] = []
  for (const e of entries) {
    const to = e.after?.[f]
    if (typeof to !== 'string') continue
    const from = e.action === 'create' ? null : (e.before?.[f] as string | undefined) ?? null
    if (from === to) continue
    const t = workflow.transitions.find((x) => x.to === to && from !== null && x.from.includes(from)
      && (e.reason === x.label || (e.reason ?? '').startsWith(`${x.label}: `)))
    const why = t && e.reason && e.reason !== t.label ? e.reason.slice(t.label.length + 2) : (t ? null : e.reason)
    out.push({ id: e.id, at: e.at, who: e.user_name, transition: t?.id ?? null, from, to, reason: why || null,
      label: e.action === 'create' ? 'Created' : t?.label ?? 'Changed' })
  }
  return out
}

/** A record's way through its workflow (components.md §4) on the Timeline: "Archive, by Dana Clarke", then
 *  "Active → Archived · moved abroad". */
export function StatusHistory({ workflow, entries, label = 'Status changes', className }: {
  workflow: WorkflowMeta; entries: AuditEntry[]; label?: string; className?: string
}) {
  const labelOf = (key: string | null) => (key === null ? '' : workflow.states.find((s) => s.key === key)?.label ?? key)
  const toneOf = (key: string) => workflow.states.find((s) => s.key === key)?.tone ?? 'neutral'
  const steps = statusSteps(workflow, entries)
  if (!steps.length) return <Hint as="p">No status changes yet.</Hint>
  const items: TimelineItem[] = steps.map((s) => ({
    key: s.id, when: formatDateTime(s.at), tone: toneOf(s.to),
    title: `${s.label}, by ${s.who}`,
    body: <>{s.from === null ? `as ${labelOf(s.to)}` : `${labelOf(s.from)} → ${labelOf(s.to)}`}{s.reason ? ` · ${s.reason}` : ''}</>,
  }))
  return <Timeline items={items} ariaLabel={label} className={className} />
}
