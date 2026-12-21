import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import type { AccessRead, DataRuleType, IdentityClient, RuleNode } from './identity/client'
import { AccessScreen } from './identity/AccessScreen'
import { NoticeScope, OpenRecordProvider, PermissionProvider } from './index'
import { takeOpenRequest } from './resource/viewRequests'
import type { WorkflowMeta } from './resource/listMeta'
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
    dataRuleTypes: async () => TYPES, holders: async () => [], previewDataCell: async () => ({ rows: 1, of: 2 }),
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
