// The React layer of the session (review of e42763cc): PlatformProvider's focus revalidation and ActorBoundary.
// session.test.ts covers the store; this covers what the store does to the mounted app.
import { act, useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { defineBootstrap } from './bootstrap'
import { actorFence } from './fence'
import { PlatformProvider, useSession, type AppConfigLike } from './session'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const APP_CONFIG = { operationId: 'platform__app_config__get', kind: 'app_config', method: 'GET', path: '/api/v1/app-config', routeClass: 'authenticated' }
const loadConfig = defineBootstrap<AppConfigLike>(APP_CONFIG)
const ADMIN = 'aaaaaaaaaaaaaaaa'
const VIEWER = 'vvvvvvvvvvvvvvvv'
const config = (id: string): AppConfigLike => ({ actor: { kind: 'user', id, displayName: id }, permissions: [],
  businessZone: 'America/Toronto', displayZone: 'America/Toronto', locale: 'en' })
const answer = (tag: string, id: string) =>
  new Response(JSON.stringify(config(id)), { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': tag } })

let fetchMock: ReturnType<typeof vi.fn>
let root: Root
let container: HTMLElement
let mounts: number
let unmounts: number

function Probe() {
  const s = useSession()
  useEffect(() => {
    mounts += 1
    return () => { unmounts += 1 }
  }, [])
  return <span data-status={s.status} data-actor={s.status === 'ready' ? s.config.actor.id : ''} />
}

const shown = () => {
  const el = container.querySelector('span')
  return el ? [el.getAttribute('data-status'), el.getAttribute('data-actor')] : null
}

async function focus() {
  await act(async () => { window.dispatchEvent(new Event('focus')) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
}

beforeEach(async () => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  actorFence.clear()
  mounts = 0
  unmounts = 0
  container = document.createElement('div')
  document.body.appendChild(container)
  fetchMock.mockResolvedValueOnce(answer(ADMIN, 'admin'))
  root = createRoot(container)
  await act(async () => { root.render(<PlatformProvider loadConfig={loadConfig} compat={1}><Probe /></PlatformProvider>) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
})
afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  vi.unstubAllGlobals()
})

describe('PlatformProvider and ActorBoundary', () => {
  it('admission: the first bootstrap shows the actor', () => {
    expect(shown()).toEqual(['ready', 'admin'])
  })

  it('a focus revalidation with the same tag keeps the app mounted', async () => {
    const before = mounts
    fetchMock.mockResolvedValueOnce(answer(ADMIN, 'admin'))
    await focus()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect([shown(), mounts - before]).toEqual([['ready', 'admin'], 0])
  })

  it('a focus revalidation with another tag remounts everything below the boundary', async () => {
    const before = { mounts, unmounts }
    fetchMock.mockResolvedValueOnce(answer(VIEWER, 'viewer'))
    await focus()
    expect([shown(), mounts - before.mounts, unmounts - before.unmounts]).toEqual([['ready', 'viewer'], 1, 1])
    expect(actorFence.current()).toBe(VIEWER)
  })

  it('a focus revalidation that fails (503, network) keeps the app mounted and the actor unchanged', async () => {
    const before = { mounts, unmounts }
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 503 }))
    await focus()
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await focus()
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect([shown(), mounts - before.mounts, unmounts - before.unmounts, actorFence.current()])
      .toEqual([['ready', 'admin'], 0, 0, ADMIN])
  })

  it('after unmount, focus no longer revalidates', async () => {
    await act(async () => root.unmount())
    window.dispatchEvent(new Event('focus'))
    await new Promise((r) => setTimeout(r, 0))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    root = createRoot(container)                                // afterEach unmounts again
  })
})
