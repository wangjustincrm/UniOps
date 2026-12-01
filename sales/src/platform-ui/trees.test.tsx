import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TreeView } from './primitives/TreeView'
import { PathCell } from './primitives/PathCell'
import { shortPath } from './primitives/pathParts'
import { TreePicker } from './patterns/TreePicker'
import { TreePage } from './patterns/TreePage'
import { filterFrom, draftFrom } from './patterns/searchDraft'
import { filterText } from './patterns/listView'
import type { FieldMeta } from './resource/listMeta'
import type { FoundNode, TreeClient, TreeNode } from './resource/treeClient'
import { chooseOption } from './testing'

// Trees in the UI (design step 3 P2): TreeView's keyboard and lazy levels, PathCell, the `under` filter's draft and
// text, TreePicker, TreePage's rules. Every refusal is paired with its admission.

const n = (id: number, parent_id: number | null, name: string, kind: string, child_count = 0, extra: Partial<TreeNode> = {}): TreeNode => (
  { id, parent_id, depth: parent_id === null ? 1 : 2, version: 1, name, kind, child_count, active: true, auto_created: false, ...extra })
const LEVELS: Record<string, TreeNode[]> = {
  root: [n(1, null, 'Retail', 'channel', 2), n(2, null, 'Online', 'channel', 0)],
  1: [n(10, 1, 'Loblaws', 'account', 0), n(11, 1, 'Sobeys', 'account', 0)],
}
const found = (node: TreeNode, path: string[]): FoundNode => ({ ...node, path: path.map((name, i) => ({ id: i, name })) })

function fakeClient(over: Partial<TreeClient> = {}): TreeClient {
  return {
    meta: vi.fn(async () => ({ kinds: { channel: [''], account: ['channel'], province: ['account'] }, kind_order: ['channel', 'account'] })),
    children: vi.fn(async (p: number | null) => LEVELS[p === null ? 'root' : String(p)] ?? []),
    search: vi.fn(async () => [found(LEVELS[1][0], ['Retail', 'Loblaws']), found(LEVELS.root[0], ['Retail'])]),
    paths: vi.fn(async (ids: number[]) => Object.fromEntries(ids.map((id) => [String(id), [{ id, name: `Node ${id}` }]]))),
    add: vi.fn(), rename: vi.fn(), move: vi.fn(), deactivate: vi.fn(), activate: vi.fn(), reviewed: vi.fn(),
    ...over,
  } as TreeClient
}
const item = (name: string) => screen.getByRole('treeitem', { name: new RegExp(name) })

