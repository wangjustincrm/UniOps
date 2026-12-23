import { Background, BackgroundVariant, ReactFlow, ReactFlowProvider, useReactFlow, useViewport, ViewportPortal, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Maximize, Trash2, ZoomIn, ZoomOut } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type FocusEvent } from 'react'
import { cn } from '../../lib/cn'
import { HelpTip } from '../../help'
import { IconButton } from '../../primitives/IconButton'
import { useElementWidth } from '../../primitives/useResponsive'
import { AddStep, outletName, StepBody, StepHead } from './StepParts'
import type { StepHost } from './stepHost'
import { CARD_FOOT, CARD_W, INLET_Y, layoutSteps, linePath, OUTLET_ROW, START_ID, START_W, STUB_H, STUB_W, type StepLayout } from './stepLayout'
import { branchesOf, childAt, walk, type Outlet, type StepNode } from './stepModel'
import { BRANCH_LABEL, NO_STEP, stepName } from './stepWords'

// The step builder's canvas (components.md §8), loaded with React.lazy. React Flow gives the ground, dragging it about and
// the zoom; where the cards go is ours (stepLayout) and the lines are drawn as one picture under them. Unlike the
// workflow map (FlowCanvas) the cards are real: their buttons take the focus in reading order, and a card that gets the
// focus is brought into view.

/** Fit never shrinks below this: 14 px text (the smallest on a card) stays at 12 px. A flow too wide for it is dragged sideways. */
export const STEP_FIT_MIN = 0.86
const PAD = 24
const HEIGHT = { min: 300, max: 720 }
const Host = createContext<StepHost | null>(null)
/** A card says how tall it is: the layout is made of the real heights. */
const Sized = createContext<(id: string, height: number) => void>(() => undefined)
const useHost = () => useContext(Host)!

type CardData = { step: StepNode | null }
type StepCardNode = Node<CardData, 'step' | 'stub'>
// React Flow turns the pointer off on a node nobody can drag or select: these hold buttons. It also reads "node" to a
// screen reader, which says nothing to a person.
const COMMON = { draggable: false, selectable: false, focusable: false, connectable: false, style: { pointerEvents: 'all' as const },
  domAttributes: { 'aria-roledescription': undefined } }

const CARD = 'group/card relative rounded-xl border border-neutral-200 bg-white text-left shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-600'

/** A way out at a card's foot: its word, and the + on the card's edge (read-only: a dot). */
function OutletRow({ at, after }: { at: Outlet; after: string }) {
  const host = useHost()
  return (
    <div className="relative flex items-center justify-end pr-5" style={{ height: OUTLET_ROW }} data-outlet={at.branch}>
      <span className="text-sm text-neutral-600">{BRANCH_LABEL[at.branch]}</span>
      <span className="absolute -right-3 top-1/2 flex w-6 -translate-y-1/2 justify-center">
        {host.readOnly ? <span aria-hidden className="h-2.5 w-2.5 rounded-full bg-primary-600" /> : <AddStep at={at} host={host} after={after} />}
      </span>
    </div>
  )
}

