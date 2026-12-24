import { Redo2, Undo2 } from 'lucide-react'
import { lazy, Suspense, useMemo, useRef, useState } from 'react'
import type { RuleFieldInfo } from '../../identity/client'
import { describe } from '../../identity/dataRules'
import { Segmented } from '../../primitives/ChoiceControls'
import { IconButton } from '../../primitives/IconButton'
import { Callout } from '../../primitives/Callout'
import { Button, Skeleton } from '../../primitives/shell'
import { useReportUnsaved } from '../../primitives/unsaved'
import { useMediaQuery } from '../../primitives/useResponsive'
import { RemoveCheck } from './RemoveStep'
import type { StepHost } from './stepHost'
import { START_ID } from './stepLayout'
import {
  addStep, countSteps, duplicateStep, findStep, isRefused, moveEarlier, moveLater, pushHistory, redo, removeStep, setConfig, setCriteria,
  startHistory, undo, type Edited, type StepHistory, type StepNode,
} from './stepModel'
import { reachChanges } from './stepReach'
import { StepOutline } from './StepOutline'
import { ActionPanel, CheckPanel } from './StepPanel'
import { ReviewSteps, StepSummary } from './StepReviewParts'
import { stepProblems, type StepProblem } from './stepReview'
import { stepsSummary } from './stepSummary'
import { hasCriteria, stepName, type StepActionKind, type StepStart } from './stepWords'

// Loaded only where steps are shown: no other page carries React Flow.
const StepCanvas = lazy(() => import('./StepCanvas'))

/** The save was refused: what is wrong with which step (none: the page says why itself). The steps stay unsaved. */
export interface Refused { refused: StepProblem[] }

export interface StepBuilderProps {
  /** The rule's steps (`{steps}` as the server stores it: components.md §8). Another object is another value: undo starts
   *  again from it. */
  value: StepNode | null
  onChange?: (steps: StepNode | null) => void
  /** What starts the rule: "When a contact is archived". */
  start: StepStart
  /** The record type's fields a check may ask about. */
  fields: RuleFieldInfo[]
  /** What may be done, as data: a new kind of action changes nothing here. */
  actions: StepActionKind[]
  readOnly?: boolean
  /** Save as the builder's own button, under the steps: off while something is wrong or nothing is changed. Without it the
   *  page saves, and asks `stepProblems` first. */
  onSave?: (steps: StepNode | null) => void | Refused | Promise<void | Refused>
  saveLabel?: string
  /** The builder's name for a screen reader. */
  label?: string
}

/** Build the steps of a rule (components.md §8): checks that part the ways (Then / Otherwise) and actions, on a canvas
 *  laid out by itself, or as an outline (the only view on a phone). Every edit is a pure function of the tree
 *  (stepModel), so both views do the same and undo is exact. */
