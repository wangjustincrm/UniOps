import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { AskHost, NotificationsPage, PermissionProvider, ViewsProvider, createNotificationClient } from './index'
import type { HttpClient } from './resource/ResourceClient'
import { chooseOption, noticeIn, openTab } from './testing'
import { tellWords } from './criteria/notify/tell'

const MANAGE = 'notifications.rules.manage'
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }
const RULE = { id: 1, event: 'c.off', event_label: 'Contact off', offered: true, name: 'Tell them',
  steps: { id: 's4', kind: 'action', action: 'email', config: { users: ['u1'], roles: [7], record: [], external: 'p•••@x.example' }, next: null }, fields: [],
  recipients: [{ kind: 'user', id: 'u1', label: 'Dana', active: true }, { kind: 'role', id: '7', label: 'Old role', active: false }],
  sentence: 'When a contact is deactivated, send e-mail to Dana.', active: true, version: 4, last_test_at: null, last_test_status: null, last_test_detail: null }
const ROW = { id: 9, at: '2026-12-18T15:20:00Z', event: 'c.off', event_label: 'Contact off', rule_name: 'Tell them', step: 2, record_type: 'c', record_id: null,
  subject: 'Contact off: Maple', people: 'Dana', external: null, test: true, outcome: 'UNCONFIRMED', detail: 'One mail for 480 more records (a rule sends at most 20 separate mails per change)', attempts: 0, sent_at: null }
const OPTIONS = { actions: [{ key: 'email', label: 'Send e-mail' }], roles: [{ id: 3, label: 'Security' }], events: [
  { key: 'c.off', label: 'Contact off', kind: 'Contacts', happens: 'a contact is deactivated', record_type: 'c', fields: [], record: [{ kind: 'record', id: 'owner_id', label: 'Owner', active: true }] },
  { key: 'i.bad', label: 'Import failed', kind: 'Imports', happens: 'an import fails', record_type: 'i', fields: [], record: [] }] }

beforeAll(() => {  // no wide window: the outline
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})

function show(granted: string[] = [MANAGE], props: { rules?: boolean; history?: boolean } = {}, rule: unknown = RULE, byName = true, row: unknown = ROW) {
  const get = vi.fn(async (url: string) => {
    if (url.includes('/meta')) return META
    if (url.endsWith('/options')) return OPTIONS
    if (url.includes('/people?q=')) return [{ user_id: 'u9', name: 'Zoe' }]
    if (url.endsWith('/allowed')) return { write: { allowed: true }, remove: { allowed: true } }
    if (url.includes('/records?q=')) return byName ? { by_name: true, items: [
      { id: '12', name: 'Ali Smith', hint: '#12 · Maple' }, { id: '13', name: 'Ali Smith', hint: '#13 · Harbour' }] } : { by_name: false, items: [] }
    if (url.endsWith('try?record=12')) return TRIED
    if (url.includes('try?')) throw { body: { error: { code: 'not_found', message: 'Contact 13 not found', details: {} } } }
    if (url.startsWith('/notifications')) return { items: [row], total: 1 }
    const tested = post.mock.calls.some((c) => String(c[0]).endsWith('/test'))  // a test changes its Last test
    return { items: [tested ? { ...(rule as object), version: 5, last_test_status: 'SENT' } : rule], total: 1 }
  })
  const post = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => RULE)
  const patch = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => RULE)
  const http = { get, post, patch, put: patch } as unknown as HttpClient
  const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ViewsProvider client={views}>
    <AskHost /><PermissionProvider can={(k) => granted.includes(k)}><NotificationsPage client={createNotificationClient(http)} {...props} /></PermissionProvider>
  </ViewsProvider></QueryClientProvider>)
  return { get, post, patch }
}

async function openRule(tab = 'Steps') {
  fireEvent.click(await screen.findByText('Tell them'))
  const sheet = await screen.findByRole('dialog')
  await openTab(sheet, tab)
  return sheet
}
const TRIED = { record: 'Contact #12', told: true, summary: 'If this happened to it now, 2 people would be told.', path: [
  { node: 'c', step: 1, kind: 'check', result: true, lines: ['Company is Maple'], action: null, people: [], external: 0, note: null },
  { node: 's4', step: 2, kind: 'action', result: null, lines: [], action: 'email', people: ['Dana'], external: 1, note: null }] }

