import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { send } from '../transport/send'
import { defineBootstrap } from './bootstrap'
import { actorFence } from './fence'
import { createPlatformQueryClient, SessionStore, type AppConfigLike } from './session'

// Review of d3c26121, finding 1: a late `/app-config` answer of the previous account must not bring it back.
const APP_CONFIG = { operationId: 'platform__app_config__get', kind: 'app_config', method: 'GET', path: '/api/v1/app-config', routeClass: 'authenticated' }
const ADMIN = 'aaaaaaaaaaaaaaaa'
const VIEWER = 'vvvvvvvvvvvvvvvv'
const config = (id: string, permissions: string[]): AppConfigLike => ({
  actor: { kind: 'user', id, displayName: id }, permissions, businessZone: 'America/Toronto',
  displayZone: 'America/Toronto', locale: 'en' })
const answer = (tag: string, body: AppConfigLike) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': tag } })

type Held = { resolve: (r: Response) => void }
let held: Held[]
let store: SessionStore
let detach: () => void = () => {}
afterEach(() => detach())
beforeEach(() => {
  held = []
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => held.push({ resolve }))))
  actorFence.clear()
  let s: SessionStore | null = null
  const qc: QueryClient = createPlatformQueryClient(() => s?.signedOut())       // as PlatformProvider wires it
  store = s = new SessionStore(qc, defineBootstrap<AppConfigLike>(APP_CONFIG))
  detach = store.attach()                                       // as PlatformProvider's effect does
})
afterEach(() => vi.unstubAllGlobals())

const ready = () => {
  const s = store.get()
  if (s.status !== 'ready') throw new Error(`not ready: ${s.status}`)
  return s
}

describe('SessionStore bootstrap tickets', () => {
  it('admission: one bootstrap sets the tag and the config together', async () => {
    const b = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', ['catalog.category.create'])))
    await b
    expect([ready().actorTag, ready().config.actor.id, actorFence.current()]).toEqual([ADMIN, 'admin', ADMIN])
  })

  it('the viewer answers first; the late admin answer changes neither the tag nor the config', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', ['catalog.category.create'])))
    await first
    const oldRead = store.bootstrap(true)                     // admin's focus revalidation, still in flight ...
    const newRead = store.bootstrap(true)                     // ... when the account switch is noticed
    held[2].resolve(answer(VIEWER, config('viewer', [])))
    await newRead
    expect([ready().actorTag, actorFence.current()]).toEqual([VIEWER, VIEWER])
    const generation = ready().generation
    held[1].resolve(answer(ADMIN, config('admin', ['catalog.category.create'])))   // the late admin answer
    await oldRead
    expect([ready().actorTag, ready().config.actor.id, ready().config.permissions, actorFence.current(), ready().generation])
      .toEqual([VIEWER, 'viewer', [], VIEWER, generation])
  })

  it('a bootstrap answer that arrives after sign-out does not sign the tab back in', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const late = store.bootstrap(true)
    store.signedOut()
    held[1].resolve(answer(ADMIN, config('admin', [])))
    await late
    expect([store.get().status, actorFence.current()]).toEqual(['signed_out', null])
  })

  it('a new actor gets a new generation and an empty cache; the same actor keeps both', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['x'], 1)
    const same = store.bootstrap(true)
    held[1].resolve(answer(ADMIN, config('admin', [])))
    await same
    expect([ready().generation, store.queryClient.getQueryData(['x'])]).toEqual([1, 1])
    const other = store.bootstrap(true)
    held[2].resolve(answer(VIEWER, config('viewer', [])))
    await other
    expect([ready().generation, store.queryClient.getQueryData(['x'])]).toEqual([2, undefined])
  })
})

// Review of 9bf719b9, case 2: a write of account A answered 401 (no X-Actor) after B became active.
const PATCH = { operationId: 'catalog__category__update', method: 'PATCH', path: '/api/v1/catalog.category/{id}', routeClass: 'authenticated' }
const unauthorized = () => new Response(JSON.stringify({ code: 'auth.session_expired', title: 'Signed out' }),
  { status: 401, headers: { 'Content-Type': 'application/json' } })
const write = () => store.queryClient.getMutationCache()
  .build(store.queryClient, { mutationFn: () => send(PATCH, { path: { id: 'x' }, body: { version: 1 } }) })
  .execute(undefined).catch((e: unknown) => e)

describe('fence listeners', () => {
  it('a detached store neither restarts on a trip nor commits a bootstrap still in flight', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const inFlight = store.bootstrap(true)
    detach()
    held[1].resolve(answer(VIEWER, config('viewer', [])))
    await inFlight
    expect([ready().actorTag, actorFence.current()]).toEqual([ADMIN, ADMIN])
    actorFence.accept(VIEWER)                                   // trips the fence
    await new Promise((r) => setTimeout(r, 0))
    expect(held.length).toBe(2)                                 // no restart: nothing listens any more
  })
})

describe('a different tag on an answer of the current generation', () => {
  it('drops the answer, clears the previous data and bootstraps again', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['admin-data'], 1)
    const read = send(PATCH, { path: { id: 'x' }, body: { version: 1 } }).catch((e: unknown) => e)
    await vi.waitFor(() => expect(held.length).toBe(2))
    held[1].resolve(answer(VIEWER, config('viewer', [])))     // sent as the admin, answered for the viewer
    expect(await read).toMatchObject({ code: 'client.actor_changed' })
    expect(store.queryClient.getQueryData(['admin-data'])).toBeUndefined()
    await vi.waitFor(() => expect(held.length).toBe(3))       // the fence tripped: /app-config is read again
    held[2].resolve(answer(VIEWER, config('viewer', [])))
    await vi.waitFor(() => expect(store.get().status).toBe('ready'))
    expect([ready().actorTag, actorFence.current()]).toEqual([VIEWER, VIEWER])
  })
})

