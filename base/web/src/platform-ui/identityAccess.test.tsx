import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, type AccessRead, type DataRuleType, type IdentityClient, type RuleNode } from './index'
import { AccessScreen, PersonAccess } from './identity/AccessScreen'
import { chooseOption } from './testing'
import { RoleAccessTab } from './identity/RoleAccessTab'
import { changeLines, dayWords, endsSoon, keyIndex, mayTake, refusalId, rowsOf, savedScope, scopeWords, setKeys, setScope, templates, toPatch, EMPTY_DRAFT, type ScopeState } from './identity/accessModel'

// The role screen's matrix (role-management-ux.md, option C) over a fake client: the read drawn as a grid (shared keys
// linked, a child as a line, Security & system at the end), Space and Enter, locks, the View chip and
// its side panel, the change bar's one save (a reason, the version), the server's refusals marked, zone and Default, a
// unit's screen (keys read-only, rows only), and Advanced: all keys. P1.2 slice 2: the Edit, Delete and Export rows
// (Same as View / None / templates with "While …" / Conditions…), Create following Edit.

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

const OWN: RuleNode = { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } }
const TYPES: DataRuleType[] = [{ key: 'contacts.contact', label: 'Contact', module: 'contacts', actions: [], fields: [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq', 'in', 'is_empty'], choices: [],
    variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq', 'in'] }] },
  { name: 'org_unit_id', label: 'Unit', kind: 'tree', tree: 'identity.org_unit', ops: ['eq', 'in', 'under', 'is_empty'], choices: [],
    variables: [{ name: 'me.org_units', label: 'My organization units', many: true, ops: ['in', 'under'] }] },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['contains', 'eq', 'in', 'is_empty', 'starts_with'], choices: [], variables: [] },
  { name: 'active', label: 'Active', kind: 'bool', tree: null, ops: ['eq', 'is_empty'], choices: [], variables: [], role: 'state' },
] }]
const ACTIVE: RuleNode = { field: 'active', op: 'eq', value: true }
const block = (mode: 'all' | 'conditions' | 'none', condition: RuleNode | null) => ({ id: 1, mode, condition, label: null,
  created_at: '2026-12-15T10:00:00Z', created_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null })
const key = (k: string, label: string, given: boolean, extra: object = {}) =>
  ({ key: k, key_label: label, given, parent: null, lock: null, ...extra })
const READ_C = key('contacts.read', 'View contacts', true)
const MANAGE = key('contacts.manage', 'Add and change contacts', false, { parent: 'contacts.read' })

const SAME = { mode: 'same' as const, blocks: [], yours: { all: true, conditions: [] } }

function read(over: Partial<AccessRead> = {}): AccessRead {
  return {
    owner: 'role', owner_id: 3, owner_label: 'Contacts reader', owner_key: 'contacts_reader', owner_active: true, version: 3,
    zone: null, is_default: false, system: false, zones: ['intranet'], locks: { keys: null, zone: null, default: null },
    scopes_shown: true, unknown: [],
    modules: [
      { name: 'contacts', label: 'Contacts', system: false, entities: [
        { record_type: 'contacts.company', label: 'Company', children: [], scope: null, cells: {
          view: { ...READ_C, shared_with: ['export'] }, create: { ...MANAGE, shared_with: ['edit', 'delete'] },
          edit: { ...MANAGE, shared_with: ['create', 'delete'] }, delete: { ...MANAGE, shared_with: ['create', 'edit'] },
          export: { ...READ_C, shared_with: ['view'] } } },
        { record_type: 'contacts.contact', label: 'Contact', children: ['Contact note'], cells: {
          view: { ...READ_C, shared_with: ['export'] }, create: { ...MANAGE, shared_with: ['edit', 'delete'] },
          edit: { ...MANAGE, shared_with: ['create', 'delete'] }, delete: { ...MANAGE, shared_with: ['create', 'edit'] },
          export: { ...READ_C, shared_with: ['view'] } },
          scope: { mode: 'conditions', blocks: [block('conditions', OWN)], lock: null, yours: { all: true, conditions: [] },
            actions: { write: SAME, delete: SAME, export: SAME } } },
      ], more: [{ ...key('contacts.import', 'Import contacts', false, { parent: 'contacts.read',
        lock: { code: 'not_held', message: 'you don’t hold “Import contacts”, so you can’t give it' } }), depth: 1 }] },
      { name: 'identity', label: 'Users and roles', system: true, entities: [], more: [
        { ...key('identity.users.read', 'View users', false), depth: 0 },
        { ...key('identity.users.impersonate', 'Log in as', false, { parent: 'identity.users.read',
          lock: { code: 'feature_off', message: 'Login-as is off on this server' } }), depth: 1 },
      ] },
    ],
    ...over,
  }
}

/** The role also gives "Add and change contacts" (every cell of the key). */
function withManage(): AccessRead {
  const r = read()
  for (const e of r.modules[0].entities) for (const v of ['create', 'edit', 'delete'] as const) e.cells[v] = { ...e.cells[v]!, given: true }
  return r
}

function client(over: Partial<IdentityClient> = {}, r: AccessRead = read()) {
  return {
    access: vi.fn(async () => r),
    dataRuleTypes: vi.fn(async () => TYPES),
    previewDataCell: vi.fn(async (...a: unknown[]) => (a[6] && a[6] !== 'read'
      ? { rows: 19, of: 24, for: a[5] === 7 ? 'Ray Reader' : null, action: a[6], within: a[5] === 7 ? 'theirs' : 'yours' }
      : { rows: 40, of: 120, for: a[5] === 7 ? 'Ray Reader' : null })),
    holders: vi.fn(async () => [{ id: 7, login: 'ray', display_name: 'Ray Reader', active: true, direct: true, via: [] }]),
    changeRoleAccess: vi.fn(async () => r),
    changeUnitAccess: vi.fn(async () => r),
    permissionTree: vi.fn(async () => []),
    rolePermissions: vi.fn(async () => ({ role_id: 3, role_active: true, role_zone: null, keys: ['contacts.read'], history: [] })),
    network: vi.fn(async () => ({ zones: [] })),
    ...over,
  } as unknown as IdentityClient
}

