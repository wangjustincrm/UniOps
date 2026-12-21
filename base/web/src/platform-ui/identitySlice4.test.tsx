import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ExplainDialog, NoticeScope, OrgUnitsPage, PermissionProvider, type AccessRead, type DataRuleType, type IdentityClient, type RuleNode } from './index'
import { PersonAccess } from './identity/AccessScreen'
import { templates } from './identity/accessModel'
import type { TreeClient, TreeNode } from './resource/treeClient'
import { chooseOption, pickSuggestion } from './testing'

// P1.2 slice 4 in the UI: the templates My team and My unit's region, a unit's Manager toggle and its attributes, the
// explainer ("Who can see this?") and a person's Access with their Edit / Delete / Export rows per source. Each refusal
// has its admission beside it.

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

const v = (name: string, label: string, many = true, ops = ['in', 'under']) => ({ name, label, many, ops })
const type = (manager: boolean, region: boolean): DataRuleType => ({ key: 'contacts.contact', label: 'Contact', module: 'contacts', actions: [], fields: [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq', 'in'], choices: [],
    variables: [v('me.user_id', 'Me', false, ['eq', 'in']), ...(manager ? [v('me.managed_people', 'People I manage (and me)', true, ['in'])] : [])] },
  { name: 'org_unit_id', label: 'Unit', kind: 'tree', tree: 'identity.org_unit', ops: ['eq', 'in', 'under'], choices: [],
    variables: [v('me.org_units', 'My organization units'), ...(manager ? [v('me.managed_units', 'Units I manage')] : [])] },
  { name: 'company.region_id', label: 'Company › Region', kind: 'tree', tree: 'contacts.region', ops: ['eq', 'in', 'under'], choices: [],
    variables: region ? [v('me.unit_attr.region', "My unit's region")] : [] },
] })

describe('templates', () => {
  it('My team: own, the people I manage, the units I manage — only where the variables are offered', () => {
    expect(templates(type(false, false)).map((t) => t.label)).not.toContain('My team')            // deny
    const team = templates(type(true, false)).find((t) => t.label === 'My team')                  // admit
    expect(team?.condition).toEqual({ any: [
      { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } },
      { field: 'owner_id', op: 'in', value: { var: 'me.managed_people' } },
      { field: 'org_unit_id', op: 'under', value: { var: 'me.managed_units' } }] } satisfies RuleNode)
  })

  it("My unit's region: a tree field (a related record's too) whose variables include a unit attribute", () => {
    expect(templates(type(false, false)).map((t) => t.label)).not.toContain("My unit's region")    // deny
    expect(templates(type(false, true)).find((t) => t.label === "My unit's region")?.condition)   // admit
      .toEqual({ field: 'company.region_id', op: 'under', value: { var: 'me.unit_attr.region' } })
  })
})

// ── a unit: Manager and attributes ──
const AT = '2026-12-15T10:00:00Z'
const node = (id: number, parent: number | null, name: string, code: string, child_count = 0): TreeNode =>
  ({ id, parent_id: parent, depth: parent === null ? 1 : 2, version: 1, kind: 'unit', name, code, active: true, child_count })
const grant = { granted_at: AT, granted_by_name: 'Ava', revoked_at: null, revoked_by_name: null }
const member = (id: number, userId: number, name: string, manager = false) => ({
  id, ...grant, org_unit_id: 1, org_unit_code: 'NORTH', org_unit_name: 'North', org_unit_path: 'North', org_unit_active: true,
  user_id: userId, user_login: name.toLowerCase(), user_name: name, user_active: true, manager })
const person = (id: number, user_id: string, display_name: string) => ({ id, user_id, display_name, login: display_name.toLowerCase(), active: true })
const tree = { meta: vi.fn(async () => ({ kinds: { unit: ['', 'unit'] }, kind_order: [], coded: { unit: null } })),
  children: vi.fn(async (p: number | null) => (p === null ? [node(1, null, 'North', 'NORTH')] : [])),
  search: vi.fn(async () => []), paths: vi.fn(async () => ({})) } as unknown as TreeClient
const REGION = { name: 'region', label: 'Region', kind: 'tree' as const, tree: 'contacts.region', variable: 'me.unit_attr.region',
  variable_label: "My unit's region", choices: [{ value: 1, label: 'Ontario', depth: 0 }, { value: 2, label: 'Quebec', depth: 0 }] }

