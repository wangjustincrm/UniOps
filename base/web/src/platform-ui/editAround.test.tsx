import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, MasterDetailForm, PermissionProvider, SchemaForm, ViewsProvider, textColumn, type FieldSpec, type ListMeta } from './index'
import { keptFields, mayHaveChanged, micros } from './patterns/withheldChange'
import type { AuditEntry, ResourceClient } from './resource/ResourceClient'

// Typed input when the record moves under it: a version that changed none of the fields the form edits is taken around what
// was typed; any other, and any that may hide a change from the person, is said and theirs to take. The server still refuses
// a save on a version that is not the record's (the fake below does, as the real one).
interface Rec { id: number; name: string; city: string; email: string; phone?: string; status: string; version: number; updated_at: string | null; created_at: string }
const NOTICE = 'Someone else saved this record meanwhile'
const T = (n: number) => `2026-12-21T10:00:0${n}.000100Z`
const entry = (n: number, user_name: string, after: Record<string, unknown>, more: Partial<AuditEntry> = {}): AuditEntry =>
  ({ id: n, at: `2026-12-21T10:00:0${n}.000400Z`, user_name, action: 'update', before: {}, after, reason: null, ...more })

/** A contacts-like list whose record others can change; `hides`: what is kept from this person. */
function page(access: ListMeta['field_access'] = undefined, more: { historyFails?: boolean } = {}) {
  let rec: Rec = { id: 1, name: 'Ada', city: 'Toronto', email: 'ada@example.com', status: 'lead', version: 1, updated_at: T(1), created_at: T(0) }
  let past = [entry(1, 'Someone', { city: 'Toronto' })]
  const sent: { data: unknown; version?: number }[] = []
  const history = vi.fn(async () => { if (more.historyFails) throw new Error('no'); return past })
  const client = {
    basePath: '/around', exportPath: () => '', history,
    list: async () => ({ items: [rec], total: 1 }), get: async () => rec,
    meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], field_access: access, views: [{ key: 'all', name: 'All', state: { version: 1 } }],
      capabilities: { export: null, suggest: false, history: true, actions: [] } }),
    update: vi.fn(async (_id: number, data: Partial<Rec>, version?: number) => {
      sent.push({ data, version })
      if (version !== rec.version) throw Object.assign(new Error('stale'), { body: { error: { code: 'entity.stale', message: 'this record was changed by someone else', details: {} } } })
      rec = { ...rec, ...data, version: rec.version + 1, updated_at: T(rec.version + 1) }
      return rec
    }),
  } as unknown as ResourceClient<Rec, Rec, Rec>
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const schema = z.object({ name: z.string(), city: z.string(), email: z.string(), phone: z.string() })
  const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }, { name: 'city', label: 'City' }, { name: 'email', label: 'Email' }, { name: 'phone', label: 'Phone' }]
  render(<QueryClientProvider client={qc}><ViewsProvider client={{ list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() } as never}><PermissionProvider can={() => true}>
    <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={[{ accessorKey: 'name', header: 'Name' }]} writePermission="w" createSchema={schema} updateSchema={schema}
      fields={fields} emptyValues={{}} toFormValues={(r) => ({ ...r, phone: r.phone ?? '' })} />
  </PermissionProvider></ViewsProvider></QueryClientProvider>)
  return {
    sent, history,
    /** Someone changes it (their audit entry with it), and the page reads again. */
    move: async (by: string, change: Partial<Rec>, seen: Partial<AuditEntry> = {}) => {
      const v = rec.version + 1
      rec = { ...rec, ...change, version: v, updated_at: T(v) }
      past = [entry(v, by, { ...change }, seen), ...past]
      await act(async () => { await qc.invalidateQueries() })
    },
    /** The same, not yet read by the page. */
    moveUnseen: (by: string, change: Partial<Rec>) => {
      const v = rec.version + 1
      rec = { ...rec, ...change, version: v, updated_at: T(v) }; past = [entry(v, by, { ...change }), ...past]
    },
  }
}
const sheet = async () => { fireEvent.click(await screen.findByText('Ada')); return screen.findByRole('dialog') }
const box = (s: HTMLElement, name: string) => within(s).getByRole('textbox', { name })
const type = (s: HTMLElement, name: string, value: string) => fireEvent.change(box(s, name), { target: { value } })
const save = (s: HTMLElement) => fireEvent.click(within(s).getByRole('button', { name: 'Save' }))
const calm = () => act(() => new Promise((r) => setTimeout(r, 40)))

