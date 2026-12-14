// One list definition, several places (DELIVERY_PLAN stage 2; FE §4.1.6, A-6, A-7). Rendered with the real ui
// primitives; only the fetch is a fake server that filters, searches, sorts and pages like the backend.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, useState, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { FieldMeta, ResourceDef } from '../defs/types'
import { MessagesProvider } from '../i18n/messages'
import type { ListQuery } from '../transport/send'
import { ListView } from './ListView'
import { defineList, definePlacement, fixedFilter } from './placement'
import { TextField } from '../ui'
import { PickerDialog, RefPicker, type RefValue } from './RefPicker'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

interface Item { readonly id: string; readonly code: string; readonly name: string; readonly active: boolean }
const field = (name: string, over: Partial<FieldMeta> = {}): FieldMeta => ({ name, kind: 'TEXT', role: null, labelKey: `t.${name}`,
  required: false, nullable: false, maxLength: null, precision: null, ref: null, enum: null, list: null, ops: [], form: null,
  writable: { create: false, update: false }, system: false, sensitivity: 'NORMAL', maskable: false, reveal: null, ...over })
const ITEM: ResourceDef<Item> = {
  key: 'sample.item', kind: 'MASTER', keySpec: { type: 'uuid', wire: 'string' }, label: 'l', labelPlural: 'ls', titleField: 'name',
  permissions: { read: 'r', write: null, delete: null }, inputs: {}, operations: {}, actions: [], parts: [],
  fields: { code: field('code'), name: field('name'), active: field('active', { kind: 'BOOL', ops: ['='] }) },
  source: { sort: ['code', 'name'], filter: ['active'], search: true, defaultSort: [{ field: 'code', desc: false }],
    limits: { pageSizes: [2, 4], defaultPageSize: 4, maxPageSize: 4, maxOffset: 100 } },
}
// A1..A5 active, B1 inactive
const ITEMS: readonly Item[] = [1, 2, 3, 4, 5].map((n) => ({ id: `a${n}`, code: `A${n}`, name: `Alpha ${n}`, active: true }))
  .concat([{ id: 'b1', code: 'B1', name: 'Beta 1', active: false }])

const server = vi.fn(async (query: ListQuery = {}) => {
  let rows = ITEMS.filter((r) => !query.q || r.code.includes(query.q))
  for (const f of query.filter ?? []) {
    const [name, , ...value] = f.split(':')
    rows = rows.filter((r) => (r as unknown as Record<string, unknown>)[name] === JSON.parse(value.join(':')))
  }
  if (query.sort?.startsWith('-')) rows = [...rows].reverse()
  const at = ((query.page ?? 1) - 1) * query.size!
  return { items: rows.slice(at, at + query.size!), totalCount: rows.length }
})

const list = defineList(ITEM, server, { columns: ['code', 'name', 'active'], rowHref: (r) => `/items/${r.id}` })
const numbered = defineList({ ...ITEM, fields: { ...ITEM.fields, name: field('name', { kind: 'INT' }) } } as ResourceDef<Item>, server, { columns: ['code', 'name'] })
const numberPlace = definePlacement(numbered, { id: 't.numbers' })
const pagePlace = definePlacement(list, { id: 't.page' })
const panelPlace = definePlacement(list, { id: 't.panel', columns: ['code'], pageSize: 2, fixedParams: { active: { op: '=' } } })
const pickPlace = definePlacement(list, { id: 't.pick', row: 'select', columns: ['code', 'name'], pageSize: 2, fixedParams: { active: { op: '=' } } })

