// A document's lines in its form: what is checked on the page, what is sent, and where the server's errors land.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { requestsRequest } from '../../app/gen/requests.request.gen'
import type { RequestDto, RequestLineDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import { MessagesProvider } from '../i18n/messages'
import { RecordLines } from '../record/RecordLines'
import { ApiProblem } from '../transport/send'
import { defineForm, RecordForm } from './RecordForm'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const LINE_FIELDS = ['description', 'quantity', 'unit']
const line = (n: number, over: Partial<RequestLineDto> = {}): RequestLineDto =>
  ({ id: `l${n}`, requestId: 'r1', lineNo: n, description: `Thing ${n}`, quantity: '2.5', unit: 'box', ...over })
const draft = (over: Partial<RequestDto> = {}): RequestDto => ({ id: 'r1', title: 'Pallets', categoryId: 'c1', status: 'draft',
  version: 4, createdAt: '2026-12-10T10:00:00Z', lines: [line(1), line(2)], _allowed: { update: true }, ...over })

let root: Root
let host: HTMLElement
let qc: QueryClient
const show = (node: ReactNode) => act(async () => root.render(
  <QueryClientProvider client={qc}><MessagesProvider messages={MESSAGES}>{node}</MessagesProvider></QueryClientProvider>))
const press = (text: string, within: ParentNode = host) => act(async () => {
  const b = [...within.querySelectorAll('button')].find((x) => x.textContent === text || x.getAttribute('aria-label') === text)
  if (!b) throw new Error(`no button ${text}`)
  b.click()
})
const input = (name: string) => {
  const el = host.querySelector<HTMLInputElement>(`input[name="${name}"]`)
  if (!el) throw new Error(`no input ${name}`)
  return el
}
const type = (name: string, text: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input(name), text)
  input(name).dispatchEvent(new Event('input', { bubbles: true }))
})
const lineKeys = () => [...host.querySelectorAll<HTMLInputElement>('.line input')]
  .map((i) => i.name.split('.')[1]).filter((k, i, all) => all.indexOf(k) === i)
const fieldError = (name: string) => input(name).closest('.field')!.querySelector('.field-error-slot')!.textContent

beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

it('a form names line fields the part has and the user writes', () => {
  const define = (fields: string[]) => () => defineForm(requestsRequest, {}, { fields: ['title'], lines: { fields } })
  expect(define(['description', 'colour'])).toThrow('form.field_unknown: requests.request_line.colour')
  expect(define(['lineNo'])).toThrow('form.field_not_written: requests.request_line.lineNo')
  expect(define(['id'])).toThrow('form.field_not_written: requests.request_line.id')
  expect(define([])).toThrow('form.lines_empty')
  expect(define(LINE_FIELDS)).not.toThrow()
})

it('create sends every new line under its own key, after the page has checked them', async () => {
  const create = vi.fn(async () => draft())
  const form = defineForm(requestsRequest, { create }, { fields: ['title'], lines: { fields: LINE_FIELDS } })
  await show(<RecordForm form={form} mode="create" onSaved={() => {}} />)
  expect(host.textContent).toContain('No lines yet.')
  await type('title', 'Pallets')
  await press('Add line')
  const [k] = lineKeys()
  expect(document.activeElement).toBe(input(`lines.${k}.description`))
  await type(`lines.${k}.description`, 'Filter')
  await type(`lines.${k}.quantity`, '1.2345')
  await press('Create')
  expect(create).not.toHaveBeenCalled()
  expect(fieldError(`lines.${k}.quantity`)).toBe('Enter a number with at most 3 decimals, like 12 or 2.5.')
  expect(fieldError(`lines.${k}.unit`)).toBe('Enter a value.')
  expect(document.activeElement).toBe(input(`lines.${k}.quantity`))
  await type(`lines.${k}.quantity`, '12')
  expect(fieldError(`lines.${k}.quantity`)).toBe('')
  await type(`lines.${k}.unit`, 'each')
  await press('Create')
  expect(create.mock.calls).toEqual([[{ title: 'Pallets', lines: { add: [{ _key: k, description: 'Filter', quantity: '12', unit: 'each' }] } }, { idempotencyKey: expect.any(String) }]])
})

