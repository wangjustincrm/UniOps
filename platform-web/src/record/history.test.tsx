// A record's history: what each entry says, which fields it shows, and when it is read again.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { requestsRequest } from '../../app/gen/requests.request.gen'
import type { ChangeSetOut, RequestDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import type { Paged } from '../defs/types'
import { MessagesProvider } from '../i18n/messages'
import { RecordHistory } from './RecordHistory'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const request = (version: number): RequestDto => ({ id: 'r1', title: 'Pallets', categoryId: 'c1', status: 'draft', version,
  createdAt: '2026-12-10T10:00:00Z', _allowed: {}, _refs: { categoryId: { id: 'c1', label: 'Wood', masked: false } } })

const returned: ChangeSetOut = { id: '9', op: 'update', action: 'requests.request.return_for_edit', reason: 'Which oak?',
  actorName: 'Boss', createdAt: '2026-12-10T12:00:00Z',
  changes: [{ field: 'status', old: 'submitted', new: 'draft' }, { field: 'categoryId', old: 'c0', new: 'c1' },
    { field: 'details', masked: true }] }
const lineRemoved: ChangeSetOut = { id: '5', op: 'delete', action: 'requests.request.update', actorName: 'Ana',
  createdAt: '2026-12-10T11:00:00Z', part: { resource: 'requests.request_line', id: 'l2', lineNo: 2 },
  changes: [{ field: 'description', old: 'Strap', new: null }] }
const made: ChangeSetOut = { id: '1', op: 'create', action: 'requests.request.create', actorName: null,
  createdAt: '2026-12-10T10:00:00Z', changes: [{ field: 'title', new: 'Pallets' }, { field: 'internalNote', new: 'x-secret-x' }] }

let root: Root
let host: HTMLElement
let qc: QueryClient
const settle = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)) })
const show = async (node: ReactNode) => {
  await act(async () => root.render(
    <QueryClientProvider client={qc}><MessagesProvider messages={MESSAGES}>{node}</MessagesProvider></QueryClientProvider>))
  await settle()
}
const entries = () => [...host.querySelectorAll('.history-entry')].map((e) => e.textContent)

beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

it('names each step, its line, who and why, and shows only the fields the record publishes', async () => {
  const history = vi.fn(async (): Promise<Paged<ChangeSetOut>> => ({ items: [returned, lineRemoved, made], totalCount: null, nextAfter: null }))
  await show(<RecordHistory resource={requestsRequest} api={{ history }} record={request(4)} />)
  const [first, second, third] = entries()
  expect(first).toContain('Return for edit')
  expect(first).toContain('Boss')
  expect(first).toContain('Reason: Which oak?')
  expect(first).toContain('Status Waiting for a decision → Draft')
  expect(first).toContain('Details changed (hidden)')
  expect(first).toContain('Category c0 → Wood')  // the current reference is named; an earlier one as stored
  expect(second).toContain('Line 2: Removed')
  expect(second).toContain('Description Strap')
  expect(third).toContain('Created')
  expect(third).toContain('Someone')
  expect(third).toContain('Title Pallets')
  expect(third).not.toContain('x-secret-x')  // not a field of the request: not shown
  expect(history).toHaveBeenCalledWith('r1', { size: 20 }, expect.objectContaining({ signal: expect.anything() }))
})

it('reads older pages after the last one, and again from the top when the record changes', async () => {
  const history = vi.fn(async (_id: string, query?: { after?: string }): Promise<Paged<ChangeSetOut>> =>
    query?.after ? { items: [made], totalCount: null, nextAfter: null } : { items: [returned], totalCount: null, nextAfter: '9' })
  await show(<RecordHistory resource={requestsRequest} api={{ history }} record={request(4)} />)
  expect(entries()).toHaveLength(1)
  const older = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Show older changes')!
  await act(async () => older.click())
  await settle()
  expect(history).toHaveBeenLastCalledWith('r1', { size: 20, after: '9' }, expect.anything())
  expect(entries()).toHaveLength(2)
  expect([...host.querySelectorAll('button')].map((b) => b.textContent)).toEqual([])
  await show(<RecordHistory resource={requestsRequest} api={{ history }} record={request(5)} />)
  expect(history).toHaveBeenLastCalledWith('r1', { size: 20 }, expect.anything())
})

it('says so when there is nothing yet, and when the history cannot be read', async () => {
  await show(<RecordHistory resource={requestsRequest} api={{ history: async () => ({ items: [], totalCount: null, nextAfter: null }) }} record={request(1)} />)
  expect(host.textContent).toContain('No changes recorded yet.')
  await show(<RecordHistory resource={requestsRequest} api={{ history: async () => { throw new Error('down') } }} record={request(2)} />)
  expect(host.textContent).toContain('The history could not be loaded.')
})