describe('TreeView', () => {
  it('loads the roots, opens a level on → (once), and moves with ↓ ↑ ← Home End and a typed letter', async () => {
    const client = fakeClient()
    const onSelect = vi.fn()
    render(<TreeView aria-label="Groups" load={client.children} onSelect={onSelect} />)
    await screen.findByRole('treeitem', { name: /Retail/ })
    const retail = item('Retail')
    expect(retail).toHaveAttribute('aria-expanded', 'false')
    expect(retail).toHaveAttribute('tabindex', '0')  // the one in the tab order
    retail.focus()
    fireEvent.keyDown(retail, { key: 'ArrowRight' })
    await screen.findByRole('treeitem', { name: /Loblaws/ })
    expect(item('Retail')).toHaveAttribute('aria-expanded', 'true')
    expect(item('Loblaws')).toHaveAttribute('aria-level', '2')
    fireEvent.keyDown(item('Retail'), { key: 'ArrowDown' })
    expect(document.activeElement).toBe(item('Loblaws'))
    fireEvent.keyDown(item('Loblaws'), { key: 'End' })
    expect(document.activeElement).toBe(item('Online'))
    fireEvent.keyDown(item('Online'), { key: 'Home' })
    expect(document.activeElement).toBe(item('Retail'))
    fireEvent.keyDown(item('Retail'), { key: 's' })
    expect(document.activeElement).toBe(item('Sobeys'))
    fireEvent.keyDown(item('Sobeys'), { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(item('Retail'))  // ← on a leaf: its parent
    fireEvent.keyDown(item('Retail'), { key: 'ArrowLeft' })  // ← on an open one: closes
    expect(screen.queryByRole('treeitem', { name: /Loblaws/ })).toBeNull()
    fireEvent.keyDown(item('Retail'), { key: 'ArrowRight' })
    await screen.findByRole('treeitem', { name: /Loblaws/ })
    expect(client.children).toHaveBeenCalledTimes(2)  // the roots, then Retail's level once
    fireEvent.keyDown(item('Retail'), { key: 'Enter' })
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }))
  })

  it('a level that fails says so with Retry, and Retry loads it (the pair)', async () => {
    let fail = true
    const load = vi.fn(async () => { if (fail) throw new Error('down'); return LEVELS.root })
    render(<TreeView aria-label="Groups" load={load} />)
    const note = await screen.findByRole('treeitem', { name: "Couldn't load — Retry" })
    expect(note).toHaveAttribute('tabindex', '0')  // nothing else to reach: the tree is still in the tab order
    fail = false
    fireEvent.keyDown(note, { key: 'Enter' })
    expect(await screen.findByRole('treeitem', { name: /Retail/ })).toBeInTheDocument()
    expect(screen.queryByText(/Couldn't load/)).toBeNull()
  })

  it('an answer to an older version is dropped; the newer one is shown', async () => {
    let release: (v: TreeNode[]) => void = () => {}
    const slow = new Promise<TreeNode[]>((r) => { release = r })
    const load = vi.fn().mockReturnValueOnce(slow).mockResolvedValueOnce([n(5, null, 'Newer', 'channel')])
    const { rerender } = render(<TreeView aria-label="Groups" load={load} version={1} />)
    rerender(<TreeView aria-label="Groups" load={load} version={2} />)
    await screen.findByRole('treeitem', { name: /Newer/ })
    await act(async () => { release([n(4, null, 'Older', 'channel')]) })
    expect(screen.queryByRole('treeitem', { name: /Older/ })).toBeNull()
    expect(item('Newer')).toBeInTheDocument()
  })

  it('an open level still loading is said under its node, which stays expanded', async () => {
    const load = vi.fn((p: number | null) => (p === null ? Promise.resolve(LEVELS.root) : new Promise<TreeNode[]>(() => {})))
    render(<TreeView aria-label="Groups" load={load} />)
    const retail = await screen.findByRole('treeitem', { name: /Retail/ })
    fireEvent.keyDown(retail, { key: 'ArrowRight' })
    expect(item('Retail')).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('treeitem', { name: 'Loading…' })).toHaveAttribute('aria-level', '2')
  })
})

