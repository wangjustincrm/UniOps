import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Hint, Text } from '../../primitives/Text'
import type { WorkflowMeta, WorkflowTransition } from '../../resource/listMeta'
import { RuleSentence } from '../RuleSentence'
import { holders } from '../sentence'
import type { FlowItem, FlowState } from './flowModel'
import { FlowView } from './FlowView'

/** A record type's workflow for its administrators (components.md §4, the Workflow page): the diagram beside the list
 *  (FlowView), and the detail of what is chosen in either: a state's help and where it leads; a transition's sentence,
 *  its key and what it asks for. Read-only: the module declares the states and transitions (Q5); who holds a key is set
 *  on Roles, which records on Data access. `who`: each transition's holders (role labels); `keyLabel`: a key's words. */
export function WorkflowOverview({ workflow, who = {}, keyLabel = (k) => k, label = 'Workflow', below, counts, countsFailed }: {
  workflow: WorkflowMeta; who?: Record<string, string[]>; keyLabel?: (key: string) => string; label?: string
  /** More under a chosen transition's words (WorkflowAdmin: which records each role may take it on). */
  below?: (t: WorkflowTransition) => ReactNode
  /** How many records stand in each state (useStateCounts), on its box and in the list. */
  counts?: Record<string, FlowState['count']>
  countsFailed?: boolean
}) {
  const [chosen, setChosen] = useState<FlowItem | null>(null)
  // What is chosen is read under the diagram: brought into view, or a click seems to do nothing.
  const detail = useRef<HTMLElement>(null)
  useEffect(() => { if (chosen) detail.current?.scrollIntoView?.({ block: 'nearest' }) }, [chosen])
  const move = chosen?.kind === 'transition' ? workflow.transitions.find((t) => t.id === chosen.id) : undefined
  const labelOf = (key: string) => workflow.states.find((s) => s.key === key)?.label ?? key
  const states = workflow.states.map((s) => ({ key: s.key, label: s.label, tone: s.tone, final: s.final, help: s.help, count: counts?.[s.key] }))
  const transitions = workflow.transitions.map((t) => ({
    id: t.id, label: t.label, from: t.from, to: t.to, system: t.system,
    who: t.system ? undefined : holders(who[t.id] ?? []),
  }))
  return (
    <div className="flex flex-col gap-4" data-workflow-overview>
      <FlowView states={states} transitions={transitions} onSelect={setChosen} label={label} />
      {counts && <Hint as="p">The numbers count the {workflow.transitions[0]?.parts.many ?? 'records'} you may see.</Hint>}
      {countsFailed && <Hint as="p">The numbers could not be read.</Hint>}
      <section ref={detail} aria-label="Chosen" aria-live="polite" className="rounded-md border border-neutral-200 bg-white p-3" data-workflow-detail>
        {!chosen && <Hint as="p">Choose a state or a transition, in the diagram or in the list, to read it here.</Hint>}
        {chosen?.kind === 'state' && (() => {
          const s = workflow.states.find((x) => x.key === chosen.key)
          if (!s) return null
          const out = workflow.transitions.filter((t) => t.from.includes(s.key))
          const first = workflow.states[0]?.key === s.key
          return (
            <div className="flex flex-col gap-1">
              <Text weight="medium">{s.label}{first ? ' · where a record starts' : ''}{s.final ? ' · final' : ''}</Text>
              {s.help && <Text size="sm">{s.help}</Text>}
              <Text size="sm" tone="secondary">
                {out.length ? `Ways out: ${out.map((t) => `${t.label} → ${labelOf(t.to)}`).join(', ')}.` : 'No way out: a record stays here.'}
              </Text>
              {s.flags.map((f) => <Text key={f} size="sm" tone="warning">{f}</Text>)}
            </div>
          )
        })()}
        {chosen?.kind === 'transition' && (() => {
          const t = workflow.transitions.find((x) => x.id === chosen.id)
          if (!t) return null
          return (
            <div className="flex flex-col gap-1">
              <Text weight="medium">{t.label}: {t.from.map(labelOf).join(', ')} → {labelOf(t.to)}</Text>
              <RuleSentence parts={{ ...t.parts, who: who[t.id] ?? [], criteria: null }} />
              {t.key && <Text size="sm" tone="secondary">Needs the permission “{keyLabel(t.key)}” (Roles){below ? '.' : `; which records: ${t.condition ? `the role’s ${t.label} line, inside its Edit cell` : 'the role’s Edit cell'} (Data access).`}</Text>}
              {(who[t.id]?.length ?? 0) > 2 && <Text size="sm" tone="secondary">Held by: {who[t.id].join(', ')}.</Text>}
              {t.confirm && <Text size="sm" tone="secondary">Asks to confirm: {t.confirm}</Text>}
              {t.sends && <Text size="sm" tone="secondary">Sends {t.sends}.</Text>}
            </div>
          )
        })()}
      </section>
      {move && below?.(move)}
    </div>
  )
}
