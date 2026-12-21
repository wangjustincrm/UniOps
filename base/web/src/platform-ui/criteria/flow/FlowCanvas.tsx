import { layout as dagreLayout, graphlib } from '@dagrejs/dagre'
import { BaseEdge, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type EdgeProps, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Maximize, ZoomIn, ZoomOut } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { IconButton } from '../../primitives/IconButton'
import { useElementWidth } from '../../primitives/useResponsive'
import { flagWords, flowFlags, type FlowItem, type FlowState, type FlowTransition } from './flowModel'

// The diagram (components.md §3): the only file that imports React Flow (@xyflow/react, MIT) and dagre (@dagrejs/dagre,
// MIT); importRule.test.ts keeps it so. Loaded with React.lazy by FlowView. Read-only: nothing moves, nothing connects.
// The canvas is aria-hidden and holds nothing focusable (FlowList beside it is the way to read it by keyboard and
// screen reader); zoom and fit are our own labelled buttons, outside it.

const W = 152
const H = 64
// One more line in every box: how many records stand there.
const COUNT_H = 20
// fitView frames the boxes only: room around them for the arrows' labels outside a box's width. In React Flow 13 a
// number is pixels (0.15 would floor to 0: what the first build did, a box touching each side).
const FIT_PADDING = 16
// Fit never shrinks below this: the text must read without zooming (labels 14 px and titles 15 px are 12.6 and 13.5 on
// screen). A flow too wide for the panel at this zoom is dragged sideways; the canvas grows taller to hold it.
export const FIT_MIN_ZOOM = 0.9
const FIT = { padding: FIT_PADDING, minZoom: FIT_MIN_ZOOM }
// A transition open from this many states or more (Cancel, say) is drawn quieter, so the main path reads first.
export const QUIET_FROM = 3

type StateData = { label: string; current: boolean; final: boolean; flags: string[]; start: boolean; count?: FlowState['count']; height: number }

function StateBox({ data }: NodeProps<Node<StateData>>) {
  return (
    <div className={`rounded-lg border bg-white px-3 py-2 text-center shadow-sm ${data.current ? 'border-2 border-primary-600' : data.flags.length ? 'border-warning-500' : 'border-neutral-300'}`}
      style={{ width: W, minHeight: data.height }}>
      <Handle type="target" position={Position.Top} isConnectable={false} className="!opacity-0" />
      <div className="truncate text-[15px] font-semibold text-neutral-900" data-flow-title>{data.label}</div>
      <div className="text-sm leading-tight text-neutral-600" data-flow-sub>
        {[data.current ? 'Current' : null, data.start ? 'Start' : null, data.final ? 'Final' : null].filter(Boolean).join(' · ')}
      </div>
      {/* tabIndex -1: the canvas is aria-hidden; the list beside it has the same count as a button */}
      {data.count && (data.count.onOpen
        ? <button type="button" tabIndex={-1} className="nodrag nopan text-sm font-medium leading-tight text-primary-700 hover:underline" data-flow-count
            onClick={(e) => { e.stopPropagation(); data.count!.onOpen!() }}>{data.count.words}</button>
        : <div className="text-sm leading-tight text-neutral-500" data-flow-count>{data.count.words}</div>)}
      {data.flags.map((f) => <div key={f} className="text-sm font-medium leading-tight text-warning-700">{f}</div>)}
      <Handle type="source" position={Position.Bottom} isConnectable={false} className="!opacity-0" />
    </div>
  )
}
const NODE_TYPES = { state: StateBox }

type RouteData = { transition: string; points: { x: number; y: number }[]; labelX: number; labelY: number; quiet: boolean }
const MAIN = '#525252' // neutral-600
const MUTED = '#a3a3a3' // neutral-400

/** A path through dagre's points (smoothed at each bend), so arrows that share two states do not lie on each other. */
export function routePath(points: { x: number; y: number }[]): string {
  if (points.length === 0) return ''
  let d = `M ${points[0].x} ${points[0].y}`
  for (let i = 1; i < points.length - 1; i++) {
    const p = points[i], q = points[i + 1]
    d += ` Q ${p.x} ${p.y} ${(p.x + q.x) / 2} ${(p.y + q.y) / 2}`
  }
  const last = points.at(-1)!
  return points.length > 1 ? `${d} L ${last.x} ${last.y}` : d
}

/** An arrow along dagre's route, its label where dagre made room for it. */
function RoutedEdge({ data, label, markerEnd }: EdgeProps<Edge<RouteData>>) {
  const quiet = !!data?.quiet
  // The label sits on a solid pill, so no line ever crosses its text.
  return <BaseEdge path={routePath(data?.points ?? [])} markerEnd={markerEnd} label={label}
    style={{ stroke: quiet ? MUTED : MAIN, strokeWidth: quiet ? 1.25 : 1.75, strokeDasharray: quiet ? '6 4' : undefined }}
    labelX={data?.labelX} labelY={data?.labelY}
    labelStyle={{ fontSize: 14, fill: quiet ? '#737373' : '#262626', fontWeight: quiet ? 400 : 500 }}
    labelShowBg labelBgStyle={{ fill: '#ffffff', stroke: quiet ? '#e5e5e5' : '#d4d4d4' }} labelBgPadding={[6, 3]} labelBgBorderRadius={9} />
}
const EDGE_TYPES = { routed: RoutedEdge }

