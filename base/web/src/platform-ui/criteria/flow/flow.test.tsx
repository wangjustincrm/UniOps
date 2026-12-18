import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { FIT_MIN_ZOOM, layoutFlow, QUIET_FROM, quietWords, routePath } from './FlowCanvas'
import { FlowList } from './FlowList'
import { flowFlags, NO_WAY_IN, NO_WAY_OUT, type FlowState, type FlowTransition } from './flowModel'
import { FlowView } from './FlowView'

// components.md §3: a workflow as a diagram beside the same flow as a list. The list is the keyboard, phone and
// screen-reader way; the diagram is aria-hidden with nothing focusable in it; its flags are words on both.

const STATES: FlowState[] = [
  { key: 'lead', label: 'Lead' }, { key: 'active', label: 'Active' },
  { key: 'archived', label: 'Archived', final: true },
]
const MOVES: FlowTransition[] = [
  { id: 'activate', label: 'Activate', from: ['lead'], to: 'active', who: 'Contacts editor', sentence: 'Contacts editor can activate a contact while it is Lead.' },
  { id: 'archive', label: 'Archive', from: ['lead', 'active'], to: 'archived', who: 'Contacts editor' },
]
// a stuck state (no way out, not final) and an orphan (no way in)
const BROKEN: FlowState[] = [...STATES.slice(0, 2), { key: 'held', label: 'Held' }, { key: 'orphan', label: 'Orphan', final: true }]
const BROKEN_MOVES: FlowTransition[] = [{ id: 'hold', label: 'Hold', from: ['lead'], to: 'held' }, { id: 'go', label: 'Go', from: ['lead'], to: 'active', system: true }]

beforeAll(() => {
  // jsdom lays nothing out: what React Flow measures (its docs' test setup)
  class RO { observe() {} unobserve() {} disconnect() {} }
  vi.stubGlobal('ResizeObserver', RO)
  vi.stubGlobal('DOMMatrixReadOnly', class { m22 = 1; constructor() {} })
  Object.defineProperties(HTMLElement.prototype, {
    offsetHeight: { configurable: true, get() { return 64 } },
    offsetWidth: { configurable: true, get() { return 184 } },
  })
})

const TABBABLE = 'a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])'

describe('flowFlags', () => {
  it('a state with no way in (never the start) and a non-final state with no way out', () => {
    const f = flowFlags(BROKEN, BROKEN_MOVES)
    expect([...f.noWayIn]).toEqual(['orphan'])            // the start (lead) is not flagged, though nothing leads to it
    expect([...f.noWayOut].sort()).toEqual(['active', 'held'])
    const ok = flowFlags(STATES, MOVES)
    expect(ok.noWayIn.size + ok.noWayOut.size).toBe(0)    // admit: a sound flow has no flags
  })
})

describe('FlowList', () => {
  it('each state with its ways out as buttons; the current one marked; choosing calls onSelect', () => {
    const onSelect = vi.fn()
    render(<FlowList states={STATES} transitions={MOVES} current="active" onSelect={onSelect} label="Contact workflow" />)
    const list = screen.getByRole('list', { name: 'Contact workflow' })
    const active = within(list).getByRole('button', { name: 'Active' }).closest('li')!
    expect(active).toHaveAttribute('aria-current', 'step')
    expect(active).toHaveTextContent('Current')
    expect(within(list).getByText('Where a record starts')).toBeInTheDocument()
    expect(within(list).getAllByText('Final')).toHaveLength(1)
    expect(within(list).getAllByRole('button', { name: 'Archive to Archived' })).toHaveLength(2)  // from Lead and from Active
    fireEvent.click(within(list).getByRole('button', { name: 'Activate to Active' }))
    expect(onSelect).toHaveBeenLastCalledWith({ kind: 'transition', id: 'activate' })
    fireEvent.click(within(list).getByRole('button', { name: 'Lead' }))
    expect(onSelect).toHaveBeenLastCalledWith({ kind: 'state', key: 'lead' })
    expect(screen.getByText('Contacts editor can activate a contact while it is Lead.')).toBeInTheDocument()
  })
  it('the flags in words; a system move says so; no states: "No workflow"', () => {
    const { unmount } = render(<FlowList states={BROKEN} transitions={BROKEN_MOVES} />)
    expect(screen.getAllByText(NO_WAY_OUT)).toHaveLength(2)
    expect(screen.getAllByText(NO_WAY_IN)).toHaveLength(1)
    expect(screen.getByText('(the system only)')).toBeInTheDocument()
    unmount()
    render(<FlowList states={[]} transitions={[]} />)
    expect(screen.getByText('No workflow')).toBeInTheDocument()
  })
})

