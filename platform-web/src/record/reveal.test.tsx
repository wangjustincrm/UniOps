// A masked field (contract §6.6): "Hidden" for everyone; a Show button only for who holds the field's reveal
// permission; the value comes from `reveal`, is shown in this component only, and is gone at the next version.
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { salesCustomer } from '../../app/gen/sales.customer.gen'
import type { CustomerDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import { MessagesProvider } from '../i18n/messages'
import { defineBootstrap } from '../session/bootstrap'
import { actorFence } from '../session/fence'
import { PlatformProvider, type AppConfigLike } from '../session/session'
import { RecordDetails } from './RecordDetails'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const loadConfig = defineBootstrap<AppConfigLike>({ operationId: 'platform__app_config__get', kind: 'app_config', method: 'GET', path: '/api/v1/app-config', routeClass: 'authenticated' })
const answer = (permissions: string[]) => new Response(JSON.stringify({ actor: { kind: 'user', id: 'u', displayName: 'u' }, permissions,
  businessZone: 'America/Toronto', displayZone: 'America/Toronto', locale: 'en' }), { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': 'aaaaaaaaaaaaaaaa' } })
const customer = (over: Partial<CustomerDto> = {}): CustomerDto => ({ id: 'c1', version: 2, createdAt: '2026-12-01T10:00:00Z', name: 'Ada',
  email: null, phone: null, _masked: ['email', 'phone'], ...over })

let root: Root
let host: HTMLElement
beforeEach(() => { actorFence.clear(); host = document.body.appendChild(document.createElement('div')); root = createRoot(host) })
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals() })

async function show(permissions: string[], node: () => ReactNode) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(answer(permissions)))
  const render = () => root.render(<PlatformProvider loadConfig={loadConfig} compat={1}><MessagesProvider messages={MESSAGES}>{node()}</MessagesProvider></PlatformProvider>)
  await act(async () => render())
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  return render
}
const values = () => [...host.querySelectorAll('dd')].map((d) => d.querySelector('span')?.textContent ?? d.textContent)
const showButtons = () => [...host.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))

it('who holds the reveal permission is offered Show, and sees the value from the server, not from the record', async () => {
  const reveal = vi.fn(async (_id: string, body: { field: string }) => ({ field: body.field, value: 'ada@example.com', version: 2 }))
  let record = customer()
  const render = await show(['sales.read', 'sales.customer.read'], () =>
    <RecordDetails resource={salesCustomer} record={record} api={{ reveal }} fields={['name', 'email', 'phone']} />)
  expect(values()).toEqual(['Ada', 'Hidden', 'Hidden'])
  expect(showButtons()).toEqual(['Show Email', 'Show Phone'])
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="Show Email"]')!.click() })
  expect(reveal).toHaveBeenCalledWith('c1', { field: 'email' })
  expect(values()).toEqual(['Ada', 'ada@example.com', 'Hidden'])
  expect(record.email).toBeNull()                                     // never written into the record
  record = customer({ version: 3 })                                    // read again: hidden again
  await act(async () => render())
  expect(values()).toEqual(['Ada', 'Hidden', 'Hidden'])
})

it('without the permission, or without the proxy, the value stays hidden and nothing is offered', async () => {
  const reveal = vi.fn()
  await show(['sales.read'], () => <RecordDetails resource={salesCustomer} record={customer()} api={{ reveal }} fields={['email']} />)
  expect([values(), showButtons()]).toEqual([['Hidden'], []])
  await show(['sales.customer.read'], () => <RecordDetails resource={salesCustomer} record={customer()} fields={['email']} />)
  expect([values(), showButtons()]).toEqual([['Hidden'], []])
  expect(reveal).not.toHaveBeenCalled()
})

it('a refused reveal says so and shows nothing', async () => {
  const reveal = vi.fn(async () => { throw new Error('403') })
  await show(['sales.customer.read'], () => <RecordDetails resource={salesCustomer} record={customer()} api={{ reveal }} fields={['email']} />)
  await act(async () => { host.querySelector('button')!.click() })
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('This value could not be shown.')
  expect(values()).toEqual(['Hidden'])
})
