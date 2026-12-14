// What a second module adds to a list it does not own: where it may go, who sees it, and how its data is read.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { FieldMeta, ResourceDef } from '../defs/types'
import { defineForm, RecordForm } from '../form/RecordForm'
import { MessagesProvider } from '../i18n/messages'
import type { ListQuery } from '../transport/send'
import { defineListExtension, extendPlacement, type AddedColumn, type RowActionProps } from './extension'
import { ListView } from './ListView'
import { defineList, definePlacement } from './placement'
import { defineRelation, useRelated } from './relation'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const held = new Set<string>()
vi.mock('../session/session', () => ({ useHolds: () => (p: string | null) => p === null || held.has(p) }))

const field = (name: string, over: Partial<FieldMeta> = {}): FieldMeta => ({ name, kind: 'TEXT', role: null, labelKey: `t.${name}`,
  required: false, nullable: false, maxLength: null, precision: null, ref: null, enum: null, list: null, ops: [], form: null,
  writable: { create: false, update: false }, system: false, sensitivity: 'NORMAL', maskable: false, reveal: null, ...over })
const resource = <T,>(key: string, fields: Record<string, FieldMeta>, filter: string[], pageSizes: number[]): ResourceDef<T> => ({
  key, kind: 'MASTER', keySpec: { type: 'uuid', wire: 'string' }, label: 'l', labelPlural: 'ls', titleField: null,
  permissions: { read: `${key}.read`, write: `${key}.manage`, delete: null }, operations: {}, actions: [], parts: [], fields,
  inputs: { create: { itemId: { required: true }, text: { required: false } }, update: { text: { required: false } } },
  source: { sort: [], filter, search: false, defaultSort: [], limits: { pageSizes, defaultPageSize: pageSizes[0], maxPageSize: pageSizes.at(-1)!, maxOffset: 9999 } } })

interface Item { readonly id: string; readonly code: string; readonly name: string }
interface Note { readonly id: string; readonly itemId: string; readonly text: string; readonly version: number }
const ITEM = resource<Item>('base.item', { code: field('code'), name: field('name') }, [], [60])
const NOTE = resource<Note>('extra.note', { itemId: field('itemId', { kind: 'REF', ops: ['in'] }),
  text: field('text', { nullable: true, form: { on: ['create', 'update'] } }) }, ['itemId'], [25, 50])

const ITEMS: readonly Item[] = Array.from({ length: 60 }, (_, i) => ({ id: `i${i + 1}`, code: `C${i + 1}`, name: `Item ${i + 1}` }))
let notes: Note[]
const fetchNotes = vi.fn(async (query: ListQuery = {}) => {
  const ids = JSON.parse(query.filter![0].replace('itemId:in:', '')) as string[]
  if (ids.length > query.size!) throw new Error('page too small for its keys')
  const items = notes.filter((n) => ids.includes(n.itemId))
  return { items, totalCount: items.length }
})
const api = {
  create: async (b: { itemId: string; text: string }) => { const n = { id: `n-${b.itemId}`, version: 1, ...b }; notes.push(n); return n },
  update: async (id: string, b: { version: number; text?: string }) => {
    notes = notes.map((n) => (n.id === id ? { ...n, text: b.text ?? n.text, version: n.version + 1 } : n))
    return notes.find((n) => n.id === id)!
  },
}

const list = defineList(ITEM, async () => ({ items: ITEMS, totalCount: 60 }), { columns: ['code', 'name'] })
const page = definePlacement(list, { id: 'base.page' })
const relation = defineRelation(NOTE, fetchNotes, { by: 'itemId' })
const form = defineForm(NOTE, api, { fields: ['text'] })
function Edit({ row, close }: RowActionProps<Item>) {
  const note = useRelated(relation, row.id)
  if (note.isPending) return <p>wait</p>
  return note.data ? <RecordForm form={form} mode="update" record={note.data} onSaved={close} />
    : <RecordForm form={form} mode="create" fixed={{ itemId: row.id }} onSaved={close} />
}
const column = (name: `extra.${string}`): AddedColumn & { name: `extra.${string}` } =>
  ({ name, label: 'x.note', permission: 'extra.note.read', related: relation, show: 'text' })
const ext = defineListExtension(ITEM, { module: 'extra', columns: (l) => l.addAfter('code', column('extra.text')),
  actions: [{ name: 'extra.edit', label: 'x.edit', permission: 'extra.note.manage', content: Edit }] })
const names = (p: { order: readonly (string | AddedColumn)[] }) => p.order.map((c) => (typeof c === 'string' ? c : c.name))

describe('placing what a module adds', () => {
  it('goes next to its anchor and leaves the base placement as it was', () => {
    const extended = extendPlacement(page, [ext])
    expect(names(extended)).toEqual(['code', 'extra.text', 'name'])
    expect([extended.id, extended.problems, names(page), page.actions]).toEqual(['base.page', [], ['code', 'name'], []])
    const before = defineListExtension(ITEM, { module: 'extra', columns: (l) => { l.addBefore('name', column('extra.b')); l.add(column('extra.z')); l.addBefore('code', column('extra.a')) } })
    // never in front of the first column, which names the row
    expect(names(extendPlacement(page, [before]))).toEqual(['code', 'extra.a', 'extra.b', 'name', 'extra.z'])
  })

  it('an anchor that is gone does not stop the app: the column goes last and the problem is reported', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const lost = defineListExtension(ITEM, { module: 'extra', columns: (l) => l.addAfter('other.gone', column('extra.text')) })
    const p = extendPlacement(page, [lost])
    expect(names(p)).toEqual(['code', 'name', 'extra.text'])
    expect(p.problems).toHaveLength(1)
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('view.prop_unknown: base.page extra.text'))
    warn.mockRestore()
  })

  it('refuses a name outside the module, a taken name, a wrong list, an unknown field and a relation without "in"', () => {
    const bad = (name: string) => defineListExtension(ITEM, { module: 'extra', columns: (l) => l.add(column(name as 'extra.x')) })
    expect(() => extendPlacement(page, [bad('text')])).toThrow('extension.name_prefix')
    expect(() => extendPlacement(page, [ext, ext])).toThrow('extension.name_taken')
    expect(() => extendPlacement(page, [defineListExtension(NOTE, { module: 'extra' }) as never])).toThrow('extension.resource')
    expect(() => extendPlacement(page, [defineListExtension(ITEM, { module: 'extra', columns: (l) => l.add({ ...column('extra.q'), show: 'nope' }) })])).toThrow('view.field_unknown')
    expect(() => defineRelation(NOTE, fetchNotes, { by: 'text' })).toThrow('view.related_not_filterable')
  })
})