const cell = (name: RegExp) => screen.getByRole('gridcell', { name })
const press = (el: HTMLElement, k: string) => { act(() => el.focus()); fireEvent.keyDown(el, { key: k }) }
const bar = () => screen.getByRole('region', { name: 'Unsaved changes' })
async function saveWith(reason: string) {
  fireEvent.change(within(bar()).getByRole('textbox', { name: /Reason/ }), { target: { value: reason } })
  await act(async () => { fireEvent.click(within(bar()).getByRole('button', { name: 'Save' })) })
}

describe('accessModel', () => {
  const idx = keyIndex(read())
  it('gives a key with its parent, takes one with its children, and leaves a locked one', () => {
    const taken = setKeys(idx, EMPTY_DRAFT, ['contacts.read'], false).draft
    expect(taken.keys).toEqual({ 'contacts.read': false })  // contacts.manage was not given: nothing to take
    const given = setKeys(idx, taken, ['contacts.manage'], true)
    expect(given.draft.keys).toEqual({ 'contacts.manage': true })  // its parent back as it was
    expect(setKeys(idx, EMPTY_DRAFT, ['contacts.import', 'identity.users.read'], true)).toMatchObject({ skipped: 1,
      draft: { keys: { 'identity.users.read': true } } })
  })
  it('takes a given key only when you hold it (a feature-off one freely), and always unticks your own tick', () => {
    const r = read()
    const lockOf = (code: string) => ({ code, message: code })
    r.modules[1].more = [
      { ...key('identity.roles.manage', 'Manage roles', true, { lock: lockOf('not_held') }), depth: 0 },
      { ...key('identity.users.impersonate', 'Log in as', true, { lock: lockOf('feature_off') }), depth: 0 },
      { ...key('identity.users.read', 'View users', true), depth: 0 },
      { ...key('identity.users.manage', 'Manage users', false, { lock: lockOf('not_held') }), depth: 0 },
    ]
    const at = keyIndex(r)
    expect(mayTake(at, 'identity.roles.manage')).toBe(false)  // deny: given, and you do not hold it
    expect(setKeys(at, EMPTY_DRAFT, ['identity.roles.manage'], false)).toMatchObject({ skipped: 1, draft: { keys: {} } })
    expect(mayTake(at, 'identity.users.impersonate')).toBe(true)  // admit: its feature is off, it gives nothing
    expect(mayTake(at, 'identity.users.read')).toBe(true)  // admit: you hold it
    expect(setKeys(at, EMPTY_DRAFT, ['identity.users.read'], false).draft.keys).toEqual({ 'identity.users.read': false })
    expect(mayTake(at, 'identity.users.manage')).toBe(true)  // not given when read: unticking only undoes a tick
  })
  it('makes templates from the fields, and your own conditions when you see only some rows', () => {
    expect(templates(TYPES[0]).map((t) => t.label)).toEqual(['Own', 'My unit and below', 'Own or my unit'])
    const narrow = templates(TYPES[0], { all: false, conditions: [{ field: 'city', op: 'eq', value: 'Toronto' }] })
    expect(narrow.at(-1)!.label).toBe('Yours: City is "Toronto"')
  })
  it('says the draft in words and sends it as one change', () => {
    const d = { ...setKeys(idx, EMPTY_DRAFT, ['contacts.manage'], true).draft, zone: 'intranet', isDefault: true,
      scopes: { 'contacts.contact': rowsOf('all') } }
    expect(changeLines(read(), idx, d, TYPES).map((l) => l.text)).toEqual([
      'Company, Contact › Create · Edit · Delete (6 boxes): give “Add and change contacts”', 'Contact › View rows: Own → All',
      'Counts from: anywhere → intranet only', 'Default: given to every new user'])
    expect(toPatch(d)).toEqual({ keys: { add: ['contacts.manage'], remove: [] }, zone: 'intranet', is_default: true,
      scopes: [{ record_type: 'contacts.contact', action: 'read', mode: 'all', condition: null }] })
  })
})

describe('accessModel: Edit, Delete and Export rows (slice 2)', () => {
  const r = read()
  const idx = keyIndex(r)
  const contact = r.modules[0].entities[1]
  it('reads each action from its own blocks: none is Same as View, a none block is None', () => {
    const plain = (s: ScopeState) => ({ mode: s.mode, conditions: s.blocks.map((b) => b.condition) })
    expect(plain(savedScope(contact, 'write'))).toEqual({ mode: 'same', conditions: [] })
    const e = { ...contact, scope: { ...contact.scope!, actions: { ...contact.scope!.actions, delete: { mode: 'none' as const, blocks: [block('none', null)] },
      write: { mode: 'conditions' as const, blocks: [block('conditions', ACTIVE)] } } } }
    expect(plain(savedScope(e, 'delete'))).toEqual({ mode: 'none', conditions: [] })
    expect(plain(savedScope(e, 'write'))).toEqual({ mode: 'conditions', conditions: [ACTIVE] })
    expect(plain(savedScope(e))).toEqual({ mode: 'conditions', conditions: [OWN] })  // View is its own
  })
  it('offers "While Active" (a state field) for an action, never for View', () => {
    expect(templates(TYPES[0], undefined, 'write').map((t) => t.label)).toEqual(['Own', 'My unit and below', 'Own or my unit', 'While Active'])
    expect(templates(TYPES[0]).map((t) => t.label)).not.toContain('While Active')
  })
  it('says each action’s change and sends it with its action; going back to the saved state drops it', () => {
    let d = setScope(contact, EMPTY_DRAFT, rowsOf('none'), 'delete')
    d = setScope(contact, d, rowsOf('conditions', ACTIVE), 'write')
    expect(changeLines(r, idx, d, TYPES).map((l) => l.text)).toEqual([
      'Contact › Delete rows: Same as View → None', 'Contact › Edit rows: Same as View → While Active'])
    expect(toPatch(d).scopes).toEqual([
      { record_type: 'contacts.contact', action: 'delete', mode: 'none', condition: null },
      { record_type: 'contacts.contact', action: 'write', mode: 'conditions', condition: ACTIVE }])
    expect(setScope(contact, d, rowsOf('same'), 'delete').scopes).not.toHaveProperty('contacts.contact|delete')
    expect(refusalId({ part: 'scope', record_type: 'contacts.contact', action: 'delete', code: 'x', message: 'x' })).toBe('scope:contacts.contact|delete')
    expect(refusalId({ part: 'scope', record_type: 'contacts.contact', action: 'read', code: 'x', message: 'x' })).toBe('scope:contacts.contact')
  })
})

