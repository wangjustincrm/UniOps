import { Info } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { BarItem } from '../../patterns/actionBar'
import { RecordActionBar } from '../../patterns/RecordActionBar'
import { RecordActionDialog } from '../../patterns/RecordActionDialog'
import type { ActionHost, RecordAction } from '../../patterns/recordActions'
import { Popover } from '../../primitives/Popover'
import { useNow } from '../../primitives/useNow'
import { Badge } from '../../primitives/shell'
import type { WorkflowMeta, WorkflowTransition } from '../../resource/listMeta'
import type { AuditEntry, OpenTransition } from '../../resource/ResourceClient'
import { ruleSentence } from '../sentence'
import { reasonInput } from './stepActions'
import { timeInState } from './timeInState'

const VARIANT = { neutral: 'neutral', info: 'info', success: 'success', warning: 'warning', danger: 'danger' } as const

/** A state's badge as its workflow says it (label, tone): on a record, in a list's cell. */
export function StateBadge({ workflow, state }: { workflow: WorkflowMeta | undefined; state: string }) {
  const st = workflow?.states.find((s) => s.key === state)
  return <Badge variant={VARIANT[st?.tone ?? 'neutral']}>{st?.label ?? state}</Badge>
}

/** A record's state and its next steps (components.md §4): the state's badge (its help in a popover), then the
 *  transitions out of it as the record's actions (RecordActionBar: at most two buttons, the rest in "⋯", all in "⋯" on
 *  a phone). Each shows its sentence as the hint; one the person may not take is greyed with why (`why_not`, from the
 *  server's /allowed). Running one opens the confirm step: the server's dry run, the reason where it asks for one.
 *  `who`: each transition's holders (role labels) for its sentence; not given, it says "You". The server decides again when it runs. */
export function RecordStatus<T extends { id: number; version: number }>({ workflow, state, transitions, record, host, who, entries,
  label = 'Status', onDone }: {
  workflow: WorkflowMeta
  state: string
  /** The record's open transitions (`allowed(id).transitions`). */
  transitions: OpenTransition[]
  record: T
  host: ActionHost<T>
  who?: Record<string, string[]>
  /** The record's audit history (newest first): how long it has been in this state is read from it ("Lead since today"). */
  entries?: AuditEntry[]
  label?: string
  /** After a transition ran: what is on screen (the record, its history, its transitions, the list) is read again; then this. */
  onDone?: () => void
}) {
  // The button that ran a step goes with it: the keyboard then stays here, not at the top of the page.
  const box = useRef<HTMLDivElement>(null)
  const from = useRef<string | null>(null)  // the state a step was opened or run in, until the next one shows
  const [running, setRunning] = useState<RecordAction<T> | null>(null)
  useEffect(() => {
    if (running || from.current === null || from.current === state) return
    from.current = null
    if (document.activeElement === document.body) box.current?.focus()
  })
  const now = useNow()
  const since = entries ? timeInState(workflow, state, entries, now) : null
  const unknown = !!entries && !since  // said in the badge's help only: beside most badges it would be noise
  const st = workflow.states.find((s) => s.key === state)
  const labelOf = (key: string) => workflow.states.find((s) => s.key === key)?.label ?? key
  const declared = new Map(workflow.transitions.map((t) => [t.id, t]))
  const sentenceOf = (t: WorkflowTransition) => ruleSentence({ ...t.parts, who: who?.[t.id] ?? ['You'], criteria: null })
  const items: BarItem[] = transitions.flatMap((o, n): BarItem[] => {
    const t = declared.get(o.id)
    if (!t) return []
    return [{
      id: `transition:${o.id}`, label: o.label, primary: n, hint: sentenceOf(t), fit: o.allowed ? true : (o.why_not ?? 'Not now.'),
      sends: t.sends ?? undefined, opensDialog: true, refreshes: false,
      onSelect: () => { from.current = state; setRunning(transitionAction<T>(t, labelOf, host, record)) },
    }]
  })
  return (
    <div ref={box} tabIndex={-1} className="flex flex-wrap items-center gap-x-3 gap-y-2 focus:outline-none" data-record-status>
      <div className="flex items-center gap-1.5">
        <span className="sr-only">{label}:</span>
        <StateBadge workflow={workflow} state={state} />
        {since && <span className="text-sm text-neutral-700" title={since.title} data-time-in-state>{since.words}</span>}
        {(st?.help || unknown) && (
          <Popover align="start" className="max-w-xs text-sm"
            trigger={<button type="button" aria-label={`About ${st?.label ?? state}`}
              className="inline-flex h-6 w-6 items-center justify-center rounded text-neutral-500 hover:text-neutral-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500">
              <Info aria-hidden className="h-4 w-4" />
            </button>}>
            {st?.help && <p>{st.help}</p>}
            {unknown && <p className={st?.help ? 'mt-1 text-neutral-600' : undefined}>Since when is not recorded.</p>}
          </Popover>
        )}
      </div>
      {items.length > 0 && <RecordActionBar items={items} label="Next steps" />}
      {running && (
        <RecordActionDialog one action={running} target={{ rows: [record] }} host={host} open
          onOpenChange={(v) => { if (v) return; if (from.current === state) from.current = null; setRunning(null) }}
          onDone={() => { from.current = state; onDone?.() }} />
      )}
    </div>
  )
}

/** A transition as a record action for the confirm step: its reason form (required or optional), its words. */
export function transitionAction<T>(t: WorkflowTransition, labelOf: (key: string) => string, host: ActionHost<T>, record: T): RecordAction<T> {
  const to = labelOf(t.to)
  return {
    id: t.id, label: t.label, permission: t.key ?? '', scope: 'single', placement: ['header'],
    input: reasonInput(t),
    title: () => `${t.label}: ${host.name(record)}`,
    description: t.confirm ?? undefined,
    done: (n) => (n ? `${t.label}: it is now ${to}` : `${t.label}: nothing changed`),
    will: () => `It will be ${to}.`,
  }
}
