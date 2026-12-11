// Record actions and a reference field in a form: what is offered, what is asked, and what is sent.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, useState, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import type { ResourceDef } from '../defs/types'
import { requestsRequest } from '../../app/gen/requests.request.gen'
import { categoryPanelPlacement, categoryPickerPlacement } from '../../app/catalog'
import type { RequestDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import { defineForm, RecordForm } from '../form/RecordForm'
import { MessagesProvider } from '../i18n/messages'
import { recordKeys } from '../list/keys'
import { ApiProblem } from '../transport/send'
import { RecordActions } from './RecordActions'
import { RecordDetails } from './RecordDetails'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const request = (over: Partial<RequestDto> = {}): RequestDto => ({ id: 'r1', title: 'Pallets', categoryId: 'c1', status: 'submitted',
  version: 4, createdAt: '2026-12-10T10:00:00Z', _allowed: { update: false, submit: false, approve: true, reject: true },
  _refs: { categoryId: { id: 'c1', label: 'Wood', masked: false } }, ...over })

let root: Root
let host: HTMLElement
let qc: QueryClient
const show = (node: ReactNode) => act(async () => root.render(
  <QueryClientProvider client={qc}><MessagesProvider messages={MESSAGES}>{node}</MessagesProvider></QueryClientProvider>))
const buttons = (within: ParentNode = host) => [...within.querySelectorAll('button')].map((b) => b.textContent)
const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')
const press = (text: string, within: ParentNode = document) => act(async () => {
  const b = [...within.querySelectorAll('button')].find((x) => x.textContent === text)
  if (!b) throw new Error(`no button ${text}`)
  b.click()
})
const type = (text: string, within: ParentNode = dialog()!) => act(async () => {
  const input = within.querySelector('input')!
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text)
  input.dispatchEvent(new Event('input', { bubbles: true }))
})

beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

it('offers only what the server allowed for this record, and says why the writer cannot decide', async () => {
  await show(<RecordActions resource={requestsRequest} api={{}} record={request()} />)
  expect(buttons()).toEqual(['Approve', 'Reject'])
  await show(<RecordActions resource={requestsRequest} api={{}} record={request({
    _allowed: { approve: false, reject: false, submit: false }, _refusals: { approve: 'sod.same_actor', reject: 'sod.same_actor', submit: 'workflow.edge_not_allowed' } })} />)
  expect(buttons()).toEqual([])
  expect(host.textContent).toBe('You wrote this request, so someone else must decide it.')
  await show(<RecordActions resource={requestsRequest} api={{}} record={request({ _allowed: {}, _refusals: { approve: 'permission.denied' } })} />)
  expect(host.textContent).toBe('')
})

it('asks first, needs a reason only where the action says so, and sends the version that was on the screen', async () => {
  const done = request({ status: 'rejected', version: 5, _allowed: {} })
  const actionReject = vi.fn(async () => ({ record: done }))
  await show(<RecordActions resource={requestsRequest} api={{ actionReject }} record={request()} />)
  await press('Reject')
  // the record is refreshed behind the open question: the user still answers about what they saw
  await show(<RecordActions resource={requestsRequest} api={{ actionReject }} record={request({ version: 9 })} />)
  await press('Reject', dialog()!)
  expect(dialog()!.textContent).toContain('Enter a value.')
  expect(actionReject).not.toHaveBeenCalled()
  await type('  Too much ')
  await press('Reject', dialog()!)
  expect(actionReject.mock.calls).toEqual([['r1', { version: 4, _reason: 'Too much' }, { idempotencyKey: expect.any(String) }]])
  expect(qc.getQueryData(recordKeys.get('requests.request', 'r1'))).toEqual(done)
  expect(dialog()).toBeNull()
  expect(host.textContent).toContain('Reject: done.')
})

