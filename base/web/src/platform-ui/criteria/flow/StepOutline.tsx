import { useEffect, useRef, useState } from 'react'
import { AddStep, outletName, StepBody, StepHead } from './StepParts'
import type { StepHost } from './stepHost'
import { START_ID } from './stepLayout'
import type { CheckNode, Outlet, StepNode } from './stepModel'
import { BRANCH_LABEL, NO_STEP, stepName } from './stepWords'

/** The same steps as a nested list, with every edit of the canvas (components.md §8): the only view on a phone, and the
 *  one that reads best by keyboard and screen reader. Steps one after the other are one list; a check holds a list for Then
 *  and one for Otherwise. */
export function StepOutline({ host }: { host: StepHost }) {
  const box = useRef<HTMLDivElement>(null)
  const done = useRef(0)
  const [focused, setFocused] = useState(0)  // data-focus: whether the focus of the last edit is still to come
  const { focus, paused } = host
  useEffect(() => {
    if (!focus || paused || done.current === focus.n) return
    done.current = focus.n
    const t = setTimeout(() => {
      const el = box.current?.querySelector<HTMLElement>(`[data-step="${focus.id}"]`)
      el?.focus({ preventScroll: true })
      el?.scrollIntoView?.({ block: 'nearest' })
      setFocused(focus.n)
    })
    return () => clearTimeout(t)
  }, [focus, paused])
  return (
    <div ref={box} data-step-outline data-focus={focus && !paused && focused !== focus.n ? 'pending' : 'settled'}>
      <div role="group" aria-label={`Start: ${host.start.title}`} tabIndex={-1} data-step={START_ID}
        className="rounded-lg border border-neutral-200 bg-white p-3 text-sm font-semibold text-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-600">
        {host.start.title}
      </div>
      <Way at={{ from: null, branch: 'next' }} first={host.steps} host={host} after={`Then, after ${host.start.title}`} label="Then" />
    </div>
  )
}

/** The steps in a row from here: actions, up to the check that parts the ways (or the end). */
function row(first: StepNode | null): StepNode[] {
  const out: StepNode[] = []
  for (let n = first; n; n = n.kind === 'action' ? n.next : null) out.push(n)
  return out
}

function Way({ at, first, host, after, label }: { at: Outlet; first: StepNode | null; host: StepHost; after: string; label: string }) {
  const steps = row(first)
  return (
    <div className="mt-2 border-l-2 border-neutral-200 pl-3" data-way={at.branch}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-neutral-700">{label}</span>
        {!first && <span className="text-sm text-neutral-600">{NO_STEP}</span>}
        {!host.readOnly && <AddStep at={at} host={host} after={after} words={!first} />}
      </div>
      {steps.length > 0 && (
        <ol className="mt-2 flex flex-col gap-2" aria-label={after}>
          {steps.map((n) => <Step key={n.id} node={n} host={host} />)}
        </ol>
      )}
    </div>
  )
}

function Step({ node, host }: { node: StepNode; host: StepHost }) {
  return (
    <li>
      <div role="group" aria-label={stepName(node, host.fields, host.kinds)} tabIndex={-1} data-step={node.id}
        className="flex flex-col gap-2 rounded-lg border border-neutral-200 bg-white p-3 shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-600">
        <StepHead node={node} host={host} />
        <StepBody node={node} host={host} />
      </div>
      {node.kind === 'check' ? <Ways node={node} host={host} /> : !host.readOnly && (
        <div className="mt-2 pl-3"><AddStep at={{ from: node.id, branch: 'next' }} host={host} after={outletName(node, { from: node.id, branch: 'next' }, host)} /></div>
      )}
    </li>
  )
}

function Ways({ node, host }: { node: CheckNode; host: StepHost }) {
  return <>{(['then', 'otherwise'] as const).map((b) => (
    <Way key={b} at={{ from: node.id, branch: b }} first={node[b]} host={host} label={BRANCH_LABEL[b]}
      after={outletName(node, { from: node.id, branch: b }, host)} />
  ))}</>
}
