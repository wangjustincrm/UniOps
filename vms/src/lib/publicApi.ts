/** Client for the public registration form (vms-api /public/invitations).
 *
 *  No login: it sends no Authorization header and never redirects to the
 *  Portal (the logged-in client in lib/api.ts does both). */
import type { VisitorType } from '@/services/api'

const BASE = (import.meta.env.VITE_API_URL as string | undefined) || ''

export interface PublicEntry {
  id: string
  first_name: string
  last_name: string
  company_name: string
  job_title: string | null
  phone: string | null
  email: string | null
  visitor_type: VisitorType
  visit_date: string
  is_late: boolean
  /** "confirmed": the host confirmed this visitor; it can no longer be changed here. */
  status: 'submitted' | 'confirmed'
}

export interface PublicForm {
  company_or_event: string
  start_date: string
  end_date: string
  host_name: string
  zone_label: string
  is_open: boolean
  health_questions_required: boolean
  health_questions: { id: string; text: string }[]
  is_full: boolean
  /** Only this browser's own rows (the ones whose keys it sent). */
  entries: PublicEntry[]
  /** POST only: the new row's edit key, given once. */
  edit_key: string | null
  /** Plain text, shown as text (never HTML), and its version (0 = the default). */
  privacy_notice: string
  privacy_notice_version: number
}

export type PublicEntryInput = Omit<PublicEntry, 'id' | 'is_late' | 'status'> & {
  /** GMP-grade zones: an answer to every question. Never sent back by the server. */
  health_answers: Record<string, 'yes' | 'no'> | null
  /** The privacy notice version the form showed (stored on the row). */
  privacy_notice_version?: number
}

export class PublicApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

function detailText(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail
      .map((d) => {
        const field = Array.isArray(d?.loc) ? String(d.loc[d.loc.length - 1]).replace(/_/g, ' ') : ''
        return d?.msg ? (field ? `${field}: ${d.msg}` : String(d.msg)) : ''
      })
      .filter(Boolean)
    if (parts.length) return parts.join('; ')
  }
  return fallback
}

// ── This browser's row keys ─────────────────────────────────────────────────
// Each row added from this browser comes back with its own edit key. Only a
// caller who sends a row's key sees it or may change it, so other people who
// scan the same QR code never see these rows. Kept per invitation link.

const MAX_KEYS = 200
const storageKey = (token: string) => `vms-registration-keys:${token}`

function loadKeys(token: string): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(storageKey(token)) ?? '[]')
    return Array.isArray(raw) ? raw.filter((k): k is string => typeof k === 'string').slice(-MAX_KEYS) : []
  } catch { return [] }
}

function saveKeys(token: string, keys: string[]) {
  try { localStorage.setItem(storageKey(token), JSON.stringify(keys.slice(-MAX_KEYS))) } catch { /* private mode */ }
}

async function call(token: string, method: string, rest: string, body?: unknown): Promise<PublicForm> {
  const keys = loadKeys(token)
  const headers: Record<string, string> = {}
  if (body) headers['Content-Type'] = 'application/json'
  if (keys.length) headers['X-Row-Keys'] = keys.join(',')
  let res: Response
  try {
    res = await fetch(`${BASE}/api/v1/public/invitations/${encodeURIComponent(token)}${rest}`, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
      credentials: 'omit',
    })
  } catch {
    throw new PublicApiError(0, 'Could not reach the server. Please check your connection and try again.')
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new PublicApiError(res.status, detailText(err?.detail, `Something went wrong (${res.status}).`))
  }
  const form = await res.json() as PublicForm
  if (form.edit_key) saveKeys(token, [...keys, form.edit_key])
  return form
}

const row = (id: string) => `/entries/${encodeURIComponent(id)}`

export const publicApi = {
  form: (token: string) => call(token, 'GET', ''),
  add: (token: string, entry: PublicEntryInput) => call(token, 'POST', '/entries', entry),
  update: (token: string, id: string, entry: PublicEntryInput) => call(token, 'PUT', row(id), entry),
  // A removed row's key stays stored but matches nothing any more (the server
  // ignores it), so there is nothing to clean up.
  remove: (token: string, id: string) => call(token, 'DELETE', row(id)),
}

// ── The visitor's own page (/my-visit/<token>): their check-in QR code ─────

/** Everything the server sends for a visitor's own page, nothing else. */
export interface MyVisit {
  first_name: string
  visit_date: string
  /** Plant wall clock, "HH:MM". */
  planned_arrival: string | null
  planned_departure: string | null
  host_name: string
  /** The area the visit is for. */
  site: string
  /** What the QR code encodes: the check-in page in VMS (the Host logs in). */
  check_in_url: string
  privacy_notice: string
  privacy_notice_version: number
}

export async function fetchMyVisit(token: string): Promise<MyVisit> {
  let res: Response
  try {
    res = await fetch(`${BASE}/api/v1/public/my-visit/${encodeURIComponent(token)}`, { credentials: 'omit' })
  } catch {
    throw new PublicApiError(0, 'Could not reach the server. Please check your connection and try again.')
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new PublicApiError(res.status, detailText(err?.detail, `Something went wrong (${res.status}).`))
  }
  return await res.json() as MyVisit
}
