import { layout as dagreLayout, graphlib } from '@dagrejs/dagre'
import { BaseEdge, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type EdgeProps, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Maximize, ZoomIn, ZoomOut } from 'lucide-react'
import { useMemo } from 'react'
import { IconButton } from '../../primitives/IconButton'
import { flagWords, flowFlags, type FlowItem, type FlowState, type FlowTransition } from './flowModel'

// The diagram (components.md §3): the only file that imports React Flow (@xyflow/react, MIT) and dagre (@dagrejs/dagre,
// MIT); importRule.test.ts keeps it so. Loaded with React.lazy by FlowView. Read-only: nothing moves, nothing connects.
// The canvas is aria-hidden and holds nothing focusable (FlowList beside it is the way to read it by keyboard and
// screen reader); zoom and fit are our own labelled buttons, outside it.

const W = 184
// fitView frames the boxes only: room around them for the arrows' labels outside a box's width. In React Flow 13 a
// number is pixels (0.15 would floor to 0: what the first build did, a box touching each side).
const FIT_PADDING = 40
const H = 64

type StateData = { label: string; current: boolean; final: boolean; flags: string[]; start: boolean }

function StateBox({ data }: NodeProps<Node<StateData>>) {
  return (
    <div className={`rounded-lg border bg-white px-3 py-2 text-center shadow-sm ${data.current ? 'border-2 border-primary-600' : data.flags.length ? 'border-warning-500' : 'border-neutral-300'}`}
      style={{ width: W, minHeight: H }}>
      <Handle type="target" position={Position.Top} isConnectable={false} className="!opacity-0" />
      <div className="text-sm font-semibold text-neutral-900">{data.label}</div>
      <div className="text-[11px] leading-tight text-neutral-500">
        {[data.current ? 'Current' : null, data.start ? 'Start' : null, data.final ? 'Final' : null].filter(Boolean).join(' · ')}
      </div>
      {data.flags.map((f) => <div key={f} className="text-[11px] font-medium leading-tight text-warning-700">{f}</div>)}
      <Handle type="source" position={Position.Bottom} isConnectable={false} className="!opacity-0" />
    </div>
  )
}
const NODE_TYPES = { state: StateBox }

type RouteData = { transition: string; points: { x: number; y: number }[]; labelX: number; labelY: number }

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
function RoutedEdge({ data, label, markerEnd, style }: EdgeProps<Edge<RouteData>>) {
  return <BaseEdge path={routePath(data?.points ?? [])} markerEnd={markerEnd} style={style} label={label}
    labelX={data?.labelX} labelY={data?.labelY} labelStyle={{ fontSize: 11 }} labelBgPadding={[4, 2]} labelBgBorderRadius={4} />
}
const EDGE_TYPES = { routed: RoutedEdge }

/** The boxes and arrows, placed top to bottom by dagre (a layered layout: enough for a workflow's small graph). */
export function layoutFlow(states: FlowState[], transitions: FlowTransition[], current?: string): { nodes: Node<StateData>[]; edges: Edge<RouteData>[] } {
  const flags = flowFlags(states, transitions)
  const g = new graphlib.Graph({ multigraph: true })
  g.setGraph({ rankdir: 'TB', nodesep: 48, ranksep: 72, edgesep: 24 })
  g.setDefaultEdgeLabel(() => ({}))
  for (const s of states) g.setNode(s.key, { width: W, height: H })
  const edges: Edge<RouteData>[] = []
  for (const t of transitions) {
    for (const from of t.from) {
      if (!g.hasNode(from) || !g.hasNode(t.to)) continue
      const id = `${t.id}:${from}`
      g.setEdge(from, t.to, { width: Math.max(48, t.label.length * 6.5 + 12), height: 20, labelpos: 'c' }, id)
      edges.push({ id, type: 'routed', source: from, target: t.to, label: t.label, focusable: false,
        markerEnd: { type: MarkerType.ArrowClosed }, data: { transition: t.id, points: [], labelX: 0, labelY: 0 } })
    }
  }
  dagreLayout(g)
  for (const e of edges) {
    const r = g.edge({ v: e.source, w: e.target, name: e.id }) as { points: { x: number; y: number }[]; x: number; y: number }
    e.data = { ...(e.data as RouteData), points: r.points, labelX: r.x, labelY: r.y }
  }
  const nodes = states.map((s, i): Node<StateData> => {
    const p = g.node(s.key)
    return { id: s.key, type: 'state', position: { x: p.x - W / 2, y: p.y - H / 2 }, focusable: false, draggable: false, connectable: false,
      data: { label: s.label, current: s.key === current, final: !!s.final, flags: flagWords(flags, s.key), start: i === 0 } }
  })
  return { nodes, edges }
}

function Controls() {
  const flow = useReactFlow()
  return (
    <div className="flex gap-1" role="group" aria-label="Diagram view">
      <IconButton label="Zoom in" icon={<ZoomIn className="h-4 w-4" />} onClick={() => { void flow.zoomIn() }} />
      <IconButton label="Zoom out" icon={<ZoomOut className="h-4 w-4" />} onClick={() => { void flow.zoomOut() }} />
      <IconButton label="Fit to view" icon={<Maximize className="h-4 w-4" />} onClick={() => { void flow.fitView({ padding: FIT_PADDING }) }} />
    </div>
  )
}

export default function FlowCanvas({ states, transitions, current, onSelect, height = 420 }: {
  states: FlowState[]; transitions: FlowTransition[]; current?: string; onSelect?: (item: FlowItem) => void; height?: number
}) {
  const { nodes, edges } = useMemo(() => layoutFlow(states, transitions, current), [states, transitions, current])
  return (
    <ReactFlowProvider>
      <div className="flex flex-col gap-2" data-flow-diagram>
        <Controls />
        {/* aria-hidden: the list beside it says the same; nothing in here takes the focus */}
        <div aria-hidden="true" data-flow-canvas className="rounded-md border border-neutral-200 bg-neutral-50" style={{ height }}>
          <ReactFlow nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES} fitView fitViewOptions={{ padding: FIT_PADDING }}
            nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} nodesFocusable={false} edgesFocusable={false}
            disableKeyboardA11y zoomOnDoubleClick={false} minZoom={0.3} maxZoom={2} proOptions={{ hideAttribution: true }}
            onNodeClick={(_, n) => onSelect?.({ kind: 'state', key: n.id })}
            onEdgeClick={(_, e) => onSelect?.({ kind: 'transition', id: String((e.data as { transition: string }).transition) })} />
        </div>
      </div>
    </ReactFlowProvider>
  )
}