describe('layoutFlow (dagre)', () => {
  it('top to bottom: a state sits above the states it leads to; one arrow per from-state; nothing movable or focusable', () => {
    const { nodes, edges } = layoutFlow(STATES, MOVES, 'active')
    const y = Object.fromEntries(nodes.map((n) => [n.id, n.position.y]))
    expect(y.lead).toBeLessThan(y.active)
    expect(y.active).toBeLessThan(y.archived)
    expect(edges.map((e) => e.id).sort()).toEqual(['activate:lead', 'archive:active', 'archive:lead'])
    expect(nodes.every((n) => n.draggable === false && n.focusable === false && n.connectable === false)).toBe(true)
    expect(edges.every((e) => e.focusable === false)).toBe(true)
    expect(nodes.find((n) => n.id === 'active')!.data.current).toBe(true)
  })
  it('arrows follow dagre\'s routes: two arrows between the same states take different paths and labels', () => {
    const { edges } = layoutFlow(STATES, [...MOVES, { id: 'skip', label: 'Skip', from: ['lead'], to: 'active' }])
    const a = edges.find((e) => e.id === 'activate:lead')!.data!, b = edges.find((e) => e.id === 'skip:lead')!.data!
    expect(a.points.length).toBeGreaterThanOrEqual(2)
    expect(routePath(a.points)).not.toBe(routePath(b.points))
    expect(`${a.labelX},${a.labelY}`).not.toBe(`${b.labelX},${b.labelY}`)
    expect(routePath([{ x: 0, y: 0 }, { x: 10, y: 10 }, { x: 20, y: 0 }])).toBe('M 0 0 Q 10 10 15 5 L 20 0')
  })
  it('a move open from many states (Cancel) is drawn quieter and named in the legend; the main path is not', () => {
    const cancel: FlowTransition = { id: 'cancel', label: 'Cancel', from: ['lead', 'active', 'archived'], to: 'archived' }
    expect(cancel.from.length).toBeGreaterThanOrEqual(QUIET_FROM)
    const { edges } = layoutFlow(STATES, [...MOVES, cancel])
    expect(edges.filter((e) => e.data!.quiet).map((e) => e.id).sort()).toEqual(['cancel:active', 'cancel:archived', 'cancel:lead'])
    expect(edges.filter((e) => !e.data!.quiet).map((e) => e.id).sort()).toEqual(['activate:lead', 'archive:active', 'archive:lead'])
    expect(quietWords([...MOVES, cancel])).toBe('Dashed grey arrows (Cancel) are open from many states; the solid ones are the main path.')
    expect(quietWords(MOVES)).toBeNull()
  })
  it('fit never shrinks the text below what reads: labels 14 and titles 15 at the smallest fit zoom are 12 and 13 on screen', () => {
    expect(14 * FIT_MIN_ZOOM).toBeGreaterThanOrEqual(12)
    expect(15 * FIT_MIN_ZOOM).toBeGreaterThanOrEqual(13)
    const { height } = layoutFlow(STATES, MOVES)
    expect(height).toBeGreaterThan(3 * 64)                                     // the canvas height is made from it
  })
  it('an arrow to or from a state that is not declared is left out, not drawn to nowhere', () => {
    const { edges } = layoutFlow(STATES, [...MOVES, { id: 'x', label: 'X', from: ['ghost'], to: 'lead' }])
    expect(edges.some((e) => e.id.startsWith('x:'))).toBe(false)
  })
})

describe('FlowView', () => {
  it('phone (no wide window): the list at once, the diagram behind "Show diagram"', async () => {
    render(<FlowView states={STATES} transitions={MOVES} />)
    expect(screen.getByRole('list', { name: 'Workflow' })).toBeInTheDocument()
    expect(document.querySelector('[data-flow-diagram]')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show diagram' }))
    expect(await screen.findByRole('group', { name: 'Diagram view' }, { timeout: 5000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Hide diagram' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('the diagram is aria-hidden and nothing in it takes the focus; its zoom buttons are outside it; a click on a box selects', async () => {
    const onSelect = vi.fn()
    render(<FlowView states={STATES} transitions={MOVES} current="lead" onSelect={onSelect} />)
    fireEvent.click(screen.getByRole('button', { name: 'Show diagram' }))
    await screen.findByRole('group', { name: 'Diagram view' }, { timeout: 5000 })
    const hidden = document.querySelector('[data-flow-canvas]')!
    expect(hidden).toHaveAttribute('aria-hidden', 'true')
    await vi.waitFor(() => expect(hidden.querySelectorAll('.react-flow__node')).toHaveLength(3))
    expect(hidden.querySelectorAll(TABBABLE)).toHaveLength(0)                 // nothing focusable inside
    const tabbable = [...document.querySelectorAll<HTMLElement>(TABBABLE)]
    expect(tabbable.some((el) => hidden.contains(el))).toBe(false)            // Tab across the page never lands in it
    for (const name of ['Zoom in', 'Zoom out', 'Fit to view']) {
      const b = screen.getByRole('button', { name })
      expect(hidden.contains(b)).toBe(false)
    }
    expect(hidden.querySelector('.react-flow__attribution')).toBeNull()       // its link would be a focusable in there
    fireEvent.click(hidden.querySelector('.react-flow__node[data-id="active"]')!)
    expect(onSelect).toHaveBeenLastCalledWith({ kind: 'state', key: 'active' })
    expect(hidden.querySelector('.react-flow__node[data-id="lead"]')).toHaveTextContent('Current')
  })
})