export function StepBuilder({ value, onChange, start, fields, actions, readOnly = false, onSave, saveLabel = 'Save steps', label = 'Steps of the rule' }: StepBuilderProps) {
  const [kept, setKept] = useState<StepHistory>(() => startHistory(value))
  // Another value from outside (loaded again, another rule): it is where undo starts now.
  const [given, setGiven] = useState(value)
  const [stored, setStored] = useState(value)
  /** After a move or a removal: which actions now reach other records, and the step it was done to. */
  const [changed, setChanged] = useState<{ words: string[]; id: string } | null>(null)
  let history = kept
  if (value !== given) {
    setGiven(value)
    if (value !== kept.now) { history = startHistory(value); setKept(history); setChanged(null); setStored(value) }  // our own change coming back is not another value
  }
  const wide = useMediaQuery('(min-width: 768px)')
  const [view, setView] = useState<'canvas' | 'outline'>('canvas')
  const [flipped, setFlipped] = useState<ReadonlySet<string>>(new Set())
  const [all, setAll] = useState<ReadonlySet<string>>(new Set())
  const [editing, setEditing] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const [focus, setFocus] = useState<StepHost['focus']>(null)
  const [said, setSaid] = useState('')
  const [saving, setSaving] = useState(false)
  const box = useRef<HTMLElement>(null)

  const steps = history.now
  /** What the server found, until the steps are changed. */
  const [refused, setRefused] = useState<{ steps: StepNode | null; problems: StepProblem[] } | null>(null)
  const problems = useMemo(() => (readOnly ? [] : [...stepProblems(steps, actions), ...(refused?.steps === steps ? refused.problems : [])]),
    [readOnly, steps, actions, refused])
  const byStep = useMemo(() => {
    const m = new Map<string, string[]>()
    for (const p of problems) m.set(p.id, [...(m.get(p.id) ?? []), p.text])
    return m
  }, [problems])
  const summary = useMemo(() => stepsSummary(steps, { criteria: (n) => (hasCriteria(n.criteria) ? describe(n.criteria, fields) : '(no criteria yet)'), action: (n) => stepName(n, fields, actions) }), [steps, fields, actions])
  const dirty = !!onSave && !readOnly && steps !== stored
  const go = (h: StepHistory) => { setKept(h); setChanged(null); onChange?.(h.now) }
  const show = (id: string | null) => setFocus((f) => ({ id: id ?? START_ID, n: (f?.n ?? 0) + 1 }))
  /** Does an edit: keeps it for undo, says it, and brings its step to the person. */
  const apply = (e: Edited, words: string, moveFocus = true) => {
    if (isRefused(e)) { setSaid(e.refused); return }
    go(pushHistory(history, e.steps))
    setSaid(words)
    if (moveFocus) show(e.focus)
  }
  /** A move or a removal: also says who is reached now, when that changed. */
  const move = (e: Edited, words: string, id: string) => {
    const now = isRefused(e) ? [] : reachChanges(steps, e.steps, fields, actions)
    apply(e, [words, ...now].join(' '))
    if (now.length) setChanged({ words: now, id })
  }
  const nameOf = (id: string) => { const p = findStep(steps, id); return p ? stepName(p.node, fields, actions) : 'The step' }
  const flip = (set: ReadonlySet<string>, id: string) => { const next = new Set(set); if (!next.delete(id)) next.add(id); return next }

  const host: StepHost = {
    steps, start, fields, kinds: actions, readOnly, focus, problems: byStep, paused: editing !== null || removing !== null,
    isOpen: (n) => (n.kind === 'check') !== flipped.has(n.id),  // a check starts open, an action closed
    toggle: (n) => setFlipped((s) => flip(s, n.id)),
    showsAll: (id) => all.has(id),
    toggleAll: (id) => setAll((s) => flip(s, id)),
    add: (at, step) => {
      const e = addStep(steps, at, step)
      apply(e, step.kind === 'check' ? 'A check is added.' : 'An action is added.')
      if (!isRefused(e)) setEditing(e.focus)  // a new step says nothing yet: straight to its editor
    },
    edit: setEditing,
    duplicate: (id) => apply(duplicateStep(steps, id), `Duplicated: ${nameOf(id)}.`),
    earlier: (id) => move(moveEarlier(steps, id), `Moved earlier: ${nameOf(id)}.`, id),
    later: (id) => move(moveLater(steps, id), `Moved later: ${nameOf(id)}.`, id),
    remove: (id) => {
      const n = findStep(steps, id)?.node
      if (n?.kind === 'check' && (n.then || n.otherwise)) setRemoving(id)
      else move(removeStep(steps, id), `Removed: ${nameOf(id)}. Undo brings it back.`, id)
    },
  }
  const step = (h: StepHistory, words: string) => {
    go(h)
    setSaid(words)
    // The button that did it may be off now, and an off button loses the focus: to its neighbour, not to nowhere.
    setTimeout(() => {
      const at = document.activeElement
      if (!at || at === document.body || (at as HTMLButtonElement).disabled) box.current?.querySelector<HTMLElement>('[data-step-history] button:not([disabled])')?.focus()
    })
  }
  /** True once saved. */
  const save = async (): Promise<boolean> => {
    setSaving(true)
    try {
      const no = await onSave?.(steps)
      if (no) { setRefused({ steps, problems: no.refused }); setSaid('Not saved.'); if (no.refused[0]) show(no.refused[0].id) } else { setStored(steps); setSaid('Saved.') }
      return !no
    } finally { setSaving(false) }
  }
  // Leaving with unsaved steps offers to save them first (once they have no problems).
  useReportUnsaved(dirty, problems.length ? undefined : () => save())
  const edited = editing ? findStep(steps, editing)?.node : undefined
  const kind = edited?.kind === 'action' ? actions.find((k) => k.key === edited.action) : undefined
  const gone = removing ? findStep(steps, removing)?.node : undefined
  const canvas = wide && view === 'canvas'
  const count = useMemo(() => countSteps(steps), [steps])
  return (
    <section ref={box} aria-label={label} data-step-builder className="flex min-w-0 flex-col gap-2">
      <StepSummary start={start} lines={summary} />
      <div className="flex flex-wrap items-center gap-2">
        {wide && (
          <Segmented aria-label="Show as" value={view} onChange={(v) => setView(v as typeof view)}
            options={[{ value: 'canvas', label: 'Canvas' }, { value: 'outline', label: 'Outline' }]} />
        )}
        <span className="text-sm text-neutral-600">{count} step{count === 1 ? '' : 's'}</span>
        {!readOnly && (
          <span className="ml-auto flex gap-1" data-step-history>
            <IconButton label="Undo" icon={<Undo2 className="h-4 w-4" />} disabled={!history.past.length} onClick={() => step(undo(history), 'Undone.')} />
            <IconButton label="Redo" icon={<Redo2 className="h-4 w-4" />} disabled={!history.future.length} onClick={() => step(redo(history), 'Done again.')} />
          </span>
        )}
      </div>
      {changed && (
        // The status line below reads it out; here it is seen, with the way back beside it.
        // Sticky: in a long outline the step it is about may be far below.
        <div className="sticky top-2 z-20"><Callout label="Who is reached now">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <ul className="min-w-0 flex-1 basis-60">{changed.words.map((w) => <li key={w}>{w}</li>)}</ul>
            <Button type="button" size="sm" variant="secondary" onClick={() => { step(undo(history), 'Undone.'); show(changed.id) }}>
              <Undo2 className="h-4 w-4" aria-hidden />Undo this
            </Button>
          </div>
        </Callout></div>
      )}
      {canvas ? (
        <Suspense fallback={<Skeleton className="h-72 w-full" />}><StepCanvas host={host} label={label} /></Suspense>
      ) : <StepOutline host={host} />}
      {!readOnly && (
        <ReviewSteps problems={problems} nameOf={nameOf} start={start} onShow={show}>
          {onSave && (
            <Button type="button" onClick={() => { void save() }} disabled={problems.length > 0 || !dirty || saving}>{saving ? 'Saving…' : saveLabel}</Button>
          )}
        </ReviewSteps>
      )}
      <p className="sr-only" role="status">{said}</p>
      {edited?.kind === 'check' && (
        <CheckPanel key={edited.id} check={edited} fields={fields} onClose={() => setEditing(null)}
          onSave={(c) => { apply(setCriteria(steps, edited.id, c), 'The criteria are changed.', false); setEditing(null) }} />
      )}
      {edited?.kind === 'action' && kind && (
        <ActionPanel key={edited.id} action={edited} kind={kind} onClose={() => setEditing(null)}
          onSave={(c) => { apply(setConfig(steps, edited.id, c), `Changed: ${kind.label}.`, false); setEditing(null) }} />
      )}
      {gone?.kind === 'check' && (
        <RemoveCheck key={gone.id} check={gone} fields={fields} kinds={actions} onCancel={() => setRemoving(null)}
          onRemove={(keep) => { move(removeStep(steps, gone.id, keep), `Removed: ${nameOf(gone.id)}. Undo brings it back.`, gone.id); setRemoving(null) }} />
      )}
    </section>
  )
}