function Card({ id, data }: NodeProps<StepCardNode>) {
  const host = useHost()
  const sized = useContext(Sized)
  const card = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = card.current
    if (!el) return
    const tell = () => { if (el.offsetHeight) sized(id, el.offsetHeight) }  // its own height, whatever the zoom
    tell()
    if (typeof ResizeObserver === 'undefined') return
    const o = new ResizeObserver(tell)
    o.observe(el)
    return () => o.disconnect()
  }, [id, sized])
  const n = data.step
  if (!n) {
    return (
      <div role="group" aria-label={`Start: ${host.start.title}`} tabIndex={-1} ref={card} data-step={START_ID} className={cn(CARD, 'border-primary-200')} style={{ width: START_W, paddingBottom: CARD_FOOT }}>
        <div className="flex items-start gap-1 px-3 pt-3 text-sm font-semibold text-neutral-900">
          <span className="min-w-0 break-words">{host.start.title}</span>
          {host.start.help && <HelpTip entry={{ title: host.start.title, body: host.start.help }} label="Help: how it starts" className="nopan" />}
        </div>
        <OutletRow at={{ from: null, branch: 'next' }} after={`Then, after ${host.start.title}`} />
      </div>
    )
  }
  const name = stepName(n, host.fields, host.kinds)
  const ways = branchesOf(n).filter((b) => !(host.readOnly && b === 'next' && !childAt(n, b)))  // read-only: an action at the end just ends
  return (
    <div role="group" aria-label={name} tabIndex={-1} ref={card} data-step={n.id} style={{ width: CARD_W, paddingBottom: CARD_FOOT }}
      className={cn(CARD, host.problems.has(n.id) && 'border-warning-500')}>
      {!host.readOnly && (
        // A shortcut for the mouse, shown on the card under the pointer or with the focus: grey, as nothing is wrong
        // (a red one on every card looked like an error). The keyboard has Remove in the card's Actions menu.
        <button type="button" tabIndex={-1} aria-hidden title="Remove" onClick={() => host.remove(n.id)} style={{ top: INLET_Y - 12 }} data-remove-shortcut
          className="nopan absolute -left-3 flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-neutral-500 text-white opacity-0 shadow transition-opacity hover:bg-neutral-700 group-hover/card:opacity-100 group-focus-within/card:opacity-100">
          <Trash2 className="h-3 w-3" aria-hidden />
        </button>
      )}
      <div className="flex flex-col gap-2 pl-4 pr-3 pt-3">
        <StepHead node={n} host={host} />
        <StepBody node={n} host={host} />
      </div>
      {ways.map((b) => <OutletRow key={b} at={{ from: n.id, branch: b }} after={outletName(n, { from: n.id, branch: b }, host)} />)}
    </div>
  )
}

function Stub() {
  return (
    <div className="flex items-center justify-center rounded-full border border-dashed border-neutral-400 bg-white text-sm text-neutral-600"
      style={{ width: STUB_W, height: STUB_H }} data-step-nothing>{NO_STEP}</div>
  )
}
const NODE_TYPES = { step: Card, stub: Stub }

function Lines({ layout }: { layout: StepLayout }) {
  return (
    <ViewportPortal>
      <svg aria-hidden className="pointer-events-none absolute left-0 top-0 overflow-visible" width={1} height={1} data-step-lines>
        {layout.lines.map((l) => (
          <g key={l.key} fill="none" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" className={l.quiet ? 'stroke-neutral-400' : 'stroke-primary-600'}>
            <path d={linePath(l)} strokeDasharray={l.quiet ? '4 5' : undefined} strokeWidth={l.quiet ? 1.5 : 2} />
            {!l.quiet && <path d={`M ${l.x2 - 21} ${l.y2 - 6} L ${l.x2 - 14} ${l.y2} L ${l.x2 - 21} ${l.y2 + 6}`} />}
          </g>
        ))}
      </svg>
    </ViewportPortal>
  )
}

type Side = 'left' | 'right' | 'top' | 'bottom'
const SIDES: Record<Side, { label: string; icon: typeof ArrowLeft; fade: string }> = {
  left: { label: 'More steps to the left', icon: ArrowLeft, fade: 'inset-y-0 left-0 w-16 bg-gradient-to-r' },
  right: { label: 'More steps to the right', icon: ArrowRight, fade: 'inset-y-0 right-0 w-16 bg-gradient-to-l' },
  top: { label: 'More steps above', icon: ArrowUp, fade: 'inset-x-0 top-0 h-10 bg-gradient-to-b' },
  bottom: { label: 'More steps below', icon: ArrowDown, fade: 'inset-x-0 bottom-0 h-10 bg-gradient-to-t' },
}