describe('TreeView: a failed level under a node', () => {
  it('its Retry row is reached by ↓ and ← goes back to the node; Enter loads it', async () => {
    let fail = true
    const load = vi.fn(async (p: number | null) => { if (p !== null && fail) throw new Error('down'); return LEVELS[p === null ? 'root' : String(p)] ?? [] })
    render(<TreeView aria-label="Groups" load={load} />)
    const retail = await screen.findByRole('treeitem', { name: /Retail/ })
    retail.focus()
    fireEvent.keyDown(retail, { key: 'ArrowRight' })
    const note = await screen.findByRole('treeitem', { name: "Couldn't load — Retry" })
    fireEvent.keyDown(item('Retail'), { key: 'ArrowDown' })
    expect(document.activeElement).toBe(note)
    fireEvent.keyDown(note, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(item('Retail'))
    fail = false
    fireEvent.keyDown(note, { key: 'Enter' })
    expect(await screen.findByRole('treeitem', { name: /Loblaws/ })).toBeInTheDocument()
  })
})

describe('TreeView focus', () => {
  it('a chosen node that is not shown (under a closed parent, or gone) leaves the first row in the tab order; a shown one is it (the pair)', async () => {
    const client = fakeClient()
    const { rerender } = render(<TreeView aria-label="Groups" load={client.children} selected={10} />)  // Loblaws: under Retail, closed
    await screen.findByRole('treeitem', { name: /Retail/ })
    expect(item('Retail')).toHaveAttribute('tabindex', '0')
    rerender(<TreeView aria-label="Groups" load={client.children} selected={2} />)  // Online: shown
    expect(item('Online')).toHaveAttribute('tabindex', '0')
    expect(item('Retail')).toHaveAttribute('tabindex', '-1')
  })
})

describe('PathCell', () => {
  it('shortens a long path in the middle, the whole of it in its title; a hidden part is "…"', () => {
    expect(shortPath(['A', 'B', 'C'])).toEqual(['A', 'B', 'C'])
    expect(shortPath(['Retail', 'Loblaws', 'Ontario', 'Pickering', 'DC'])).toEqual(['Retail', '…', 'Pickering', 'DC'])
    render(<PathCell value="Retail › Loblaws › Ontario › Pickering › DC" />)
    expect(screen.getByTitle('Retail › Loblaws › Ontario › Pickering › DC')).toHaveTextContent('Retail›…›Pickering›DC')
    render(<PathCell value={['Retail', null, 'DC']} />)
    expect(screen.getByTitle('Retail › … › DC')).toBeInTheDocument()
  })
})

describe('the under filter', () => {
  const field: FieldMeta = { name: 'customer_group', label: 'Customer group', type: 'tree', enum_values: [], filterable: true,
    sortable: true, groupable: false, operators: ['under', 'is_null', 'not_null'], tree: 'shop.region' }
  it('keeps the chosen names in its label, and without them says the ids', () => {
    const d = { ...draftFrom(field, []), on: true, op: 'under' as const, values: ['10', '11'], names: ['Loblaws', 'Sobeys'] }
    const f = filterFrom(field, d)!
    expect(f).toEqual({ field: 'customer_group', op: 'under', value: ['10', '11'], label: 'Customer group under Loblaws or Sobeys' })
    const bare = filterFrom(field, { ...d, names: [] })!
    expect(bare.label).toBeUndefined()
    expect(filterText(bare, field)).toBe('Customer group under #10 or #11')
    expect(draftFrom(field, [f]).values).toEqual(['10', '11'])  // reopened: its names are read again (/paths)
  })
})

describe('TreePicker', () => {
  it('finds nodes with their paths; a kind not allowed is shown, not chosen, and an allowed one is', async () => {
    const onPick = vi.fn()
    render(<TreePicker client={fakeClient()} label="Choose a group" allowKinds={['account']} onPick={onPick} trigger={<button>Pick</button>} />)
    fireEvent.click(screen.getByRole('button', { name: 'Pick' }))
    const results = await screen.findByRole('listbox', { name: 'Choose a group: results' }, { timeout: 2000 })
    await waitFor(() => expect(within(results).getAllByRole('option')).toHaveLength(2), { timeout: 2000 })
    const [loblaws, retail] = within(results).getAllByRole('option')
    expect(retail).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(retail)
    expect(onPick).not.toHaveBeenCalled()
    expect(loblaws).toHaveTextContent('Retail › Loblaws')
    fireEvent.click(loblaws)
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: 10 }))
  })
})

describe('TreePage', () => {
  it('offers to add only the kinds that may sit under the node, and only to whom may change the tree (the pair)', async () => {
    const client = fakeClient()
    const { unmount } = render(<TreePage title="Groups" client={client} kinds={{}} canWrite={false} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Retail/ }))
    await screen.findByText('channel')
    expect(screen.queryByRole('button', { name: /^Add / })).toBeNull()
    unmount()
    render(<TreePage title="Groups" client={client} kinds={{}} canWrite />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Retail/ }))
    expect(await screen.findByRole('button', { name: 'Add account' })).toBeDisabled()  // nothing typed yet
    expect(screen.queryByRole('button', { name: 'Add province' })).toBeNull()  // not under a channel
  })

  it('a province (a coded kind) needs its code chosen before it can be added; an account does not (the pair)', async () => {
    const client = fakeClient({
      meta: vi.fn(async () => ({ kinds: { channel: [''], account: ['channel'], province: ['account'] }, kind_order: [], coded: { province: ['ON', 'QC'] } })),
      children: vi.fn(async (p: number | null) => (p === null ? [n(10, null, 'Loblaws', 'account', 0)] : [])),
    })
    render(<TreePage title="Groups" client={client} kinds={{}} canWrite />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Loblaws/ }))
    fireEvent.change(await screen.findByRole('textbox', { name: 'Name of the new province' }), { target: { value: 'Ontario' } })
    expect(screen.getByRole('combobox', { name: 'Code of the new province' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add province' })).toBeDisabled()  // no code yet
  })
})


