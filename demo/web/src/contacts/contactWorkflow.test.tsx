// The contacts' workflow on the demo's pages (components.md §5), over a fetch stub: the Workflow page names the roles that
// hold each step's key now (retired ones not, one holding a broader key too), and a contact's record shows its state and
// steps while its form never carries the status.
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { PermissionProvider } from '@uniops/base-ui'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ContactsPage from './ContactsPage'
import ContactWorkflowPage from './ContactWorkflowPage'

const parts = (verb: string, from: string[]) => ({ verb, one: 'contact', many: 'contacts', from, criteria: null, reason: 'none', then: [], system: false })
const FLOW = { name: 'contact', field: 'status',
  states: [{ key: 'lead', label: 'Lead', tone: 'info', help: '', final: false, flags: [] }, { key: 'active', label: 'Active', tone: 'success', help: '', final: false, flags: [] }],
  transitions: [
    { id: 'activate', label: 'Activate', from: ['lead'], to: 'active', key: 'contacts.status', reason: 'none', confirm: null, sends: null, system: false, condition: false, parts: parts('activate', ['Lead']) },
    { id: 'undo', label: 'Undo', from: ['active'], to: 'lead', key: 'contacts.archive', reason: 'none', confirm: null, sends: null, system: false, condition: true, parts: parts('undo', ['Active']) }] }
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
  capabilities: { export: null, suggest: false, history: true, actions: [], workflow: FLOW } }
const ADA = { id: 7, name: 'Ada L', email: 'ada@example.com', phone: null, company: null, city: null, status: 'lead', active: true,
  owner_name: null, org_unit_name: null, version: 3, created_at: '2026-12-01T00:00:00Z', created_by_name: 'x', updated_at: null, updated_by_name: null }
const node = (key: string, label: string, more: object = {}) => ({ key, label, parent: null, requires_feature: null, zones: null, held: true, children: [], ...more })
const TREE = [{ name: 'contacts', label: 'Contacts', permissions: [node('contacts.read', 'View contacts', { children: [
  node('contacts.status', 'Activate contacts', { included_in: [{ key: 'contacts.all', label: 'All of contacts' }] }), node('contacts.archive', 'Archive contacts')] })] }]
const ROLES = [{ id: 1, label: 'Editor', active: true }, { id: 2, label: 'Old editor', active: false }, { id: 3, label: 'Boss', active: true }, { id: 4, label: 'Reader', active: true }]
const KEYS: Record<number, string[]> = { 1: ['contacts.status', 'contacts.archive'], 2: ['contacts.status'], 3: ['contacts.all'], 4: ['contacts.read'] }
const accessOf = (id: number) => {
  const cell = { key: 'contacts.read', key_label: 'x', given: true, parent: null, lock: null }, same = { mode: 'same', blocks: [], yours: { all: true, conditions: [] } }
  return { owner: 'role', owner_id: id, owner_label: 'x', owner_key: 'x', owner_active: true, version: 1, zone: null, is_default: false, zones: [], locks: {}, scopes_shown: true, unknown: [],
    modules: [{ name: 'contacts', label: 'Contacts', system: false, more: [], entities: [{ record_type: 'contacts.contact', label: 'Contact', children: [],
      cells: { view: cell, create: cell, edit: cell, delete: cell, export: cell },
      scope: { mode: 'all', blocks: [], lock: null, actions: { write: same, 'move:contact.undo': same }, moves: [{ action: 'move:contact.undo', label: 'Undo', verb: 'undo', key: 'contacts.archive', key_label: 'x' }] } }] }] }
}
let moved: boolean  // someone else activated Ada in another tab
let sent: { path: string; method: string; body: unknown }[]

beforeEach(() => {
  sent = []
  moved = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input instanceof Request ? input.url : input), 'http://t')
    const path = url.pathname.replace(/^\/api\/v1/, ''), method = (init?.method ?? 'GET').toUpperCase()
    const json = (b: unknown) => new Response(JSON.stringify(b), { headers: { 'content-type': 'application/json' } })
    if (method !== 'GET') sent.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null })
    if (path === '/contacts/meta') return json(META)
    if (path === '/contacts/actions/activate') {
      moved = true
      return json({ action: 'activate', dry_run: true, counts: { done: 0, skipped: 0, failed: 1 },
        results: [{ id: 7, status: 'failed', code: 'workflow.moved', reason: 'Someone else changed this record: it is now Active.' }] })
    }
    if (path === '/contacts/7/allowed') return json({ write: { allowed: true, code: null, reason: null }, remove: { allowed: true, code: null, reason: null },
      transitions: moved ? [] : [{ id: 'activate', label: 'Activate', to: 'active', reason: 'none', allowed: true, why_not: null }] })
    if (path === '/contacts/7/audit') return json([{ id: 1, at: '2026-12-01T00:00:00Z', user_name: 'Dana', action: 'create', before: null, after: { status: 'lead' }, reason: null }])
    if (path === '/contacts/7') return json({ ...ADA, version: 4 })
    if (path === '/contacts') return json({ items: [moved ? { ...ADA, status: 'active', version: 4 } : ADA], total: 1 })
    if (path === '/identity/permissions') return json(TREE)
    const access = /^\/identity\/roles\/(\d+)\/access$/.exec(path)
    if (access) return json(accessOf(Number(access[1])))
    if (path === '/identity/data-rules/types') return json([{ key: 'contacts.contact', label: 'Contact', module: 'contacts', actions: [], fields: [] }])
    if (path === '/identity/roles') return json({ items: ROLES, total: ROLES.length })
    const role = /^\/identity\/roles\/(\d+)\/permissions$/.exec(path)
    if (role) return json({ role_id: Number(role[1]), role_active: true, role_zone: null, keys: KEYS[Number(role[1])], history: [] })
    return json([])
  })
})
afterEach(() => vi.restoreAllMocks())