/** Steps that run off an edge are said there: the edge fades, with a button that goes on to them. */
function MoreSteps({ layout, width, height, go }: { layout: StepLayout; width: number; height: number; go: (dx: number, dy: number) => void }) {
  const { x, y, zoom } = useViewport()
  const cut = 24  // a card's shadow or its + at the edge is not a step out of sight
  const more: Record<Side, boolean> = {
    left: x < -cut, right: layout.width * zoom + x > width + cut, top: y < -cut, bottom: layout.height * zoom + y > height + cut,
  }
  const by: Record<Side, [number, number]> = { left: [width * 0.7, 0], right: [-width * 0.7, 0], top: [0, height * 0.7], bottom: [0, -height * 0.7] }
  if (!width) return null
  const sides = (Object.keys(SIDES) as Side[]).filter((s) => more[s])
  return (
    <>
      {sides.map((s) => <div key={s} aria-hidden className={cn('pointer-events-none absolute z-[5] from-neutral-400/40 to-transparent', SIDES[s].fade)} />)}
      {/* In the bar below, so it never covers a card's own buttons. For the pointer: by keyboard the next card comes into
          view by itself. */}
      <div className="absolute right-2 top-full z-10 flex h-10 items-center gap-1">
        {sides.map((s) => {
          const { label, icon: Arrow } = SIDES[s]
          return (
            <button key={s} type="button" tabIndex={-1} onClick={() => go(...by[s])} data-more-steps={s}
              className="inline-flex items-center gap-1 rounded-full border border-neutral-300 bg-white px-3 py-1 text-sm font-medium text-neutral-800 hover:bg-neutral-50">
              {s === 'right' ? <>{label}<Arrow className="h-4 w-4" aria-hidden /></> : <><Arrow className="h-4 w-4" aria-hidden />{label}</>}
            </button>
          )
        })}
      </div>
    </>
  )
}

const still = () => typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
const byKeyboard = (el: Element) => { try { return el.matches(':focus-visible') } catch { return false } }