describe('NotificationsPage', () => {
  it('lists each rule in the server\'s sentence, and the history on its tab with a mail never confirmed said so', async () => {
    show()
    expect(await screen.findByText(RULE.sentence)).toBeInTheDocument()
    expect(screen.getByText('Not tested')).toBeInTheDocument()
    await openTab(document.body, 'History')
    expect(await screen.findByText('Contact off: Maple')).toBeInTheDocument()
    expect(screen.getByText('Not confirmed')).toBeInTheDocument()
    expect(screen.getByText('Test')).toBeInTheDocument()
  })

  it('a new rule says itself while it is written, offers the record\'s people of its event only, and sends lists', async () => {
    const { post } = show()
    fireEvent.click(await screen.findByRole('button', { name: /^New/ }))
    const form = await screen.findByRole('dialog')
    await waitFor(() => expect(within(form).getByLabelText(/^When/)).toHaveFocus())  // the first field, not Close
    expect(within(form).queryByText('From the record')).toBeNull()
    expect(within(form).getByText('Choose an event…')).toBeInTheDocument()
    fireEvent.click(within(form).getByRole('button', { name: /^(Create|Save)/ }))
    expect(await within(form).findByText('Choose what the rule waits for')).toBeInTheDocument()
    await chooseOption(within(form).getByLabelText(/^When/), 'Import failed')
    expect(within(form).queryByText('From the record')).toBeNull()
    await chooseOption(within(form).getByLabelText(/^When/), 'Contact off')
    expect(within(form).getByText('From the record')).toBeInTheDocument()
    expect(within(form).getByText('Everyone named here gets the mail, whether or not they may open the record.')).toBeInTheDocument()
    expect(within(form).getByText('When a contact is deactivated, send e-mail to nobody.')).toBeInTheDocument()
    fireEvent.change(within(form).getByLabelText(/^Rule name/), { target: { value: 'N' } })
    fireEvent.click(within(form).getByRole('button', { name: /^(Create|Save)/ }))
    expect(await within(form).findByText('Say who is told: at least one person, role or address.')).toBeInTheDocument()
    expect(post).not.toHaveBeenCalled()  // a rule that tells nobody is not saved
    fireEvent.change(within(form).getByLabelText(/^External addresses/), { target: { value: 'a@x.example, A@x.example' } })
    expect(within(form).getByText('When a contact is deactivated, send e-mail to 1 external address.')).toBeInTheDocument()
    fireEvent.click(within(form).getByRole('button', { name: /^(Create|Save)/ }))
    await waitFor(() => expect(post).toHaveBeenCalled())
    expect(post.mock.calls[0]).toEqual(['/notification-rules', { event: 'c.off', name: 'N',
      steps: { id: 's1', kind: 'action', action: 'email', config: { users: [], roles: [], record: [], external: 'a@x.example, A@x.example' }, next: null } }])
  })

  it('the test goes to the rule\'s own route, and what it says stays over the list\'s own refresh', async () => {
    const { post, get } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Send me a test' }))
    await waitFor(() => expect(post.mock.calls.map((c) => c[0])).toEqual(['/notification-rules/1/test']))
    const done = 'Test on its way to your own address; Last test says how it went'
    await waitFor(() => expect(noticeIn()).toHaveTextContent(done))
    const reads = get.mock.calls.length
    await new Promise((ok) => setTimeout(ok, 700))
    expect(get.mock.calls.length).toBe(reads)  // the list had read again before it was said
    expect(noticeIn()).toHaveTextContent(done)
  })

  it('a reader has no New and no test; a manager\'s people are searched on the server as they type', async () => {
    const reader = show([])
    await screen.findByText(RULE.sentence)
    expect(screen.queryByRole('button', { name: 'Send me a test' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^New/ })).toBeNull()
    expect(reader.get.mock.calls.some(([u]) => String(u).includes('/people'))).toBe(false)
    cleanup()
    const { get } = show([MANAGE])
    fireEvent.click(await screen.findByRole('button', { name: /^New/ }))
    const form = await screen.findByRole('dialog')
    await chooseOption(within(form).getByLabelText(/^When/), 'Import failed')
    const people = within(form).getByRole('combobox', { name: 'People' })
    fireEvent.change(people, { target: { value: 'zo & e' } })
    fireEvent.click(await screen.findByRole('option', { name: 'Zoe' }))
    expect(get.mock.calls.map(([u]) => u)).toContain('/notification-rules/people?q=zo%20%26%20e')
    expect(within(form).getByText('When an import fails, send e-mail to Zoe.')).toBeInTheDocument()
    expect(within(form).getByRole('button', { name: 'Remove Zoe' })).toBeInTheDocument()
  })

  it('the Steps tab is the rule\'s step builder: whom it has by name, and Save sends the whole tree with its version', async () => {
    const { patch } = show()
    const sheet = await openRule()
    fireEvent.keyDown(await within(sheet).findByRole('button', { name: /^Actions: Send e-mail/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: /^Edit/ }))
    const panel = await screen.findByRole('dialog', { name: 'Send e-mail' })
    expect(within(panel).getByRole('button', { name: 'Remove Old role (inactive)' })).toBeInTheDocument()
    expect(within(panel).getByText('A hidden address (•••) stays as it is unless you change it.')).toBeInTheDocument()
    expect(within(panel).getByText('From the record')).toBeInTheDocument()
    expect(within(panel).getByText('Everyone named here gets the mail, whether or not they may open the record.')).toBeInTheDocument()
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove Dana' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Save steps' }))
    await waitFor(() => expect(patch).toHaveBeenCalled())
    expect(String(patch.mock.calls[0][0])).toContain('version=4')
    expect(patch.mock.calls[0][1]).toEqual({ steps: { ...RULE.steps, config: { ...RULE.steps.config, users: [] } } })
  })

  it('leaving unsaved steps for Try may save them first', async () => {
    const { patch } = show()
    const sheet = await openRule()
    fireEvent.keyDown(await within(sheet).findByRole('button', { name: /^Actions: Send e-mail/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: /^Edit/ }))
    const panel = await screen.findByRole('dialog', { name: 'Send e-mail' })
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove Dana' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    const tryTab = within(sheet).getByRole('tab', { name: /^Try/ })
    fireEvent.mouseDown(tryTab, { button: 0 })
    const asked = await screen.findByRole('dialog', { name: 'Discard your changes?' })
    expect(within(asked).getByRole('button', { name: 'Discard' })).toBeInTheDocument()  // still offered
    fireEvent.click(within(asked).getByRole('button', { name: 'Save and try' }))
    await waitFor(() => expect(patch).toHaveBeenCalled())
    await waitFor(() => expect(tryTab).toHaveAttribute('aria-selected', 'true'))  // then on the Try tab
  })

  it('what the server refuses stands on its step, and the edit is kept', async () => {
    const { patch } = show()
    patch.mockRejectedValue({ body: { error: { code: 'notification.steps', message: 'step 1: Zoe has no e-mail address',
      details: { field: 'steps', problems: [{ node: 's4', problem: 'Zoe has no e-mail address' }] } } } })
    const sheet = await openRule()
    fireEvent.keyDown(await within(sheet).findByRole('button', { name: /^Actions: Send e-mail/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: /^Edit/ }))
    const panel = await screen.findByRole('dialog', { name: 'Send e-mail' })
    fireEvent.click(within(panel).getByRole('button', { name: 'Remove Dana' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Save steps' }))
    const review = await within(sheet).findByRole('region', { name: 'Review steps' })
    expect(await within(review).findByText('Zoe has no e-mail address.')).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: 'Save steps' })).toBeDisabled()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Undo' }))
    expect(within(review).queryByText('Zoe has no e-mail address.')).toBeNull()
  })

  it('Try finds a record by name, two of one name told apart', async () => {
    const { get } = show()
    const sheet = await openRule('Try')
    const field = await within(sheet).findByRole('combobox', { name: 'Record' })
    await waitFor(() => expect(field).toBeEnabled())
    fireEvent.click(field)
    fireEvent.change(await screen.findByLabelText('Record: search'), { target: { value: 'ali' } })
    fireEvent.click(await screen.findByRole('option', { name: /Ali Smith.*#12 · Maple/ }))
    expect(get.mock.calls.map(([u]) => u)).toContain('/notification-rules/1/records?q=ali')
    fireEvent.click(within(sheet).getByRole('button', { name: 'Try' }))
    expect(await within(sheet).findByText(/Contact #12: If this happened/)).toBeInTheDocument()
  })

  it('of a kind with no name, by number: the way it goes, who would be told; a record not found is said', async () => {
    const { get } = show([MANAGE], {}, RULE, false)
    const sheet = await openRule('Try')
    expect(await within(sheet).findByText(/^Its number: the Audit log shows it/)).toBeInTheDocument()
    fireEvent.change(within(sheet).getByLabelText('Record'), { target: { value: '12' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Try' }))
    expect(await within(sheet).findByText(/Contact #12: If this happened to it now, 2 people would be told\./)).toBeInTheDocument()
    expect(within(sheet).getByText('Step 1. It matches: Then')).toBeInTheDocument()
    expect(within(sheet).getByText('Company is Maple')).toBeInTheDocument()
    expect(within(sheet).getByText('Step 2. Send e-mail to Dana, 1 external address')).toBeInTheDocument()
    expect(get.mock.calls.map(([u]) => u)).toContain('/notification-rules/1/try?record=12')
    fireEvent.change(within(sheet).getByLabelText('Record'), { target: { value: '13' } })
    expect(within(sheet).queryByText(/Contact #12/)).toBeNull()  // an answer never stands beside another record
    fireEvent.click(within(sheet).getByRole('button', { name: 'Try' }))
    expect(await within(sheet).findByText('Contact 13 not found')).toBeInTheDocument()
  })

  it('who may only read sees the steps without edits and no Try', async () => {
    show([])
    const sheet = await openRule()
    expect(await within(sheet).findByText('Always: send e-mail to Dana, everyone with the role Old role (inactive) and 1 external address.')).toBeInTheDocument()
    expect(within(sheet).queryByRole('button', { name: 'Save steps' })).toBeNull()
    expect(within(sheet).queryByRole('tab', { name: 'Try' })).toBeNull()
  })

  it('a message opens in full: why it was not sent, whole', async () => {
    show([], { rules: false })
    fireEvent.click(await screen.findByText('Contact off: Maple'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText(`${ROW.detail}.`)).toBeInTheDocument()
    expect(within(sheet).getByText('Not confirmed')).toBeInTheDocument()
  })

  it('a mail not sent says what to do next', async () => {
    show([], { rules: false }, RULE, true, { ...ROW, outcome: 'FAILED', detail: 'The mail server did not take it (3 tries)' })
    const next = 'The mail server did not take it (3 tries). It is not tried again; ask IT to check the mail server.'
    expect(await screen.findByText(next)).toBeInTheDocument()  // in the list
    fireEvent.click(screen.getByText('Contact off: Maple'))
    expect(within(await screen.findByRole('dialog')).getByText(next)).toBeInTheDocument()
  })

  it('shows only the tabs it is given', async () => {
    show([], { rules: false })
    expect(await screen.findByText('Contact off: Maple')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Rules' })).toBeNull()
  })
})

it('who is told, in words: an address is counted once and never written', () => {
  expect(tellWords({ users: ['Dana'], roles: ['Security'], record: ["Owner's managers"], external: 'a@x.example; b@x.example' }))
    .toEqual(['Dana', 'everyone with the role Security', "the record's owner's managers", '2 external addresses'])
  expect(tellWords({ users: [], roles: [], record: [], external: null })).toEqual([])
})
