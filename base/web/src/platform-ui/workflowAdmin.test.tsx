import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import type { AccessRead, DataRuleType, IdentityClient, RuleNode } from './identity/client'
import { AccessScreen } from './identity/AccessScreen'
import { NoticeScope, OpenRecordProvider, PermissionProvider } from './index'
import { takeOpenRequest, takeViewRequest } from './resource/viewRequests'
import type { WorkflowMeta } from './resource/listMeta'
import { personSteps } from './criteria/flow/stepAccess'
import { WorkflowAdmin } from './criteria/flow/WorkflowAdmin'

// components.md §4 (r3): on the Workflow page, which records each role may take a step on, read and changed through the
// same access routes as the role's Access tab: one setting, two places.

const ACTIVE: RuleNode = { field: 'active', op: 'eq', value: true }
const TYPES: DataRuleType[] = [{ key: 'crm.contact', label: 'Contact', module: 'crm', actions: [], fields: [
  { name: 'active', label: 'Active', kind: 'bool', tree: null, ops: ['eq'], choices: [], variables: [], role: 'state' },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq'], choices: [], variables: [] }] }]
const step = (id: string, label: string, condition: boolean) => ({ id, label, from: ['lead'], to: 'done', key: `crm.${id}`, reason: 'none' as const, confirm: null, sends: null, system: false, condition,
  parts: { verb: label.toLowerCase(), one: 'contact', many: 'contacts', from: ['Lead'], criteria: null, reason: 'none' as const, then: [], system: false } })
const FLOW: WorkflowMeta = { name: 'contact', field: 'status', transitions: [step('archive', 'Archive', true), step('activate', 'Activate', false)],
  states: [{ key: 'lead', label: 'Lead', tone: 'info', help: '', final: false, flags: [] }, { key: 'done', label: 'Done', tone: 'neutral', help: '', final: true, flags: [] }] }
const ARCHIVE = 'move:contact.archive' as const
const yours = { all: true, conditions: [] }
const block = (condition: RuleNode) => ({ id: 1, mode: 'conditions' as const, condition, label: null, created_at: '2026-12-01T00:00:00Z', created_by_name: 'x', revoked_at: null, revoked_by_name: null })

function access(id: number, over: { lock?: { code: string; message: string } | null; shown?: boolean; rows?: RuleNode } = {}): AccessRead {
  const cell = { key: 'crm.edit', key_label: 'Edit contacts', given: true, parent: null, lock: null }
  return { owner: 'role', owner_id: id, owner_label: id === 1 ? 'Editor' : 'Boss', owner_key: `r${id}`, owner_active: true, version: 5, zone: null, is_default: false, zones: [],
    locks: { keys: null, zone: null, default: null }, scopes_shown: over.shown ?? true, unknown: [],
    modules: [{ name: 'crm', label: 'CRM', system: false, more: [{ ...cell, key: 'crm.archive', key_label: 'Archive contacts', depth: 0 }], entities: [{ record_type: 'crm.contact', label: 'Contact', children: [],
      cells: { view: cell, create: cell, edit: cell, delete: cell, export: cell },
      scope: over.shown === false ? null : { mode: 'all', blocks: [], lock: over.lock ?? null, yours,
        moves: [{ action: ARCHIVE, label: 'Archive', verb: 'archive', key: 'crm.archive', key_label: 'Archive contacts' }],
        actions: { write: { mode: 'conditions', blocks: [block({ field: 'city', op: 'eq', value: 'York' })], yours },
          [ARCHIVE]: over.rows ? { mode: 'conditions', blocks: [block(over.rows)], yours } : { mode: 'same', blocks: [], yours } } } }] }] } as AccessRead
}
function client(reads: Record<number, AccessRead>, over: object = {}) {
  return {
    permissionTree: async () => [{ name: 'crm', label: 'CRM', permissions: ['archive', 'activate'].map((k) => ({ key: `crm.${k}`, label: `${k} contacts`, children: [] })) }],
    roles: { basePath: '/identity/roles', list: async () => ({ items: [{ id: 1, label: 'Editor', active: true }, { id: 2, label: 'Boss', active: true }, { id: 3, label: 'Old', active: false }], total: 3 }) },
    rolePermissions: async () => ({ keys: ['crm.archive', 'crm.activate'] }),
    users: { list: async () => ({ items: [], total: 0 }) }, dataRuleTypes: async () => TYPES, holders: async () => [], previewDataCell: async () => ({ rows: 1, of: 2 }),
    access: vi.fn(async (_: string, id: number) => reads[id]), changeRoleAccess: vi.fn(async (id: number) => reads[id]), ...over,
  } as unknown as IdentityClient & { changeRoleAccess: ReturnType<typeof vi.fn>; access: ReturnType<typeof vi.fn> }
}
const show = (c: IdentityClient, { can = () => true, go = vi.fn(), ui }: { can?: (k: string) => boolean; go?: (to: string) => void; ui?: React.ReactNode } = {}) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><OpenRecordProvider navigate={go}><NoticeScope>
      {ui ?? <WorkflowAdmin client={c} workflow={FLOW} recordType="crm.contact" label="Flow" />}</NoticeScope></OpenRecordProvider></PermissionProvider></QueryClientProvider>)
const choose = async (name: RegExp) => fireEvent.click(within(await screen.findByRole('list', { name: 'Flow' })).getAllByRole('button', { name })[0])
const line = async (id: number) => waitFor(() => { const e = document.querySelector(`[data-role="${id}"]`); expect(e).not.toBeNull(); expect(e).not.toHaveTextContent('…'); return e as HTMLElement })

describe('WorkflowAdmin', () => {
  it('a step with criteria of its own: each live role with its rows; edited, saved as one change with a reason and the version', async () => {
    const c = client({ 1: access(1, { rows: ACTIVE }), 2: access(2) })
    show(c)
    await choose(/^Archive/)
    expect(await line(1)).toHaveTextContent('EditorWhile Active')
    expect(await line(2)).toHaveTextContent('BossSame as Edit: every contact it may edit')
    expect(document.querySelector('[data-role="3"]')).toBeNull()                        // a retired role
    fireEvent.click(screen.getByRole('button', { name: 'Edit criteria: Boss, Archive' }))
    const panel = await screen.findByRole('complementary', { name: 'Boss · Archive: which contacts' })
    fireEvent.click(within(panel).getByRole('button', { name: 'While Active' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    expect(await line(2)).toHaveTextContent('While Active: Active is Yes (not saved yet)')
    expect(c.changeRoleAccess).not.toHaveBeenCalled()
    // the other role waits: one role's change at a time
    expect(screen.getByRole('button', { name: 'Edit criteria: Editor, Archive' })).toHaveAttribute('aria-disabled', 'true')
    const bar = screen.getByRole('region', { name: 'Unsaved changes' })
    expect(bar).toHaveTextContent('Boss: Contact › Archive rows: Same as Edit → While Active')
    fireEvent.change(within(bar).getByRole('textbox'), { target: { value: 'only live ones' } })
    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: 'Save' })) })
    expect(c.changeRoleAccess).toHaveBeenCalledWith(2, { reason: 'only live ones', base_version: 5,
      scopes: [{ record_type: 'crm.contact', action: ARCHIVE, mode: 'conditions', condition: ACTIVE }] })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull())
  })
  it('a change not saved yet survives a look at another step', async () => {
    show(client({ 1: access(1), 2: access(2) }))
    await choose(/^Archive/)
    await line(1)
    fireEvent.click(screen.getByRole('button', { name: 'Edit criteria: Editor, Archive' }))
    fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: 'While Active' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Close the panel' })) })   // closing keeps a finished change
    await choose(/^Activate/)
    expect(screen.getByRole('region', { name: 'Unsaved changes' })).toBeInTheDocument()
    await choose(/^Archive/)
    expect(await line(1)).toHaveTextContent('While Active: Active is Yes (not saved yet)')
  })
  it('a step without: "Follows Edit", the rows of Edit, and the way to the Access tab; no editor', async () => {
    const go = vi.fn()
    show(client({ 1: access(1), 2: access(2) }), { go })
    await choose(/^Activate/)
    expect(await screen.findByText(/^Follows Edit: a role may activate the contacts it may edit/)).toBeInTheDocument()
    expect(await line(1)).toHaveTextContent('City is "York"')
    expect(screen.queryByRole('button', { name: /^Edit criteria/ })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: 'Open the Access tab of Editor' }))
    expect(go).toHaveBeenCalledWith('/roles')
    expect(takeOpenRequest('/identity/roles')).toEqual({ id: 1, tab: 'access' })
  })
  it('who may not change roles reads the rows and gets no button; who may not see data access gets the sentence only', async () => {
    const c = client({ 1: access(1, { lock: { code: 'no_manage', message: 'you may not change data access' }, rows: ACTIVE }), 2: access(2, { shown: false }) })
    const { unmount } = show(c)
    await choose(/^Archive/)
    expect(await line(1)).toHaveTextContent('While Active')
    expect(await line(2)).toHaveTextContent('Not shown to you')
    expect(screen.queryByRole('button', { name: /^Edit criteria/ })).toBeNull()
    unmount()
    c.access.mockClear()
    show(c, { can: (k) => k !== 'identity.data_rules.read' })
    await choose(/^Archive/)
    expect(screen.getByText('Editor or Boss can archive a contact while it is Lead.')).toBeInTheDocument()
    expect(document.querySelector('[data-workflow-records]')).toBeNull()
    expect(c.access).not.toHaveBeenCalled()
  })
  it('a refusal stays on its change, in the server’s words; nothing is lost', async () => {
    const refused = Object.assign(new Error('refused'), { body: { error: { code: 'role_access.refused', message: 'nothing was saved',
      details: { cells: [{ part: 'scope', record_type: 'crm.contact', action: ARCHIVE, code: 'data_rule.escalation', message: 'you archive only part of these' }] } } } })
    show(client({ 1: access(1), 2: access(2) }, { changeRoleAccess: vi.fn(async () => { throw refused }) }))
    await choose(/^Archive/)
    await line(1)
    fireEvent.click(screen.getByRole('button', { name: 'Edit criteria: Editor, Archive' }))
    const panel = await screen.findByRole('complementary')
    fireEvent.click(within(panel).getByRole('button', { name: 'While Active' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    const bar = screen.getByRole('region', { name: 'Unsaved changes' })
    fireEvent.change(within(bar).getByRole('textbox'), { target: { value: 'try it' } })
    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: 'Save' })) })
    await waitFor(() => expect(bar).toHaveTextContent('refused: you archive only part of these'))
    expect(await line(1)).toHaveTextContent('not saved yet')
  })
  it('one setting in two places: a save here is what the role’s Access tab shows, with no reload', async () => {
    const reads: Record<number, AccessRead> = { 1: access(1), 2: access(2) }
    const c = client(reads, { changeRoleAccess: vi.fn(async (id: number) => (reads[id] = access(id, { rows: ACTIVE }))) })
    show(c, { ui: <><WorkflowAdmin client={c} workflow={FLOW} recordType="crm.contact" label="Flow" /><AccessScreen client={c} owner="role" ownerId={1} /></> })
    await choose(/^Archive/)
    await line(1)
    expect(await screen.findByRole('gridcell', { name: /^Contact › Archive, Edit: given\. rows: Same as Edit/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit criteria: Editor, Archive' }))
    const panel = await screen.findByRole('complementary')
    fireEvent.click(within(panel).getByRole('button', { name: 'While Active' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply' }))
    const bar = screen.getByRole('region', { name: 'Unsaved changes' })
    fireEvent.change(within(bar).getByRole('textbox'), { target: { value: 'one place' } })
    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: 'Save' })) })
    expect(await screen.findByRole('gridcell', { name: /^Contact › Archive, Edit: given\. rows: While Active/ })).toBeInTheDocument()
  })
})

