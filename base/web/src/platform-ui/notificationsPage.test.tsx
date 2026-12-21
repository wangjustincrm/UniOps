import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NotificationsPage, PermissionProvider, ViewsProvider, createNotificationClient } from './index'
import type { HttpClient } from './resource/ResourceClient'
import { chooseOption, openTab } from './testing'
import { tellWords } from './criteria/notify/tell'

const MANAGE = 'notifications.rules.manage'
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }
const RULE = { id: 1, event: 'c.off', event_label: 'Contact off', offered: true, name: 'Tell them',
  steps: { id: 's4', kind: 'action', action: 'email', config: { users: ['u1'], roles: [7], record: [], external: 'p•••@x.example' }, next: null },
  recipients: [{ kind: 'user', id: 'u1', label: 'Dana', active: true }, { kind: 'role', id: '7', label: 'Old role', active: false }],
  sentence: 'When a contact is deactivated, e-mail Dana.', active: true, version: 4, last_test_at: null, last_test_status: null, last_test_detail: null }
const ROW = { id: 9, at: '2026-12-18T15:20:00Z', event: 'c.off', event_label: 'Contact off', rule_name: 'Tell them', step: 2, record_type: 'c', record_id: null,
  subject: 'Contact off: Maple', people: 'Dana', external: null, test: true, outcome: 'UNCONFIRMED', detail: 'Stands for 480 more records: a rule sends at most 20 mails of their own for one change', attempts: 0, sent_at: null }
const OPTIONS = { actions: [{ key: 'email', label: 'E-mail' }], roles: [{ id: 3, label: 'Security' }], events: [
  { key: 'c.off', label: 'Contact off', kind: 'Contacts', happens: 'a contact is deactivated', record: [{ kind: 'record', id: 'owner_id', label: 'Owner', active: true }] },
  { key: 'i.bad', label: 'Import failed', kind: 'Imports', happens: 'an import fails', record: [] }] }

function show(granted: string[] = [MANAGE], props: { rules?: boolean; history?: boolean } = {}, rule: unknown = RULE) {
  const get = vi.fn(async (url: string) => {
    if (url.includes('/meta')) return META
    if (url.endsWith('/options')) return OPTIONS
    if (url.includes('/people?q=')) return [{ user_id: 'u9', name: 'Zoe' }]
    if (url.endsWith('/allowed')) return { write: { allowed: true }, remove: { allowed: true } }
    if (url === '/notification-rules/1') return rule
    if (url.startsWith('/notifications')) return { items: [ROW], total: 1 }
    return { items: [rule], total: 1 }
  })
  const post = vi.fn(async (..._: unknown[]) => RULE)
  const patch = vi.fn(async (..._: unknown[]) => RULE)
  const http = { get, post, patch, put: patch } as unknown as HttpClient
  const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ViewsProvider client={views}>
    <PermissionProvider can={(k) => granted.includes(k)}><NotificationsPage client={createNotificationClient(http)} {...props} /></PermissionProvider>
  </ViewsProvider></QueryClientProvider>)
  return { get, post, patch }
}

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
    expect(within(form).queryByText('From the record')).toBeNull()
    await chooseOption(within(form).getByLabelText(/^When/), 'Import failed')
    expect(within(form).queryByText('From the record')).toBeNull()
    await chooseOption(within(form).getByLabelText(/^When/), 'Contact off')
    expect(within(form).getByText('From the record')).toBeInTheDocument()
    expect(within(form).getByText('When a contact is deactivated, e-mail nobody.')).toBeInTheDocument()
    fireEvent.change(within(form).getByLabelText(/^Rule name/), { target: { value: 'N' } })
    fireEvent.change(within(form).getByLabelText(/^External addresses/), { target: { value: 'a@x.example, A@x.example' } })
    expect(within(form).getByText('When a contact is deactivated, e-mail 1 external address.')).toBeInTheDocument()
    fireEvent.click(within(form).getByRole('button', { name: /^(Create|Save)/ }))
    await waitFor(() => expect(post).toHaveBeenCalled())
    expect(post.mock.calls[0]).toEqual(['/notification-rules', { event: 'c.off', name: 'N',
      steps: { id: 's1', kind: 'action', action: 'email', config: { users: [], roles: [], record: [], external: 'a@x.example, A@x.example' }, next: null } }])
  })

  it('the test goes to the rule\'s own route', async () => {
    const { post } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Send me a test' }))
    await waitFor(() => expect(post.mock.calls.map((c) => c[0])).toEqual(['/notification-rules/1/test']))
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
    expect(within(form).queryByText(/Hidden addresses/)).toBeNull()
    const people = within(form).getByRole('combobox', { name: 'People' })
    fireEvent.change(people, { target: { value: 'zo & e' } })
    fireEvent.click(await screen.findByRole('option', { name: 'Zoe' }))
    expect(get.mock.calls.map(([u]) => u)).toContain('/notification-rules/people?q=zo%20%26%20e')
    expect(within(form).getByText('When an import fails, e-mail Zoe.')).toBeInTheDocument()
    expect(within(form).getByRole('button', { name: 'Remove Zoe' })).toBeInTheDocument()
  })

  it('a rule\'s own form names whom it already has, retired ones too, and says what a hidden address does', async () => {
    show()
    fireEvent.click(await screen.findByText('Tell them'))
    const form = await screen.findByRole('dialog')
    expect(await within(form).findByRole('button', { name: 'Remove Dana' })).toBeInTheDocument()
    expect(within(form).getByRole('button', { name: 'Remove Old role (inactive)' })).toBeInTheDocument()
    expect(within(form).getByText('Hidden addresses (p•••@x.example) stay as they are unless you change them.')).toBeInTheDocument()
  })

  it('an edit sends the whole step with only what changed changed, its id and its hidden addresses kept', async () => {
    const { patch } = show()
    fireEvent.click(await screen.findByText('Tell them'))
    const form = await screen.findByRole('dialog')
    fireEvent.click(await within(form).findByRole('button', { name: 'Remove Dana' }))
    fireEvent.click(within(form).getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(patch).toHaveBeenCalled())
    expect(patch.mock.calls[0][1]).toEqual({ steps: { ...RULE.steps, config: { ...RULE.steps.config, users: [] } } })
  })

  it('a rule with several steps is said in words, its people not offered here', async () => {
    const steps = { id: 'c', kind: 'check', criteria: { field: 'x', op: 'eq', value: 1 }, then: RULE.steps, otherwise: null }
    const { patch } = show([MANAGE], {}, { ...RULE, steps, sentence: 'When a contact is deactivated: if X is 1, e-mail Dana.' })
    fireEvent.click(await screen.findByText('Tell them'))
    const form = await screen.findByRole('dialog')
    expect(within(form).queryByRole('combobox', { name: 'People' })).toBeNull()
    expect(within(form).getAllByText('When a contact is deactivated: if X is 1, e-mail Dana.').length).toBeGreaterThan(0)
    fireEvent.change(within(form).getByLabelText(/^Rule name/), { target: { value: 'Other' } })
    fireEvent.click(within(form).getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(patch).toHaveBeenCalled())
    expect(patch.mock.calls[0][1]).toEqual({ name: 'Other' })
  })

  it('a message opens in full: why it was not sent, whole', async () => {
    show([], { rules: false })
    fireEvent.click(await screen.findByText('Contact off: Maple'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText(ROW.detail)).toBeInTheDocument()
    expect(within(sheet).getByText('Not confirmed')).toBeInTheDocument()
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