function stub(over: Record<string, unknown> = {}): IdentityClient {
  return {
    me: async () => ({ user_id: 'me-uuid', name: 'Ava', permissions: [] }),
    users: { list: async () => ({ items: [person(1, 'me-uuid', 'Ava'), person(2, 'u-max', 'Max'), person(3, 'u-tom', 'Tom')], total: 3 }) },
    roles: { list: async () => ({ items: [], total: 0 }) },
    orgUnits: tree,
    orgUnitMembers: async (id: number) => ({ org_unit_id: id, org_unit_active: true, history: [],
      live: [member(11, 1, 'Ava'), member(12, 2, 'Max', true), member(13, 3, 'Tom')] }),
    orgUnitRoles: async (id: number) => ({ org_unit_id: id, org_unit_active: true, history: [], live: [], inherited: [] }),
    setOrgUnitManager: vi.fn(async () => ({})),
    unitAttributeTypes: async () => [],
    orgUnitAttributes: async (id: number) => ({ org_unit_id: id, org_unit_active: true, history: [],
      values: [{ name: 'region', label: 'Region', kind: 'tree', value: 1, value_label: 'Ontario', own: false, from: { id: 9, name: 'Canada' } }] }),
    setOrgUnitAttribute: vi.fn(async () => ({})),
    ...over,
  } as unknown as IdentityClient
}

describe("a unit's managers", () => {
  it('Make manager and End manager send the toggle; your own row is refused with the reason', async () => {
    const client = stub()
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    const members = await screen.findByRole('table', { name: 'Members' })
    const ava = within(members).getByText('Ava (ava)').closest('tr')!
    await waitFor(() => expect(within(ava).getByRole('button', { name: /Make manager/ })).toHaveAttribute('aria-disabled', 'true'))  // deny
    expect(within(members).getByText('Max (max) · Manager')).toBeInTheDocument()
    expect(screen.getByText('A manager sees their team\'s records through "My team" rules.')).toBeInTheDocument()  // L6
    const tom = within(members).getByText('Tom (tom)').closest('tr')!
    await act(async () => { fireEvent.click(within(tom).getByRole('button', { name: /Make manager/ })) })                         // admit
    expect(client.setOrgUnitManager).toHaveBeenCalledWith(1, 13, true)
    const max = within(members).getByText('Max (max) · Manager').closest('tr')!
    await act(async () => { fireEvent.click(within(max).getByRole('button', { name: /End manager/ })) })
    expect(client.setOrgUnitManager).toHaveBeenCalledWith(1, 12, false)
  })

  it("a refusal (a rule names the managers' variables and you do not see all of it) is said", async () => {
    const client = stub({ setOrgUnitManager: vi.fn(async () => {
      throw Object.assign(new Error('refused'), { body: { error: { code: 'org_unit_manager.escalation', message: 'x', details: { cells: [] } } } })
    }) })
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    const tom = within(await screen.findByRole('table', { name: 'Members' })).getByText('Tom (tom)').closest('tr')!
    await act(async () => { fireEvent.click(within(tom).getByRole('button', { name: /Make manager/ })) })
    expect(await screen.findByText(/only someone who sees all of those rows makes or ends a manager/)).toBeInTheDocument()
  })

  it('without identity.org_units.members no toggle is offered', async () => {
    wrap(<OrgUnitsPage client={stub()} />, (k) => k === 'identity.org_units.read')
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    await screen.findByRole('table', { name: 'Members' })
    expect(screen.queryByRole('button', { name: /manager/ })).toBeNull()
  })
})