// Slice 2: how many records stand in each state, and which steps one person may take.
const role = (label: string, over: object = {}) => ({ kind: 'role' as const, role_label: label, role_zone: null, counts_here: true, ...over })
function person(over: { key?: string[]; edit?: ReturnType<typeof role>[]; view?: ReturnType<typeof role>[]; writeRows?: object[]; moveRows?: object[]; active?: boolean; broader?: boolean; shown?: boolean } = {}): AccessRead {
  const base = access(1), m = base.modules[0], e = m.entities[0]
  const cell = (key: string, key_label: string, sources: object[], included_in: object[] = []) => ({ key, key_label, given: sources.length > 0, parent: null, lock: null, sources, included_in })
  const via = role('Editor'), held = over.key ?? ['crm.archive', 'crm.activate'], edit = over.edit ?? [via], view = over.view ?? [via]
  return { ...base, owner: 'user', owner_id: 9, owner_label: 'Nia', owner_active: over.active ?? true, scopes_shown: over.shown ?? true, modules: [{ ...m,
    more: [cell('crm.archive', 'Archive contacts', held.includes('crm.archive') ? [via] : [], over.broader ? [{ key: 'crm.all', label: 'All' }] : []),
      cell('crm.activate', 'Activate contacts', held.includes('crm.activate') ? [via] : []), ...(over.broader ? [cell('crm.all', 'All', [role('Boss')])] : [])].map((c) => ({ ...c, depth: 0 })),
    entities: [{ ...e, cells: { view: cell('crm.read', 'View contacts', view), create: null, edit: cell('crm.edit', 'Edit contacts', edit), delete: null, export: null },
      scope: over.shown === false ? null : { ...e.scope!, sources: view.map((s) => ({ ...s, blocks: [{ ...block(ACTIVE), mode: 'all', condition: null }] })),
        actions: { write: { mode: 'same', blocks: [], sources: edit.map((s) => ({ ...s, blocks: over.writeRows ?? [] })) },
          [ARCHIVE]: { mode: 'same', blocks: [], sources: [{ ...via, blocks: over.moveRows ?? [] }] } } } }] }] } as unknown as AccessRead
}
const verdicts = (r: AccessRead) => Object.fromEntries(personSteps(r, FLOW, 'crm.contact').map((s) => [s.t.id, s.why ?? 'may']))
const NONE = { ...block(ACTIVE), mode: 'none', condition: null }