function Canvas({ host, label }: { host: StepHost; label: string }) {
  const flow = useReactFlow()
  const box = useRef<HTMLDivElement>(null)
  const [heights, setHeights] = useState<ReadonlyMap<string, number>>(new Map())
  const layout = useMemo(() => layoutSteps(host.steps, heights), [host.steps, heights])
  const nodes = useMemo((): StepCardNode[] => {
    const steps = new Map(walk(host.steps).map((p) => [p.node.id, p.node]))
    return [
      ...layout.cards.map((c): StepCardNode => {
        const width = c.id === START_ID ? START_W : CARD_W, height = heights.get(c.id)
        return { ...COMMON, id: c.id, type: 'step', position: { x: c.x, y: c.y }, data: { step: steps.get(c.id) ?? null },
          measured: height ? { width, height } : undefined }
      }),
      ...layout.stubs.map((s): StepCardNode => ({ ...COMMON, id: `nothing:${s.id}`, type: 'stub', position: { x: s.x, y: s.y }, data: { step: null },
        measured: { width: STUB_W, height: STUB_H } })),
    ]
  }, [host.steps, layout, heights])
  const sized = useCallback((id: string, h: number) => setHeights((m) => (m.get(id) === h ? m : new Map([...m, [id, h]]))), [])

  const width = useElementWidth(box) ?? 0
  const height = Math.min(HEIGHT.max, Math.max(HEIGHT.min, Math.ceil(layout.height + 2 * PAD)))
  const moved = useRef(false)
  const fit = useCallback(() => {
    moved.current = false
    const zoom = Math.min(1, Math.max(STEP_FIT_MIN, Math.min((width - 2 * PAD) / layout.width, (height - 2 * PAD) / layout.height)))
    void flow.setViewport({ x: PAD, y: PAD, zoom })  // from the start: a flow too wide runs off to the right
  }, [flow, width, height, layout.width, layout.height])
  // Until the person moves the canvas it stays fitted, as cards get their heights and steps come and go.
  useEffect(() => { if (width && !moved.current) fit() }, [width, fit])

  /** The least move that shows the whole card. */
  const reveal = useCallback((id: string) => {
    const at = layout.cards.find((c) => c.id === id)
    if (!at || !width) return
    const v = flow.getViewport()
    const h = heights.get(id) ?? 0
    const shift = (from: number, size: number, room: number) => (from < PAD || size > room - 2 * PAD ? PAD - from : from + size > room - PAD ? room - PAD - from - size : 0)
    const dx = shift(at.x * v.zoom + v.x, (id === START_ID ? START_W : CARD_W + 12) * v.zoom, width), dy = shift(at.y * v.zoom + v.y, h * v.zoom, height)
    if (!dx && !dy) return
    moved.current = true
    void flow.setViewport({ ...v, x: v.x + dx, y: v.y + dy }, { duration: still() ? 0 : 200 })
  }, [flow, layout, heights, width, height])

  // After an edit the focus goes to its step: once its card is measured (React Flow hides it until then).
  // data-focus says whether that is still to come: a test waits for it, not for a delay.
  const done = useRef(0)
  const [focused, setFocused] = useState(0)
  const { focus, paused } = host
  useEffect(() => {
    if (!focus || paused || done.current === focus.n || !heights.has(focus.id)) return
    const t = setTimeout(() => {
      const el = box.current?.querySelector<HTMLElement>(`[data-step="${focus.id}"]`)
      if (!el) return
      done.current = focus.n
      el.focus({ preventScroll: true })
      setFocused(focus.n)
      reveal(focus.id)
    })
    return () => clearTimeout(t)
  }, [focus, paused, heights, reveal])
  // By keyboard only: a card that moved under the pointer between press and release would lose the click.
  const onFocus = (e: FocusEvent<HTMLElement>) => {
    const id = e.target.closest<HTMLElement>('[data-step]')?.dataset.step
    if (id && byKeyboard(e.target)) reveal(id)
  }
  return (
    <Sized.Provider value={sized}><div ref={box} data-step-canvas data-focus={focus && !paused && focused !== focus.n ? 'pending' : 'settled'} className="overflow-hidden rounded-lg border border-neutral-200" onFocus={onFocus}>
      <div className="relative bg-neutral-100" style={{ height }}>
      <ReactFlow nodes={nodes} edges={[]} nodeTypes={NODE_TYPES}
        // React Flow calls itself an application, which turns a screen reader's reading keys off: it is a group of cards.
        ref={(el) => { el?.setAttribute('role', 'group'); el?.setAttribute('aria-label', label) }}
        onMoveStart={(e) => { if (e) moved.current = true }}
        nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} nodesFocusable={false} disableKeyboardA11y
        zoomOnScroll={false} preventScrolling={false} zoomOnDoubleClick={false} minZoom={0.4} maxZoom={1.5} proOptions={{ hideAttribution: true }}>
        <Background variant={BackgroundVariant.Dots} gap={18} size={1.5} color="#c4c4c4" />
        <Lines layout={layout} />
      </ReactFlow>
      <MoreSteps layout={layout} width={width} height={height} go={(dx, dy) => {
        moved.current = true
        const v = flow.getViewport()
        // never past the last card
        const x = Math.max(Math.min(v.x + dx, PAD), Math.min(PAD, width - PAD - layout.width * v.zoom)), y = Math.max(Math.min(v.y + dy, PAD), Math.min(PAD, height - PAD - layout.height * v.zoom))
        void flow.setViewport({ ...v, x, y }, { duration: still() ? 0 : 200 })
      }} />
      </div>
      <div className="flex h-10 items-center gap-1 border-t border-neutral-200 bg-white px-2" role="group" aria-label="Canvas view">
        <IconButton label="Zoom in" icon={<ZoomIn className="h-4 w-4" />} onClick={() => { moved.current = true; void flow.zoomIn() }} />
        <IconButton label="Zoom out" icon={<ZoomOut className="h-4 w-4" />} onClick={() => { moved.current = true; void flow.zoomOut() }} />
        <IconButton label="Fit to view" icon={<Maximize className="h-4 w-4" />} onClick={fit} />
      </div>
    </div></Sized.Provider>
  )
}

export default function StepCanvas({ host, label }: { host: StepHost; label: string }) {
  return (
    <Host.Provider value={host}>
      <ReactFlowProvider><Canvas host={host} label={label} /></ReactFlowProvider>
    </Host.Provider>
  )
}
