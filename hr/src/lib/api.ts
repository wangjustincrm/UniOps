// Absolute URLs from VITE_* env (same shape as inventory/src/lib/api.ts).
//   * hr-api   (VITE_API_URL)      — everything in this module
//   * epms-api (VITE_EPMS_API_URL) — company branding only
const BASE = (import.meta.env.VITE_API_URL as string | undefined) || 'http://localhost:8015'
const EPMS_BASE = (import.meta.env.VITE_EPMS_API_URL as string | undefined) || 'http://localhost:8000'

export const PORTAL_URL = (import.meta.env.VITE_PORTAL_URL as string | undefined) || 'http://localhost:5174'

function getToken(): string | null {
  try {
    for (const key of ['hr-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const token = raw ? JSON.parse(raw)?.state?.token : null
      if (token) return token
    }
    return null
  } catch { return null }
}

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(message: string, status: number, detail: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

function detailToMessage(detail: unknown, fallback: string): string {
  if (detail == null) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : String(d)))
    return msgs.join('; ') || fallback
  }
  try { return JSON.stringify(detail) } catch { return fallback }
}

async function send(url: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers)
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const res = await fetch(url, { ...init, headers })
  if (res.status === 401) {
    localStorage.removeItem('hr-auth')
    window.location.href = `${PORTAL_URL}/logout`
    throw new Error('Session expired. Redirecting to portal…')
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }))
    const detail = (body as { detail?: unknown })?.detail
    throw new ApiError(detailToMessage(detail, `HTTP ${res.status}`), res.status, detail)
  }
  return res
}

async function json<T>(url: string, method: string, body?: unknown): Promise<T> {
  const res = await send(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 204) return undefined as T
  return res.json()
}

function client(base: string) {
  return {
    get: <T>(path: string) => json<T>(`${base}${path}`, 'GET'),
    post: <T>(path: string, body?: unknown) => json<T>(`${base}${path}`, 'POST', body),
    put: <T>(path: string, body: unknown) => json<T>(`${base}${path}`, 'PUT', body),
  }
}

/** hr-api, mounted under /api/v1 — pass paths without it. */
export const api = {
  ...client(`${BASE}/api/v1`),
  /** multipart/form-data (signed paper scans). */
  form: async <T>(path: string, form: FormData): Promise<T> =>
    (await send(`${BASE}/api/v1${path}`, { method: 'POST', body: form })).json(),
  /** Opens a protected file (PDF, scan) in a new tab: the browser cannot send
   *  the bearer token on a plain link, so it is fetched and shown as a blob. */
  open: async (path: string): Promise<void> => {
    const win = window.open('', '_blank')
    try {
      const blob = await (await send(`${BASE}/api/v1${path}`, { method: 'GET' })).blob()
      const url = URL.createObjectURL(blob)
      if (win) win.location.href = url
      else window.location.href = url
      setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch (e) {
      win?.close()
      throw e
    }
  },
}

/** epms-api (branding). Paths include /api/v1. */
export const epmsApi = client(EPMS_BASE)
