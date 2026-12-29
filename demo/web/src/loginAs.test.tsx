// The demo page signed in through the server (P1.3 slice 3): the screens before a session, no redirect loop (§6 item 6),
// signing out, the network picker only where the server takes it, and Login-as riding on the session (ux §7 H5, M3):
// starting lands on the person's own Home, ending returns to their record in Users. The server is a fetch stub; the
// browser's session is `signedIn` (the cookie the page never sees).
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { focusManager } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { session } from './api'

// The person returns to the tab: TanStack asks again what it asks on focus (the Login-as poll, always).
const refocus = () => act(async () => { focusManager.setFocused(false); focusManager.setFocused(true) })

const NET = { ip: '10.10.1.5', ingress: null, zones: ['intranet'], override: false }
const IVY = { user_id: 'u-ivy', name: 'Ivy Impersonator', permissions: ['identity.users.read', 'identity.users.impersonate'], impersonator: null, network: NET, roles: ['Impersonator'] }
const CAL = { user_id: 'u-cal', name: 'Cal Clerk', permissions: ['contacts.read'], network: NET,  // Home is his first page
  impersonator: { user_id: 'u-ivy', name: 'Ivy Impersonator', session_id: 's-1', expires_at: '2026-12-15T15:30:00Z' } }
const MINE = { target_id: 8, target_name: 'Cal Clerk', started_at: '2026-12-15T15:00:00Z', expires_at: '2026-12-15T15:30:00Z' }
const CAL_ROW = { id: 8, user_id: 'u-cal', login: 'cal', display_name: 'Cal Clerk', email: null, active: true, version: 1 }

type Call = { method: string; path: string; kind: string | null; ip: string | null }
let calls: Call[]
let live: boolean       // the Login-as session on the server
let signedIn: boolean   // the browser's sign-in session
let override: boolean   // the server takes X-Demo-Client-IP
let refusal: string     // the 401's code when not signed in
let code: Record<string, unknown> | null  // GET /identity/me/sign-in-code (null: the default answer)

function server() {
  calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input instanceof Request ? input.url : input), 'http://t')
    const method = (init?.method ?? 'GET').toUpperCase()
    const h = new Headers(init?.headers)
    const path = url.pathname.replace(/^\/api\/v1/, '')
    calls.push({ method, path, kind: h.get('X-Request-Kind'), ip: h.get('X-Demo-Client-IP') })
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
    if (path === '/dev/people') return json({ error: { code: 'not_found', message: 'Not Found' } }, 404)  // the sign-in
    if (path === '/auth/logout') { signedIn = false; live = false; return new Response(null, { status: 204 }) }
    if (!signedIn) return json({ error: { code: refusal, message: 'no' } }, 401)
    if (path === '/me') { const m = live ? CAL : IVY; return json({ ...m, network: { ...m.network, override } }) }
    if (path === '/identity/impersonation/mine') return json(live ? MINE : null)
    if (path === '/identity/impersonation/end') { live = false; return json({ ended: 1 }) }
    if (path === '/identity/users/8/impersonate') { live = true; return json({ session_id: 's-1', expires_at: MINE.expires_at, target_name: 'Cal Clerk', target_id: 8 }) }
    if (path === '/identity/users/meta') return json({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] })
    if (path === '/identity/users/8') return json(CAL_ROW)
    if (path === '/identity/users') return json({ items: [CAL_ROW], total: 1 })
    if (path === '/my-tasks') return json({ open: [], closed: [] })  // every person's page
    if (path === '/my-tasks/count') return json({ overdue: 0, today: 0 })
    if (path === '/identity/me/sign-in-code' && code) { if (method === 'PUT') code = { ...code, ask: true }; return json(code) }
    return json([])
  })
}

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  live = false; signedIn = true; override = false; refusal = 'auth.unauthenticated'; code = null
  session.set('unknown')
  server()
})
afterEach(() => { vi.restoreAllMocks(); focusManager.setFocused(undefined); window.history.replaceState(null, '', '/') })