describe('on the screen', () => {
  let root: Root
  let box: HTMLElement
  beforeEach(() => {
    notes = [{ id: 'n1', itemId: 'i2', text: 'fragile', version: 1 }, { id: 'n2', itemId: 'i55', text: 'late', version: 1 }]
    fetchNotes.mockClear()
    held.clear()
    held.add('extra.note.read').add('extra.note.manage')
    box = document.body.appendChild(document.createElement('div'))
    root = createRoot(box)
  })
  afterEach(async () => { await act(async () => root.unmount()); box.remove() })
  const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  const show = async (node: ReactNode) => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    await act(async () => root.render(<QueryClientProvider client={qc}><MessagesProvider messages={{}}>{node}</MessagesProvider></QueryClientProvider>))
    await settle()
  }
  const heads = () => [...document.querySelectorAll('[role="columnheader"]')].map((h) => h.textContent)
  const note = (row: number) => document.querySelectorAll('tbody [role="row"]')[row - 1].querySelector('[data-label="Note"]')?.textContent
  const button = (label: string) => document.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)
  const click = async (b: Element) => { await act(async () => { (b as HTMLElement).click() }); await settle() }
  const submit = () => document.querySelector('[role="dialog"] button[type="submit"]')!
  const type = async (value: string) => {
    const input = document.querySelector<HTMLInputElement>('[role="dialog"] input')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
  }
  const extended = extendPlacement(page, [ext])

  it('shows the column in its place, from one request per 50 rows and none per row', async () => {
    await show(<ListView placement={extended} label="Items" />)
    expect(heads()).toEqual(['Code', 'Note', 'Name', 'Actions'])
    expect([note(1), note(2), note(55)]).toEqual(['', 'fragile', 'late'])
    expect(fetchNotes).toHaveBeenCalledTimes(2)
    expect(document.querySelector('[data-label="Note"]')!.closest('table')!.querySelectorAll('[data-allows-sorting]')).toHaveLength(0)
  })

  it('without the permission there is no column, no button and no request', async () => {
    held.clear()
    await show(<ListView placement={extended} label="Items" />)
    expect(heads()).toEqual(['Code', 'Name'])
    expect(fetchNotes).not.toHaveBeenCalled()
  })

  it('a reader sees the column without the button', async () => {
    held.delete('extra.note.manage')
    await show(<ListView placement={extended} label="Items" />)
    expect(heads()).toEqual(['Code', 'Note', 'Name'])
  })

  it('when the other module fails, the list stays and only its column says so; Refresh asks again', async () => {
    fetchNotes.mockRejectedValueOnce(new Error('down'))
    await show(<ListView placement={extended} label="Items" />)
    expect([note(1), note(2)]).toEqual(['Unavailable', 'Unavailable'])
    expect(document.querySelectorAll('tbody [role="row"]')).toHaveLength(60)
    await click([...document.querySelectorAll('button')].find((b) => b.textContent === 'Refresh')!)
    expect(note(2)).toBe('fragile')
  })

  it('two records for one row are an error, never one of them shown as the only one', async () => {
    notes.push({ id: 'n3', itemId: 'i2', text: 'second', version: 1 })
    await show(<ListView placement={extended} label="Items" />)
    expect(note(2)).toBe('Unavailable')
  })

  it('the button creates with the row\'s key or edits the existing record, and the column follows', async () => {
    await show(<ListView placement={extended} label="Items" />)
    await click(button('Edit: C1')!)
    await type('new one')
    await click(submit())
    expect(notes.find((n) => n.itemId === 'i1')).toMatchObject({ text: 'new one', version: 1 })
    expect([document.querySelector('[role="dialog"]'), note(1)]).toEqual([null, 'new one'])
    await click(button('Edit: C2')!)
    expect(document.querySelector<HTMLInputElement>('[role="dialog"] input')!.value).toBe('fragile')
    await type('robust')
    await click(submit())
    expect(notes.find((n) => n.itemId === 'i2')).toMatchObject({ id: 'n1', text: 'robust', version: 2 })
    expect(note(2)).toBe('robust')
  })

  it('a picker shows the added column but no buttons: there a row is chosen', async () => {
    const pick = extendPlacement(definePlacement(list, { id: 'base.pick', row: 'select' }), [ext])
    await show(<ListView placement={pick} label="Items" onSelect={() => {}} />)
    expect(heads()).toEqual(['Code', 'Note', 'Name'])
  })

  it('a form\'s fixed members must be create members the user does not see', async () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    for (const fixed of [{ nope: 1 }, { text: 'x' }]) {
      await expect(show(<RecordForm form={form} mode="create" fixed={fixed} onSaved={() => {}} />)).rejects.toThrow('form.fixed_unknown')
    }
    spy.mockRestore()
  })
})
