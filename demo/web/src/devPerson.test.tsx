// The dev header (devPerson.ts), until the UniOps provider exists: the picker and X-Demo-User only where the server
// lists its people (GET /dev/people); with the sign-in (404) neither. Login-as rides in X-Impersonation, in this tab
// only. The server is a fetch stub.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { session } from './api'

const NET = { ip: '10.10.1.5', ingress: null, zones: ['intranet'], override: true }
const PEOPLE = [{ login: 'ava', name: 'Ava Admin' }, { login: 'ivy', name: 'Ivy Impersonator' }, { login: 'nia', name: 'Nia Nobody' }]
const ME: Record<string, object> = {
  ava: { user_id: 'u-ava', name: 'Ava Admin', permissions: ['identity.users.read'], impersonator: null, network: NET, roles: ['Administrator'] },
  ivy: { user_id: 'u-ivy', name: 'Ivy Impersonator', permissions: ['identity.users.read', 'identity.users.impersonate'], impersonator: null, network: NET, roles: ['Impersonator'] },
}
const CAL = { user_id: 'u-cal', name: 'Cal Clerk', permissions: ['contacts.read'], network: NET,
  impersonator: { user_id: 'u-ivy', name: 'Ivy Impersonator', session_id: 's-1', expires_at: '2026-12-15T15:30:00Z' } }
const MINE = { target_id: 8, target_name: 'Cal Clerk', started_at: '2026-12-15T15:00:00Z', expires_at: '2026-12-15T15:30:00Z' }
const CAL_ROW = { id: 8, user_id: 'u-cal', login: 'cal', display_name: 'Cal Clerk', email: null, active: true, version: 1 }

type Call = { path: string; user: string | null; imp: string | null }
let calls: Call[]
let dev: boolean    // the server runs with the dev header (else: the sign-in, and nobody is signed in)
let live: boolean   // the Login-as session on the server

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  calls = []; dev = true; live = false
  session.set('unknown')
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input instanceof Request ? input.url : input), 'http://t')
    const h = new Headers(init?.headers)
    const path = url.pathname.replace(/^\/api\/v1/, '')
    const user = h.get('X-Demo-User'), imp = h.get('X-Impersonation')
    calls.push({ path, user, imp })
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
    if (path === '/dev/people') return dev ? json(PEOPLE) : json({ error: { code: 'not_found', message: 'Not Found' } }, 404)
    if (!dev || !user) return json({ error: { code: 'auth.unauthenticated', message: 'no' } }, 401)
    if (user === 'nia') return json({ error: { code: 'auth.user_inactive', message: 'no' } }, 401)
    if (path === '/me') return json(imp === 's-1' && live ? CAL : ME[user])
    if (path === '/identity/impersonation/mine') return json(live ? MINE : null)
    if (path === '/identity/impersonation/end') { live = false; return json({ ended: 1 }) }
    if (path === '/identity/users/8/impersonate') { live = true; return json({ session_id: 's-1', expires_at: MINE.expires_at, target_name: 'Cal Clerk', target_id: 8 }) }
    if (path === '/identity/users/meta') return json({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] })
    if (path === '/identity/users/8') return json(CAL_ROW)
    if (path === '/identity/users') return json({ items: [CAL_ROW], total: 1 })
    if (path === '/my-tasks') return json({ open: [], closed: [] })  // every person's page
    if (path === '/my-tasks/count') return json({ overdue: 0, today: 0 })
    return json([])
  })
})
afterEach(() => { vi.restoreAllMocks(); window.history.replaceState(null, '', '/') })

async function pick(name: string) {
  const trigger = screen.getAllByRole('combobox', { name: 'Signed in as (demo only)' })[0]
  fireEvent.keyDown(trigger, { key: 'ArrowDown' })
  await act(async () => { fireEvent.click(await screen.findByRole('option', { name })) })
}

it('with the dev header: nobody asked as until a person is picked, then every request names them', async () => {
  window.history.replaceState(null, '', '/users')
  render(<App />)
  expect(await screen.findByText('UniOps Base demo: choose who you are to try it.')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Sign in' })).toBeNull()  // deny: no sign-in where there is none
  expect(calls.map((c) => c.path)).toEqual(['/dev/people'])  // deny: no /me as nobody
  await pick('Ava Admin')
  await screen.findByRole('button', { name: /Ava Admin/ })
  const asked = calls.filter((c) => c.path !== '/dev/people')
  expect(asked.length).toBeGreaterThan(0)
  expect(asked.every((c) => c.user === 'ava')).toBe(true)  // admit
  expect(screen.getByText('Pretend network (demo only)')).toBeInTheDocument()  // the network picker as before
})

it('with the sign-in: no picker and no X-Demo-User, even with a person kept from a dev stack', async () => {
  dev = false
  localStorage.setItem('demo-person', 'ava')
  render(<App />)
  expect(await screen.findByText('Sign in to use the UniOps Base demo.')).toBeInTheDocument()
  expect(screen.queryByText(/Signed in as \(demo only\)/)).toBeNull()  // deny
  expect(calls.every((c) => c.user === null)).toBe(true)  // deny
  expect(calls.map((c) => c.path)).toEqual(['/dev/people', '/me'])
})

it('a deactivated person: the picker again, not a sign-in link; "Sign out" goes back to the picker', async () => {
  localStorage.setItem('demo-person', 'nia')
  render(<App />)
  expect(await screen.findByText('This person is deactivated: pick another.')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Sign in' })).toBeNull()
  await pick('Ava Admin')
  fireEvent.click(await screen.findByRole('button', { name: /Ava Admin/ }))
  const menu = screen.getByRole('group', { name: 'Ava Admin' })
  await act(async () => { fireEvent.click(within(menu).getByRole('button', { name: 'Sign out' })) })
  expect(await screen.findByText('UniOps Base demo: choose who you are to try it.')).toBeInTheDocument()
  expect(localStorage.getItem('demo-person')).toBeNull()
})

it('Login-as with the dev header: the session rides in X-Impersonation until it ends', async () => {
  localStorage.setItem('demo-person', 'ivy')
  window.history.replaceState(null, '', '/users')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Log in as' }))
  fireEvent.change(await screen.findByRole('textbox', { name: /Reason/ }), { target: { value: 'ticket 42' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Log in as Cal Clerk' })) })
  const band = await screen.findByRole('region', { name: 'Login-as session' })
  expect(within(band).getByRole('status')).toHaveTextContent('You are acting as Cal Clerk. You are really Ivy Impersonator.')
  expect(calls.filter((c) => c.path === '/me').at(-1)?.imp).toBe('s-1')  // admit
  await act(async () => { fireEvent.click(within(band).getByRole('button', { name: 'End this session' })) })
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull())
  expect(calls.filter((c) => c.path === '/me').at(-1)?.imp).toBeNull()  // deny: forgotten
  expect(sessionStorage.length).toBe(0)
})
