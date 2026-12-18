// P1.3 §2, §6: the page of a server sign-in. Its clients echo the CSRF token and mark polls as background; a 401 sets
// the session's state (never a redirect); the screens offer one button to the server's sign-in.
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppShell } from './shell/AppShell'
import { changePasswordAction, createSessionClients, createSessionStore, csrfToken, retryUnlessSignedOut, sessionAccess, signInFailedAccess, startState,
  signInHref, signOut, stateAfter401 } from './session/session'
import { ApiError } from './resource/httpClient'

const reply = (status: number, body?: unknown) => new Response(body === undefined ? null : JSON.stringify(body), { status })
const COOKIES = 'theme=dark; __Host-csrf=tok%2B1; other=x'
afterEach(() => vi.restoreAllMocks())

describe('the clients', () => {
  it('echo the CSRF cookie on every request, send the cookies, and only the background twin says background', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(200, {}))
    const { http, background } = createSessionClients('/api/v1', createSessionStore(), { cookies: () => COOKIES, headers: () => ({ 'X-Extra': '1' }) })
    await http.post('/things', {})
    await background.get('/mine')
    const [a, b] = f.mock.calls.map((c) => c[1] as RequestInit)
    expect(a.credentials).toBe('same-origin')
    expect(a.headers).toEqual({ 'X-Extra': '1', 'X-CSRF-Token': 'tok+1', 'Content-Type': 'application/json' })  // no kind: interactive
    expect(b.headers).toEqual({ 'X-Extra': '1', 'X-CSRF-Token': 'tok+1', 'X-Request-Kind': 'background' })
  })

  it('without the cookie: no token header (the server refuses an unsafe request, not the page)', () => {
    expect(csrfToken('theme=dark')).toBeNull()
    expect(csrfToken(COOKIES)).toBe('tok+1')
  })

  it('a 401 sets the state: inactive from its code; expired after a sign-in; signed out on a first visit', async () => {
    const inactive = { error: { code: 'auth.user_inactive', message: 'x' } }
    const gone = { error: { code: 'auth.unauthenticated', message: 'x' } }
    expect(await stateAfter401(reply(401, inactive), 'signed_in')).toBe('inactive')
    expect(await stateAfter401(reply(401, gone), 'signed_in')).toBe('expired')
    expect(await stateAfter401(reply(401, gone), 'unknown')).toBe('signed_out')
    expect(await stateAfter401(reply(401, gone), 'left')).toBe('left')  // signed out here: it stays that
    const store = createSessionStore('signed_in')
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(401, gone))
    await expect(createSessionClients('/api', store, { cookies: () => '' }).http.get('/me')).rejects.toBeInstanceOf(ApiError)
    expect(store.get()).toBe('expired')
  })

  it('a query never retries a 401 (it would only repeat it); another failure once', () => {
    expect(retryUnlessSignedOut(0, new ApiError('x', 401, null))).toBe(false)
    expect(retryUnlessSignedOut(0, new ApiError('x', 500, null))).toBe(true)
    expect(retryUnlessSignedOut(1, new ApiError('x', 500, null))).toBe(false)
  })

  it('signing out posts with the token and leaves the page signed out, even when the request fails', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(reply(204))
    const store = createSessionStore('signed_in')
    await signOut(store, '/auth', () => COOKIES)
    expect(f).toHaveBeenCalledWith('/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': 'tok+1' } })
    expect(store.get()).toBe('left')
    const again = createSessionStore('signed_in')
    f.mockRejectedValueOnce(new TypeError('offline'))
    await expect(signOut(again, '/auth', () => COOKIES)).rejects.toThrow('offline')
    expect(again.get()).toBe('left')
  })

  it("signing out goes on to the provider's sign-out when the server names it, and only to an https URL", async () => {
    const end = 'https://idp.test/idp/end_session?client_id=demo&id_token_hint=h'
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(reply(200, { end_session_url: end }))
    const go = vi.fn()
    const store = createSessionStore('signed_in')
    await signOut(store, '/auth', () => COOKIES, go)
    expect(go).toHaveBeenCalledWith(end)  // admit
    expect(store.get()).toBe('left')
    for (const body of [{ end_session_url: 'javascript:alert(1)' }, { end_session_url: 'http://idp.test/x' }, {}]) {
      f.mockResolvedValueOnce(reply(200, body))
      const other = vi.fn()
      await signOut(createSessionStore('signed_in'), '/auth', () => COOKIES, other)
      expect(other).not.toHaveBeenCalled()  // deny: nothing else is followed
    }
    f.mockResolvedValueOnce(reply(204))
    const none = vi.fn()
    await signOut(createSessionStore('signed_in'), '/auth', () => COOKIES, none)
    expect(none).not.toHaveBeenCalled()  // a 204: the page's own "You signed out"
  })
})

