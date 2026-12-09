// Absolute URLs from VITE_* env — NOT a Vite dev proxy. The proxy below only
// helps `npm run dev` on bare metal; once this app runs in Docker (dev or
// prod), VITE_API_URL is always set explicitly and the proxy is unused. This
// mirrors oa/src/lib/api.ts — see that file's note; the Vite-proxy-in-Docker
// trap has burned this project before.
const BASE = (import.meta.env.VITE_API_URL as string | undefined) || 'http://localhost:8011'
// epms-api (branding + the cross-module GET /config/me/permissions passthrough
// the Sync button's mdm.bom.write gate uses — see hooks/usePermissions.ts).
// Wired via VITE_EPMS_API_URL in both docker-compose.*.yml and mrp/Dockerfile.
const EPMS_BASE = (import.meta.env.VITE_EPMS_API_URL as string | undefined) || 'http://localhost:8000'
// mdm-api (materials master + BOM endpoints — see lib/materials.ts and
// pages/bom/bomApi.ts). Wired via VITE_MDM_API_URL in both
// docker-compose.*.yml and mrp/Dockerfile (Task 12 — previously only the
// fallback default covered local dev; a real deployment silently hung on
// localhost:8002 without this).
const MDM_BASE = (import.meta.env.VITE_MDM_API_URL as string | undefined) || 'http://localhost:8002'
// The Inventory module's front end. WMS Inventory moved there from MRP
// (inventory design §7.1); the sidebar links out to it with a session
// handoff. Wired via VITE_INVENTORY_URL in both docker-compose.*.yml and
// mrp/Dockerfile (ARG + ENV, or the build silently falls back to localhost).
export const INVENTORY_URL = (import.meta.env.VITE_INVENTORY_URL as string | undefined) || 'http://localhost:5181'

// Session handoff to another module via `#__session=<base64>` — the same
// encoding as portal/finance encodeSession (UTF-8 bytes, then base64: btoa()
// alone throws on non-Latin1 names); the receiving app's main.tsx decodes it.
export function encodeSession(token: string, refreshToken: string, user: object): string {
  const bytes = new TextEncoder().encode(JSON.stringify({ token, refreshToken, user }))
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin)
}

function getToken(): string | null {
  try {
    // Read from MRP's own persisted store (mrp-auth), with fallback to portal-auth
    // (right after a Portal SSO handoff, mrp-auth may not be hydrated yet).
    for (const key of ['mrp-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const token = raw ? JSON.parse(raw)?.state?.token : null
      if (token) return token
    }
    return null
  } catch { return null }
}

const PORTAL_URL = (import.meta.env.VITE_PORTAL_URL as string | undefined) || 'http://localhost:5174'

// FastAPI `detail` may be a string, a structured dict (e.g. {message, ...}), or a
// 422 validation array. Coerce any of these to a readable string so callers never
// surface "[object Object]". The structured payload is attached to the Error for
// callers that want it (see ApiError.detail).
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

export const isApiError = (e: unknown): e is ApiError => e instanceof ApiError

function detailToMessage(detail: unknown, fallback: string): string {
  if (detail == null) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail.map(d => (d && typeof d === 'object' && 'msg' in d ? String((d as any).msg) : String(d)))
    return msgs.join('; ') || fallback
  }
  if (typeof detail === 'object' && 'message' in (detail as any)) {
    return String((detail as any).message)
  }
  try { return JSON.stringify(detail) } catch { return fallback }
}

async function toApiError(res: Response): Promise<ApiError> {
  const body = await res.json().catch(() => ({ detail: res.statusText }))
  const detail = (body as any)?.detail
  return new ApiError(detailToMessage(detail, `HTTP ${res.status}`), res.status, detail)
}

async function authFetch(
  url: string,
  opts: { method?: string; body?: unknown; form?: FormData; handle401?: boolean } = {},
): Promise<Response> {
  const h: Record<string, string> = {}
  const token = getToken()
  if (token) h['Authorization'] = `Bearer ${token}`

  let bodyInit: BodyInit | undefined
  if (opts.form) {
    bodyInit = opts.form                 // multipart — let the browser set the boundary
  } else if (opts.body !== undefined) {
    h['Content-Type'] = 'application/json'
    bodyInit = JSON.stringify(opts.body)
  }

  const res = await fetch(url, { method: opts.method ?? 'GET', headers: h, body: bodyInit })

  if (opts.handle401 !== false && res.status === 401) {
    localStorage.removeItem('mrp-auth')
    window.location.href = `${PORTAL_URL}/logout`
    throw new Error('Session expired. Redirecting to portal…')
  }
  return res
}

