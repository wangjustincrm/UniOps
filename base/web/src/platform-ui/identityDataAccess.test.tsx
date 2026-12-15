import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, type DataCells, type DataRuleType, type IdentityClient, type RuleNode } from './index'
import { DataAccessTab } from './identity/DataAccessTab'
import { describe as words, toGroup, toNode } from './identity/dataRules'

// Data access (P1.2 slice 1) in the UI: the table (Read live, the others "Same as read", greyed without the key), the
// cell editor (None / All / Conditions, the builder, the words, the preview, a reason) and the condition's round trip.

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

const TYPES: DataRuleType[] = [
  { key: 'contacts.contact', label: 'Contact', module: 'contacts',
    actions: [{ action: 'read', key: 'contacts.read', key_label: 'View contacts', live: true }],
    fields: [
      { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq', 'in', 'is_empty'],
        choices: [{ value: 'u-ray', label: 'Ray Reader' }], variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq', 'in'] }] },
      { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['contains', 'eq', 'in', 'is_empty', 'starts_with'], choices: [], variables: [] },
    ] },
  { key: 'shop.order', label: 'Order', module: 'shop', actions: [], fields: [] },
]
const OWN: RuleNode = { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } }
const block = (mode: 'all' | 'conditions', condition: RuleNode | null) => ({ id: 1, mode, condition, label: null,
  created_at: '2026-12-15T10:00:00Z', created_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null })
const CELLS: DataCells = { owner: 'role', owner_id: 3, owner_label: 'Contacts reader', owner_active: true, cells: [
  { record_type: 'contacts.contact', action: 'read', key: 'contacts.read', key_label: 'View contacts', gives_key: true,
    blocks: [block('conditions', OWN)], history: [] },
  { record_type: 'shop.order', action: 'read', key: 'shop.read', key_label: 'View orders', gives_key: false, blocks: [], history: [] },
] }

function client(over: Partial<IdentityClient> = {}) {
  return {
    dataRuleTypes: vi.fn(async () => TYPES),
    dataCells: vi.fn(async () => CELLS),
    previewDataCell: vi.fn(async () => ({ rows: 40, of: 120 })),
    setDataCell: vi.fn(async () => CELLS),
    ...over,
  } as unknown as IdentityClient
}

describe('DataAccessTab', () => {
  it('shows Read per entity in words, the other actions as Same as read, and greys an entity the role does not give', async () => {
    wrap(<DataAccessTab client={client()} owner="role" ownerId={3} />)
    const table = await screen.findByRole('table', { name: 'Data access' })
    const contact = within(table).getByRole('row', { name: /Contact/ })
    expect(contact).toHaveTextContent('Owner is Me')
    expect(within(contact).getAllByText('Same as read')).toHaveLength(3)
    const order = within(table).getByRole('row', { name: /Order/ })
    expect(order).toHaveTextContent('This role does not give View orders.')
    expect(within(order).queryByRole('button')).toBeNull()  // deny: nothing to click
  })

  it('opens the cell editor; a new condition is previewed, needs a reason, and is saved', async () => {
    const c = client()
    wrap(<DataAccessTab client={c} owner="role" ownerId={3} />)
    fireEvent.click(await screen.findByRole('button', { name: /Contact, Read: Conditions/ }))
    expect(await screen.findByText(/As you: this shows 40 of the 120 rows you can see/)).toBeInTheDocument()
    expect(c.previewDataCell).toHaveBeenCalledWith('role', 3, 'contacts.contact', 'conditions', OWN)
    fireEvent.click(screen.getByRole('radio', { name: 'All' }))
    expect(screen.getByText('Every contact.')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toHaveAttribute('aria-disabled', 'true')  // deny: no reason yet
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: ' all of them ' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })) })
    expect(c.setDataCell).toHaveBeenCalledWith('role', 3, 'contacts.contact', 'read', { mode: 'all', condition: null, reason: 'all of them' })
  })

  it('builds a condition line by line; an unfinished line is said and not saved', async () => {
    const c = client({ dataCells: vi.fn(async () => ({ ...CELLS, cells: [{ ...CELLS.cells[0], blocks: [] }, CELLS.cells[1]] })) })
    wrap(<DataAccessTab client={c} owner="role" ownerId={3} />)
    fireEvent.click(await screen.findByRole('button', { name: /Contact, Read: None/ }))
    fireEvent.click(screen.getByRole('radio', { name: 'Conditions' }))
    expect(screen.getByText('Add a condition first.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Condition' }))
    expect(screen.getByText('Every line needs a value.')).toBeInTheDocument()
    expect(vi.mocked(c.previewDataCell).mock.calls.filter((a) => a[3] === 'conditions')).toEqual([])  // nothing to count yet
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: 'x' } })
    expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('cannot be changed without the manage key (read only)', async () => {
    wrap(<DataAccessTab client={client()} owner="role" ownerId={3} />, (k) => k !== 'identity.data_rules.manage')
    const cell = await screen.findByRole('button', { name: /Contact, Read: Conditions/ })
    expect(cell).toBeDisabled()
  })

  it("says a unit's empty cell adds nothing", async () => {
    const c = client({ dataCells: vi.fn(async () => ({ ...CELLS, owner: 'org_unit' as const, cells: [{ ...CELLS.cells[0], blocks: [] }] })) })
    wrap(<DataAccessTab client={c} owner="org_unit" ownerId={5} />)
    expect(await screen.findByRole('button', { name: /Contact, Read: Adds nothing/ })).toBeInTheDocument()
    await waitFor(() => expect(c.dataCells).toHaveBeenCalledWith('org_unit', 5))
  })
})

describe('the condition model', () => {
  const fields = TYPES[0].fields
  it('round-trips a stored condition unchanged (the server compares a delegated block verbatim)', () => {
    const shapes: RuleNode[] = [
      OWN,
      { any: [OWN, { field: 'city', op: 'eq', value: 'Toronto' }] },
      { all: [OWN, { not: { field: 'city', op: 'is_empty' } }] },
      { not: { any: [OWN, { field: 'city', op: 'contains', value: 'tor' }] } },
      { all: [{ any: [OWN, { field: 'city', op: 'in', value: ['A', 'B'] }] }, { field: 'city', op: 'starts_with', value: 'T' }] },
    ]
    for (const s of shapes) expect(toNode(toGroup(s))).toEqual(s)
    expect(toNode(toGroup(null))).toBeNull()
  })
  it('says a condition in words', () => {
    expect(words({ any: [OWN, { field: 'city', op: 'eq', value: 'Toronto' }] }, fields)).toBe('Owner is Me, or City is "Toronto"')
    expect(words({ not: { field: 'city', op: 'is_empty' } }, fields)).toBe('not (City is empty)')
    expect(words({ field: 'gone', op: 'eq', value: 1 }, fields)).toBe('gone (no longer offered) is 1')
  })
})