it('shows a refusal in the question and reads the record again', async () => {
  const refused = vi.spyOn(qc, 'invalidateQueries')
  const actionApprove = vi.fn(async () => { throw new ApiProblem(409, 'record.stale_version', 'x', [], 'cid-1') })
  await show(<RecordActions resource={requestsRequest} api={{ actionApprove }} record={request()} />)
  await press('Approve')
  await press('Approve', dialog()!)
  expect(actionApprove.mock.calls).toEqual([['r1', { version: 4 }, { idempotencyKey: expect.any(String) }]])
  expect(dialog()!.querySelector('[role="alert"]')!.textContent).toBe('The record was changed by someone else (Reference: cid-1)')
  expect(refused).toHaveBeenCalledWith({ queryKey: recordKeys.get('requests.request', 'r1') })
})

it('reads a record by its definition: reference by name, status by its label, nothing for an empty field', async () => {
  await show(<RecordDetails resource={requestsRequest} record={request()} fields={['categoryId', 'status', 'details']} />)
  expect([...host.querySelectorAll('dt, dd')].map((e) => e.textContent)).toEqual(
    ['Category', 'Wood', 'Status', 'Waiting for a decision', 'Details', '–'])
})

it('a reference field needs a picker of the record it refers to', () => {
  const define = (pickers: Parameters<typeof defineForm>[2]) => () => defineForm(requestsRequest, {}, { fields: ['categoryId'], ...pickers })
  expect(define({})).toThrow('form.picker_missing: requests.request.categoryId')
  expect(define({ pickers: { categoryId: { placement: categoryPanelPlacement } } })).toThrow('form.picker_resource')
  expect(define({ pickers: { categoryId: { placement: { ...categoryPickerPlacement, list: { ...categoryPickerPlacement.list,
    resource: requestsRequest as unknown as ResourceDef<never> } } } } })).toThrow('form.picker_resource')
  expect(define({ pickers: { categoryId: { placement: categoryPickerPlacement, fixed: { active: true } } } })).not.toThrow()
})

it('a required reference without a value is refused before sending; the server\'s refusal lands on the field', async () => {
  const create = vi.fn(async () => { throw new ApiProblem(422, 'catalog.category.inactive', 'x',
    [{ loc: ['categoryId'], code: 'catalog.category.inactive', params: {} }], 'cid') })
  const update = create
  const form = defineForm(requestsRequest, { create, update }, { fields: ['title', 'categoryId'],
    pickers: { categoryId: { placement: categoryPickerPlacement, fixed: { active: true } } } })
  const draft = request({ status: 'draft' })
  await show(<RecordForm form={form} mode="create" record={{ ...draft, categoryId: '' }} onSaved={() => {}} />)
  const group = () => host.querySelector('[role="group"]')!
  await press('Create')
  expect(create).not.toHaveBeenCalled()
  expect(group().textContent).toContain('Enter a value.')
  expect(document.activeElement!.textContent).toBe('Choose…')
  await show(<RecordForm key="2" form={form} mode="create" record={draft} onSaved={() => {}} />)
  expect(group().textContent).toContain('Wood')
  await press('Create')
  expect(create.mock.calls).toEqual([[{ title: 'Pallets', categoryId: 'c1' }, { idempotencyKey: expect.any(String) }]])
  expect(group().textContent).toContain('Choose an active category.')
})

it('a step waits until the changes on the page are saved', async () => {
  const form = defineForm(requestsRequest, {}, { fields: ['title'] })
  const draft = request({ status: 'draft', _allowed: { update: true, submit: true } })
  function Page() {
    const [unsaved, setUnsaved] = useState(false)
    return <><RecordForm form={form} mode="update" record={draft} onDirtyChange={setUnsaved} onSaved={() => {}} />
      <RecordActions resource={requestsRequest} api={{}} record={draft} unsaved={unsaved} /></>
  }
  await show(<Page />)
  const submit = () => [...host.querySelectorAll('button')].find((b) => b.textContent === 'Submit')!
  expect(submit().disabled).toBe(false)
  await type('Three pallets', host)
  expect(submit().disabled).toBe(true)
  expect(host.textContent).toContain('Save your changes first.')
  await type('Pallets', host)
  expect(submit().disabled).toBe(false)
})