const page = (el: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
  <PermissionProvider can={() => true}><MemoryRouter>{el}</MemoryRouter></PermissionProvider></QueryClientProvider>)

it('the Workflow page names the live roles that hold each step’s key, and its words', async () => {
  page(<ContactWorkflowPage />)
  const list = await screen.findByRole('list', { name: 'Contacts workflow' })
  const detail = document.querySelector('[data-workflow-detail]') as HTMLElement
  fireEvent.click(within(list).getAllByRole('button', { name: /^Activate/ })[0])
  expect(detail).toHaveTextContent('Editor or Boss can activate a contact while it is Lead.')  // Boss: a broader key; the retired role not
  expect(detail).toHaveTextContent('Needs the permission “Activate contacts”')
  fireEvent.click(within(list).getAllByRole('button', { name: /^Undo/ })[0])
  expect(detail).toHaveTextContent('Editor can undo a contact while it is Active.')
  // its criteria, on the record type the server names: edited here for the one role that holds its key
  expect(await screen.findByRole('button', { name: 'Edit criteria: Editor, Undo' })).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Edit criteria/ })).toHaveLength(1)
  fireEvent.click(within(list).getAllByRole('button', { name: /^Activate/ })[0])
  expect(await screen.findByRole('button', { name: 'Open the Access tab of Boss' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Edit criteria/ })).toBeNull()
})

it('a contact shows its state, its steps and their history; its form has Enabled and never the status', async () => {
  page(<ContactsPage />)
  fireEvent.click(await screen.findByText('Ada L'))
  const sheet = await screen.findByRole('dialog')
  const bar = await waitFor(() => { const e = sheet.querySelector('[data-record-status]'); expect(e).not.toBeNull(); return e as HTMLElement })
  expect(within(bar).getByText('Lead')).toBeInTheDocument()
  expect(await within(bar).findByText(/^for \d+ days$/)).toBeInTheDocument()                    // from its history
  expect(await within(bar).findByRole('button', { name: 'Activate' })).toBeInTheDocument()
  expect(within(sheet).getByLabelText('Enabled')).toBeChecked()
  expect(within(sheet).queryByLabelText('Status')).toBeNull()
  fireEvent.change(within(sheet).getByLabelText('City'), { target: { value: 'Regina' } })
  fireEvent.click(within(sheet).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent).toEqual([{ path: '/contacts/7', method: 'PUT', body: { city: 'Regina' } }]))
  fireEvent.mouseDown(within(sheet).getByRole('tab', { name: 'Status history' }), { button: 0 })
  expect(await within(sheet).findByText('Created, by Dana')).toBeInTheDocument()
})

it('a contact someone else moved: only why, the drawer shows the new state, and what was typed in the form stays', async () => {
  page(<ContactsPage />)
  fireEvent.click(await screen.findByText('Ada L'))
  const sheet = await screen.findByRole('dialog')
  fireEvent.change(await within(sheet).findByLabelText('City'), { target: { value: 'Regina' } })
  fireEvent.click(await within(sheet).findByRole('button', { name: 'Activate' }))
  const why = await screen.findByText('Someone else changed this record: it is now Active.')
  const step = why.closest('[role=dialog]') as HTMLElement
  expect(step).not.toBe(sheet)
  expect(step).not.toHaveTextContent(/none of them|left out/)
  const bar = sheet.querySelector('[data-record-status]') as HTMLElement
  await waitFor(() => expect(bar).toHaveTextContent('Active'))
  await waitFor(() => expect(within(bar).queryByText('Activate')).toBeNull())
  fireEvent.click(within(within(step).getByRole('group', { name: 'Form actions' })).getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(step).not.toBeInTheDocument())
  expect(screen.queryByRole('alertdialog')).toBeNull()                       // closing it asks nothing about the form's edits
  expect(within(sheet).getByLabelText('City')).toHaveValue('Regina')
  // the step changed none of the form's fields: the form took the new version around what was typed, nothing to decide
  await waitFor(() => expect(within(sheet).queryByText('Someone else saved this record meanwhile')).toBeNull())
})

it('selected contacts: the steps open to at least one of them are offered beside Set city; the server is asked before anything moves', async () => {
  page(<ContactsPage />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Ada L' }))
  const bar = await screen.findByRole('toolbar', { name: 'Selected records' })
  expect(within(bar).getByRole('button', { name: 'Set city (up to 1)' })).toBeInTheDocument()
  expect(within(bar).queryByRole('button', { name: /^Undo/ })).toBeNull()                       // Ada is a Lead: not open to her
  fireEvent.click(within(bar).getByRole('button', { name: 'Activate (up to 1)' }))
  const dialog = await screen.findByRole('dialog', { name: 'Activate: 1 contact' })
  expect(await within(dialog).findByText('It applies to none of them.')).toBeInTheDocument()   // someone else was first
  expect(within(dialog).getByText('Ada L: Someone else changed this record: it is now Active.')).toBeInTheDocument()
  expect(sent).toEqual([{ path: '/contacts/actions/activate', method: 'POST', body: { ids: { 7: 3 }, dry_run: true } }])
})