describe('a newer version that changed none of the fields the form edits', () => {
  it.each(['Me', 'Somebody else'])("%s took a step (its status only): what was typed stays, Save sends the new version and only what was typed", async (who) => {
    const p = page(), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move(who, { status: 'active' })
    await calm()
    expect(within(s).queryByText(NOTICE)).toBeNull()
    expect(box(s, 'City')).toHaveValue('Ottawa')
    expect(box(s, 'Name')).toHaveValue('Ada')
    save(s)
    await waitFor(() => expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 2 }]))
    expect(p.history).not.toHaveBeenCalled()  // nothing is kept from this person: nothing to ask
  })
  it('several steps, one after the other', async () => {
    const p = page(), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Me', { status: 'active' }); await p.move('Me', { status: 'archived' }); await calm()
    save(s)
    await waitFor(() => expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 3 }]))
  })
  it('found only by the refused save: nothing is saved by itself; it says so, and the next Save goes', async () => {
    const p = page(), s = await sheet()
    type(s, 'City', 'Ottawa')
    p.moveUnseen('Somebody else', { status: 'active' })
    save(s)
    expect(await within(s).findByText(/none of the fields here.*save again/)).toBeInTheDocument()
    expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 1 }])   // refused, and not sent again on its own
    expect(within(s).queryByText(/changed by someone else/)).toBeNull()
    save(s)
    await waitFor(() => expect(p.sent.at(-1)).toEqual({ data: { city: 'Ottawa' }, version: 2 }))
    await waitFor(() => expect(within(s).queryByText(/save again/)).toBeNull())
  })
  it('a field they only read here changed: taken, and it shows the new value', async () => {
    const p = page({ email: { level: 'read_only', reason: 'r' } }), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Somebody else', { email: 'new@example.com' })
    expect(await within(s).findByText('new@example.com')).toBeInTheDocument()
    expect(within(s).queryByText(NOTICE)).toBeNull()
    expect(box(s, 'City')).toHaveValue('Ottawa')
  })
})

describe('a newer version that did, or may have', () => {
  it.each([['the same field', { city: 'Montreal' }, 'City'], ['another field of the form', { name: 'Ada B' }, 'Name'],
    ['a step with it', { status: 'active', name: 'Ada B' }, 'Name']])('%s: said by name, kept, and the save still refused', async (_what, change, label) => {
    const p = page(), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Somebody else', change)
    expect(await within(s).findByText(NOTICE)).toBeInTheDocument()
    expect(within(s).getByText(`Changed: ${label}.`)).toBeInTheDocument()
    expect(box(s, 'City')).toHaveValue('Ottawa')
    save(s)
    await waitFor(() => expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 1 }]))
    await calm()
    expect(within(s).getByText(NOTICE)).toBeInTheDocument()
  })
  const HIDDEN = { phone: { level: 'hidden' as const, reason: null } }, MASKED = { phone: { level: 'masked' as const, reason: 'r' } }
  it('a hidden field counts as changed, and is not named', async () => {
    const p = page(HIDDEN), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Somebody else', { status: 'active' }, { withheld: 1 })
    expect(await within(s).findByText(NOTICE)).toBeInTheDocument()
    expect(within(s).getByText(/something else in the record changed/)).toBeInTheDocument()
    expect(s).not.toHaveTextContent('Phone')
    save(s)
    await waitFor(() => expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 1 }]))
  })
  it('a masked one too, by its name in the history', async () => {
    const p = page(MASKED), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Somebody else', { status: 'active' }, { after: { phone: '•••' } })
    expect(await within(s).findByText(NOTICE)).toBeInTheDocument()
  })
  it.each([['hidden', HIDDEN], ['masked', MASKED]])('with a %s field, a step alone is taken: the history shows it was only that', async (_l, access) => {
    const p = page(access), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Me', { status: 'active' })
    await calm()
    expect(p.history).toHaveBeenCalled()
    expect(within(s).queryByText(NOTICE)).toBeNull()
    save(s)
    await waitFor(() => expect(p.sent).toEqual([{ data: { city: 'Ottawa' }, version: 2 }]))
  })
  it('the history cannot be read: not known, so said', async () => {
    const p = page(HIDDEN, { historyFails: true }), s = await sheet()
    type(s, 'City', 'Ottawa')
    await p.move('Me', { status: 'active' })
    expect(await within(s).findByText(NOTICE)).toBeInTheDocument()
  })
})