it('update sends only what changed in the lines, with the removed ones by id', async () => {
  const update = vi.fn(async () => draft({ version: 5 }))
  const form = defineForm(requestsRequest, { update }, { fields: ['title'], lines: { fields: LINE_FIELDS } })
  const dirty = vi.fn()
  await show(<RecordForm form={form} mode="update" record={draft()} onDirtyChange={dirty} onSaved={() => {}} />)
  expect(lineKeys()).toEqual(['l1', 'l2'])
  await press('Save')
  expect(update).not.toHaveBeenCalled()
  expect(host.textContent).toContain('Nothing was changed.')
  await type('lines.l1.quantity', '3')
  expect(dirty).toHaveBeenLastCalledWith(true)
  await type('lines.l1.quantity', '2.5')
  expect(dirty).toHaveBeenLastCalledWith(false)
  await type('lines.l1.quantity', '3')
  await press('Remove Line 2')
  expect(lineKeys()).toEqual(['l1'])
  await press('Add line')
  const k = lineKeys()[1]
  await type(`lines.${k}.description`, 'New')
  await type(`lines.${k}.quantity`, '1')
  await type(`lines.${k}.unit`, 'kg')
  await press('Save')
  expect(update.mock.calls).toEqual([['r1', { version: 4, lines: {
    add: [{ _key: k, description: 'New', quantity: '1', unit: 'kg' }], update: [{ id: 'l1', quantity: '3' }], remove: ['l2'] } }, { idempotencyKey: expect.any(String) }]])
})

it('the server\'s error on a line lands on that line\'s field; one it cannot place is said above the form', async () => {
  let errors = [{ loc: ['lines', 'l2', 'quantity'], code: 'field.out_of_range', params: {} }]
  const update = vi.fn(async () => { throw new ApiProblem(422, 'request.invalid', 'Invalid', errors, 'cid') })
  const form = defineForm(requestsRequest, { update }, { fields: ['title'], lines: { fields: LINE_FIELDS } })
  await show(<RecordForm form={form} mode="update" record={draft()} onSaved={() => {}} />)
  await type('lines.l2.quantity', '0')
  await press('Save')
  expect((update.mock.calls[0] as unknown[])[1]).toEqual({ version: 4, lines: { add: [], update: [{ id: 'l2', quantity: '0' }], remove: [] } })
  expect(fieldError('lines.l2.quantity')).toBe('This value is out of range.')
  expect(document.activeElement).toBe(input('lines.l2.quantity'))
  expect(host.querySelector('[role="alert"]')).toBeNull()
  errors = [{ loc: ['lines'], code: 'lines.too_many', params: {} }]
  await press('Save')
  expect(host.querySelector('[role="alert"]')!.textContent).toContain('Too many lines in one request')
})

it('reads the lines as a table, numbers aligned to the end', async () => {
  await show(<RecordLines resource={requestsRequest} record={draft()} fields={LINE_FIELDS} />)
  expect(host.querySelector('h2')!.textContent).toBe('Lines')
  const rows = [...host.querySelectorAll('[role="row"]')].map((r) => [...r.querySelectorAll('[role="gridcell"], [role="rowheader"], [role="columnheader"]')].map((c) => c.textContent))
  expect(rows).toEqual([['#', 'Description', 'Quantity', 'Unit'], ['1', 'Thing 1', '2.5', 'box'], ['2', 'Thing 2', '2.5', 'box']])
  await show(<RecordLines resource={requestsRequest} record={draft({ lines: [] })} fields={LINE_FIELDS} />)
  expect(host.textContent).toContain('No lines yet.')
})

it('one intent, one key: a failed save is sent again with the same key, the next save after a success with a new one', async () => {
  let fail = true
  const update = vi.fn(async (_id: string, body: { version: number }) => {
    if (fail) { fail = false; throw new ApiProblem(503, 'internal.error', 'x', [], 'cid') }
    return draft({ version: body.version + 1 })
  })
  const form = defineForm(requestsRequest, { update }, { fields: ['title'] })
  await show(<RecordForm form={form} mode="update" record={draft()} onSaved={() => {}} />)
  await type('title', 'One')
  await press('Save')
  await press('Save')
  await type('title', 'Two')
  await press('Save')
  const keys = update.mock.calls.map((c) => (c as unknown[])[2] as { idempotencyKey: string })
  expect(keys).toHaveLength(3)
  expect(keys[1].idempotencyKey).toBe(keys[0].idempotencyKey)
  expect(keys[2].idempotencyKey).not.toBe(keys[0].idempotencyKey)
  expect(keys[0].idempotencyKey).toMatch(/^[A-Za-z0-9_-]{1,128}$/)
})