describe('accessModel: blocks with limits (slice 3)', () => {
  const r = read()
  const contact = r.modules[0].entities[1]
  const limited = (over: object) => ({ ...block('conditions', OWN), ...over })
  it('says each block with its window, zones and cap, and an expired one as expired', () => {
    const e = { ...contact, scope: { ...contact.scope!, blocks: [
      limited({ valid_until_day: '2026-12-31', zones: ['intranet'], status: 'active', days_left: 16 }),
      limited({ id: 2, condition: { field: 'city', op: 'eq', value: 'Toronto' }, valid_until_day: '2026-12-01', status: 'expired', days_left: -14 })] } }
    const s = savedScope(e)
    expect(scopeWords(s, TYPES[0], 'role')).toBe('Own (temporary, until Dec 31 · intranet only) or City is "Toronto" (expired Dec 1)')
    expect(endsSoon(s)).toBe(true)  // the expired one: the chip's warning tone
    const soon = savedScope({ ...contact, scope: { ...contact.scope!, blocks: [limited({ valid_until_day: '2026-12-17', status: 'active', days_left: 2 })] } })
    expect(scopeWords(soon, TYPES[0], 'role')).toBe('Own (temporary, ends in 2 days)')
    const cap = { ...contact, scope: { ...contact.scope!, actions: { ...contact.scope!.actions, export: { mode: 'same' as const,
      blocks: [{ ...block('all', null), max_rows: 50 }] } } } }
    expect(scopeWords(savedScope(cap, 'export'), TYPES[0], 'role')).toBe('Same as View (at most 50 rows)')
    expect(dayWords('2027-01-05')).toBe('Jan 5')
  })
  it('sends one plain block as a condition, and blocks with limits as blocks', () => {
    const s: ScopeState = { mode: 'conditions', blocks: [{ condition: OWN }, { condition: ACTIVE, limits: { valid_until: '2026-12-31', zones: ['intranet'] } }] }
    expect(toPatch(setScope(contact, EMPTY_DRAFT, s)).scopes).toEqual([{ record_type: 'contacts.contact', action: 'read', mode: 'conditions',
      condition: null, blocks: [{ condition: OWN }, { condition: ACTIVE, valid_until: '2026-12-31', zones: ['intranet'] }] }])
    expect(toPatch(setScope(contact, EMPTY_DRAFT, { mode: 'same', blocks: [{ condition: null, limits: { max_rows: 50 } }] }, 'export')).scopes).toEqual([
      { record_type: 'contacts.contact', action: 'export', mode: 'same', condition: null, blocks: [{ condition: null, max_rows: 50 }] }])
  })
})