describe('a late 401 of the previous account', () => {
  it('does not sign the new account out', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const pending = write()                                   // A's write, held
    await vi.waitFor(() => expect(held.length).toBe(2))
    const switched = store.bootstrap(true)
    held[2].resolve(answer(VIEWER, config('viewer', [])))
    await switched
    held[1].resolve(unauthorized())                           // A's late 401, no X-Actor
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
    expect([store.get().status, ready().actorTag, actorFence.current()]).toEqual(['ready', VIEWER, VIEWER])
  })

  it('admission: a 401 of the current account signs the tab out', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const pending = write()
    await vi.waitFor(() => expect(held.length).toBe(2))
    held[1].resolve(unauthorized())
    expect(await pending).toMatchObject({ status: 401 })
    expect([store.get().status, actorFence.current()]).toEqual(['signed_out', null])
  })
})

describe('a failed focus revalidation', () => {
  const failures: [string, () => Response | Error][] = [
    ['a 503', () => new Response(JSON.stringify({ code: 'http.503', title: 'Unavailable' }), { status: 503, headers: { 'Content-Type': 'application/problem+json' } })],
    ['a network error', () => new TypeError('Failed to fetch')],
  ]
  for (const [label, failure] of failures) {
    it(`keeps a ready session, its generation and its cache after ${label}`, async () => {
      const first = store.bootstrap()
      held[0].resolve(answer(ADMIN, config('admin', ['catalog.category.create'])))
      await first
      store.queryClient.setQueryData(['kept'], 1)
      const generation = ready().generation
      const revalidate = store.bootstrap(true)
      const f = failure()
      held[1].resolve(f instanceof Error ? Promise.reject(f) as unknown as Response : f)   // a rejected fetch
      await revalidate
      expect([ready().actorTag, ready().generation, actorFence.current(), store.queryClient.getQueryData(['kept'])])
        .toEqual([ADMIN, generation, ADMIN, 1])
      expect(store.lastBackgroundError).not.toBeNull()
    })
  }

  const problem = (status: number, code: string, tag: string | null) => new Response(JSON.stringify({ code, title: code }),
    { status, headers: { 'Content-Type': 'application/problem+json', ...(tag ? { 'X-Actor': tag } : {}) } })

  it('a failure tagged with ANOTHER actor (403 for an account that signed in elsewhere) leaves the previous actor', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['secret'], 'of admin')
    const revalidate = store.bootstrap(true)
    held[1].resolve(problem(403, 'auth.forbidden', VIEWER))
    await revalidate
    expect([store.get(), actorFence.current(), store.queryClient.getQueryData(['secret'])])
      .toEqual([{ status: 'error', code: 'auth.forbidden' }, null, undefined])
  })

  it('admission: a failure tagged with the SAME actor keeps the session', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['kept'], 1)
    const revalidate = store.bootstrap(true)
    held[1].resolve(problem(503, 'http.503', ADMIN))
    await revalidate
    expect([ready().actorTag, actorFence.current(), store.queryClient.getQueryData(['kept'])]).toEqual([ADMIN, ADMIN, 1])
  })

  it('a background 2xx without X-Actor (a contract violation) is not kept as ready', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['secret'], 'of admin')
    const revalidate = store.bootstrap(true)
    held[1].resolve(new Response(JSON.stringify(config('x', [])), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    await revalidate
    expect([store.get(), actorFence.current(), store.queryClient.getQueryData(['secret'])])
      .toEqual([{ status: 'error', code: 'client.actor_tag_missing' }, null, undefined])
  })

  const unreadable = (tag: string) =>
    new Response('<html>oops', { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': tag } })

  it('a 2xx of ANOTHER actor whose body cannot be read leaves the previous actor', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    store.queryClient.setQueryData(['secret'], 'of admin')
    const revalidate = store.bootstrap(true)
    held[1].resolve(unreadable(VIEWER))
    await revalidate
    expect([store.get(), actorFence.current(), store.queryClient.getQueryData(['secret'])])
      .toEqual([{ status: 'error', code: 'client.body_unreadable' }, null, undefined])
  })

  it('admission: a 2xx of the SAME actor whose body cannot be read keeps the session', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const revalidate = store.bootstrap(true)
    held[1].resolve(unreadable(ADMIN))
    await revalidate
    expect([ready().actorTag, actorFence.current(), store.lastBackgroundError]).toEqual([ADMIN, ADMIN, 'client.body_unreadable'])
  })

  it('admission: an interactive bootstrap that fails is an error state', async () => {
    const first = store.bootstrap()
    held[0].resolve(new Response('{}', { status: 503 }))
    await first
    expect(store.get()).toMatchObject({ status: 'error', code: 'http.503' })
  })

  it('admission: a background 401 still signs the tab out', async () => {
    const first = store.bootstrap()
    held[0].resolve(answer(ADMIN, config('admin', [])))
    await first
    const revalidate = store.bootstrap(true)
    held[1].resolve(new Response(JSON.stringify({ code: 'auth.session_expired', title: 'Signed out' }), { status: 401, headers: { 'Content-Type': 'application/problem+json' } }))
    await revalidate
    expect([store.get().status, actorFence.current()]).toEqual(['signed_out', null])
  })
})
