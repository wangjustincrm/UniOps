import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { generate } from '../../scripts/generate-proxy.mjs'
import { send } from '../transport/send'
import { defineBootstrap, type BootstrapReader } from './bootstrap'
import { actorFence } from './fence'
import { SessionStore, type AppConfigLike } from './session'

// Owner review of f92591c4: the generator recognises the bootstrap from x-platform-op; only its reader can hand an
// X-Actor tag to the SessionStore; the API prefix comes from the backend (two exported documents).
const ROOT = resolve(process.cwd())                       // vitest runs from platform-web/
const TAG = 'aaaaaaaaaaaaaaaa'
const CONFIG: AppConfigLike = { actor: { kind: 'user', id: 'u1', displayName: 'U' }, permissions: [],
  businessZone: 'America/Toronto', displayZone: 'America/Toronto', locale: 'en' }
const ok = (tag: string | null) => new Response(JSON.stringify(CONFIG),
  { status: 200, headers: { 'Content-Type': 'application/json', ...(tag ? { 'X-Actor': tag } : {}) } })

let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  actorFence.clear()
})
afterEach(() => vi.unstubAllGlobals())

async function generatedReader(document: string, label: string) {
  const doc = JSON.parse(readFileSync(join(ROOT, document), 'utf8'))
  const dir = join(ROOT, '.codegen-test', label)
  rmSync(dir, { recursive: true, force: true })
  mkdirSync(dir, { recursive: true })
  for (const [name, text] of Object.entries(generate(doc))) writeFileSync(join(dir, name), text)
  const mod = await import(/* @vite-ignore */ join(dir, 'platform.gen.ts'))
  return { prefix: doc['x-platform-service'].prefix as string, reader: mod.platformAppConfigGet as BootstrapReader<AppConfigLike> }
}

describe('the generated bootstrap reader', () => {
  for (const [document, label] of [['openapi/platform.json', 'default'], ['openapi/platform.prefix-custom.json', 'custom']]) {
    it(`starts the session through the generated client (${label} prefix)`, async () => {
      const { prefix, reader } = await generatedReader(document, label)
      if (label === 'custom') expect(prefix).not.toBe('/api/v1')
      fetchMock.mockResolvedValue(ok(TAG))
      const store = new SessionStore(new QueryClient(), reader)
      await store.bootstrap()
      expect(fetchMock.mock.calls[0][0]).toBe(`${prefix}/app-config`)
      const s = store.get()
      expect([s.status, s.status === 'ready' && s.actorTag, actorFence.current()]).toEqual(['ready', TAG, TAG])
    })
  }

  it('a bootstrap 304 without X-Actor is client.actor_tag_missing (contract §8.2)', async () => {
    const { reader } = await generatedReader('openapi/platform.json', 'default')
    fetchMock.mockResolvedValue(new Response(null, { status: 304 }))
    const store = new SessionStore(new QueryClient(), reader)
    await store.bootstrap()
    expect([store.get(), actorFence.current()]).toEqual([{ status: 'error', code: 'client.actor_tag_missing' }, null])
  })

  it('a bootstrap answer without X-Actor is refused', async () => {
    const { reader } = await generatedReader('openapi/platform.json', 'default')
    fetchMock.mockResolvedValue(ok(null))
    const store = new SessionStore(new QueryClient(), reader)
    await store.bootstrap()
    expect([store.get(), actorFence.current()]).toEqual([{ status: 'error', code: 'client.actor_tag_missing' }, null])
  })
})

describe('ordinary requests cannot take the bootstrap path', () => {
  const op = { operationId: 'platform__app_config__get', kind: 'app_config', method: 'GET', path: '/api/v1/app-config',
    routeClass: 'authenticated' }

  it('defineBootstrap refuses every operation that is not the app_config read', () => {
    for (const bad of [{ ...op, kind: 'get' }, { ...op, kind: undefined }, { ...op, method: 'POST' },
      { ...op, routeClass: 'public' }, { ...op, path: '/api/v1/catalog.category/{id}', kind: 'app_config' }]) {
      expect(() => defineBootstrap(bad)).toThrow('client.bootstrap_operation_invalid')
    }
  })

  it('the SessionStore refuses a hand-written loader that claims a tag', () => {
    const forged = async () => ({ config: CONFIG, actorTag: TAG })
    expect(() => new SessionStore(new QueryClient(), forged)).toThrow('client.bootstrap_reader_required')
  })

  it('a plain send of the app_config operation is fenced like any request', async () => {
    fetchMock.mockResolvedValue(ok(TAG))
    await expect(send(op)).rejects.toMatchObject({ code: 'client.actor_changed' })   // no actor yet
    expect(actorFence.current()).toBeNull()
  })
})