describe('the role screen', () => {
  it('a key included in a broader one says so in words, and "held here" while that key is given', async () => {
    const withIncluded = (readGiven: boolean) => read({ modules: [read().modules[0], { name: 'identity', label: 'Users and roles',
      system: true, entities: [], more: [
        { ...key('identity.users.read', 'View users', readGiven), depth: 0 },
        { ...key('identity.users.list', 'List users', false, { included_in: [{ key: 'identity.users.read', label: 'View users' }] }), depth: 0 },
      ] }] })
    const { unmount } = wrap(<AccessScreen client={client({}, withIncluded(false))} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(cell(/^List users, Access: not given\. Included in “View users”: whoever holds it holds this one too$/)).toBeInTheDocument()  // admit
    expect(cell(/^View users, Access: not given$/)).toBeInTheDocument()  // deny: the broader key says nothing
    expect(screen.getByText('Included in “View users”: whoever holds it holds this one too.')).toBeInTheDocument()  // visible
    unmount()
    wrap(<AccessScreen client={client({}, withIncluded(true))} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(cell(/^List users, Access: not given\. Included in “View users”: whoever holds it holds this one too\. Held here through it$/)).toBeInTheDocument()
  })

  it('draws the matrix: modules, entities, linked keys, a child line, Security & system last', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    const grid = await screen.findByRole('grid', { name: 'Contacts reader: access' })
    expect(within(grid).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(
      ['Entity', 'Access', 'View', 'Create', 'Edit', 'Delete', 'Export', 'More'])
    expect(cell(/^Contact, Edit: not given\. One permission, “Add and change contacts”: Company, Contact › Create · Edit · Delete \(6 boxes\)\. Ticking one ticks them all$/)).toBeInTheDocument()
    expect(cell(/^Contact, View: given\. One permission, “View contacts”: Company, Contact › View · Export \(4 boxes\)\. Ticking one ticks them all\. rows: Own$/)).toBeInTheDocument()
    expect(screen.getByRole('rowheader', { name: /Contact note.*follows Contact/ })).toBeInTheDocument()
    expect(screen.queryByText('Fields (later)')).toBeNull()  // P1.4 slice 3: the Fields summary replaced the legend
    expect(screen.queryByText(/Fields \(hide or lock/)).toBeNull()  // no entity here declares fields
    const rows = within(grid).getAllByRole('rowheader').map((r) => r.textContent)
    expect(rows.at(-3)).toMatch(/Users and roles.*Security & system/)
    expect(cell(/^Log in as, Access: not given\. locked: Login-as is off on this server$/)).toBeInTheDocument()
    expect(cell(/^Contacts, More: not given$/)).toHaveTextContent('0 of 1')
    expect(within(cell(/^Company, Edit/)).queryByRole('button', { name: /rows/ })).toBeNull()  // no rows to choose: Company has no scope
    expect(within(cell(/^Contact, Edit/)).queryByText('Same as View')).toBeNull()  // not given: no rows
  })

  it('Space gives a key (every cell it covers follows), the bar says it, Save sends it once with the reason and the version', async () => {
    const c = client()
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Contact, Edit/), ' ')
    expect(cell(/^Contact, Create: given/)).toHaveAccessibleName(/changed, not saved/)
    expect(cell(/^Company, Delete: given/)).toBeInTheDocument()  // one key, every cell
    expect(within(cell(/^Contact, Edit/)).getByText('Same as View')).toBeInTheDocument()
    expect(bar()).toHaveTextContent('Company, Contact › Create · Edit · Delete (6 boxes): give “Add and change contacts”')  // H1: every box it ticks
    await saveWith('desk needs it')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, { reason: 'desk needs it', base_version: 3, keys: { add: ['contacts.manage'], remove: [] } })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull())
  })

  it('a module’s Access gives every key you may and says how many were left locked', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Contacts, Access: some given/), ' ')
    expect(bar()).toHaveTextContent('1 unsaved change')  // contacts.manage; Import is locked
    expect(cell(/^Contacts, More: not given/)).toBeInTheDocument()
    press(cell(/^Log in as, Access/), ' ')
    expect(bar()).toHaveTextContent('1 unsaved change')  // deny: a locked key stays
    press(cell(/^View users, Access/), ' ')
    expect(bar()).toHaveTextContent('2 unsaved changes')  // admit
  })

  it('Enter opens the View chip: a template or All goes into the draft; Conditions… opens the side panel', async () => {
    const c = client()
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Contact, View/), 'Enter')  // a template: the chip
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'All' }))
    expect(bar()).toHaveTextContent('Contact › View rows: Own → All')
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: All/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    const panel = screen.getByRole('complementary', { name: 'Contact · View rows' })
    expect(screen.getByRole('grid')).toBeInTheDocument()  // the matrix stays
    fireEvent.click(within(panel).getByRole('button', { name: 'Own or my unit' }))
    expect(await within(panel).findByText(/For Ray Reader: this shows 40 of the 120/)).toBeInTheDocument()
    expect(within(panel).getByText(/“Me” and “My units” mean each holder/)).toBeInTheDocument()
    expect(c.previewDataCell).toHaveBeenLastCalledWith('role', 3, 'contacts.contact', 'conditions', expect.anything(), 7, 'read')
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    expect(bar()).toHaveTextContent('Contact › View rows: Own → Own or my unit')
    await saveWith('wider')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, expect.objectContaining({ scopes: [{ record_type: 'contacts.contact', action: 'read',
      mode: 'conditions', condition: { any: [OWN, { field: 'org_unit_id', op: 'under', value: { var: 'me.org_units' } }] } }] }))
  })

  it('closing the panel keeps a finished change in the bar, and asks before dropping an unfinished one', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: Own/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    let panel = screen.getByRole('complementary')
    expect(within(panel).queryByRole('radiogroup', { name: 'Combine the lines' })).toBeNull()  // one line: nothing to combine
    fireEvent.click(within(panel).getByRole('radio', { name: 'All' }))
    fireEvent.keyDown(within(panel).getByRole('radio', { name: 'All' }), { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    expect(bar()).toHaveTextContent('Contact › View rows: Own → All')  // kept, not lost
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: All/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    panel = screen.getByRole('complementary')
    fireEvent.click(within(panel).getByRole('radio', { name: 'Conditions' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Condition' }))
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    fireEvent.click(within(panel).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1))
    expect(screen.getByRole('complementary')).toBeInTheDocument()  // "keep editing"
    fireEvent.click(within(panel).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    expect(bar()).toHaveTextContent('Own → All')  // the earlier change stays
    confirm.mockRestore()
  })

  it('an unfinished condition is said and not applied', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: Own/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    const panel = screen.getByRole('complementary')
    fireEvent.click(within(panel).getByRole('button', { name: 'Condition' }))
    expect(within(panel).getByText('Every line needs a value.')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Apply' })).toBeDisabled()
  })

  it('marks the cells the server refused and keeps the changes (nothing saved)', async () => {
    const refused = Object.assign(new Error('refused'), { body: { error: { code: 'role_access.refused', message: 'nothing was saved',
      details: { cells: [{ part: 'key', key: 'contacts.manage', code: 'role.permission_escalation', message: 'you cannot give a permission you do not hold: contacts.manage' }] } } } })
    const c = client({ changeRoleAccess: vi.fn(async () => { throw refused }) })
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Contact, Edit/), ' ')
    await saveWith('try it')
    expect(bar()).toHaveTextContent('1 unsaved change, 1 refused')
    expect(bar()).toHaveTextContent('refused: you cannot give a permission you do not hold')
    expect(cell(/^Contact, Edit: given.*refused$/)).toBeInTheDocument()
  })

  it('zone and Default are part of the same change', async () => {
    const c = client()
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('checkbox', { name: /Default role/ }))
    expect(bar()).toHaveTextContent('Default: given to every new user')
    await saveWith('everyone')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, { reason: 'everyone', base_version: 3, is_default: true })
  })

  it('read-only without the manage key: Space changes nothing, the reason is said', async () => {
    const r = read({ locks: { keys: { code: 'no_manage', message: 'you may not change roles' }, zone: null, default: null } })
    wrap(<AccessScreen client={client({}, r)} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(screen.getByText(/you may not change roles/)).toBeInTheDocument()
    press(cell(/^Contact, Edit/), ' ')
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()
  })

  it('Edit, Delete and Export rows: chips over View (Create follows Edit), the panel without All, one save with each action', async () => {
    const r = withManage()
    const c = client({}, r)
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(cell(/^Contact, Edit: given\..*rows: Same as View$/)).toBeInTheDocument()
    expect(cell(/^Contact, Create: given\..*rows: same as Edit \(Same as View\)$/)).toHaveTextContent('Same as Edit')
    press(cell(/^Contact, Delete/), 'Enter')
    expect(screen.queryByRole('menuitemradio', { name: 'All' })).toBeNull()  // deny: All is View's alone
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'None' }))  // admit
    expect(bar()).toHaveTextContent('Contact › Delete rows: Same as View → None')
    fireEvent.click(screen.getByRole('button', { name: /Contact, Edit rows: Same as View/ }))
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'While Active' }))
    expect(bar()).toHaveTextContent('Contact › Edit rows: Same as View → While Active')
    fireEvent.click(screen.getByRole('button', { name: /Contact, Export rows: Same as View/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    const panel = screen.getByRole('complementary', { name: 'Contact · Export rows' })
    expect(within(panel).queryByRole('radio', { name: 'All' })).toBeNull()
    expect(within(panel).getByRole('radio', { name: 'Same as View' })).toBeChecked()
    expect(within(panel).getByText('Export: the rows of View.')).toBeInTheDocument()
    expect(c.previewDataCell).not.toHaveBeenCalled()  // nothing to count for Same as View
    fireEvent.click(within(panel).getByRole('button', { name: 'Own' }))
    // H2: counted inside Ray's own View (19 of the 24 rows he sees), never of the 120 rows you see
    expect(await within(panel).findByText(/Ray Reader may export 19 of the 24 rows they see/)).toBeInTheDocument()
    expect(within(panel).queryByText(/of the 120/)).toBeNull()
    expect(c.previewDataCell).toHaveBeenLastCalledWith('role', 3, 'contacts.contact', 'conditions', expect.anything(), 7, 'export')
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    expect(bar()).toHaveTextContent('Contact › Export rows: Same as View → Own')
    await saveWith('desk edits active ones')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, expect.objectContaining({ scopes: [
      { record_type: 'contacts.contact', action: 'delete', mode: 'none', condition: null },
      { record_type: 'contacts.contact', action: 'export', mode: 'conditions', condition: OWN },
      { record_type: 'contacts.contact', action: 'write', mode: 'conditions', condition: ACTIVE }] }))
  })

  it('a refused Delete rows cell is marked on its own cell', async () => {
    const r = withManage()
    const refused = Object.assign(new Error('refused'), { body: { error: { code: 'role_access.refused', message: 'nothing was saved',
      details: { cells: [{ part: 'scope', record_type: 'contacts.contact', action: 'delete', code: 'data_rule.escalation', message: 'you see only part of these rows' }] } } } })
    const c = client({ changeRoleAccess: vi.fn(async () => { throw refused }) }, r)
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Contact, Delete/), 'Enter')
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Own' }))
    await saveWith('try it')
    expect(cell(/^Contact, Delete: given.*refused$/)).toBeInTheDocument()
    expect(cell(/^Contact, View: given/)).not.toHaveAccessibleName(/refused/)
  })

  it('the panel adds a temporary set of rows beside a lasting one; Temporary only keeps the entities with one', async () => {
    const c = client()
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: Own/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Conditions…' }))
    const panel = screen.getByRole('complementary', { name: 'Contact · View rows' })
    fireEvent.click(within(panel).getByRole('button', { name: 'Add more rows' }))
    const second = within(panel).getByRole('region', { name: 'Rows 2' })
    fireEvent.focus(within(second).getByLabelText('Rows 2: counts until (last day)'))
    fireEvent.click(within(panel).getByRole('button', { name: 'My unit and below' }))  // fills the block in focus
    fireEvent.change(within(second).getByLabelText('Rows 2: counts until (last day)'), { target: { value: '2026-12-31' } })
    fireEvent.click(within(second).getByRole('checkbox', { name: 'Only from intranet' }))
    expect(within(panel).getByText(/temporary, until Dec 31, intranet only/)).toBeInTheDocument()
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    expect(bar()).toHaveTextContent('Contact › View rows: Own → Own or My unit and below (temporary, until Dec 31 · intranet only)')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Temporary only' }))
    expect(screen.queryByRole('rowheader', { name: /^Company/ })).toBeNull()   // deny: no temporary block
    expect(screen.getAllByRole('rowheader', { name: /^Contact\b/ }).length).toBeGreaterThan(0)  // admit
    await saveWith('cover')
    const mine = { field: 'org_unit_id', op: 'under', value: { var: 'me.org_units' } }
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, expect.objectContaining({ scopes: [{ record_type: 'contacts.contact', action: 'read',
      mode: 'conditions', condition: null, blocks: [{ condition: OWN }, { condition: mine, valid_until: '2026-12-31', zones: ['intranet'] }] }] }))
  })

  it('Advanced: all keys shows the permission tree behind a link', async () => {
    wrap(<RoleAccessTab client={client()} roleId={3} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Advanced: all keys' }))
    expect(await screen.findByRole('textbox', { name: 'Search permissions' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back to the matrix' }))
    expect(await screen.findByRole('grid')).toBeInTheDocument()
  })
})

describe("a unit's screen", () => {
  it("shows its roles' keys read-only and saves only its rows", async () => {
    const r = read({ owner: 'org_unit', owner_id: 5, owner_label: 'North', version: 2, roles: [{ id: 3, label: 'Contacts reader' }],
      locks: { keys: { code: 'by_roles', message: 'a unit’s permissions are its roles’' }, zone: null, default: null } })
    r.modules[0].entities[1].scope = { ...r.modules[0].entities[1].scope!, mode: 'none', blocks: [] }
    const c = client({}, r)
    wrap(<AccessScreen client={c} owner="org_unit" ownerId={5} />)
    await screen.findByRole('grid', { name: 'North: access' })
    expect(screen.getByText(/its roles’ permissions \(Contacts reader\)/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /Default role/ })).toBeNull()
    press(cell(/^Contact, Edit/), ' ')
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()  // keys: read-only
    fireEvent.click(screen.getByRole('button', { name: /Contact, View rows: Adds nothing/ }))
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Own' }))
    await saveWith('north desk')
    expect(c.changeUnitAccess).toHaveBeenCalledWith(5, { reason: 'north desk', base_version: 2,
      scopes: [{ record_type: 'contacts.contact', action: 'read', mode: 'conditions', condition: OWN }] })
  })
})

// ── P1.4 slice 3: the Fields side panel (probe 18 on the screen), a person's fields ──
const FIELDS = [
  { name: 'phone', label: 'Phone', default: 'editable', level: 'hidden', masked_allowed: false, yours: 'editable' },
  { name: 'email', label: 'Email', default: 'editable', level: null, masked_allowed: false, yours: 'read_only' },
  { name: 'company', label: 'Company', default: 'editable', level: 'hidden', masked_allowed: false, yours: 'read_only' },
] as const
function withFields(manage = true): AccessRead {
  const r = manage ? withManage() : read()
  r.modules[0].entities[1].fields = FIELDS.map((f) => ({ ...f }))
  return r
}
async function openFields(label: RegExp) {
  fireEvent.click(await screen.findByRole('button', { name: label }))
  return screen.findByRole('complementary', { name: 'Contact · Fields' })
}
async function optionsOf(trigger: HTMLElement) {
  fireEvent.keyDown(trigger, { key: 'ArrowDown' })
  const list = await screen.findByRole('listbox')
  const out = within(list).getAllByRole('option').map((o) => `${o.textContent}${o.hasAttribute('data-disabled') ? ' (disabled)' : ''}`)
  fireEvent.keyDown(list, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
  return out
}

describe('the Fields side panel (P1.4 slice 3)', () => {
  it('M3: a role without the Edit key shows what it yields: Read-only (no Edit key), as the person view says', async () => {
    wrap(<AccessScreen client={client({}, withFields(false))} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    const email = within(panel).getByRole('combobox', { name: 'Email' })
    expect(email).toHaveTextContent('Default: Read-only (no Edit key)')                       // deny: not "Editable"
    expect(panel).toHaveTextContent('Now: Default (Read-only: no Edit key).')
    expect(panel).toHaveTextContent('This role does not give the Edit key, so a visible field is read-only.')
    expect(await optionsOf(within(panel).getByRole('combobox', { name: 'Phone' })))
      .toEqual(['Default: Read-only (no Edit key)', 'Hidden', 'Read-only', 'Editable (read-only here: no Edit key)'])
  })
  it('M3 admit: with the Edit key, Default is Editable', async () => {
    wrap(<AccessScreen client={client({}, withFields())} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(within(panel).getByRole('combobox', { name: 'Email' })).toHaveTextContent('Default: Editable')
    expect(panel).not.toHaveTextContent('no Edit key')
  })
  it('M4: the help names Masked only when a field offers it', async () => {
    const r = withFields()
    wrap(<AccessScreen client={client({}, r)} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(panel).not.toHaveTextContent('Masked: shown masked')                                // deny: none offers it
  })
  it('M4 admit: a sensitive field offers Masked, and the help says what it is', async () => {
    const r = withFields()
    r.modules[0].entities[1].fields![0].masked_allowed = true
    wrap(<AccessScreen client={client({}, r)} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(panel).toHaveTextContent('Masked: shown masked, never revealed.')
  })

  it('replaces the legend with "n restricted" per entity that declares fields, and opens the panel', async () => {
    wrap(<AccessScreen client={client({}, withFields())} owner="role" ownerId={3} />)
    const btn = await screen.findByRole('button', { name: 'Contact fields: 2 restricted' })
    expect(btn.closest('[role="rowheader"]')?.textContent).toMatch(/^Contact/)  // L4: in its entity row, not below the grid
    expect(screen.queryByRole('button', { name: /^Company fields/ })).toBeNull()  // Company declares no fields
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(within(panel).getByRole('combobox', { name: 'Phone' })).toHaveTextContent('Hidden')
    expect(within(panel).getByRole('combobox', { name: 'Email' })).toHaveTextContent('Default: Editable')
  })

  it('a change is a change-bar line and is sent in the one save', async () => {
    const c = client({}, withFields())
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()               // deny: nothing yet
    await chooseOption(within(panel).getByRole('combobox', { name: 'Phone' }), 'Default: Editable')
    expect(bar()).toHaveTextContent('Contact › Phone: Hidden → Default')                       // admit
    expect(screen.getByRole('button', { name: 'Contact fields: 1 restricted' })).toBeInTheDocument()
    await saveWith('phones back')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, { reason: 'phones back', base_version: 3,
      fields: [{ record_type: 'contacts.contact', field: 'phone', level: null }] })
  })

  it('choices above your own level are disabled with the reason; a level above yours is locked', async () => {
    wrap(<AccessScreen client={client({}, withFields())} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    expect(await optionsOf(within(panel).getByRole('combobox', { name: 'Phone' })))              // admit: yours Editable
      .toEqual(['Default: Editable', 'Hidden', 'Read-only', 'Editable'])
    expect(await optionsOf(within(panel).getByRole('combobox', { name: 'Company' })))            // deny above Read-only
      .toEqual(['Default: Editable (disabled)', 'Hidden', 'Read-only', 'Editable (disabled)'])
    expect(panel).toHaveTextContent('You see Company read-only yourself: choices above that are disabled.')
    const email = within(panel).getByRole('combobox', { name: 'Email' })                           // Default (Editable) > yours
    expect(email).toBeDisabled()
    expect(panel).toHaveTextContent('You see Email read-only yourself: you cannot change a level above yours.')
  })

  it('a field the server refused is marked in the bar and in the panel (nothing saved)', async () => {
    const refused = Object.assign(new Error('refused'), { body: { error: { code: 'role_access.refused', message: 'nothing was saved',
      details: { cells: [{ part: 'field', record_type: 'contacts.contact', field: 'company', code: 'field_access.escalation',
        message: 'Contact › Company: you see it read-only yourself' }] } } } })
    const c = client({ changeRoleAccess: vi.fn(async () => { throw refused }) }, withFields())
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    const panel = await openFields(/^Contact fields: 2 restricted/)
    await chooseOption(within(panel).getByRole('combobox', { name: 'Phone' }), 'Read-only')
    await chooseOption(within(panel).getByRole('combobox', { name: 'Company' }), 'Read-only')
    await saveWith('try it')
    expect(bar()).toHaveTextContent('2 unsaved changes, 1 refused')
    expect(panel).toHaveTextContent('Refused: Contact › Company: you see it read-only yourself')
    expect(panel).not.toHaveTextContent('Refused: Contact › Phone')
  })
})

describe("a person's fields (P1.4 slice 3)", () => {
  it('each field: its level here and each source, saying when one does not count from here', async () => {
    const r = read({ owner: 'user', owner_id: 7, owner_label: 'Ray Reader' })
    const src = { kind: 'role', role_label: 'Contacts reader', org_unit_name: null, role_zone: null, counts_here: true, key: 'read', level: 'hidden' }
    r.modules[0].entities[1].fields = [
      { name: 'phone', label: 'Phone', default: 'editable', level: 'hidden', sources: [src] },
      { name: 'email', label: 'Email', default: 'editable', level: 'read_only', sources: [{ ...src, level: 'editable', words: 'Visible; no Edit key, so read-only' },
        { ...src, role_label: 'Office desk', role_zone: 'intranet', counts_here: false, key: 'write', level: 'editable' }] },
    ] as never
    wrap(<PersonAccess client={client({}, r)} userId={7} />)
    const t = await screen.findByRole('table', { name: 'Contact: fields' })
    const row = (f: string) => within(t).getByRole('row', { name: new RegExp(`^${f}`) })
    expect(row('Phone')).toHaveTextContent('PhoneHiddenContacts reader (View key): Hidden')
    expect(row('Phone')).not.toHaveTextContent('not from here')
    expect(row('Email')).toHaveTextContent('Office desk (Edit key): Editable, not from here (only from intranet)')
    expect(row('Email')).toHaveTextContent('EmailRead-onlyContacts reader (View key): Visible; no Edit key, so read-only')
    expect(row('Email')).not.toHaveTextContent('Contacts reader (View key): Editable')  // the server's words, not the raw level
  })
})

describe('UX round 3 later rows', () => {
  it("a person's matrix is a summary: plain marks with the source, no linked-box chrome (M7)", async () => {
    const r = read({ owner: 'user', owner_id: 7, owner_label: 'Ray Reader' })
    r.modules[0].entities[1].cells.view = { ...r.modules[0].entities[1].cells.view!, given: true,
      sources: [{ kind: 'role', role_label: 'Contacts reader', role_zone: null }] }
    wrap(<PersonAccess client={client({}, r)} userId={7} />)
    const grid = await screen.findByRole('grid', { name: 'Ray Reader: access' })
    const view = cell(/^Contact, View: given/)
    expect(within(grid).queryAllByRole('gridcell', { name: /Ticking one/ })).toHaveLength(0)
    expect(within(view).getByRole('button', { name: 'From' })).toBeInTheDocument()
    expect(within(grid).queryAllByRole('button', { name: 'Linked boxes' })).toHaveLength(0)
    expect(within(grid).queryAllByRole('checkbox')).toHaveLength(0)
    expect(within(cell(/^Contact, Edit: not given/)).getByText('—')).toBeInTheDocument()
  })

  it('the role screen keeps its boxes and linked-box hints (M7 admit), a key row shows one "—" (L10) and the Fields button sits in its row (L4)', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    const grid = await screen.findByRole('grid', { name: 'Contacts reader: access' })
    expect(within(grid).getAllByRole('button', { name: 'Linked boxes' }).length).toBeGreaterThan(0)
    expect(within(grid).getAllByRole('gridcell', { name: /Ticking one/ }).length).toBeGreaterThan(0)
    const loginAs = within(grid).getByRole('row', { name: /^Log in as/ })
    expect(within(loginAs).getAllByText('—')).toHaveLength(1)
    // L5: the label column keeps a minimum width; the grid scrolls rather than squeezing it
    expect(within(grid).getAllByRole('columnheader')[0]).toHaveClass('min-w-[12rem]')
    expect(within(grid).getByRole('rowheader', { name: /^Log in as/ })).toHaveClass('min-w-[12rem]')
  })
})

// Slice 5b (components.md §4): a workflow transition with criteria of its own is a line under its entity, its rows in
// the Edit column, named by the transition's own words and edited with the one criteria editor.
const APPROVE = 'move:contact.approve' as const
function withMove(given: boolean, over: object = {}): AccessRead {
  const r = withManage()
  const contact = r.modules[0].entities[1]
  contact.scope = { ...contact.scope!, moves: [{ action: APPROVE, label: 'Approve', verb: 'approve', key: 'contacts.approve', key_label: 'Approve contacts' }],
    actions: { ...contact.scope!.actions, [APPROVE]: { ...SAME, ...over } } }
  r.modules[0].more = [{ ...key('contacts.approve', 'Approve contacts', given), depth: 1 }]
  return r
}

describe('a transition with criteria of its own (slice 5b)', () => {
  it('a line under its entity by its own words; an entity without one has none', async () => {
    wrap(<AccessScreen client={client({}, withMove(true))} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(cell(/^Contact › Approve, Edit: given\. rows: Same as Edit$/)).toHaveTextContent('Same as Edit')  // admit
    expect(cell(/^Contact › Approve, View: nothing here$/)).toBeInTheDocument()
    expect(screen.getByText('inside Contact’s Edit')).toBeInTheDocument()
    expect(screen.queryByRole('gridcell', { name: /^Company › / })).toBeNull()  // deny
    expect(screen.queryByText(/move:/)).toBeNull()  // never its key
  })

  it('without its permission: no rows to choose, and what it needs; ticking the permission offers them', async () => {
    wrap(<AccessScreen client={client({}, withMove(false))} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    expect(cell(/^Contact › Approve, Edit: not given: it needs “Approve contacts”$/)).toBeInTheDocument()
    press(cell(/^Contact › Approve, Edit/), 'Enter')
    expect(screen.queryByRole('button', { name: /Approve rows/ })).toBeNull()  // deny
    press(cell(/^Contacts, More/), ' ')
    expect(screen.getByRole('button', { name: 'Contact, Approve rows: Same as Edit' })).toBeInTheDocument()  // admit
  })

  it('its panel is the one editor, one group deep, in the words of Edit; saved under its own action', async () => {
    const c = client({}, withMove(true))
    wrap(<AccessScreen client={c} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('button', { name: 'Contact, Approve rows: Same as Edit' }))
    expect(screen.queryByRole('menuitemradio', { name: 'All' })).toBeNull()
    expect(await screen.findByRole('menuitemradio', { name: 'Same as Edit' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Conditions…' }))
    const panel = screen.getByRole('complementary', { name: 'Contact · Approve rows' })
    expect(within(panel).getByText(/^Holders may approve only rows they can edit\./)).toBeInTheDocument()
    expect(within(panel).getByText('Approve: the rows of Edit.')).toBeInTheDocument()
    fireEvent.click(within(panel).getByRole('button', { name: 'Own' }))
    expect(within(panel).getByText('Rows of Edit where Owner is Me.')).toBeInTheDocument()
    expect(await within(panel).findByText(/Ray Reader may approve 19 of the 24 rows they see/)).toBeInTheDocument()
    expect(c.previewDataCell).toHaveBeenLastCalledWith('role', 3, 'contacts.contact', 'conditions', expect.anything(), 7, APPROVE)
    fireEvent.click(within(panel).getByRole('button', { name: 'Group' }))  // admit: one group
    expect(within(panel).getAllByRole('button', { name: 'Group' })).toHaveLength(1)  // deny: none inside it
    fireEvent.click(within(panel).getByRole('button', { name: 'Own' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    expect(bar()).toHaveTextContent('Contact › Approve rows: Same as Edit → Own')
    expect(cell(/^Contact › Approve, Edit: given\. rows: Own\. changed, not saved$/)).toBeInTheDocument()
    expect(cell(/^Contact, Edit: given/)).not.toHaveAccessibleName(/changed/)  // Edit itself is as it was
    await saveWith('own ones only')
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, { reason: 'own ones only', base_version: 3,
      scopes: [{ record_type: 'contacts.contact', action: APPROVE, mode: 'conditions', condition: OWN }] })
  })

  it('a refused one is marked on its own line; Temporary only finds one with an end date', async () => {
    const refused = Object.assign(new Error('refused'), { body: { error: { code: 'role_access.refused', message: 'nothing was saved',
      details: { cells: [{ part: 'scope', record_type: 'contacts.contact', action: APPROVE, code: 'data_rule.escalation', message: 'you approve only part of these rows' }] } } } })
    const r = withMove(true, { mode: 'conditions', blocks: [{ ...block('conditions', ACTIVE), valid_until_day: '2026-12-31', status: 'active', days_left: 10 }] })
    wrap(<AccessScreen client={client({ changeRoleAccess: vi.fn(async () => { throw refused }) }, r)} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Temporary only' }))
    expect(cell(/^Contact › Approve, Edit: given\. rows: While Active \(temporary, until Dec 31\)$/)).toBeInTheDocument()  // admit
    expect(screen.queryByRole('rowheader', { name: /^Company/ })).toBeNull()  // deny
    fireEvent.click(screen.getByRole('button', { name: /Contact, Approve rows/ }))
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'None' }))
    await saveWith('try it')
    expect(bar()).toHaveTextContent('refused: you approve only part of these rows')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Temporary only' }))
    expect(cell(/^Contact › Approve, Edit: given\. rows: None.*refused$/)).toBeInTheDocument()
    expect(cell(/^Contact, Edit: given/)).not.toHaveAccessibleName(/refused/)
  })

  it("a person's: each source with its own rows, the rows of Edit where it has none", async () => {
    const src = (label: string, blocks: object[]) => ({ kind: 'role' as const, role_label: label, role_zone: null, blocks })
    const r = withMove(true, { mode: 'conditions', blocks: [block('conditions', ACTIVE)],
      sources: [src('Approver', [block('conditions', ACTIVE)]), src('Lead', [])] })
    wrap(<PersonAccess client={client({}, { ...r, owner: 'user', owner_label: 'Ray Reader' })} userId={7} />)
    await screen.findByRole('grid')
    fireEvent.click(screen.getByRole('button', { name: /Contact, Approve rows/ }))
    expect((await screen.findByText('Approver')).closest('li')).toHaveTextContent('Approver: Active is Yes')
    expect(screen.getByText('Lead').closest('li')).toHaveTextContent('Lead: Same as Edit (the rows of Edit)')
  })
})