it('the first visit: one link to the sign-in, back to this page, and nothing else is asked', async () => {
  signedIn = false
  window.history.replaceState(null, '', '/contacts/7')
  render(<App />)
  expect(await screen.findByText('Sign in to use the UniOps Base demo.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/auth/login?return_to=%2Fcontacts%2F7')
  expect(calls.map((c) => c.path)).toEqual(['/dev/people', '/me'])  // the sign-in's or the dev header's, then one question, no retry
})

it('§6 item 6, the loop\'s shape: a session that ends while every API answers 401 settles on "signed out", with no navigation', async () => {
  window.history.replaceState(null, '', '/users')
  const assign = vi.fn()
  vi.stubGlobal('location', new Proxy(window.location, { get: (t, k) => (k === 'assign' || k === 'replace' ? assign : Reflect.get(t, k)) }))
  try {
    render(<App />)
    await screen.findByRole('button', { name: 'Log in as' })  // signed in
    signedIn = false  // expired on the server: every request is refused from now on
    await refocus()  // the next question is refused: the page learns it from that answer
    expect(await screen.findByText('You have been signed out.')).toBeInTheDocument()
    const settled = calls.length
    await act(async () => { await new Promise((r) => setTimeout(r, 300)) })
    expect(calls.length).toBe(settled)  // the requests stopped
    expect(window.location.pathname).toBe('/users')  // and nothing navigated
    expect(assign).not.toHaveBeenCalled()
  } finally { vi.unstubAllGlobals() }
})

it('a deactivated account: said, with no way back in from here', async () => {
  signedIn = false; refusal = 'auth.user_inactive'
  render(<App />)
  expect(await screen.findByText('Your account is turned off.')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Sign in' })).toBeNull()
})

it('a failed sign-in: the reference to quote and "Try again"; nothing is asked', async () => {
  window.history.replaceState(null, '', '/auth/failed?cid=c0ffee')
  render(<App />)
  expect(await screen.findByText(/give this reference: c0ffee/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Try again' })).toHaveAttribute('href', '/auth/login?return_to=%2F')
  expect(calls).toEqual([])
})

it('the person\'s menu signs out: the server is told, and the page says so', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  fireEvent.click(screen.getByRole('button', { name: /Ivy Impersonator/ }))
  const menu = screen.getByRole('group', { name: 'Ivy Impersonator' })
  await act(async () => { fireEvent.click(within(menu).getByRole('button', { name: 'Sign out' })) })
  expect(calls.some((c) => c.method === 'POST' && c.path === '/auth/logout')).toBe(true)
  expect(await screen.findByText('You signed out.')).toBeInTheDocument()
})

it('the person\'s menu names the roles in plain words; the raw keys only behind "Details (for admins)"', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  fireEvent.click(screen.getByRole('button', { name: /Ivy Impersonator/ }))
  const menu = screen.getByRole('group', { name: 'Ivy Impersonator' })
  expect(within(menu).getByText('Roles: Impersonator')).toBeInTheDocument()
  expect(within(menu).queryByText('identity.users.impersonate')).toBeNull()  // deny: no keys at first sight
  fireEvent.click(within(menu).getByRole('button', { name: /Details \(for admins\)/ }))
  expect(within(menu).getByText('identity.users.impersonate')).toBeInTheDocument()  // admit: one click away
  expect(within(menu).getByRole('button', { name: 'Sign out' }).className).not.toMatch(/danger/)  // nothing is lost
})

it('the network picker shows only where the server takes a pretended address, and then its address is sent', async () => {
  window.history.replaceState(null, '', '/users')
  const { unmount } = render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  expect(screen.queryByText(/Pretend network/)).toBeNull()  // deny: no dead control
  unmount()
  override = true; session.set('unknown')
  render(<App />)
  expect(await screen.findByText('Pretend network (demo only)')).toBeInTheDocument()  // admit
  expect(calls.filter((c) => c.path === '/me').every((c) => c.ip === '10.10.1.5')).toBe(true)
})

it('polls are background requests (they never keep an idle session alive); what the person does is not', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  await waitFor(() => expect(calls.some((c) => c.path === '/identity/impersonation/mine' && c.kind === 'background')).toBe(true))
  expect(calls.find((c) => c.path === '/me')?.kind).toBeNull()
})

it('M3: Log in as lands on the person\'s own Home, as the session; End this session returns to their record in Users', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Log in as' }))
  fireEvent.change(await screen.findByRole('textbox', { name: /Reason/ }), { target: { value: 'ticket 42' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Log in as Cal Clerk' })) })
  const band = await screen.findByRole('region', { name: 'Login-as session' })
  expect(within(band).getByRole('status')).toHaveTextContent('You are acting as Cal Clerk. You are really Ivy Impersonator.')
  await waitFor(() => expect(window.location.pathname).toBe('/home'))  // his Home, not the administrator's screen
  expect(sessionStorage.length).toBe(0)  // nothing kept in the page: the session carries it
  await act(async () => { fireEvent.click(within(band).getByRole('button', { name: 'End this session' })) })
  await waitFor(() => expect(window.location.pathname).toBe('/users/8'))
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull())
})

it('started in another tab: this tab acts as the target too once the poll says so', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull()
  live = true  // the other tab started it, on the same session
  await refocus()
  const band = await screen.findByRole('region', { name: 'Login-as session' }, { timeout: 3000 })
  expect(within(band).getByRole('status')).toHaveTextContent('You are acting as Cal Clerk.')
})

it("the person's menu offers \"Ask me for a sign-in code\" to the people chosen; not during a Login-as", async () => {
  code = { user_id: 1, ask: false, asked: false, mode: 'per_user', server_allows: true, has_email: true }
  window.history.replaceState(null, '', '/users')
  render(<App />)
  await screen.findByRole('button', { name: 'Log in as' })
  fireEvent.click(screen.getByRole('button', { name: /Ivy Impersonator/ }))
  const menu = screen.getByRole('group', { name: 'Ivy Impersonator' })
  fireEvent.click(await within(menu).findByRole('button', { name: 'Ask me for a sign-in code' }))  // admit
  const dialog = await screen.findByRole('dialog')
  await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Ask me for a code' })) })
  expect(calls.some((c) => c.method === 'PUT' && c.path === '/identity/me/sign-in-code')).toBe(true)
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Ask me for a sign-in code' })).toBeNull())  // on: gone
  live = true  // acting as Cal: never offered (the server refuses it too)
  code = { ...code, ask: false }
  await refocus()
  await screen.findByRole('region', { name: 'Login-as session' })
  fireEvent.click(screen.getByRole('button', { name: /Cal Clerk/ }))
  expect(screen.queryByRole('button', { name: 'Ask me for a sign-in code' })).toBeNull()  // deny
})