describe("a unit's attributes", () => {
  it('no attribute type: no Attributes tab (deny); with one: the inherited value, Save sends the pick, Clear only on its own', async () => {
    const { unmount } = wrap(<OrgUnitsPage client={stub()} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    await screen.findByRole('table', { name: 'Members' })
    expect(screen.queryByRole('tab', { name: /Attributes/ })).toBeNull()
    unmount()
    const client = stub({ unitAttributeTypes: async () => [REGION] })
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    fireEvent.mouseDown(await screen.findByRole('tab', { name: /Attributes/ }), { button: 0 })
    expect(await screen.findByText('Region: Ontario (from Canada)')).toBeInTheDocument()
    const panel = screen.getByRole('tabpanel', { name: /Attributes/ })
    expect(within(panel).getByRole('button', { name: /^Save$/ })).toHaveAttribute('aria-disabled', 'true')   // nothing picked yet
    expect(within(panel).queryByRole('button', { name: /^Clear$/ })).toBeNull()                            // not its own
    await chooseOption(within(panel).getByRole('combobox', { name: 'Region' }), 'Quebec')
    await act(async () => { fireEvent.click(within(panel).getByRole('button', { name: /^Save$/ })) })
    expect(client.setOrgUnitAttribute).toHaveBeenCalledWith(1, 'region', 2)
  })

  it('its own value can be cleared; without identity.org_units.manage nothing is offered', async () => {
    const own = { orgUnitAttributes: async (id: number) => ({ org_unit_id: id, org_unit_active: true, history: [],
      values: [{ name: 'region', label: 'Region', kind: 'tree', value: 2, value_label: 'Quebec', own: true, from: null }] }) }
    const client = stub({ unitAttributeTypes: async () => [REGION], ...own })
    const { unmount } = wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    fireEvent.mouseDown(await screen.findByRole('tab', { name: /Attributes/ }), { button: 0 })
    expect(await screen.findByText('Region: Quebec')).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Clear$/ })) })
    expect(client.setOrgUnitAttribute).toHaveBeenCalledWith(1, 'region', null)
    unmount()
    wrap(<OrgUnitsPage client={stub({ unitAttributeTypes: async () => [REGION], ...own })} />, (k) => k === 'identity.org_units.read')
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    fireEvent.mouseDown(await screen.findByRole('tab', { name: /Attributes/ }), { button: 0 })
    expect(await screen.findByText('Region: Quebec')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(Save|Clear)$/ })).toBeNull()
  })
})

// ── the explainer ──
const ANSWER = { person: 'Ray Reader', user_id: 3, record_type: 'contacts.contact', record_label: 'Contact', record_id: 7, action: 'read',
  key: 'contacts.read', key_label: 'View contacts', sees: false, network: ['intranet'],
  sources: [{ kind: 'role', name: 'Reader', role_label: 'Reader', org_unit_name: null, role_zone: null, counts_here: true, admits: false,
    why: 'its View rows do not include it',
    blocks: [{ cell: 'view', label: null, mode: 'conditions', admits: false, why: 'Unit is under My organization units (East); the contact’s unit is Toronto' }] }],
  summary: 'Ray Reader does not see this contact. Reader: Unit is under My organization units (East); the contact’s unit is Toronto' }

