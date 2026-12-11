import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { actorFence } from '../session/fence'
import { compatState } from './compat'
import { ApiProblem, ClientRefusal, buildUrl, keySegment, send, type SendOptions } from './send'

const OP = { operationId: 'catalog__category__update', method: 'PATCH', path: '/api/v1/catalog.category/{id}',
  routeClass: 'authenticated' }
const GET = { ...OP, method: 'GET', operationId: 'catalog__category__get' }
const APP_CONFIG = { operationId: 'platform__app_config__get', kind: 'app_config', method: 'GET', path: '/api/v1/app-config', routeClass: 'authenticated' }

function answer(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  actorFence.clear()
  actorFence.adopt('aaaaaaaaaaaaaaaa')
  compatState.configure(1)
  document.cookie = '__Host-csrf=tok%2B1; path=/; secure'
})
afterEach(() => vi.unstubAllGlobals())

describe('send (cookieCsrf)', () => {
  it('sends the CSRF cookie value on unsafe methods and the background kind when asked', async () => {
    fetchMock.mockResolvedValue(answer(200, { id: 'x' }, { 'X-Actor': 'aaaaaaaaaaaaaaaa', 'X-Api-Compat': '1' }))
    await send(OP, { path: { id: 'x' }, body: { version: 1 }, background: true })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/catalog.category/x')
    expect(init.headers['X-CSRF-Token']).toBe('tok+1')
    expect(init.headers['X-Request-Kind']).toBe('background')
    expect(init.credentials).toBe('same-origin')
    expect(JSON.parse(init.body)).toEqual({ version: 1 })
  })

  it('a 2xx without X-Actor is client.actor_tag_missing', async () => {
    fetchMock.mockResolvedValue(answer(200, {}, { 'X-Api-Compat': '1' }))
    await expect(send(GET, { path: { id: 'x' } })).rejects.toMatchObject({ code: 'client.actor_tag_missing' })
  })

  it('a 304 without X-Actor is client.actor_tag_missing too (contract §8.2)', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 304 }))
    await expect(send(GET, { path: { id: 'x' } })).rejects.toMatchObject({ code: 'client.actor_tag_missing' })
  })

  it('a 304 that carries the current tag is not data either: it is the problem http.304 (no 304 is expected)', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 304, headers: { 'X-Actor': 'aaaaaaaaaaaaaaaa' } }))
    const e = await send(GET, { path: { id: 'x' } }).catch((x: unknown) => x)
    expect(e).toBeInstanceOf(ApiProblem)
    expect(e).toMatchObject({ status: 304, code: 'http.304' })
  })

  it('an answer for another actor trips the fence and is dropped', async () => {
    const events: string[] = []
    const off = actorFence.subscribe((e) => events.push(e))
    fetchMock.mockResolvedValue(answer(200, { id: 'x' }, { 'X-Actor': 'bbbbbbbbbbbbbbbb' }))
    await expect(send(GET, { path: { id: 'x' } })).rejects.toBeInstanceOf(ClientRefusal)
    expect(events).toEqual(['tripped'])
    expect(actorFence.current()).toBeNull()
    off()
  })

  it('a late answer of the previous actor is dropped without tripping again', async () => {
    let resolve!: (r: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>((r) => { resolve = r }))
    const late = send(GET, { path: { id: 'x' } })            // sent as actor a
    actorFence.adopt('cccccccccccccccc')                        // the tab learned of a switch to c
    const events: string[] = []
    const off = actorFence.subscribe((e) => events.push(e))
    resolve(answer(200, { secret: 1 }, { 'X-Actor': 'aaaaaaaaaaaaaaaa' }))
    await expect(late).rejects.toMatchObject({ code: 'client.actor_changed' })
    expect(events).toEqual([])
    expect(actorFence.current()).toBe('cccccccccccccccc')
    off()
  })

  it('send has no bootstrap path: an onActor smuggled into the options is ignored and the answer stays fenced', async () => {
    actorFence.clear()                                        // no actor yet: a fenced answer cannot be used
    fetchMock.mockResolvedValue(answer(200, { ok: 1 }, { 'X-Actor': 'dddddddddddddddd' }))
    const seen: string[] = []
    const smuggled = { onActor: (t: string) => seen.push(t) } as unknown as SendOptions
    await expect(send(APP_CONFIG, smuggled)).rejects.toMatchObject({ code: 'client.actor_changed' })
    expect([seen, actorFence.current()]).toEqual([[], null])
  })

  // Review of d3c26121, finding 2: the header is accepted before the switch, the body arrives after it.
  function heldBody(tag: string) {
    let push!: (text: string) => void
    const stream = new ReadableStream<Uint8Array>({ start(c) { push = (text) => { c.enqueue(new TextEncoder().encode(text)); c.close() } } })
    return { response: new Response(stream, { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': tag } }), push }
  }
  const headerSeen = () => new Promise((r) => setTimeout(r, 0))

  it('a body that arrives after an account switch is dropped although its header was accepted', async () => {
    const held = heldBody('aaaaaaaaaaaaaaaa')
    fetchMock.mockResolvedValueOnce(held.response)
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    await headerSeen()                                        // the header passed the fence as actor a
    actorFence.adopt('cccccccccccccccc')                        // the tab switches to c
    held.push('{"secret":1}')
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
  })

  it('a switch away and back (a → c → a) during the body also drops it', async () => {
    const held = heldBody('aaaaaaaaaaaaaaaa')
    fetchMock.mockResolvedValueOnce(held.response)
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    await headerSeen()
    actorFence.adopt('cccccccccccccccc')
    actorFence.adopt('aaaaaaaaaaaaaaaa')
    held.push('{"secret":1}')
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
  })

  // A body that fails to read (connection cut, broken JSON) is still an answer of the account it was sent for.
  function failingBody(tag: string) {
    let fail!: () => void
    const stream = new ReadableStream<Uint8Array>({ start(c) { fail = () => c.error(new TypeError('network error mid-body')) } })
    return { response: new Response(stream, { status: 200, headers: { 'Content-Type': 'application/json', 'X-Actor': tag } }), fail }
  }

  it('a body that fails after an account switch is client.actor_changed, not the raw error', async () => {
    const held = failingBody('aaaaaaaaaaaaaaaa')
    fetchMock.mockResolvedValueOnce(held.response)
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    await headerSeen()
    actorFence.adopt('cccccccccccccccc')
    held.fail()
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
  })

  it('admission: a body that fails with no switch reaches the caller as it is', async () => {
    const held = failingBody('aaaaaaaaaaaaaaaa')
    fetchMock.mockResolvedValueOnce(held.response)
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    await headerSeen()
    held.fail()
    const e = await pending
    expect(e).toBeInstanceOf(TypeError)
    expect(e).toMatchObject({ message: 'network error mid-body' })
  })

  // Review of 9bf719b9: the epoch is noted at send time, not when the header arrives.
  function heldFetch() {
    let resolve!: (r: Response) => void
    let reject!: (e: unknown) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>((res, rej) => { resolve = res; reject = rej }))
    return { resolve, reject }
  }

  it('A → B → A before the header arrives: the old request\'s answer is dropped although its tag is current again', async () => {
    const held = heldFetch()
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    actorFence.adopt('cccccccccccccccc')
    actorFence.adopt('aaaaaaaaaaaaaaaa')
    held.resolve(answer(200, { secret: 1 }, { 'X-Actor': 'aaaaaaaaaaaaaaaa' }))
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
  })

  it('a late 401 without X-Actor after a switch is dropped, not reported as a 401', async () => {
    const held = heldFetch()
    const pending = send(OP, { path: { id: 'x' }, body: { version: 1 } }).catch((e: unknown) => e)
    actorFence.adopt('cccccccccccccccc')
    held.resolve(answer(401, { code: 'auth.session_expired', title: 'Signed out' }))
    const e = await pending
    expect(e).toBeInstanceOf(ClientRefusal)
    expect(e).toMatchObject({ code: 'client.actor_changed' })
  })

  it('a problem carries the answer\'s X-Actor (null when it has none)', async () => {
    fetchMock.mockResolvedValueOnce(answer(403, { code: 'auth.forbidden', title: 'No' }, { 'X-Actor': 'aaaaaaaaaaaaaaaa' }))
    fetchMock.mockResolvedValueOnce(answer(503, { code: 'http.503', title: 'Down' }))
    const tagged = await send(GET, { path: { id: 'x' } }).catch((x: unknown) => x)
    const untagged = await send(GET, { path: { id: 'x' } }).catch((x: unknown) => x)
    expect([(tagged as ApiProblem).actorTag, (untagged as ApiProblem).actorTag]).toEqual(['aaaaaaaaaaaaaaaa', null])
  })

  it('admission: a 401 with no switch is reported as a 401', async () => {
    fetchMock.mockResolvedValueOnce(answer(401, { code: 'auth.session_expired', title: 'Signed out' }))
    const e = await send(OP, { path: { id: 'x' }, body: { version: 1 } }).catch((x: unknown) => x)
    expect(e).toMatchObject({ status: 401, code: 'auth.session_expired' })
  })

  it('a late network error after a switch is dropped as well', async () => {
    const held = heldFetch()
    const pending = send(GET, { path: { id: 'x' } }).catch((e: unknown) => e)
    actorFence.adopt('cccccccccccccccc')
    held.reject(new TypeError('Failed to fetch'))
    expect(await pending).toMatchObject({ code: 'client.actor_changed' })
  })

  it('admission: the same slow body with no switch is delivered', async () => {
    const held = heldBody('aaaaaaaaaaaaaaaa')
    fetchMock.mockResolvedValueOnce(held.response)
    const pending = send(GET, { path: { id: 'x' } })
    await headerSeen()
    actorFence.adopt('aaaaaaaaaaaaaaaa')                        // a revalidation of the same actor changes nothing
    held.push('{"secret":1}')
    expect(await pending).toEqual({ secret: 1 })
  })

  it('a Problem becomes an ApiProblem with its field errors and correlation id', async () => {
    fetchMock.mockResolvedValue(answer(422, { code: 'field.too_long', title: 'A value is too long', correlationId: 'c1',
      errors: [{ loc: ['name'], code: 'field.too_long', params: { max: 200 } }] }, { 'X-Actor': 'aaaaaaaaaaaaaaaa' }))
    const e = (await send(OP, { path: { id: "x" }, body: {} }).catch((x: unknown) => x)) as ApiProblem
    expect(e).toBeInstanceOf(ApiProblem)
    expect([e.status, e.code, e.correlationId, e.errors[0].loc]).toEqual([422, 'field.too_long', 'c1', ['name']])
  })

  it('another X-Api-Compat marks the service skewed; a missing header changes nothing', async () => {
    fetchMock.mockResolvedValueOnce(answer(200, {}, { 'X-Actor': 'aaaaaaaaaaaaaaaa' }))
    await send(GET, { path: { id: 'x' } })
    expect(compatState.isSkewed()).toBe(false)
    fetchMock.mockResolvedValueOnce(answer(200, {}, { 'X-Actor': 'aaaaaaaaaaaaaaaa', 'X-Api-Compat': '2' }))
    await send(GET, { path: { id: 'x' } })
    expect(compatState.isSkewed()).toBe(true)
  })
})

