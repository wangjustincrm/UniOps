// Login-as in the demo app (ux §7 H5, M3): every tab shows a live session and can end it; starting lands on the
// person's own Home, ending returns to their record in Users. The server is a fetch stub.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'

const IVY = { user_id: 'u-ivy', name: 'Ivy Impersonator', permissions: ['identity.users.read', 'identity.users.impersonate'], impersonator: null }
const CAL = { user_id: 'u-cal', name: 'Cal Clerk', permissions: ['contacts.read'],  // Home is his first page
  impersonator: { user_id: 'u-ivy', name: 'Ivy Impersonator', session_id: 's-1', expires_at: '2026-12-15T15:30:00Z' } }
const MINE = { target_id: 8, target_name: 'Cal Clerk', started_at: '2026-12-15T15:00:00Z', expires_at: '2026-12-15T15:30:00Z' }
const CAL_ROW = { id: 8, user_id: 'u-cal', login: 'cal', display_name: 'Cal Clerk', email: null, active: true, version: 1 }

type Call = { method: string; path: string; session: string | null }
let calls: Call[]
let live: boolean  // the server's session

function server() {
  calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input instanceof Request ? input.url : input), 'http://t')
    const method = (init?.method ?? 'GET').toUpperCase()
    const session = new Headers(init?.headers).get('X-Impersonation')
    const path = url.pathname.replace(/^\/api\/v1/, '')
    calls.push({ method, path, session })
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
    if (session && !live) return json({ error: { code: 'impersonation.ended', message: 'ended', details: { cause: 'back' } } }, 409)
    if (path === '/me') return json(session ? CAL : IVY)
    if (path === '/identity/impersonation/mine') return json(live ? MINE : null)
    if (path === '/identity/impersonation/end') { live = false; return json({ ended: 1 }) }
    if (path === '/identity/users/8/impersonate') { live = true; return json({ session_id: 's-1', expires_at: MINE.expires_at, target_name: 'Cal Clerk', target_id: 8 }) }
    if (path === '/identity/users/meta') return json({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] })
    if (path === '/identity/users/8') return json(CAL_ROW)
    if (path === '/identity/users') return json({ items: [CAL_ROW], total: 1 })
    return json([])
  })
}

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  localStorage.setItem('demo-person', 'ivy')
  live = false
  server()
})
afterEach(() => { vi.restoreAllMocks(); window.history.replaceState(null, '', '/') })

it('another tab of the same person: the banner says a session runs elsewhere, and ending it ends it there', async () => {
  live = true  // started in another tab: this tab holds no session
  window.history.replaceState(null, '', '/users')
  render(<App />)
  const band = await screen.findByRole('region', { name: 'Login-as session' })
  expect(within(band).getByRole('status')).toHaveTextContent(/You are logged in as Cal Clerk in another tab until .+\. This tab acts as you \(Ivy Impersonator\)\./)
  await act(async () => { fireEvent.click(within(band).getByRole('button', { name: 'End that session' })) })
  expect(calls.some((c) => c.method === 'POST' && c.path === '/identity/impersonation/end' && c.session === null)).toBe(true)
  await waitFor(() => expect(window.location.pathname).toBe('/users/8'))  // M3: back on the person's record
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull())
})

it('no session anywhere: no banner (the admission above has one)', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  await waitFor(() => expect(calls.some((c) => c.path === '/identity/impersonation/mine')).toBe(true))
  expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull()
})

it('M3: Log in as lands on the person\'s own Home; End this session returns to their record in Users', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Log in as' }))
  fireEvent.change(await screen.findByRole('textbox', { name: /Reason/ }), { target: { value: 'ticket 42' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Log in as Cal Clerk' })) })
  const band = await screen.findByRole('region', { name: 'Login-as session' })
  expect(within(band).getByRole('status')).toHaveTextContent('You are acting as Cal Clerk. You are really Ivy Impersonator.')
  await waitFor(() => expect(window.location.pathname).toBe('/home'))  // his Home, not the administrator's screen
  expect(sessionStorage.getItem('demo-impersonation')).toBe('s-1')
  await act(async () => { fireEvent.click(within(band).getByRole('button', { name: 'End this session' })) })
  await waitFor(() => expect(window.location.pathname).toBe('/users/8'))
  expect(sessionStorage.getItem('demo-impersonation')).toBeNull()
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull())
})