describe('ExplainDialog', () => {
  it('Explain waits for a person (deny), then says why, per source and block (admit)', async () => {
    const client = stub({ explainDataRule: vi.fn(async () => ANSWER) })
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} recordName="Zoe" onOpenChange={() => {}} />)
    expect(await screen.findByRole('dialog', { name: 'Who can see Zoe?' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Explain/ })).toHaveAttribute('aria-disabled', 'true')
    await pickSuggestion(screen.getByRole('combobox', { name: 'Person' }), 'Tom', /Tom/)
    await chooseOption(screen.getByRole('combobox', { name: 'Action' }), 'edit')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    expect(client.explainDataRule).toHaveBeenCalledWith(3, 'contacts.contact', 7, 'write', null, null)
    const out = await screen.findByRole('status', { name: 'Explanation' })
    expect(out).toHaveTextContent(ANSWER.summary)
    expect(out).toHaveTextContent('Reader: its View rows do not include it')
    expect(out).toHaveTextContent('View rows: Unit is under My organization units (East)')
    expect(out).toHaveTextContent('This is the answer if Ray Reader connects from the intranet (your network now).')
  })

  it('more people than the list shows: it says so, and typing asks the server, so everyone can be asked about', async () => {
    const list = vi.fn(async (q: { search?: string }) => (q.search ? { items: [person(312, 'u-zoe', 'Zoe')], total: 1 } : { items: [person(1, 'u-abe', 'Abe')], total: 312 }))
    const client = stub({ users: { list }, explainDataRule: vi.fn(async () => ANSWER) })
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />)
    const pick = await screen.findByRole('combobox', { name: 'Person' })
    fireEvent.click(pick)
    expect(await screen.findByText('Showing the first 50: type to find others.')).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /Zoe/ })).toBeNull()
    fireEvent.click(pick)
    await pickSuggestion(pick, 'zoe', /Zoe/)
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'zoe', filters: [{ field: 'active', op: 'eq', value: 'true' }] }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    expect(client.explainDataRule).toHaveBeenCalledWith(312, 'contacts.contact', 7, 'read', null, null)
  })

  it('offers a transition with criteria of its own in its own words, of this record type only', async () => {
    const type = (k: string, verb: string) => ({ key: k, label: k, module: 'contacts', fields: [],
      actions: [{ action: 'write', key: 'k', key_label: 'K', live: true }, { action: `move:x.${verb}`, key: 'k', key_label: 'K', live: true, label: verb, verb }] })
    const client = stub({ dataRuleTypes: async () => [type('contacts.contact', 'approve'), type('contacts.company', 'close')],
      explainDataRule: vi.fn(async () => ANSWER) })
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />)
    await pickSuggestion(await screen.findByRole('combobox', { name: 'Person' }), 'Tom', /Tom/)
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }))
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['see', 'edit', 'delete', 'export', 'approve'])
    fireEvent.click(screen.getByRole('option', { name: 'approve' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    expect(client.explainDataRule).toHaveBeenCalledWith(3, 'contacts.contact', 7, 'move:x.approve', null, null)
  })

  it('UX round 4 M6: "Connects from" asks again for the network chosen and says it; your own network says so', async () => {
    const client = stub({ network: async () => ({ zones: ['intranet'] }),
      explainDataRule: vi.fn(async (...a: unknown[]) => (a[5] === undefined || a[5] === null ? { ...ANSWER, network_here: ['intranet'] }
        : { ...ANSWER, network: a[5] as string[], network_here: ['intranet'], sees: false, summary: 'Ray Reader does not see this contact. Reader counts only from intranet, not from here' })) })
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />)
    await pickSuggestion(await screen.findByRole('combobox', { name: 'Person' }), 'Tom', /Tom/)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    let out = await screen.findByRole('status', { name: 'Explanation' })
    expect(out).toHaveTextContent('connects from the intranet (your network now).')               // admit: default = yours
    await chooseOption(screen.getByRole('combobox', { name: 'Connects from' }), 'Outside every zone')
    await waitFor(() => expect(client.explainDataRule).toHaveBeenLastCalledWith(3, 'contacts.contact', 7, 'read', null, []))
    out = await screen.findByRole('status', { name: 'Explanation' })
    await waitFor(() => expect(out).toHaveTextContent('This is the answer if Ray Reader connects from outside every network zone.'))
    expect(out).not.toHaveTextContent('your network now')                                         // deny: not yours
    expect(out).toHaveTextContent('counts only from intranet, not from here')
  })

  it("a person holding a key you lack: the server's refusal is said, nothing explained", async () => {
    const client = stub({ explainDataRule: vi.fn(async () => {
      throw Object.assign(new Error('refused'), { body: { error: { code: 'data_rule.explain_escalation', message: 'x', details: { keys: ['books.close'] } } } })
    }) })
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />)
    await pickSuggestion(await screen.findByRole('combobox', { name: 'Person' }), 'Max', /Max/)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    expect((await screen.findAllByText(/their access is not explained to you: books.close/)).length).toBeGreaterThan(0)
    expect(screen.queryByRole('status', { name: 'Explanation' })).toBeNull()
  })

  it('why can\'t Ray see Phone (P1.4): a Field picker only when fields are given; the answer per source', async () => {
    const FIELD = { name: 'phone', label: 'Phone', level: 'hidden', level_words: 'hidden', summary: 'Tom does not see Phone.',
      sources: [{ name: 'Reader', key: 'read', level: 'hidden', counts_here: true, role_zone: null },
        { name: 'Desk', key: 'write', level: 'editable', counts_here: false, role_zone: 'intranet' },
        { name: 'Viewer', key: 'read', level: 'editable', words: 'Visible; no Edit key, so read-only', counts_here: true, role_zone: null }] }
    const client = stub({ explainDataRule: vi.fn(async () => ({ ...ANSWER, sees: true, sources: [], field: FIELD })) })
    const { unmount } = wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />)
    await screen.findByRole('combobox', { name: 'Person' })
    expect(screen.queryByRole('combobox', { name: 'Field' })).toBeNull()                       // deny: no fields given
    unmount()
    wrap(<ExplainDialog client={client} recordType="contacts.contact" recordId={7} onOpenChange={() => {}}
      fields={[{ name: 'phone', label: 'Phone' }, { name: 'city', label: 'City' }]} />)
    await pickSuggestion(await screen.findByRole('combobox', { name: 'Person' }), 'Tom', /Tom/)
    await chooseOption(screen.getByRole('combobox', { name: 'Field' }), 'Phone')               // admit
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Explain/ })) })
    expect(client.explainDataRule).toHaveBeenCalledWith(3, 'contacts.contact', 7, 'read', 'phone', null)
    const out = await screen.findByRole('status', { name: 'Explanation' })
    expect(out).toHaveTextContent('Tom does not see Phone.')
    expect(out).toHaveTextContent('Reader (View key): Hidden')
    expect(out).toHaveTextContent('Desk (Edit key): Editable, not from here (only from intranet)')
    expect(out).toHaveTextContent('Viewer (View key): Visible; no Edit key, so read-only')
  })

  it('without identity.data_rules.read there is no Explain', async () => {
    wrap(<ExplainDialog client={stub()} recordType="contacts.contact" recordId={7} onOpenChange={() => {}} />, (k) => k !== 'identity.data_rules.read')
    await screen.findByRole('combobox', { name: 'Person' })
    expect(screen.queryByRole('button', { name: /^Explain/ })).toBeNull()
  })
})