describe('mayHaveChanged', () => {
  const kept = new Set(['phone'])
  const own = entry(1, 'a', {}, { withheld: 1 }), step = entry(2, 'a', { status: 'x' }), hid = entry(2, 'a', {}, { withheld: 1 })
  it('looks after the seen version only; what it cannot place counts', () => {
    expect(mayHaveChanged([step, own], T(1), 1, kept)).toBe(false)      // the seen version's own entry is before it
    expect(mayHaveChanged([hid, own], T(1), 1, kept)).toBe(true)
    expect(mayHaveChanged([entry(2, 'a', { phone: '•••' })], T(1), 1, kept)).toBe(true)
    expect(mayHaveChanged([step], T(1), 2, kept)).toBe(true)            // two versions, one entry
    expect(mayHaveChanged([], T(1), 1, kept)).toBe(true)
  })
  it('a version without an audit row of its own (a part moved it, or touch) is not known, whichever it is', () => {
    const later = { ...step, id: 3, at: '2026-12-21T10:00:03.000400Z' }
    expect(mayHaveChanged([later, own], T(1), 2, kept)).toBe(true)     // the seen one's entry, and one of the two since
    expect(mayHaveChanged([step], T(1), 1, kept)).toBe(true)           // the seen version has none: nothing to place by
    expect(mayHaveChanged([later, step, own], T(1), 2, kept)).toBe(false)
  })
  it('an older entry of the same millisecond is not taken for the seen version\'s own', () => {
    const older = entry(0, 'a', {}, { at: '2026-12-21T10:00:01.000050Z' })   // a flush before the seen one, 50 µs before
    expect(mayHaveChanged([step, older], T(1), 1, kept)).toBe(true)
    expect(micros('2026-12-21T10:00:01.000050Z') < micros(T(1))).toBe(true)
    expect(micros('2026-12-21T10:00:01Z')).toBe(Date.parse('2026-12-21T10:00:01Z') * 1000)
  })
  it('keptFields: hidden, masked and sensitive; read-only is seen whole', () => {
    const l = (level: 'hidden' | 'masked' | 'read_only') => ({ level, reason: null })
    expect([...keptFields({ a: l('hidden'), b: l('masked'), c: l('read_only') }, { sensitive: [{ path: 'ship_to.phone', kind: 'phone', revealable: true }] } as ListMeta)]).toEqual(['a', 'b', 'ship_to'])
  })
})

describe('the forms on their own', () => {
  const schema = z.object({ name: z.string(), on: z.boolean(), tags: z.array(z.string()) })
  const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }, { name: 'on', label: 'On', type: 'checkbox' }, { name: 'tags', label: 'Tags', type: 'days', options: [{ value: 'a', label: 'A' }, { value: 'b', label: 'B' }] }]
  it('not told what is kept from the person: a newer version is never taken over typed input', async () => {
    const ui = (v: number) => <SchemaForm schema={z.object({ name: z.string() })} fields={[fields[0]]} version={v} defaultValues={{ name: 'Old' }} onSubmit={vi.fn()} />
    const { rerender } = render(ui(1))
    fireEvent.change(screen.getByRole('textbox', { name: 'Name' }), { target: { value: 'Mine' } })
    rerender(ui(2))
    expect(await screen.findByText(NOTICE)).toBeInTheDocument()
  })
  it('a ticked box and an emptied list are typed input too', async () => {
    const onSubmit = vi.fn(async () => ({ version: 3 }))
    const ui = (v: number) => <SchemaForm schema={schema} fields={fields} version={v} withheldSince={async () => false} changesOnly
      defaultValues={{ name: 'Old', on: false, tags: ['a'] }} onSubmit={onSubmit} />
    const { rerender } = render(ui(1))
    fireEvent.click(screen.getByRole('checkbox', { name: 'On' })); fireEvent.click(screen.getByRole('button', { name: 'A' }))
    rerender(ui(2)); await calm()
    expect(screen.queryByText(NOTICE)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ on: true, tags: [] }, { version: 2 }))
  })
  type L = { item: string }
  const lined = (v: number, items: string[], onSubmit: () => Promise<unknown>) => (
    <MasterDetailForm<L> schema={z.object({ name: z.string() })} fields={[fields[0]]} version={v} withheldSince={async () => false} defaultValues={{ name: 'Old' }} onSubmit={onSubmit}
      lines={{ label: 'Lines', initial: items.map((item) => ({ item })), columns: [textColumn<L>('item', 'Item', { label: (_, i) => `Item ${i + 1}`, get: (l) => l.item, set: (x) => ({ item: x }) })] }} />)
  it('MasterDetailForm: typed lines stay when neither the header nor the lines changed, and are said when they did', async () => {
    const onSubmit = vi.fn(async () => undefined)
    const { rerender } = render(lined(1, ['A'], onSubmit))
    fireEvent.change(screen.getByLabelText('Item 1'), { target: { value: 'MINE' } })
    rerender(lined(2, ['A'], onSubmit)); await calm()
    expect(screen.queryByText(NOTICE)).toBeNull()
    expect(screen.getByLabelText('Item 1')).toHaveValue('MINE')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ name: 'Old' }, [{ item: 'MINE' }], { version: 2 }))
    rerender(lined(3, ['THEIRS'], onSubmit))
    expect(await screen.findByText('Changed: Lines.')).toBeInTheDocument()
  })
})
