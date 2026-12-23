// The HTTP client every application's pages read with: made generic from the first module's lib/api.ts (its error reading, the
// JSON / multipart body, the 204, the file a GET gives and its name). What differs per application is passed in:
// the headers a request carries (a token, a session) and what a 401 does (go to the login).
import { saveFile, type FileData } from '../lib/files'
import type { HttpClient } from './ResourceClient'

// FastAPI `detail` may be a string, a structured dict, or a 422 validation array; `body` keeps the whole response
// body, e.g. {"error": {code, message, details}} (businessErrorOf reads it).
export class ApiError extends Error {
  status: number
  detail: unknown
  body: unknown
  constructor(message: string, status: number, detail: unknown, body: unknown = undefined) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.body = body
  }
}

function detailToMessage(detail: unknown, fallback: string): string {
  if (detail == null) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : String(d)))
    return msgs.join('; ') || fallback
  }
  if (typeof detail === 'object' && 'message' in (detail as object)) return String((detail as { message: unknown }).message)
  try { return JSON.stringify(detail) } catch { return fallback }
}

// The body is read once, as text, and parsed as JSON only if it is JSON: a proxy's HTML error page or an empty 502
// still gives a readable message (never "" from an empty statusText), and the raw body is kept on the error.
export async function toApiError(res: Response): Promise<ApiError> {
  const fallback = res.statusText?.trim() ? `HTTP ${res.status} ${res.statusText.trim()}` : `HTTP ${res.status}`
  const text = await res.text().catch(() => '')
  let body: unknown = text || undefined
  try { if (text) body = JSON.parse(text) } catch { /* not JSON: keep the text */ }
  const obj = body && typeof body === 'object' ? (body as { detail?: unknown; error?: { message?: unknown } }) : undefined
  const message = typeof obj?.error?.message === 'string' && obj.error.message ? obj.error.message : detailToMessage(obj?.detail, fallback)
  return new ApiError(message, res.status, obj?.detail, body)
}

/** The name a Content-Disposition gives: filename* (UTF-8, RFC 5987) when there is one, else filename. */
export function fileNameOf(header: string | null): string | undefined {
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header ?? '')?.[1]
  if (utf8) try { return decodeURIComponent(utf8) } catch { /* not valid: the plain name */ }
  return /filename="([^"]+)"/.exec(header ?? '')?.[1]
}

export interface HttpClientOptions {
  /** The headers every request carries (read on each request: a person picked or a token refreshed counts at once). */
  headers?: () => Record<string, string>
  /** A 401: the session is over. Throws after it, so the caller's request fails as well. */
  onUnauthorized?: (res: Response) => void | Promise<void>
  /** Sent with every request (a cookie session: 'include'). */
  credentials?: RequestCredentials
}

export interface FullHttpClient extends Required<HttpClient> {
  delete: <T>(path: string) => Promise<T>
  file: (path: string, fallbackName?: string) => Promise<FileData>
  postFile: (path: string, fallbackName?: string) => Promise<FileData>
}

/** A client for one API base (e.g. `/api/v1`): pass paths without it. */
export function createHttpClient(base: string, opts: HttpClientOptions = {}): FullHttpClient {
  async function send(url: string, method = 'GET', body?: unknown): Promise<Response> {
    const h: Record<string, string> = { ...(opts.headers?.() ?? {}) }
    let init: BodyInit | undefined
    if (body instanceof FormData) init = body  // multipart: the browser sets Content-Type with its boundary
    else if (body !== undefined) { h['Content-Type'] = 'application/json'; init = JSON.stringify(body) }
    const res = await fetch(url, { method, headers: h, body: init, credentials: opts.credentials })
    if (res.status === 401 && opts.onUnauthorized) {
      await opts.onUnauthorized(res.clone())
      throw await toApiError(res)
    }
    return res
  }
  async function request<T>(url: string, method: string, body?: unknown): Promise<T> {
    const res = await send(url, method, body)
    if (!res.ok) throw await toApiError(res)
    if (res.status === 204) return undefined as T  // a DELETE's empty answer is a success, not bad JSON
    return res.json()
  }
  async function fetchFile(url: string, fallbackName: string, method = 'GET'): Promise<FileData> {
    const res = await send(url, method)
    if (!res.ok) throw await toApiError(res)
    const name = fileNameOf(res.headers.get('Content-Disposition')) ?? fallbackName
    const blob = await res.blob()
    return { blob, name, type: (res.headers.get('Content-Type') ?? blob.type ?? '').split(';')[0].trim() }
  }
  const b = base.replace(/\/$/, '')
  return {
    get: <T>(path: string) => request<T>(`${b}${path}`, 'GET'),
    post: <T>(path: string, body?: unknown) => request<T>(`${b}${path}`, 'POST', body),
    put: <T>(path: string, body: unknown) => request<T>(`${b}${path}`, 'PUT', body),
    patch: <T>(path: string, body: unknown) => request<T>(`${b}${path}`, 'PATCH', body),
    delete: <T>(path: string) => request<T>(`${b}${path}`, 'DELETE'),
    upload: <T>(path: string, form: FormData) => request<T>(`${b}${path}`, 'POST', form),
    download: async (path: string, name = 'export.csv', own = false) => {
      const f = await fetchFile(`${b}${path}`, name)
      saveFile(own ? { ...f, name } : f)
    },
    file: (path: string, fallbackName = 'file') => fetchFile(`${b}${path}`, fallbackName),
    // a file made by a write (a record's print: it is audited and kept in its History), so a POST with the headers
    postFile: (path: string, fallbackName = 'file') => fetchFile(`${b}${path}`, fallbackName, 'POST'),
  }
}
