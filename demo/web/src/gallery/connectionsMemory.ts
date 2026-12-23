import type { Connection, ConnectionRun, ConnectionsClient, ConnectionTest, ConnectionWrite, ListMeta, Page } from '@uniops/base-ui'

// Connections in memory (ConnectionsPage and its parts), as uniops_base/connections gives them. Made up: no server is
// contacted, and no secret exists here (a secret is only ever a NAME on the page).

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const FINGERPRINT = 'SHA256:Zm9yIHRoZSBnYWxsZXJ5IG9ubHkgbm90IGEgcmVhbCBrZXk'
const base = {
  kind: 'SFTP', kind_label: 'SFTP server', port: null, username: 'demo', host_key: null, can_read: true, can_write: false,
  outbound_folder: null, processed_folder: null, error_folder: null, after_read: 'leave', stable_seconds: 0, active_from: null,
  active_to: null, active_days: null, auth_failed_at: null, auth_failed_reason: null, last_error: null, overdue: false, active: true,
  created_at: '2026-12-20T14:00:00Z', updated_at: null, version: 1,
} as const
let rows: Connection[] = [
  { ...base, id: 1, name: 'Partner', host: 'partner.example.invalid', secret_name: 'GALLERY_SECRET_CONN_PARTNER', secret_present: true,
    inbound_folder: '/out/partner', schedule_minutes: 5, schedule_paused: false, schedule_text: 'every 5 min',
    last_run_at: '2026-12-22T16:55:00Z', last_run_status: 'SUCCEEDED', last_run_summary: '3 files waiting', next_run_at: '2026-12-22T17:00:00Z' },
  { ...base, id: 2, name: 'Carrier', host: 'carrier.example.invalid', secret_name: 'GALLERY_SECRET_CONN_CARRIER', secret_present: false,
    inbound_folder: '/outbox', schedule_minutes: 15, schedule_paused: true, schedule_text: 'every 15 min (paused)',
    last_run_at: null, last_run_status: null, last_run_summary: null, next_run_at: null },
  { ...base, id: 3, name: 'Old partner', host: 'old.example.invalid', secret_name: 'GALLERY_SECRET_CONN_OLD', secret_present: true,
    inbound_folder: '/out', schedule_minutes: 30, schedule_paused: false, active_days: 'Mon,Tue,Wed,Thu,Fri', active_from: '06:00:00',
    active_to: '22:00:00', schedule_text: 'every 30 min, Mon–Fri 06:00–22:00', auth_failed_at: '2026-12-22T09:10:00Z',
    auth_failed_reason: 'The login was refused (user name or password).', last_run_at: '2026-12-22T09:10:00Z', last_run_status: 'FAILED',
    last_run_summary: null, last_error: 'The login was refused (user name or password).', next_run_at: null },
]
let paused = false
const META = { version: 1, searchable: true, default_sort: ['name'], fields: [], views: [
  { key: 'all', name: 'All', state: { version: 1 } }, { key: 'attention', name: 'Needs attention', state: { version: 1 } }] } as unknown as ListMeta
const find = (id: number) => rows.find((r) => r.id === id)!
const save = (id: number, edit: Partial<Connection>): Connection => {
  const next = { ...find(id), ...edit, version: find(id).version + 1 }
  rows = rows.map((r) => (r.id === id ? next : r))
  return next
}
const write = (d: ConnectionWrite): Partial<Connection> => ({ ...d, active_days: d.active_days?.length ? d.active_days.join(',') : null })

const RUNS: ConnectionRun[] = [
  { id: 2, trigger: 'SCHEDULE', status: 'SUCCEEDED', started_at: '2026-12-22T16:55:00Z', finished_at: '2026-12-22T16:55:02Z', summary: { text: '3 files waiting' }, error: null },
  { id: 1, trigger: 'MANUAL', status: 'FAILED', started_at: '2026-12-22T16:40:00Z', finished_at: '2026-12-22T16:40:01Z', summary: null, error: 'The connection failed (TimeoutError).' },
]

function testOf(c: Connection): ConnectionTest {
  const stop = (key: string, label: string, text: string): ConnectionTest => ({ ok: false, latched: false, host_key: null,
    steps: [{ key: 'secret', label: 'Secret', state: key === 'secret' ? 'failed' : 'ok', text: key === 'secret' ? text : '' },
      ...(key === 'secret' ? [] : [{ key, label, state: 'failed' as const, text }])] })
  if (!c.secret_present) return stop('secret', 'Secret', `The secret ${c.secret_name} is not set on this server.`)
  const seen = { line: 'ssh-ed25519 AAAA…', fingerprint: FINGERPRINT, pinned: !!c.host_key, matches: !!c.host_key }
  const steps: ConnectionTest['steps'] = [
    { key: 'secret', label: 'Secret', state: 'ok', text: '' }, { key: 'host', label: 'Host allowed', state: 'ok', text: '' },
    { key: 'host_key', label: 'Host key', state: c.host_key ? 'ok' : 'failed', text: c.host_key ? '' : `Not pinned yet. Its fingerprint: ${FINGERPRINT}` },
  ]
  if (!c.host_key) return { ok: false, latched: false, host_key: seen, steps: [...steps, { key: 'login', label: 'Login', state: 'not_tried', text: '' }] }
  if (c.auth_failed_at) return { ok: false, latched: true, host_key: seen, steps: [...steps, { key: 'login', label: 'Login', state: 'not_tried', text: 'Latched: a manager clears it first.' }] }
  return { ok: true, latched: false, host_key: seen, steps: [...steps, { key: 'login', label: 'Login', state: 'ok', text: '' },
    { key: 'read', label: `Read folder ${c.inbound_folder}`, state: 'ok', text: '3 files' }] }
}

export const galleryConnections: ConnectionsClient = {
  resource: {
    basePath: '/gallery/connections', meta: async () => META,
    list: async () => { await pause(); return { items: rows, total: rows.length } as unknown as Page<Connection> },
    count: async () => ({ total: rows.length }),
    get: async (id: number) => ({ ...find(id) }),
    create: async (d: ConnectionWrite) => {
      await pause()
      const row = { ...rows[1], ...write(d), id: Math.max(...rows.map((r) => r.id)) + 1, version: 1, secret_present: false,
        schedule_text: 'every 15 min (paused)', last_run_at: null, last_run_status: null, auth_failed_at: null } as Connection
      rows = [...rows, row]
      return row
    },
    update: async (id: number, d: ConnectionWrite) => { await pause(); return save(id, write(d)) },
    deactivate: async (id: number) => save(id, { active: false }),
    history: async () => [],
  } as unknown as ConnectionsClient['resource'],
  test: async (id) => { await pause(); return testOf(find(id)) },
  runNow: async () => { await pause(); return { run_id: 3 } },
  pinHostKey: async (id) => { await pause(); return save(id, { host_key: 'ssh-ed25519 AAAA…' }) },
  clearLatch: async (id) => { await pause(); return save(id, { auth_failed_at: null, auth_failed_reason: null }) },
  runs: async () => { await pause(); return RUNS },
  automaticRuns: async () => ({ paused }),
  setAutomaticRuns: async (p) => { await pause(); paused = p; return { paused } },
}

/** One connection as it stands now (the Test and Runs samples). */
export const galleryConnection = (id: number): Connection => ({ ...find(id) })
