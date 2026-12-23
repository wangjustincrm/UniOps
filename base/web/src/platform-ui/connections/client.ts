// The base's connections (uniops_base/connections, docs/design/connections.md §5–§7) over a module's HttpClient.
import { createResourceClient, type HttpClient, type ResourceClient } from '../resource/ResourceClient'

export type RunStatus = 'RUNNING' | 'SUCCEEDED' | 'PARTIAL' | 'FAILED'

export interface Connection {
  id: number
  name: string
  kind: string
  kind_label: string
  host: string | null
  port: number | null
  username: string | null
  /** The NAME of a server variable: its value is never sent to the page. */
  secret_name: string | null
  /** Every variable the name stands for is set on the server (looked up there, never read out). */
  secret_present: boolean
  host_key: string | null
  can_read: boolean
  can_write: boolean
  inbound_folder: string | null
  outbound_folder: string | null
  processed_folder: string | null
  error_folder: string | null
  after_read: 'leave' | 'move'
  stable_seconds: number
  schedule_minutes: number
  schedule_paused: boolean
  /** "HH:MM:SS" in business time, or null. */
  active_from: string | null
  active_to: string | null
  /** "Mon,Tue"; null: every day. */
  active_days: string | null
  /** "every 5 min, Mon–Fri 06:00–22:00 (paused)": the server's words. */
  schedule_text: string
  auth_failed_at: string | null
  auth_failed_reason: string | null
  last_run_at: string | null
  last_run_status: RunStatus | null
  last_run_summary: string | null
  last_error: string | null
  next_run_at: string | null
  overdue: boolean
  active: boolean
  created_at: string
  updated_at: string | null
  version: number
}

type Writable = 'name' | 'kind' | 'host' | 'port' | 'username' | 'secret_name' | 'host_key' | 'can_read' | 'can_write'
  | 'inbound_folder' | 'outbound_folder' | 'processed_folder' | 'error_folder' | 'after_read' | 'stable_seconds'
  | 'schedule_minutes' | 'schedule_paused' | 'active_from' | 'active_to'
/** What a save sends: the days as a list, and why writing is turned on (said in the audit, not kept). */
export type ConnectionWrite = Pick<Connection, Writable> & { active_days: string[] | null; reason?: string | null }

/** One line of a Test: what was checked, in plain words. `not_tried`: an earlier step stopped it, or a latch. */
export interface TestStep { key: string; label: string; state: 'ok' | 'failed' | 'not_tried'; text: string }
/** The host key the server showed (public): its fingerprint, to compare with the partner's before pinning it. */
export interface SeenHostKey { line: string; fingerprint: string; pinned: boolean; matches: boolean }
export interface ConnectionTest { ok: boolean; steps: TestStep[]; host_key: SeenHostKey | null; latched: boolean }

export interface ConnectionRun {
  id: number
  trigger: 'SCHEDULE' | 'MANUAL'
  status: RunStatus
  started_at: string
  finished_at: string | null
  summary: Record<string, unknown> | null
  error: string | null
}

export interface ConnectionsClient {
  resource: ResourceClient<Connection, ConnectionWrite, ConnectionWrite>
  /** Reads only (connections.run): the steps, stopping at the first that fails. */
  test: (id: number) => Promise<ConnectionTest>
  runNow: (id: number) => Promise<{ run_id: number }>
  /** Pins the key the server shows now, only when its fingerprint is the one compared (connections.manage). */
  pinHostKey: (id: number, fingerprint: string, version: number) => Promise<Connection>
  clearLatch: (id: number, version: number) => Promise<Connection>
  runs: (id: number) => Promise<ConnectionRun[]>
  /** Every connection's automatic runs (Run now still runs while they are paused). */
  automaticRuns: () => Promise<{ paused: boolean }>
  setAutomaticRuns: (paused: boolean, reason?: string) => Promise<{ paused: boolean }>
}

export function createConnectionsClient(http: HttpClient, path = '/connections'): ConnectionsClient {
  const base = path.replace(/\/$/, '')
  return {
    resource: createResourceClient<Connection, ConnectionWrite, ConnectionWrite>(http, base),
    test: (id) => http.post<ConnectionTest>(`${base}/${id}/test`),
    runNow: (id) => http.post<{ run_id: number }>(`${base}/${id}/run`),
    pinHostKey: (id, fingerprint, version) => http.post<Connection>(`${base}/${id}/pin-host-key`, { fingerprint, version }),
    clearLatch: (id, version) => http.post<Connection>(`${base}/${id}/clear-latch`, { version }),
    runs: (id) => http.get<ConnectionRun[]>(`${base}/${id}/runs`),
    automaticRuns: () => http.get<{ paused: boolean }>(`${base}-settings`),
    setAutomaticRuns: (paused, reason) => http.put<{ paused: boolean }>(`${base}-settings`, { paused, ...(reason ? { reason } : {}) }),
  }
}

export const CONNECTIONS_READ = 'connections.read'
export const CONNECTIONS_RUN = 'connections.run'
export const CONNECTIONS_MANAGE = 'connections.manage'
