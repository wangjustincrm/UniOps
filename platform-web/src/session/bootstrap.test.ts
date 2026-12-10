import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { generate } from '../../scripts/generate-proxy.mjs'
import { send } from '../transport/send'
import { defineBootstrap, type BootstrapReader } from './bootstrap'
import { actorFence } from './fence'
import { SessionStore, type AppConfigLike } from './session'

// Review of f92591c4: the generator recognises the bootstrap from x-platform-op; only its reader can hand an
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
      { ...op, routeClass: 'public' }, { ...op, path: '/api/v1/catalog.category/{id}', kind: 'app_config' },
      { ...op, path: '/api/v1/catalog.category' }, { ...op, path: '/api/v1/app-config-x' }]) {
      expect(() => defineBootstrap(bad)).toThrow('client.bootstrap_operation_invalid')
    }
  })

  it('the public entry has no defineBootstrap; only the generated-code entry has it', async () => {
    const pub = await import('../index')
    const gen = await import('../generated')
    expect(['defineBootstrap' in pub, typeof gen.defineBootstrap]).toEqual([false, 'function'])
  }, 30_000)   // the first import of the whole library: slow on a cold cache, not a behaviour under test

  it('the generated client takes defineBootstrap from @platform/web/generated, everything else from @platform/web', () => {
    const doc = JSON.parse(readFileSync(join(ROOT, 'openapi/platform.json'), 'utf8'))
    const text = generate(doc)['platform.gen.ts']
    expect(text).toContain(`import { defineBootstrap } from '@platform/web/generated'`)
    expect(text).not.toMatch(/import \{[^}]*defineBootstrap[^}]*\} from '@platform\/web'/)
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

describe('the generator refuses documents it cannot read safely', () => {
  const base = () => JSON.parse(readFileSync(join(ROOT, 'openapi/platform.json'), 'utf8'))
  const refusal = (doc: unknown) => { try { generate(doc) } catch (e) { return (e as { code?: string }).code ?? String(e) } return 'generated' }

  it('admission: the committed document generates', () => {
    expect(refusal(base())).toBe('generated')
  })

  it('a second app_config on a record resource is codegen.bootstrap_count (counted document-wide)', () => {
    const doc = base()
    const get = doc.paths['/api/v1/catalog.category/{id}'].get
    get['x-platform-op'] = { ...get['x-platform-op'], op: 'app_config' }
    expect(refusal(doc)).toBe('codegen.bootstrap_count')
  })

  it('an app_config that is not at <prefix>/app-config is codegen.bootstrap_shape', () => {
    const doc = base()
    doc.paths['/api/v1/session-config'] = doc.paths['/api/v1/app-config']
    delete doc.paths['/api/v1/app-config']
    expect(refusal(doc)).toBe('codegen.bootstrap_shape')
  })

  it('a record operation outside its resource path (no / boundary) is codegen.path_outside', () => {
    const doc = base()
    doc.paths['/api/v1/catalog.categoryX/{id}'] = doc.paths['/api/v1/catalog.category/{id}']
    delete doc.paths['/api/v1/catalog.category/{id}']
    expect(refusal(doc)).toBe('codegen.path_outside')
  })
})