describe('personSteps', () => {
  it('may: the step’s key, View and Edit, with rows; the first thing missing is why not', () => {
    expect(verdicts(person())).toEqual({ archive: 'may', activate: 'may' })
    expect(verdicts(person({ key: ['crm.activate'] }))).toEqual({ archive: 'they do not hold the permission “Archive contacts”', activate: 'may' })
    expect(verdicts(person({ edit: [] })).activate).toBe('they do not hold the permission “Edit contacts”')
    expect(verdicts(person({ key: [], broader: true }))).toEqual({ archive: 'may', activate: 'they do not hold the permission “Activate contacts”' })
    expect(verdicts(person({ active: false })).archive).toBe('their account is turned off')
  })
  it('holding the keys is not enough where every source gives no rows', () => {
    expect(verdicts(person({ writeRows: [NONE] }))).toEqual({ archive: 'nothing they hold gives them contacts to edit', activate: 'nothing they hold gives them contacts to edit' })
    expect(verdicts(person({ moveRows: [NONE] }))).toEqual({ archive: 'nothing they hold gives them contacts to archive', activate: 'may' })
    expect(verdicts(person({ edit: [role('x', { kind: 'direct' })] })).activate).toBe('nothing they hold gives them contacts to edit')
    expect(verdicts(person({ writeRows: [NONE, block(ACTIVE)] })).activate).toBe('may')                 // one that gives some
  })
})