describe('TreePage: adding a child', () => {
  const rules = { kinds: { channel: [''], account: ['channel'], province: ['account'], banner: ['account'] }, kind_order: [],
    coded: { province: ['ON', 'QC'] }, reserved: ['channel'],
    refs: { account: { label: 'Partner', options: [{ value: 'LBL', label: 'Loblaws (LBL)' }] } } }

  it('a code chosen for a province is not sent when the kind is changed to a banner (the form starts again)', async () => {
    const add = vi.fn(async () => n(30, 10, 'Banner', 'banner'))
    const client = fakeClient({ meta: vi.fn(async () => rules), add,
      children: vi.fn(async (p: number | null) => (p === null ? [n(10, null, 'Loblaws', 'account', 0)] : [])) })
    render(<TreePage title="Groups" client={client} kinds={{}} canWrite />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Loblaws/ }))
    await chooseOption(await screen.findByRole('combobox', { name: 'Code of the new province' }), 'ON')
    expect(screen.getByRole('button', { name: 'Add province' })).toBeEnabled()  // a code: enough (its name comes from it)
    fireEvent.click(screen.getByRole('button', { name: 'banner' }))
    expect(screen.queryByRole('combobox', { name: 'Code of the new banner' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Add banner' })).toBeDisabled()  // a banner needs its name
    fireEvent.change(screen.getByRole('textbox', { name: 'Name of the new banner' }), { target: { value: 'Banner' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add banner' }))
    await waitFor(() => expect(add).toHaveBeenCalledWith({ parent_id: 10, kind: 'banner', name: 'Banner', code: null, ref: null }))
  })

  it('a channel is never offered; an account is chosen by its partner (the pair)', async () => {
    const add = vi.fn(async () => n(31, 1, 'Loblaws', 'account'))
    const client = fakeClient({ meta: vi.fn(async () => rules), add,
      children: vi.fn(async (p: number | null) => (p === null ? [n(1, null, 'Retail', 'channel', 0)] : [])) })
    render(<TreePage title="Groups" client={client} kinds={{}} canWrite />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Retail/ }))
    const partner = await screen.findByRole('combobox', { name: 'Partner of the new account' })
    expect(screen.queryByRole('button', { name: 'Add channel' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Add account' })).toBeDisabled()
    await chooseOption(partner, 'Loblaws (LBL)')
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }))
    await waitFor(() => expect(add).toHaveBeenCalledWith({ parent_id: 1, kind: 'account', name: null, code: null, ref: 'LBL' }))
  })
})


describe('TreePage: after a change', () => {
  it('reads what may be chosen again (a partner given its account is no longer offered)', async () => {
    const rules = { kinds: { channel: [''], account: ['channel'] }, kind_order: [], reserved: ['channel'],
      refs: { account: { label: 'Partner', options: [{ value: 'LBL', label: 'Loblaws (LBL)' }] } } }
    const meta = vi.fn(async () => rules)
    const client = fakeClient({ meta, add: vi.fn(async () => n(31, 1, 'Loblaws', 'account')),
      children: vi.fn(async (p: number | null) => (p === null ? [n(1, null, 'Retail', 'channel', 0)] : [])) })
    render(<TreePage title="Groups" client={client} kinds={{}} canWrite />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /Retail/ }))
    await chooseOption(await screen.findByRole('combobox', { name: 'Partner of the new account' }), 'Loblaws (LBL)')
    expect(meta).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }))
    await waitFor(() => expect(meta).toHaveBeenCalledTimes(2))
  })
})
