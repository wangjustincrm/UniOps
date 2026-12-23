// The gallery's samples of the sign-in screens, the Sign-in tab, live lists, Table settings and the Security tab work
// on their memory back ends, with no server: each is driven once the way a person would.
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, it } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { AuditLogPage, PermissionProvider, ToastProvider, UnheldNotice, UserSignInTab } from '@uniops/base-ui'
import { frame } from './sections/frame'
import { live } from './sections/live'
import { galleryIdentity } from './identityMemory'
import { galleryAuditLog } from './memoryClient'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
let root: Root | null = null
afterEach(async () => { await act(async () => root?.unmount()); root = null; document.body.innerHTML = '' })

async function show(node: ReactNode) {
  const box = document.body.appendChild(document.createElement('div'))
  root = createRoot(box)
  await act(async () => root!.render(<QueryClientProvider client={new QueryClient()}><ToastProvider>{node}</ToastProvider></QueryClientProvider>))
  return box
}
const click = async (el: Element) => { await act(async () => { fireEvent.click(el) }) }

it('the five blocked screens: each picker button shows its heading; the button only says where it would go', async () => {
  await show(<frame.Demo />)
  const sample = document.querySelector('[data-sample="BlockedScreen"]') as HTMLElement
  expect(within(sample).getByRole('heading', { name: 'Sign in to use Base Demo.' })).toBeInTheDocument()
  for (const [button, heading] of [['Signed out after a while', 'You have been signed out.'], ['Signed out here', 'You signed out.'],
    ['Account turned off', 'Your account is turned off.'], ['Sign-in failed', 'Sign-in did not work.']]) {
    await click(within(sample).getByRole('button', { name: button }))
    expect(within(sample).getByRole('heading', { name: heading })).toBeInTheDocument()
  }
  expect(within(sample).getByText(/give this reference: 7f3a9c21/)).toBeInTheDocument()
  await click(within(sample).getByRole('button', { name: 'Try again' }))
  expect(within(sample).getByText('In the app, "Try again" opens the sign-in page.')).toBeInTheDocument()
  await click(within(sample).getByRole('button', { name: 'Account turned off' }))
  expect(within(sample).queryByRole('button', { name: /Sign in/ })).toBeNull()       // a turned-off account has no button
})

it('the Sign-in tab: accounts, history, sessions and the signed-out list; Unlink offers "Also sign out everywhere"', async () => {
  const keys = new Set(['identity.users.read', 'identity.users.sign_in', 'identity.users.sessions'])
  await show(<PermissionProvider can={(k) => keys.has(k)}><UserSignInTab client={galleryIdentity} user={{ id: 3, user_id: 'u-sam', display_name: 'Sam Patel' }} /></PermissionProvider>)
  await screen.findByRole('table', { name: 'Sign-in accounts' })
  for (const name of ['Account history', 'Live sessions', 'Signed out by an administrator']) expect(screen.getByRole('table', { name })).toBeInTheDocument()
  await click(screen.getByRole('button', { name: 'Unlink' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/Also sign out everywhere/)).toBeInTheDocument()
})

it('the live list says "N in progress · refreshing"; Table settings shows a yes/no field as a Yes/No choice', async () => {
  await show(<live.Demo />)
  await waitFor(() => expect(document.body.textContent).toMatch(/\d+ in progress · refreshing/), { timeout: 3000 })
  await click(screen.getByRole('button', { name: 'Table settings of Import jobs…' }))
  const dialog = await screen.findByRole('dialog')
  expect(await within(dialog).findByText('The default settings of this list.')).toBeInTheDocument()
  // the default rule is on Status; Rule 1's field becomes Urgent, a yes/no field: its value is one Yes/No choice
  const field = within(dialog).getByRole('combobox', { name: 'Rule 1: field' })
  await act(async () => { fireEvent.keyDown(field, { key: 'ArrowDown' }) })
  await click(await screen.findByRole('option', { name: 'Urgent' }))
  await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
  const value = await within(dialog).findByRole('combobox', { name: 'Rule 1: value' })
  await act(async () => { fireEvent.keyDown(value, { key: 'ArrowDown' }) })
  expect((await screen.findAllByRole('option')).map((o) => o.textContent)).toEqual(['—', 'Yes', 'No'])  // — : the form's empty choice
})

it('the Security tab lists the events, and an event opens its sheet with every detail', async () => {
  await show(<AuditLogPage client={galleryAuditLog} security />)
  await act(async () => { fireEvent.mouseDown(screen.getByRole('tab', { name: 'Security' }), { button: 0 }) })  // Radix: on mouse down
  const row = await screen.findByText('Lee Martin linked an account at https://sign-in.example.com to Dana Clarke')
  await click(row)
  const sheet = await screen.findByRole('dialog')
  expect(within(sheet).getByText('Target name')).toBeInTheDocument()
  expect(within(sheet).getByText('Replacement account after the lost phone')).toBeInTheDocument()
})

it("the Roles bands: the gallery's memory works out what nobody holds, and only a role manager sees it", async () => {
  const box = await show(<PermissionProvider can={() => true}><UnheldNotice client={galleryIdentity} /></PermissionProvider>)
  await waitFor(() => expect(box.querySelector('[data-key="books.reopen"]')?.textContent).toContain('Reopen a closed period'))
  expect(box.querySelector('[data-role="period_reviewer"]')?.textContent).toContain('Period reviewer')
  expect(box.querySelectorAll('[data-key], [data-role]').length).toBe(2)  // every other key and role has a holder
  await act(async () => root!.unmount()); root = null; document.body.innerHTML = ''
  const none = await show(<PermissionProvider can={(k) => k !== 'identity.roles.manage'}><UnheldNotice client={galleryIdentity} /></PermissionProvider>)
  await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
  expect(none.textContent).toBe('')  // deny: without identity.roles.manage, nothing
})