describe('WorkflowAdmin: counts and a person', () => {
  const page = (groups: unknown) => ({ page: '/contacts', client: { basePath: '/contacts', list: vi.fn(async () => ({ items: [], total: 0, groups })) } })
  const admin = (c: IdentityClient, records: ReturnType<typeof page>) => <WorkflowAdmin client={c} workflow={FLOW} recordType="crm.contact" label="Flow" records={records as never} />
  it('each state says how many, from one read; a click opens the list filtered on it', async () => {
    const go = vi.fn(), records = page([{ key: ['lead'], count: 3 }]), c = client({ 1: access(1), 2: access(2) })
    show(c, { go, ui: admin(c, records) })
    fireEvent.click(await screen.findByRole('button', { name: '3 contacts in Lead: open the list' }))
    expect(go).toHaveBeenCalledWith('/contacts')
    expect(takeViewRequest('contacts')).toEqual({ name: 'Lead', state: { filters: [{ field: 'status', op: 'eq', value: 'lead' }] } })
    expect(screen.getByRole('list', { name: 'Flow' })).toHaveTextContent('No contacts')               // Done: said, nowhere to go
    expect(screen.queryByRole('button', { name: /in Done/ })).toBeNull()
    expect(records.client.list).toHaveBeenCalledTimes(1)
    expect(records.client.list).toHaveBeenCalledWith({ page: 1, pageSize: 1, group: [{ field: 'status' }] })
    expect(screen.getByText('The numbers count the contacts you may see.')).toBeInTheDocument()
  })
  it('a list that does not group: no numbers, never a "No contacts"', async () => {
    const records = page(undefined), c = client({ 1: access(1), 2: access(2) })
    show(c, { ui: admin(c, records) })
    await waitFor(() => expect(records.client.list).toHaveBeenCalled())
    expect(await screen.findByRole('list', { name: 'Flow' })).not.toHaveTextContent('No contacts')
    expect(screen.queryByText(/The numbers/)).toBeNull()
  })
  it('a read of the numbers that fails is said in one line; the workflow is still there', async () => {
    const records = { page: '/contacts', client: { basePath: '/contacts', list: vi.fn(async () => { throw new Error('no') }) } }, c = client({ 1: access(1), 2: access(2) })
    show(c, { ui: admin(c, records as never) })
    expect(await screen.findByText('The numbers could not be read.')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Flow' })).not.toHaveTextContent('contacts')
  })
  it('more people than the list shows: it says so, and typing asks the server', async () => {
    const list = vi.fn(async (q: { search?: string }) => (q.search ? { items: [{ id: 9, login: 'nia', display_name: 'Nia' }], total: 1 }
      : { items: [{ id: 1, login: 'abe', display_name: 'Abe' }], total: 312 }))
    const c = client({ 1: access(1), 2: access(2), 9: person() }, { users: { list } })
    show(c)
    fireEvent.click(await screen.findByRole('combobox', { name: 'Person' }))
    expect(await screen.findByText('Showing the first 50: type to find others.')).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /Nia/ })).toBeNull()
    fireEvent.change(document.querySelector('input[placeholder], input')!, { target: { value: 'nia' } })
    fireEvent.click(await screen.findByRole('option', { name: /Nia/ }))
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'nia', filters: [{ field: 'active', op: 'eq', value: 'true' }] }))
    await waitFor(() => expect(screen.getByRole('status', { name: 'Their steps' })).toHaveTextContent('Nia can archive a contact while it is Lead.'))
  })
  it('a person: what they may take in a sentence with its rows, what not with why; nobody who may not see people gets the question', async () => {
    const c = client({ 1: access(1), 2: access(2), 9: person({ key: ['crm.archive'], moveRows: [block(ACTIVE)] }) },
      { users: { list: async () => ({ items: [{ id: 9, display_name: 'Nia' }], total: 1 }) } })
    const { unmount } = show(c)
    const part = await screen.findByRole('region', { name: 'Who can take these steps?' })
    fireEvent.click(within(part).getByRole('combobox', { name: 'Person' }))
    fireEvent.click(await screen.findByRole('option', { name: /Nia/ }))
    const status = within(part).getByRole('status', { name: 'Their steps' })
    await waitFor(() => expect(status).toHaveTextContent('Nia can archive a contact while it is Lead.'))
    const archive = status.querySelector('[data-step-of=archive]')
    expect(archive).toHaveTextContent('Through Editor.')
    expect(archive).toHaveTextContent('only:Editor: Active is Yes')
    expect(status.querySelector('[data-step-of=activate]')).toHaveTextContent('Nia cannot activate contacts: they do not hold the permission “Activate contacts”.')
    expect(c.access).toHaveBeenCalledWith('user', 9)
    unmount()
    show(c, { can: (k) => k !== 'identity.users.read' })
    await screen.findByRole('list', { name: 'Flow' })
    expect(screen.queryByRole('region', { name: 'Who can take these steps?' })).toBeNull()
  })
})
