import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { AllTasksPage, AskHost, MyTasksPage, NOTHING_TO_DO, PermissionProvider, ViewsProvider, createTasksClient, dueGroup, dueText } from './index'
import type { HttpClient } from './resource/ResourceClient'
import { navOf } from './shell/pages'
import { todayDate } from './primitives/dateValues'

const today = todayDate()
const shift = (days: number) => {
  const [y, m, d] = today.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10)
}
const TASK = {
  id: 1, kind: 'contacts.no_owner', kind_label: 'Contact without an owner', title: 'Give this contact an owner', detail: null,
  ends: 'Closes by itself when the contact has an owner', done_by: 'code', record_type: 'contacts.contact', record_id: '42',
  record: { type: 'contacts.contact', type_label: 'Contact', key: '42', title: 'Maple Ltd', open: true },
  assignee_user_id: null, assignee_role_id: 3, assignee: 'Contacts manager', assignee_active: true, state: 'open',
  due_on: shift(-2), priority: 'normal', closed_at: null, closed_by_name: null, close_reason: null, created_at: '2026-12-20T10:00:00Z',
  version: 1, can_done: false,
}
const MINE = {
  open: [TASK, { ...TASK, id: 2, kind: 'notify.x', kind_label: 'Contact archived', title: 'Contact 7 was archived', done_by: 'person', ends: null,
    record: { type: 'contacts.contact', type_label: 'Contact', key: '7', title: '#7', open: false }, record_id: '7',
    assignee_user_id: 'u1', assignee_role_id: null, assignee: 'Sam', due_on: today, priority: 'urgent', can_done: true, version: 3 }],
  closed: [{ ...TASK, id: 3, state: 'dismissed', closed_by_name: 'Mo', close_reason: 'A duplicate', closed_at: '2026-12-21T10:00:00Z' }],
  truncated: false,
}
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'open', name: 'Open', state: { version: 1 } }] }

beforeAll(() => { vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) })

function show(page: 'mine' | 'all', mine: unknown = MINE, granted: string[] = []) {
  const get = vi.fn(async (url: string) => {
    if (url === '/my-tasks') return mine
    if (url.includes('/meta')) return META
    if (url.startsWith('/tasks/assignees')) return { people: [{ value: 'u2', label: 'Wes' }], roles: [{ value: '3', label: 'Contacts manager' }] }
    if (url.startsWith('/tasks')) return { items: [TASK, { ...TASK, id: 4, state: 'done', assignee_active: false }], total: 2 }
    throw new Error(url)
  })
  const post = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => ({ ...TASK, state: 'done' }))
  const http = { get, post, put: post } as unknown as HttpClient
  const client = createTasksClient(http)
  const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
  render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ViewsProvider client={views}>
    <AskHost /><PermissionProvider can={(k) => granted.includes(k)}>{page === 'mine' ? <MyTasksPage client={client} /> : <AllTasksPage client={client} />}</PermissionProvider>
  </ViewsProvider></QueryClientProvider></MemoryRouter>)
  return { get, post }
}

describe('due days', () => {
  it('groups and words a day without a time zone', () => {
    expect(dueGroup(null, '2026-12-22')).toBe('none')
    expect(dueGroup('2026-12-21', '2026-12-22')).toBe('overdue')
    expect(dueGroup('2026-12-22', '2026-12-22')).toBe('today')
    expect(dueGroup('2026-12-29', '2026-12-22')).toBe('week')
    expect(dueGroup('2026-12-30', '2026-12-22')).toBe('later')
    expect(dueText('2026-12-20', '2026-12-22')).toBe('2 days late')
    expect(dueText('2026-12-21', '2026-12-22')).toBe('1 day late')
    expect(dueText('2026-12-23', '2026-12-22')).toBe('Due tomorrow')
    expect(dueText('2027-01-01', '2026-12-22')).toBe('Due in 10 days')
  })
})

describe('My tasks', () => {
  it('groups by when it is due, says how a code task ends, and offers Done only where a person closes it', async () => {
    const { post } = show('mine')
    const overdue = await screen.findByRole('region', { name: 'Overdue' })
    expect(within(overdue).getByText('Give this contact an owner')).toBeInTheDocument()
    expect(within(overdue).getByText('2 days late')).toBeInTheDocument()
    expect(within(overdue).getByText('For: Contacts manager')).toBeInTheDocument()
    expect(within(overdue).getByText('Closes by itself when the contact has an owner.')).toBeInTheDocument()
    expect(within(overdue).queryByRole('button', { name: /Done/ })).toBeNull()
    const todays = screen.getByRole('region', { name: 'Today' })
    expect(within(todays).getByText('Urgent')).toBeInTheDocument()
    expect(within(todays).getByText('Contact #7')).toHaveAttribute('title', 'You cannot open this record: ask whoever assigned the task')
    fireEvent.click(within(todays).getByRole('button', { name: /Done/ }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/my-tasks/2/done', { version: 3 }))
  })

  it('says plainly when there is nothing to do, and what closed recently', async () => {
    show('mine', { open: [], closed: MINE.closed, truncated: false })
    expect(await screen.findByText(NOTHING_TO_DO)).toBeInTheDocument()
    fireEvent.mouseDown(screen.getByRole('tab', { name: /Recently closed/ }))
    fireEvent.click(screen.getByRole('tab', { name: /Recently closed/ }))
    expect(await screen.findByText('Dismissed by Mo: A duplicate')).toBeInTheDocument()
  })
})

describe('All tasks', () => {
  it('shows the manage actions only to who manages tasks, and an inactive assignee', async () => {
    show('all', MINE, ['tasks.read'])
    expect((await screen.findAllByText('Give this contact an owner')).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Reassign' })).toBeNull()
  })

  it('dismisses with a reason, never without', async () => {
    const { post } = show('all', MINE, ['tasks.read', 'tasks.manage'])
    const [first] = await screen.findAllByRole('button', { name: 'Dismiss' })
    fireEvent.click(first)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Dismiss' }))
    expect(await within(dialog).findByText('Enter a reason')).toBeInTheDocument()
    expect(post).not.toHaveBeenCalled()
    fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: 'A duplicate' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/tasks/1/dismiss', { reason: 'A duplicate', version: 1 }))
  })
})

describe('the menu count', () => {
  it('is shown only when there is one, with what it counts', () => {
    const pages = [{ path: '/my-tasks', label: 'My tasks', element: null, count: 3, countLabel: 'due or overdue' }, { path: '/x', label: 'X', element: null, count: 0 }]
    const [mine, x] = navOf(pages, () => true)
    expect(mine).toMatchObject({ count: 3, countLabel: 'due or overdue' })
    expect(x.count).toBeUndefined()
  })
})
