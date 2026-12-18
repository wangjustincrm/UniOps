// A page of an application that signs in through the server (P1.3, docs/design/p1-3-oidc.md §2, §6): the browser
// holds no token, only the server's session cookie (HttpOnly) and its CSRF cookie. This module is everything the page
// needs for that, the same for every application:
// - the API clients: the CSRF token echoed on every request, `credentials: 'same-origin'`, and a background twin
//   (X-Request-Kind: background: a poll does not keep an idle session alive);
// - the session's state, set by the server's answers: a 401 `auth.user_inactive` → inactive; any other 401 → signed
//   out (expired, when the page had been signed in). Nothing redirects by itself (§6: no loop): the page shows a
//   screen with one button to /auth/login, and its requests stop (the app reads only while signed in);
// - signing out (POST /auth/logout, then the "You signed out" screen) and the screens as AppShell access.
import { useSyncExternalStore, type ReactNode } from 'react'
import { ApiError, createHttpClient, type FullHttpClient } from '../resource/httpClient'
import type { ShellAccess } from '../shell/AppShell'

export const CSRF_COOKIE = '__Host-csrf'
export const CSRF_HEADER = 'X-CSRF-Token'
export const KIND_HEADER = 'X-Request-Kind'

/** unknown: not asked yet (the first /me). signed_in: /me answered. signed_out: never signed in on this page (the
 *  first visit). expired: was signed in, a 401 since. left: signed out here. inactive: the account is deactivated. */
export type SessionState = 'unknown' | 'signed_in' | 'signed_out' | 'expired' | 'left' | 'inactive'

export interface SessionStore {
  get: () => SessionState
  set: (s: SessionState) => void
  subscribe: (listener: () => void) => () => void
}

/** Where the identity provider sends the browser back after signing out (the module registers this page with it). */
export const SIGNED_OUT_PATH = '/signed-out'

/** The page's first session state: on the page the provider came back to after signing out, "You signed out" (and
 *  the address becomes `/`, so "Sign in again" does not come back here); anywhere else, not known yet. */
export function startState(signedOutPath: string = SIGNED_OUT_PATH): SessionState {
  if (typeof window === 'undefined' || window.location.pathname !== signedOutPath) return 'unknown'
  window.history.replaceState(null, '', '/')
  return 'left'
}

export function createSessionStore(initial: SessionState = 'unknown'): SessionStore {
  let state = initial
  const listeners = new Set<() => void>()
  return {
    get: () => state,
    set: (s) => { if (s !== state) { state = s; listeners.forEach((l) => l()) } },
    subscribe: (l) => { listeners.add(l); return () => { listeners.delete(l) } },
  }
}

export function useSessionState(store: SessionStore): SessionState {
  return useSyncExternalStore(store.subscribe, store.get, store.get)
}

/** The CSRF cookie's value (readable by script by design: the page echoes it in a header the server compares). */
export function csrfToken(cookies: string = typeof document === 'undefined' ? '' : document.cookie): string | null {
  for (const part of cookies.split(';')) {
    const [name, ...rest] = part.trim().split('=')
    if (name === CSRF_COOKIE) return decodeURIComponent(rest.join('=')) || null
  }
  return null
}

/** What a 401 says about the session (the response body's error code). */
export async function stateAfter401(res: Response, before: SessionState): Promise<SessionState> {
  const body = await res.json().catch(() => null) as { error?: { code?: unknown } } | null
  if (body?.error?.code === 'auth.user_inactive') return 'inactive'
  return before === 'signed_in' || before === 'expired' ? 'expired' : before === 'left' ? 'left' : 'signed_out'
}

export interface SessionClients {
  /** For what the person does and sees (it keeps the session alive). */
  http: FullHttpClient
  /** For polls (X-Request-Kind: background): they never extend an idle session. */
  background: FullHttpClient
}

export interface SessionClientOptions {
  /** More headers on every request, read on each one (e.g. a dev stack's pretended address). */
  headers?: () => Record<string, string>
  /** The page's cookies (a test passes its own: a `__Host-` cookie needs https). */
  cookies?: () => string
}

