import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createHttpClient, fileNameOf } from './resource/httpClient'
import { businessErrorOf } from './resource/businessError'

const reply = (status: number, body?: unknown, headers: Record<string, string> = {}) =>
  new Response(body === undefined ? null : typeof body === 'string' ? body : JSON.stringify(body), { status, headers })

afterEach(() => vi.restoreAllMocks())

describe('createHttpClient', () => {
  it('sends the headers of the moment, JSON bodies, and joins the base without a double slash', async () => {
    let who = 'ava'
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(200, { ok: 1 }))
    const c = createHttpClient('/api/v1/', { headers: () => ({ 'X-Who': who }) })
    await c.post('/things', { a: 1 })
    who = 'ray'
    await c.get('/things')
    const [url, init] = f.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/v1/things')
    expect(init.headers).toEqual({ 'X-Who': 'ava', 'Content-Type': 'application/json' })
    expect(init.body).toBe('{"a":1}')
    expect((f.mock.calls[1][1] as RequestInit).headers).toEqual({ 'X-Who': 'ray' })
  })

  it('a refusal becomes an ApiError carrying the business error; a 204 is a success', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(reply(409, { error: { code: 'x.taken', message: 'taken', details: {} } }))
      .mockResolvedValueOnce(reply(502, '<html>bad gateway</html>'))
      .mockResolvedValueOnce(reply(204))
    const c = createHttpClient('/api')
    const e = (await c.post('/x').catch((x: unknown) => x)) as ApiError
    expect(e).toBeInstanceOf(ApiError)
    expect(e.status).toBe(409)
    expect(businessErrorOf(e)?.code).toBe('x.taken')
    const g = (await c.get('/y').catch((x: unknown) => x)) as ApiError
    expect(g.message).toBe('HTTP 502')
    expect(g.body).toBe('<html>bad gateway</html>')
    await expect(c.delete('/z')).resolves.toBeUndefined()
  })

  it('a 401 tells the application and still fails the request', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(401, { error: { code: 'auth.unauthenticated', message: 'no' } }))
    const onUnauthorized = vi.fn()
    await expect(createHttpClient('/api', { onUnauthorized }).get('/x')).rejects.toBeInstanceOf(ApiError)
    expect(onUnauthorized).toHaveBeenCalledOnce()
  })

  it("a file's name is the server's, UTF-8 first", () => {
    expect(fileNameOf(`attachment; filename="a.csv"; filename*=UTF-8''%E4%B8%AD.csv`)).toBe('中.csv')
    expect(fileNameOf('attachment; filename="a.csv"')).toBe('a.csv')
    expect(fileNameOf(null)).toBeUndefined()
  })
})
