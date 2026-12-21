import { ArrowRight } from 'lucide-react'
import { flagWords, flowFlags, type FlowItem, type FlowState, type FlowTransition } from './flowModel'

/** A workflow as plain words (components.md §3): each state, and the ways out of it, as buttons. The keyboard, phone
 *  and screen-reader way to read a workflow; the diagram beside it is never the only way. */
export function FlowList({ states, transitions, current, onSelect, label = 'Workflow' }: {
  states: FlowState[]; transitions: FlowTransition[]; current?: string; onSelect?: (item: FlowItem) => void; label?: string
}) {
  if (states.length === 0) return <p className="text-sm text-neutral-600">No workflow</p>
  const flags = flowFlags(states, transitions)
  const byKey = new Map(states.map((s) => [s.key, s]))
  return (
    <ol aria-label={label} className="space-y-3" data-flow-list>
      {states.map((s, i) => {
        const out = transitions.filter((t) => t.from.includes(s.key))
        const warn = flagWords(flags, s.key)
        const here = s.key === current
        return (
          <li key={s.key} aria-current={here ? 'step' : undefined}
            className={here ? 'rounded-md border-l-4 border-primary-600 bg-primary-50 py-1 pl-2' : 'pl-3'}>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <button type="button" className="text-sm font-semibold text-neutral-900 hover:underline"
                onClick={() => onSelect?.({ kind: 'state', key: s.key })}>{s.label}</button>
              {i === 0 && <span className="text-xs text-neutral-500">Where a record starts</span>}
              {here && <span className="text-xs font-medium text-primary-700">Current</span>}
              {s.final && <span className="text-xs text-neutral-500">Final</span>}
              {s.count && (s.count.onOpen
                ? <button type="button" className="text-xs font-medium text-primary-700 hover:underline" onClick={s.count.onOpen}
                    aria-label={`${s.count.words} in ${s.label}: open the list`}>{s.count.words}</button>
                : <span className="text-xs text-neutral-500">{s.count.words}</span>)}
              {warn.map((w) => <span key={w} className="text-xs font-medium text-warning-700">{w}</span>)}
            </div>
            {out.length > 0 && (
              <ul className="mt-1 space-y-1">
                {out.map((t) => (
                  <li key={t.id} className="text-sm">
                    <button type="button" className="inline-flex items-center gap-1 text-left text-primary-700 hover:underline"
                      onClick={() => onSelect?.({ kind: 'transition', id: t.id })}>
                      {t.label}<ArrowRight className="h-3.5 w-3.5" aria-label="to" />{byKey.get(t.to)?.label ?? t.to}
                    </button>
                    {(t.system || t.who) && <span className="text-neutral-600"> ({t.system ? 'the system only' : t.who})</span>}
                    {t.sentence && <p className="text-xs text-neutral-500">{t.sentence}</p>}
                  </li>
                ))}
              </ul>
            )}
          </li>
        )
      })}
    </ol>
  )
}