describe('coming back from the provider', () => {
  it("the page the provider comes back to after signing out says so, and the address becomes /", () => {
    window.history.replaceState(null, '', '/signed-out')
    expect(startState()).toBe('left')  // admit
    expect(window.location.pathname).toBe('/')
    expect(startState()).toBe('unknown')  // deny: anywhere else (now /), nothing is assumed
    window.history.replaceState(null, '', '/contacts')
    expect(startState()).toBe('unknown')
    expect(window.location.pathname).toBe('/contacts')
  })
})

describe('the screens', () => {
  const shell = (access: ReturnType<typeof sessionAccess>) =>
    render(<MemoryRouter><AppShell appName="Demo" appId="t" pages={[]} access={access!} /></MemoryRouter>)

  it('signed out, expired and left offer one link to the sign-in, back to this page; after signing out here it asks for the password again', () => {
    window.history.replaceState(null, '', '/contacts/7?q=a')
    for (const [state, title] of [['signed_out', 'Sign in to use Demo.'], ['expired', 'You have been signed out.'],
      ['left', 'You signed out.']] as const) {
      const { unmount } = shell(sessionAccess(state, { appName: 'Demo' }))
      expect(screen.getByRole('heading', { level: 1, name: title })).toBeInTheDocument()  // the page's heading
      expect(screen.getByRole('link', { name: state === 'left' ? 'Sign in again' : 'Sign in' }))
        .toHaveAttribute('href', '/auth/login?return_to=%2Fcontacts%2F7%3Fq%3Da' + (state === 'left' ? '&prompt=login' : ''))
      unmount()
    }
    expect(sessionAccess('signed_in', { appName: 'Demo' })).toBeNull()
    expect(sessionAccess('unknown', { appName: 'Demo' })).toBeNull()
    window.history.replaceState(null, '', '/')
  })

  it('inactive: said, with no way to sign in again from here', () => {
    shell(sessionAccess('inactive', { appName: 'Demo' }))
    expect(screen.getByRole('heading', { name: 'Your account is turned off.' })).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('a failed sign-in: the reference to quote and "Try again"; without one, the words alone', () => {
    const { unmount } = shell(signInFailedAccess('?cid=abc123'))
    expect(screen.getByRole('heading', { name: 'Sign-in did not work.' })).toBeInTheDocument()
    expect(screen.getByText(/give this reference: abc123/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Try again' })).toHaveAttribute('href', signInHref('/'))
    unmount()
    shell(signInFailedAccess(''))
    expect(screen.getByText('Please try again.')).toBeInTheDocument()
  })
})

describe('changePasswordAction', () => {
  it("goes to the server's /auth/password, back to this page (a relative path, encoded)", () => {
    const a = changePasswordAction('/contacts?q=a b')
    expect(a.label).toBe('Change password')
    expect(a.href).toBe('/auth/password?return_to=%2Fcontacts%3Fq%3Da%20b')
    expect(changePasswordAction('/x', '/api/auth').href).toBe('/api/auth/password?return_to=%2Fx')
  })
})
