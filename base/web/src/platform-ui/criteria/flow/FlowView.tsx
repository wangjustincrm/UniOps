import { lazy, Suspense, useState } from 'react'
import { Button } from '../../primitives/shell'
import { Skeleton } from '../../primitives/shell'
import { useMediaQuery } from '../../primitives/useResponsive'
import { FlowList } from './FlowList'
import type { FlowItem, FlowState, FlowTransition } from './flowModel'

// Loaded only where a diagram is shown: no other page carries React Flow and dagre.
const FlowCanvas = lazy(() => import('./FlowCanvas'))

/** A workflow: the diagram (states as boxes, transitions as arrows; React Flow, read-only) beside the same flow as a
 *  plain-words list (components.md §3). The list is always there: on a phone the diagram waits behind "Show diagram".
 *  `current`: a record's state, marked on both. `onSelect`: a box, an arrow or a list entry was chosen (the page shows
 *  its detail). */
export function FlowView({ states, transitions, current, onSelect, label = 'Workflow', height }: {
  states: FlowState[]; transitions: FlowTransition[]; current?: string; onSelect?: (item: FlowItem) => void
  label?: string; height?: number
}) {
  const wide = useMediaQuery('(min-width: 768px)')
  const [shown, setShown] = useState(false)
  const diagram = states.length > 0 && (wide || shown)
  return (
    <div className="grid gap-4 md:grid-cols-[minmax(0,3fr)_minmax(16rem,2fr)]" data-flow-view>
      <div className="min-w-0">
        {!wide && states.length > 0 && (
          <Button type="button" size="sm" variant="secondary" aria-expanded={shown} onClick={() => setShown((s) => !s)}>
            {shown ? 'Hide diagram' : 'Show diagram'}
          </Button>
        )}
        {diagram && (
          <div className="mt-2 md:mt-0">
            <p className="mb-1 text-xs text-neutral-500">A map of {label}; the list says the same in words.</p>
            <Suspense fallback={<Skeleton className="h-64 w-full" />}>
              <FlowCanvas states={states} transitions={transitions} current={current} onSelect={onSelect} height={height} />
            </Suspense>
          </div>
        )}
      </div>
      <FlowList states={states} transitions={transitions} current={current} onSelect={onSelect} label={label} />
    </div>
  )
}