/** The boxes and arrows, placed top to bottom by dagre (a layered layout: enough for a workflow's small graph). */
export function layoutFlow(states: FlowState[], transitions: FlowTransition[], current?: string):
  { nodes: Node<StateData>[]; edges: Edge<RouteData>[]; width: number; height: number } {
  const flags = flowFlags(states, transitions)
  const g = new graphlib.Graph({ multigraph: true })
  g.setGraph({ rankdir: 'TB', nodesep: 28, ranksep: 56, edgesep: 12 })
  g.setDefaultEdgeLabel(() => ({}))
  const h = states.some((s) => s.count) ? H + COUNT_H : H
  for (const s of states) g.setNode(s.key, { width: W, height: h })
  const edges: Edge<RouteData>[] = []
  for (const t of transitions) {
    for (const from of t.from) {
      if (!g.hasNode(from) || !g.hasNode(t.to)) continue
      const id = `${t.id}:${from}`
      const quiet = t.from.length >= QUIET_FROM
      g.setEdge(from, t.to, { width: Math.max(52, t.label.length * 8 + 16), height: 24, labelpos: 'c' }, id)
      edges.push({ id, type: 'routed', source: from, target: t.to, label: t.label, focusable: false,
        markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: quiet ? MUTED : MAIN },
        data: { transition: t.id, points: [], labelX: 0, labelY: 0, quiet } })
    }
  }
  dagreLayout(g)
  for (const e of edges) {
    const r = g.edge({ v: e.source, w: e.target, name: e.id }) as { points: { x: number; y: number }[]; x: number; y: number }
    e.data = { ...(e.data as RouteData), points: r.points, labelX: r.x, labelY: r.y }
  }
  const nodes = states.map((s, i): Node<StateData> => {
    const p = g.node(s.key)
    return { id: s.key, type: 'state', position: { x: p.x - W / 2, y: p.y - h / 2 }, focusable: false, draggable: false, connectable: false,
      data: { label: s.label, current: s.key === current, final: !!s.final, flags: flagWords(flags, s.key), start: i === 0, count: s.count, height: h } }
  })
  const { width = 0, height = 0 } = g.graph()
  return { nodes, edges, width, height }
}

function Controls() {
  const flow = useReactFlow()
  return (
    <div className="flex gap-1" role="group" aria-label="Diagram view">
      <IconButton label="Zoom in" icon={<ZoomIn className="h-4 w-4" />} onClick={() => { void flow.zoomIn() }} />
      <IconButton label="Zoom out" icon={<ZoomOut className="h-4 w-4" />} onClick={() => { void flow.zoomOut() }} />
      <IconButton label="Fit to view" icon={<Maximize className="h-4 w-4" />} onClick={() => { void flow.fitView(FIT) }} />
    </div>
  )
}

/** The canvas got wider or narrower (a panel opened beside it): the whole flow is fitted again, so no box is cut. */
function FitToWidth({ width }: { width: number | null }) {
  const flow = useReactFlow()
  const fitted = useRef<number | null>(null)
  useEffect(() => {
    if (width === null) return
    const before = fitted.current
    fitted.current = width
    if (before === null || before === width) return   // the first fit is React Flow's own
    const id = requestAnimationFrame(() => { void flow.fitView(FIT) })
    return () => cancelAnimationFrame(id)
  }, [width, flow])
  return null
}

/** The legend line under the diagram: which arrows are drawn quieter, by name. */
export function quietWords(transitions: FlowTransition[]): string | null {
  const names = [...new Set(transitions.filter((t) => t.from.length >= QUIET_FROM).map((t) => t.label))]
  if (!names.length) return null
  return `Dashed grey arrows (${names.join(', ')}) are open from many states; the solid ones are the main path.`
}

export default function FlowCanvas({ states, transitions, current, onSelect, height }: {
  states: FlowState[]; transitions: FlowTransition[]; current?: string; onSelect?: (item: FlowItem) => void; height?: number
}) {
  const { nodes, edges, height: graphHeight } = useMemo(() => layoutFlow(states, transitions, current), [states, transitions, current])
  // Tall enough for the whole flow at the smallest fit zoom, unless the page set a height.
  const canvasHeight = height ?? Math.max(280, Math.ceil(graphHeight * FIT_MIN_ZOOM + 2 * FIT_PADDING))
  const legend = quietWords(transitions)
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box)
  return (
    <ReactFlowProvider>
      <div className="flex flex-col gap-2" data-flow-diagram>
        <Controls />
        {/* aria-hidden: the list beside it says the same; nothing in here takes the focus */}
        <div ref={box} aria-hidden="true" data-flow-canvas className="rounded-md border border-neutral-200 bg-neutral-50" style={{ height: canvasHeight }}>
          <ReactFlow nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES} fitView fitViewOptions={FIT}
            nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} nodesFocusable={false} edgesFocusable={false}
            disableKeyboardA11y zoomOnDoubleClick={false} minZoom={0.3} maxZoom={2} proOptions={{ hideAttribution: true }}
            onNodeClick={(_, n) => onSelect?.({ kind: 'state', key: n.id })}
            onEdgeClick={(_, e) => onSelect?.({ kind: 'transition', id: String((e.data as { transition: string }).transition) })}>
            <FitToWidth width={width} />
          </ReactFlow>
        </div>
        {legend && <p className="text-xs text-neutral-600" data-flow-legend>{legend}</p>}
      </div>
    </ReactFlowProvider>
  )
}
