import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SidePanel, Tabs } from './index'
import { SheetWidenContext } from './primitives/sheetLayer'
import { ConditionBuilder } from './identity/ConditionBuilder'
import type { Group } from './identity/dataRules'
import type { RuleFieldInfo } from './identity/client'

// UX round 1 (2026-12-15): sheet tabs that do not fit scroll with a fade at each edge that has more; a condition line in
// a narrow place (the side panel) is the field on one line, the operator and the value on the next.

const ITEMS = ['Properties', 'Permissions', 'Access', 'History'].map((l) => ({ value: l.toLowerCase(), label: l, content: <p>{l} body</p> }))

/** The tab list's scroll box as a browser would measure it (jsdom lays nothing out). */
function measure(list: HTMLElement, box: { scrollWidth: number; clientWidth: number; scrollLeft: number }) {
  for (const [k, v] of Object.entries(box)) Object.defineProperty(list, k, { value: v, configurable: true, writable: true })
  fireEvent.scroll(list)
}
const fades = (root: HTMLElement) => [...root.querySelectorAll('[data-fade]')].map((f) => f.getAttribute('data-fade'))

afterEach(() => vi.restoreAllMocks())

describe('Tabs that do not fit', () => {
  it('fit: no fade; too wide: a fade at the end, then at both, then only at the start', () => {
    const { container } = render(<Tabs ariaLabel="Sections" items={ITEMS} />)
    const list = screen.getByRole('tablist', { name: 'Sections' })
    expect(list).toHaveClass('overflow-x-auto')
    measure(list, { scrollWidth: 300, clientWidth: 300, scrollLeft: 0 })
    expect(fades(container)).toEqual([])
    act(() => measure(list, { scrollWidth: 500, clientWidth: 300, scrollLeft: 0 }))
    expect(fades(container)).toEqual(['end'])
    act(() => measure(list, { scrollWidth: 500, clientWidth: 300, scrollLeft: 100 }))
    expect(fades(container)).toEqual(['start', 'end'])
    act(() => measure(list, { scrollWidth: 500, clientWidth: 300, scrollLeft: 200 }))
    expect(fades(container)).toEqual(['start'])
    for (const f of container.querySelectorAll('[data-fade]')) expect(f).toHaveAttribute('aria-hidden')
  })
  it('the chosen tab is scrolled into view', () => {
    const seen = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { value: seen, configurable: true, writable: true })
    const { rerender } = render(<Tabs ariaLabel="Sections" items={ITEMS} value="properties" />)
    seen.mockClear()
    rerender(<Tabs ariaLabel="Sections" items={ITEMS} value="history" />)
    expect(seen).toHaveBeenCalledWith({ block: 'nearest', inline: 'nearest' })
    expect(seen.mock.contexts[0]).toBe(screen.getByRole('tab', { name: 'History' }))
    delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView
  })
})

const FIELDS = [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq'], choices: [],
    variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq'] }] },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq', 'is_empty'], choices: [], variables: [] },
] as unknown as RuleFieldInfo[]

describe('a condition line', () => {
  const line = (atom: object) => {
    const g = { kind: 'group', mode: 'all', items: [{ kind: 'line', atom }] } as unknown as Group
    render(<ConditionBuilder value={g} onChange={() => {}} fields={FIELDS} />)
  }
  it('narrow: the field and its trash on the first line, the operator and the value on the second; one line from 42rem', () => {
    line({ field: 'city', op: 'eq', value: 'Toronto' })
    const field = screen.getByRole('combobox', { name: 'Field' })
    const op = screen.getByRole('combobox', { name: 'Operator' })
    const value = screen.getByRole('textbox', { name: 'Value' })
    const trash = screen.getByRole('button', { name: 'Remove this condition' })
    const grid = field.parentElement!
    expect(grid.parentElement).toHaveClass('@container')
    expect(grid).toHaveClass('grid', 'grid-cols-[minmax(0,1fr)_auto]', '@2xl:grid-cols-[auto_minmax(0,1fr)_auto]')
    expect(field).toHaveClass('row-start-1', 'w-full', '@2xl:w-48')
    expect(grid.lastElementChild).toHaveClass('row-start-1', 'col-start-2', '@2xl:col-start-3')
    expect(grid.lastElementChild).toContainElement(trash)
    const second = op.parentElement!
    expect(second).toHaveClass('row-start-2', 'col-span-2', '@2xl:row-start-1')
    expect(op).toHaveClass('w-36')                                      // smaller than on one line (w-44)
    expect(second).toContainElement(value)                              // the value beside the operator
    expect(value.parentElement).toHaveClass('flex-1', '@max-2xl:[&>*]:w-full')
  })
  it('a value from "Me": no empty box after it (nothing to type)', () => {
    line({ field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } })
    const second = screen.getByRole('combobox', { name: 'Operator' }).parentElement!
    expect(second.children).toHaveLength(2)                             // the operator and "Value from" only
  })
})

describe('a side panel in a record sheet (no squeezed matrix)', () => {
  const wideWindow = () => {
    const mm = vi.fn((q: string) => ({ matches: q.includes('min-width: 1024px'), media: q, onchange: null,
      addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false }))
    vi.stubGlobal('matchMedia', mm)
  }
  const boxWidth = (px: number) => vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    { width: px, height: 600, top: 0, left: 0, right: px, bottom: 600, x: 0, y: 0, toJSON: () => ({}) } as DOMRect)
  const panel = (open: boolean, widen: (() => () => void) | null) => (
    <SheetWidenContext.Provider value={widen}>
      <SidePanel open={open} title="Contact · View rows" onClose={() => {}} panel={<p>conditions</p>}><p>the matrix</p></SidePanel>
    </SheetWidenContext.Provider>)
  afterEach(() => vi.unstubAllGlobals())

  it('opening widens the sheet; closing gives the width back; closed, it asks nothing', () => {
    wideWindow(); boxWidth(1150)
    const release = vi.fn()
    const widen = vi.fn(() => release)
    const { rerender } = render(panel(false, widen))
    expect(widen).not.toHaveBeenCalled()
    rerender(panel(true, widen))
    expect(widen).toHaveBeenCalledTimes(1)
    expect(release).not.toHaveBeenCalled()
    expect(screen.getByRole('complementary', { name: 'Contact · View rows' }).parentElement).toHaveAttribute('data-panel-docked', 'true')
    rerender(panel(false, widen))
    expect(release).toHaveBeenCalledTimes(1)
  })
  it('where the matrix and the panel do not both fit (a normal-width sheet), it covers instead of docking', () => {
    wideWindow(); boxWidth(560)
    render(panel(true, null))
    const aside = screen.getByRole('complementary', { name: 'Contact · View rows' })
    expect(aside.parentElement).toHaveAttribute('data-panel-docked', 'false')
    expect(aside).toHaveClass('fixed', 'inset-0')
    expect(aside).not.toHaveClass('w-[26rem]')
  })
})