// mrp-api mounts everything under API_V1_PREFIX="/api/v1" — see mrp-api/app/main.py.
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await authFetch(`${BASE}/api/v1${path}`, { method, body })
  if (!res.ok) throw await toApiError(res)
  if (res.status === 204) return undefined as T
  return res.json()
}

async function postForm<T>(path: string, form: FormData): Promise<T> {
  const res = await authFetch(`${BASE}/api/v1${path}`, { method: 'POST', form })
  if (!res.ok) throw await toApiError(res)
  if (res.status === 204) return undefined as T
  return res.json()
}

async function getBlob(path: string): Promise<Blob> {
  const res = await authFetch(`${BASE}/api/v1${path}`, {})
  if (!res.ok) throw await toApiError(res)
  return res.blob()
}

// Content-Disposition header parsing for file downloads (template/export) —
// the backend sets `attachment; filename="forecast-export-FCV-....xlsx"`;
// callers use this so the saved file gets the server's real name instead of
// a generic one.
function filenameFromContentDisposition(res: Response): string | null {
  const cd = res.headers.get('Content-Disposition')
  if (!cd) return null
  const match = /filename="?([^";]+)"?/i.exec(cd)
  return match ? match[1] : null
}

async function getBlobWithFilename(path: string): Promise<{ blob: Blob; filename: string | null }> {
  const res = await authFetch(`${BASE}/api/v1${path}`, {})
  if (!res.ok) throw await toApiError(res)
  return { blob: await res.blob(), filename: filenameFromContentDisposition(res) }
}

/** mrp-api client. */
export const api = {
  get:    <T>(path: string)                => request<T>('GET', path),
  post:   <T>(path: string, body: unknown) => request<T>('POST', path, body),
  put:    <T>(path: string, body: unknown) => request<T>('PUT', path, body),
  patch:  <T>(path: string, body: unknown) => request<T>('PATCH', path, body),
  delete: <T>(path: string)                => request<T>('DELETE', path),
  postForm,
  getBlob,
  getBlobWithFilename,
}

async function epmsRequest<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(`${EPMS_BASE}${path}`, { method, body })
  if (!res.ok) throw await toApiError(res)
  return res.json()
}

/** epms-api client (used for public branding — see hooks/useBranding.ts). */
export const epmsApi = {
  get: <T>(path: string) => epmsRequest<T>(path),
  post: <T>(path: string, body: unknown) => epmsRequest<T>(path, 'POST', body),
  delete: <T>(path: string) => epmsRequest<T>(path, 'DELETE'),
}

/**
 * POST a body to EPMS API and save the response as a file.
 *
 * Through authFetch like everything else here, so there is one auth header and
 * one 401 path. Paths passed to epms* include /api/v1 — this base, unlike the
 * others in this file, does not add it.
 */
export async function epmsPostDownload(
  path: string, body: unknown, fallbackName: string,
): Promise<void> {
  const res = await authFetch(`${EPMS_BASE}${path}`, { method: 'POST', body })
  if (!res.ok) throw await toApiError(res)

  const blob = await res.blob()
  const named = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = named?.[1] ?? fallbackName
  document.body.appendChild(a)
  a.click()
  a.remove()
  // Revoking immediately can cancel the download in some browsers.
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

async function mdmRequest<T>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const res = await authFetch(`${MDM_BASE}${path}`, opts)
  if (!res.ok) throw await toApiError(res)
  // A DELETE answers 204 with no body; parsing it as JSON throws on what was
  // actually a success.
  if (res.status === 204) return undefined as T
  return res.json()
}

/** mdm-api client (materials master — see lib/materials.ts — and BOM explode/
 *  where-used/sync — see pages/bom/bomApi.ts). Mounted under /mdm/v1, unlike
 *  mrp-api's /api/v1 — pass the full `/mdm/v1/...` path. */
export const mdmApi = {
  get:   <T>(path: string)                 => mdmRequest<T>(path),
  post:  <T>(path: string, body?: unknown) => mdmRequest<T>(path, { method: 'POST', body }),
  // Supply parameters (material_suppliers) are edited from the MRP module,
  // so the mdm client needs the write verbs the BOM/material reads never did.
  patch: <T>(path: string, body?: unknown) => mdmRequest<T>(path, { method: 'PATCH', body }),
  del:   <T>(path: string)                 => mdmRequest<T>(path, { method: 'DELETE' }),
}