// ── a person's Access: Edit / Delete / Export rows per source (slice 2's deviation 6) ──
const block = (condition: RuleNode | null, mode: 'all' | 'conditions' = 'conditions') => ({ id: 1, mode, condition, label: null,
  created_at: AT, created_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null })
const cell = (k: string, label: string, given: boolean) => ({ key: k, key_label: label, given, parent: null, lock: null })
const READER = { kind: 'role' as const, role_id: 2, role_label: 'Reader', role_zone: null, org_unit_id: null, org_unit_name: null, counts_here: true }
const WRITER = { ...READER, role_id: 4, role_label: 'Writer' }
const ACTIVE: RuleNode = { field: 'active', op: 'eq', value: true }
const OWN: RuleNode = { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } }
const PERSON: AccessRead = {
  owner: 'user', owner_id: 5, owner_label: 'Eve Editor', owner_key: 'eve', owner_active: true, version: 1, zones: [],
  locks: { keys: null, zone: null, default: null }, scopes_shown: true, unknown: [],
  modules: [{ name: 'contacts', label: 'Contacts', system: false, more: [], entities: [{
    record_type: 'contacts.contact', label: 'Contact', children: [],
    cells: { view: cell('contacts.read', 'View contacts', true), create: cell('contacts.manage', 'Change contacts', true),
      edit: cell('contacts.manage', 'Change contacts', true), delete: cell('contacts.manage', 'Change contacts', true),
      export: cell('contacts.export', 'Export contacts', false) },
    scope: { mode: 'conditions', blocks: [block(OWN)], lock: null, sources: [{ ...READER, blocks: [block(OWN)] }],
      actions: {
        write: { mode: 'conditions', blocks: [block(ACTIVE)], sources: [{ ...WRITER, blocks: [block(ACTIVE)] }] },
        delete: { mode: 'same', blocks: [], sources: [{ ...WRITER, blocks: [] }] },
      } },
  }] }],
} as unknown as AccessRead
const TYPE: DataRuleType = { key: 'contacts.contact', label: 'Contact', module: 'contacts', actions: [], fields: [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq'], choices: [], variables: [v('me.user_id', 'Me', false, ['eq'])] },
  { name: 'active', label: 'Active', kind: 'bool', tree: null, ops: ['eq'], choices: [], variables: [], role: 'state' },
] }

describe("a person's Access", () => {
  it('Edit and Delete rows, read-only, each with the source that gives it; a key not held shows no rows', async () => {
    const client = stub({ access: vi.fn(async () => PERSON), dataRuleTypes: async () => [TYPE] })
    wrap(<PersonAccess client={client} userId={5} />)
    expect(client.access).not.toHaveBeenCalledWith('role', 5)
    const edit = await screen.findByRole('button', { name: /^Contact, Edit rows: While Active/ })
    fireEvent.click(edit)
    const li = (t: string) => (_: string, el: Element | null) => el?.tagName === 'LI' && el.textContent === t
    expect(await screen.findByText(li('Writer: Active is Yes'))).toBeInTheDocument()       // admit: the Edit row's source
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    fireEvent.click(screen.getByRole('button', { name: /^Contact, Delete rows: Same as View/ }))
    expect(await screen.findByText(li('Writer: Same as View (its View rows)'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Contact, Export rows/ })).toBeNull()      // deny: Export not held, no rows
    expect(client.access).toHaveBeenCalledWith('user', 5)
  })
})