let root: Root
let box: HTMLElement
beforeEach(() => {
  server.mockClear()
  box = document.body.appendChild(document.createElement('div'))
  root = createRoot(box)
})
afterEach(async () => {
  await act(async () => root.unmount())
  box.remove()
})

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)) })
async function show(node: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await act(async () => root.render(<QueryClientProvider client={qc}><MessagesProvider messages={{}}>{node}</MessagesProvider></QueryClientProvider>))
  await settle()
}
const lists = (id: string) => [...document.querySelectorAll<HTMLElement>(`[data-placement="${id}"]`)]
const rowsOf = (el: Element) => [...el.querySelectorAll('tbody [role="rowheader"]')].map((c) => c.textContent)
const button = (el: ParentNode, text: string, at = 0) => {
  const b = [...el.querySelectorAll('button')].filter((x) => x.textContent === text)[at]
  if (!b) throw new Error(`no button ${text} #${at}`)
  return b
}
async function click(el: Element) {
  await act(async () => { (el as HTMLElement).click() })
  await settle()
}
async function search(el: Element, text: string) {
  const input = el.querySelector<HTMLInputElement>('input[type="search"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) })
  await settle()
}
const row = (el: Element, code: string) =>
  [...el.querySelectorAll<HTMLElement>('tbody [role="row"]')].find((r) => r.querySelector('[role="rowheader"]')?.textContent === code)!

describe('definePlacement', () => {
  it('admission: a placement takes the list\'s defaults and states only its differences', () => {
    expect([pagePlace.columns, pagePlace.pageSize, pagePlace.row]).toEqual([['code', 'name', 'active'], 4, 'open'])
    expect([pickPlace.columns, pickPlace.pageSize, pickPlace.row]).toEqual([['code', 'name'], 2, 'select'])
  })

  it('stops at definition time on a wrong name, operator or page size', () => {
    const bad = (spec: object) => () => definePlacement(list, { id: 't.bad', ...spec })
    expect(bad({ columns: ['nope'] })).toThrow('view.prop_unknown')
    expect(bad({ columns: [] })).toThrow('view.columns_empty')
    expect(bad({ pageSize: 3 })).toThrow('view.page_size')
    expect(bad({ fixedParams: { code: { op: '=' } } })).toThrow('view.fixed_not_filterable')
    expect(bad({ fixedParams: { active: { op: '!=' } } })).toThrow('view.fixed_op')
    expect(() => defineList(ITEM, server, { columns: ['nope'] })).toThrow('view.field_unknown')
  })

  it('a missing or undeclared fixed value is an error, never a wider list', () => {
    expect(fixedFilter(panelPlace, { active: true })).toEqual(['active:=:true'])
    expect(() => fixedFilter(panelPlace, {})).toThrow('view.fixed_missing')
    expect(() => fixedFilter(panelPlace, undefined)).toThrow('view.fixed_missing')
    expect(() => fixedFilter(pagePlace, { active: true })).toThrow('view.fixed_undeclared')
  })
})

describe('one definition in three places', () => {
  it('the page links its rows; the panel shows fewer columns and only the fixed rows', async () => {
    await show(<><ListView placement={pagePlace} label="Page" /><ListView placement={panelPlace} fixed={{ active: true }} label="Panel" /></>)
    const [page] = lists('t.page')
    const [panel] = lists('t.panel')
    expect(rowsOf(page)).toEqual(['A1', 'A2', 'A3', 'A4'])
    expect(page.querySelector('tbody a')?.getAttribute('href')).toBe('/items/a1')
    expect([page.querySelectorAll('th').length, panel.querySelectorAll('th').length]).toEqual([3, 1])
    expect(rowsOf(panel)).toEqual(['A1', 'A2'])
    expect(server.mock.calls.map(([q]) => q!.filter ?? null)).toEqual([null, ['active:=:true']])
  })

  it('two instances of one placement with the same fixed values keep their own search, sort and page', async () => {
    await show(<><ListView placement={panelPlace} fixed={{ active: true }} label="One" />
      <ListView placement={panelPlace} fixed={{ active: true }} label="Two" /></>)
    const [one, two] = lists('t.panel')
    expect([rowsOf(one), rowsOf(two)]).toEqual([['A1', 'A2'], ['A1', 'A2']])
    await click(button(one, 'Next'))
    expect([rowsOf(one), rowsOf(two)]).toEqual([['A3', 'A4'], ['A1', 'A2']])
    await search(two, 'A5')
    expect([rowsOf(one), rowsOf(two)]).toEqual([['A3', 'A4'], ['A5']])
    await click(one.querySelector('th')!)                       // code: ascending → descending, back to page 1
    expect([rowsOf(one), rowsOf(two)]).toEqual([['A5', 'A4'], ['A5']])
  })

  it('a list that could not be loaded does not say that it is empty', async () => {
    await show(<ListView placement={pagePlace} label="Good" />)
    expect(lists('t.page')[0].textContent).toContain('A1')
    server.mockRejectedValueOnce(new Error('down'))
    await show(<ListView key="again" placement={pagePlace} label="Bad" />)
    const [bad] = lists('t.page')
    expect(bad.textContent).toContain('Failed')
    expect(bad.textContent).not.toContain('Empty')
    expect(bad.querySelector('[role="grid"], .pager')).toBeNull()
    await click(button(bad, 'Refresh'))
    expect(rowsOf(bad)).toContain('A1')
    expect(bad.textContent).not.toContain('Failed')
  })

  it('a number column lines up at the end from its kind alone, and every cell carries its column name for the phone card', async () => {
    await show(<ListView placement={numberPlace} label="Numbers" />)
    const ends = [...document.querySelectorAll('.align-end')].map((e) => e.getAttribute('role'))
    expect(ends.filter((r) => r === 'columnheader')).toHaveLength(1)
    expect(ends.filter((r) => r === 'gridcell')).toHaveLength(4)
    const row = document.querySelector('tbody [role="row"]')!
    const heads = [...document.querySelectorAll('[role="columnheader"]')].map((h) => h.textContent!.replace(/ [▲▼]$/, ''))
    expect([...row.children].map((c) => c.getAttribute('data-label'))).toEqual(heads)
  })

  it('a required picker says so and cannot be cleared; a disabled one cannot be opened or cleared', async () => {
    const value = { id: 'a1', label: 'Alpha 1' }
    await show(<>
      <RefPicker placement={pickPlace} fixed={{ active: true }} label="Free" value={value} onChange={() => {}} />
      <RefPicker placement={pickPlace} fixed={{ active: true }} label="Must" value={value} onChange={() => {}} isRequired />
      <RefPicker placement={pickPlace} fixed={{ active: true }} label="Locked" value={value} onChange={() => {}} isDisabled />
    </>)
    const [free, must, locked] = [...document.querySelectorAll('.ref-picker')].map((g) => ({
      text: g.querySelector('.field-label')!.textContent, buttons: [...g.querySelectorAll('button')].map((b) => b.disabled) }))
    expect(free).toEqual({ text: 'Free', buttons: [false, false] })
    expect(must).toEqual({ text: 'Must * Required', buttons: [false] })
    expect(locked).toEqual({ text: 'Locked', buttons: [true] })
  })

  it('a required field is marked for the eye and for screen readers; a disabled one takes no input', async () => {
    await show(<>
      <TextField name="a" label="Free" value="" onChange={() => {}} />
      <TextField name="b" label="Must" value="" onChange={() => {}} isRequired />
      <TextField name="c" label="Locked" value="x" onChange={() => {}} isDisabled />
    </>)
    const seen = [...document.querySelectorAll('.field')].map((f) => {
      const input = f.querySelector('input')!
      return [f.querySelector('label')!.textContent, input.getAttribute('aria-required'), input.disabled]
    })
    expect(seen).toEqual([['Free', null, false], ['Must *', 'true', false], ['Locked', null, true]])
  })

  it('the page buttons of two lists on one screen have different names', async () => {
    await show(<><ListView placement={pagePlace} label="First" /><ListView placement={pagePlace} label="Second" /></>)
    const names = [...document.querySelectorAll('.pager')].map((n) => n.getAttribute('aria-label'))
    expect(names).toEqual(['First: Pages', 'Second: Pages'])
  })

  it('another fixed value is another list: no page, search or row of the previous one carries over', async () => {
    let set!: (v: boolean) => void
    function Parent() {
      const [active, setActive] = useState(true)
      set = setActive
      return <ListView placement={panelPlace} fixed={{ active }} label="Panel" />
    }
    await show(<Parent />)
    await click(button(lists('t.panel')[0], 'Next'))
    expect(rowsOf(lists('t.panel')[0])).toEqual(['A3', 'A4'])
    let answer!: () => void
    server.mockImplementationOnce(async () => {
      await new Promise<void>((r) => { answer = r })
      return { items: [ITEMS[5]], totalCount: 1 }
    })
    await act(async () => set(false))
    await settle()
    expect(rowsOf(lists('t.panel')[0])).toEqual(['Loading'])    // the empty state: the active rows are gone already
    await act(async () => answer())
    await settle()
    expect(rowsOf(lists('t.panel')[0])).toEqual(['B1'])
    expect(server.mock.lastCall![0]).toMatchObject({ page: 1, filter: ['active:=:false'] })
  })
})

describe('pickers', () => {
  function Two({ log }: { log: (which: string, v: RefValue | null) => void }) {
    const [a, setA] = useState<RefValue | null>(null)
    const [b, setB] = useState<RefValue | null>(null)
    return <>
      <RefPicker placement={pickPlace} fixed={{ active: true }} label="Left" value={a} onChange={(v) => { setA(v); log('left', v) }} />
      <RefPicker placement={pickPlace} fixed={{ active: true }} label="Right" value={b} onChange={(v) => { setB(v); log('right', v) }} />
    </>
  }
  const shown = () => [...box.querySelectorAll('.ref-picker-value')].map((e) => e.textContent)

  it('two pickers open at the same time keep their own search, page and choice', async () => {
    const log = vi.fn()
    await show(<Two log={log} />)
    const [openLeft, openRight] = [button(box, 'Choose', 0), button(box, 'Choose', 1)]
    await click(openLeft)
    await click(openRight)
    const [left, right] = lists('t.pick')
    expect([rowsOf(left), rowsOf(right)]).toEqual([['A1', 'A2'], ['A1', 'A2']])
    await search(left, 'A5')
    await click(button(right, 'Next'))
    expect([rowsOf(left), rowsOf(right)]).toEqual([['A5'], ['A3', 'A4']])
    await click(row(right, 'A4'))
    expect(log.mock.calls).toEqual([['right', { id: 'a4', label: 'Alpha 4' }]])
    expect(lists('t.pick').map(rowsOf)).toEqual([['A5']])        // only the right dialog closed; the left search stands
    await click(row(lists('t.pick')[0], 'A5'))
    expect(log.mock.calls[1]).toEqual(['left', { id: 'a5', label: 'Alpha 5' }])
    expect([shown(), lists('t.pick').length]).toEqual([['Alpha 5', 'Alpha 4'], 0])
  })

  it('a reopened picker starts fresh, marks the chosen row, and choosing it again keeps it', async () => {
    const log = vi.fn()
    await show(<Two log={log} />)
    await click(button(box, 'Choose'))
    await search(lists('t.pick')[0], 'A2')
    await click(row(lists('t.pick')[0], 'A2'))
    await click(button(box, 'Choose'))
    const dialog = lists('t.pick')[0]
    expect(rowsOf(dialog)).toEqual(['A1', 'A2'])                 // the search did not survive the close
    expect([row(dialog, 'A1'), row(dialog, 'A2')].map((r) => r.getAttribute('aria-selected'))).toEqual(['false', 'true'])
    await click(row(dialog, 'A2'))
    expect([log.mock.lastCall, shown()[0], lists('t.pick').length]).toEqual([['left', { id: 'a2', label: 'Alpha 2' }], 'Alpha 2', 0])
  })

  it('cancel changes nothing, clear empties the value, and rows in a picker are not links', async () => {
    const log = vi.fn()
    await show(<Two log={log} />)
    await click(button(box, 'Choose'))
    expect(lists('t.pick')[0].querySelectorAll('tbody a').length).toBe(0)
    await click(button(document, 'Cancel'))
    expect([log.mock.calls.length, lists('t.pick').length]).toEqual([0, 0])
    await click(button(box, 'Choose'))
    await click(row(lists('t.pick')[0], 'A1'))
    await click(button(box, 'Clear'))
    expect([log.mock.lastCall, shown()[0]]).toEqual([['left', null], 'None'])
  })

  it('searching in a picker does not submit the form around it', async () => {
    const submit = vi.fn((e: { preventDefault(): void }) => e.preventDefault())
    await show(<form onSubmit={submit}><Two log={() => {}} /></form>)
    await click(button(box, 'Choose'))
    await search(lists('t.pick')[0], 'A3')
    await click(row(lists('t.pick')[0], 'A3'))
    expect([shown()[0], submit.mock.calls.length]).toEqual(['Alpha 3', 0])
  })

  it('a placement is used for what it says: an "open" placement in a picker is refused', async () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    await expect(show(<PickerDialog placement={pagePlace} title="x" isOpen onOpenChange={() => {}} onPick={() => {}} />))
      .rejects.toThrow('view.row_use')
    quiet.mockRestore()
  })
})