/** The API clients of a signed-in page, over one base (e.g. `/api/v1`). */
export function createSessionClients(base: string, store: SessionStore, opts: SessionClientOptions = {}): SessionClients {
  const cookies = opts.cookies ?? (() => document.cookie)
  const make = (kind?: 'background') => createHttpClient(base, {
    credentials: 'same-origin',
    headers: () => {
      const token = csrfToken(cookies())
      return { ...(opts.headers?.() ?? {}), ...(token ? { [CSRF_HEADER]: token } : {}), ...(kind ? { [KIND_HEADER]: kind } : {}) }
    },
    onUnauthorized: async (res) => { store.set(await stateAfter401(res, store.get())) },
  })
  return { http: make(), background: make('background') }
}

/** A query's retry: never after a 401 (the session is over; asking again only repeats it), else once. */
export function retryUnlessSignedOut(failures: number, error: unknown): boolean {
  return !(error instanceof ApiError && error.status === 401) && failures < 1
}

/** Where "Sign in" goes: the server's sign-in, back to this page afterwards (the server keeps only a relative path).
 *  `prompt: 'login'`: the provider asks for the password even while its own session lives (after signing out here,
 *  so that someone else can sign in on this browser). */
export function signInHref(returnTo: string = typeof window === 'undefined' ? '/' : window.location.pathname + window.location.search,
  authBase = '/auth', prompt?: 'login'): string {
  return `${authBase}/login?return_to=${encodeURIComponent(returnTo)}${prompt ? `&prompt=${prompt}` : ''}`
}

/** The person's menu "Change password": the server's /auth/password, which sends the browser to the provider's page
 *  and back to this page afterwards (only where the server offers it: OidcSettings.password_change_url). */
export function changePasswordAction(returnTo: string = typeof window === 'undefined' ? '/' : window.location.pathname + window.location.search,
  authBase = '/auth'): { label: string; href: string; onSelect: () => void } {
  return { label: 'Change password', href: `${authBase}/password?return_to=${encodeURIComponent(returnTo)}`, onSelect: () => {} }
}

/** Signs out on the server (the session and a Login-as on it end, the cookies go), then the page shows "You signed
 *  out". The state changes even when the request fails: the person asked to leave, and the next sign-in starts anew.
 *  When the server answers with the provider's sign-out (`end_session_url`, an https URL), the browser goes there:
 *  the provider ends its own session and the other modules', then comes back to the page the module registered. */
export async function signOut(store: SessionStore, authBase = '/auth', cookies: () => string = () => document.cookie,
  go: (url: string) => void = (url) => window.location.assign(url)): Promise<void> {
  const token = csrfToken(cookies())
  let next: string | null = null
  try {
    const res = await fetch(`${authBase}/logout`, { method: 'POST', credentials: 'same-origin', headers: token ? { [CSRF_HEADER]: token } : {} })
    if (res.status === 200) {
      const url = ((await res.json().catch(() => null)) as { end_session_url?: unknown } | null)?.end_session_url
      if (typeof url === 'string' && url.startsWith('https://')) next = url
    }
  } finally {
    store.set('left')
  }
  if (next) go(next)
}

/** The screen for a session that is not signed in (AppShell `access`), or null when the app goes on. `detail`: the
 *  app's own words under the title (e.g. where a demo's people are). */
export function sessionAccess(state: SessionState, opts: { appName: string; detail?: ReactNode }): ShellAccess | null {
  const signIn = { label: 'Sign in', href: signInHref() }
  switch (state) {
    case 'signed_out': return { status: 'blocked', title: `Sign in to use ${opts.appName}.`, detail: opts.detail, action: signIn }
    case 'expired': return { status: 'blocked', title: 'You have been signed out.',
      detail: 'This can happen after a while without activity. Sign in again to continue where you were.', action: signIn }
    case 'left': return { status: 'blocked', title: 'You signed out.', detail: 'You can close this window now.',
      action: { label: 'Sign in again', href: signInHref(undefined, undefined, 'login') } }  // the password again
    case 'inactive': return { status: 'blocked', title: 'Your account is turned off.',
      detail: 'You cannot sign in at the moment. If you think this is a mistake, ask your manager or an administrator.' }
    default: return null
  }
}

/** The page the server sends a failed sign-in to (/auth/failed?cid=…): the reference to quote and "Try again". It never
 *  redirects by itself. */
export function signInFailedAccess(search: string = typeof window === 'undefined' ? '' : window.location.search): ShellAccess {
  const cid = new URLSearchParams(search).get('cid')?.slice(0, 64) || null
  return {
    status: 'blocked', title: 'Sign-in did not work.',
    detail: cid ? `Please try again. If it keeps happening, ask for help and give this reference: ${cid}` : 'Please try again.',
    action: { label: 'Try again', href: signInHref('/') },
  }
}