describe('paths', () => {
  it('encodes key segments; "-" travels as %2D (contract §2.1)', () => {
    expect(keySegment('-')).toBe('%2D')
    expect(keySegment('a/b c')).toBe('a%2Fb%20c')
    expect(buildUrl(GET, { path: { id: 'a,b' }, query: { q: 'x y', filter: ['code:=:"A"'], page: 2, size: 25 } }))
      .toBe('/api/v1/catalog.category/a%2Cb?q=x+y&filter=code%3A%3D%3A%22A%22&page=2&size=25')
  })
})

describe('Idempotency-Key (contract §8.1)', () => {
  const TAG = { 'X-Actor': 'aaaaaaaaaaaaaaaa', 'X-Api-Compat': '1' }
  const busy = () => answer(409, { code: 'idempotency.in_progress', title: 'busy', errors: [] }, { ...TAG, 'Retry-After': '1' })

  it('sends the key, and asks again with the same key while the first send is still running', async () => {
    vi.useFakeTimers()
    try {
      fetchMock.mockResolvedValueOnce(busy()).mockResolvedValueOnce(answer(200, { id: 'x' }, TAG))
      const done = send(OP, { path: { id: 'x' }, body: { version: 1 }, idempotencyKey: 'intent-1' })
      await vi.advanceTimersByTimeAsync(1000)
      expect(await done).toEqual({ id: 'x' })
      expect(fetchMock.mock.calls.map(([, init]) => init.headers['Idempotency-Key'])).toEqual(['intent-1', 'intent-1'])
    } finally {
      vi.useRealTimers()
    }
  })

  it('gives up after a few tries, and never retries a send without a key', async () => {
    vi.useFakeTimers()
    try {
      fetchMock.mockImplementation(async () => busy())
      const failed = send(OP, { path: { id: 'x' }, body: {}, idempotencyKey: 'k' }).catch((e: unknown) => e)
      await vi.advanceTimersByTimeAsync(10_000)
      expect(await failed).toMatchObject({ code: 'idempotency.in_progress', retryAfterSeconds: 1 })
      expect(fetchMock).toHaveBeenCalledTimes(5)
      fetchMock.mockClear()
      await expect(send(OP, { path: { id: 'x' }, body: {} })).rejects.toMatchObject({ code: 'idempotency.in_progress' })
      expect(fetchMock).toHaveBeenCalledTimes(1)
      expect(fetchMock.mock.calls[0][1].headers['Idempotency-Key']).toBeUndefined()
    } finally {
      vi.useRealTimers()
    }
  })
})
