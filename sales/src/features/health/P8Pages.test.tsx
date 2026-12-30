import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { RouterOpenRecord } from '@/app/RouterOpenRecord'
import { PermissionProvider, ToastProvider } from '@/platform-ui'
import { takeOpenRequest, takeViewRequest } from '@/platform-ui/resource/viewRequests'
import type { DashboardRead, HealthRead } from './healthApi'

const health: HealthRead = {
  result: 'FAILED', checked_at: '2026-11-02T20:00:00Z', shadow_mode: true, partner_writes_enabled: false,
  external_email_enabled: false, scheduler_enabled: true, gate_ok: false, jobs: [
    { scope: 'system', label: 'System job', connection_id: null, interval_minutes: 1, schedule: 'every 1 min', paused: false,
      last_run_at: '2026-11-02T19:59:00Z', last_run_status: 'SUCCEEDED', last_run_summary: '0 940s queued, 0 sent, 0 problems',
      next_run_at: '2026-11-02T20:00:00Z', overdue: false },
    { scope: 'connection:7', label: 'radiant', connection_id: 7, interval_minutes: 5, schedule: 'every 5 min, Mon–Fri 06:00–22:00',
      paused: false, last_run_at: '2026-11-02T19:00:00Z', last_run_status: 'FAILED', last_run_summary: 'OSError: timed out',
      next_run_at: '2026-11-02T19:05:00Z', overdue: true }],
  scheduler_paused: false, system_minutes: 1,
  cards: { critical: 1, warnings: 2, failed_inbound: 3, failed_outbound: 0, waiting_ack: 1, rejected_ack: 0, ack_timeout: 0,
    exceptions_944: 0, exceptions_945: 0, transfer_discrepancies: 0 },
  checks: [
    { key: 'settings', label: 'Required settings', result: 'PASSED', detail: 'set', count: null, link: { page: '/config/connections' } },
    { key: 'connection:7', label: 'Connection radiant', result: 'FAILED', detail: 'authentication failed', count: null,
      link: { page: '/config/connections' } },
    { key: 'failed_inbound', label: 'Failed inbound files', result: 'WARNING', detail: '3', count: 3,
      link: { page: '/documents', resource: 'documents', filters: [{ field: 'direction', op: 'eq', value: 'IN' },
        { field: 'processing_status', op: 'eq', value: 'Failed' }] } },
  ],
  gate: [{ event_type: '940_failed', label: '940 failed', rule_id: null, recipients: 0, tested_at: null, ok: false,
    problem: 'no active rule; no test notification sent' }],
}
const dashboard: DashboardRead = {
  cards: [{ key: 'on_hold', label: 'On Hold', count: 4, parts: [],
    link: { page: '/orders', resource: 'orders', filters: [{ field: 'order_state', op: 'eq', value: 'On Hold' }] } }],
  open_tasks: [{ type: 'sales_940_failed', count: 2 }], needs_review: 1, waiting_delivery: 0,
  runs: [{ id: 9, trigger: 'SCHEDULED', status: 'SUCCEEDED', started_at: '2026-11-02T19:55:00Z', finished_at: null, error: null }],
}

const h = vi.hoisted(() => ({ health: vi.fn(), dash: vi.fn(), resolve: vi.fn(), test: vi.fn(), system: vi.fn(), getRun: vi.fn() }))
vi.mock('./healthApi', async (orig) => ({ ...(await orig<typeof import('./healthApi')>()),
  fetchHealth: h.health, fetchDashboard: h.dash, resolveInbox: h.resolve }))
vi.mock('@/features/operations/operationsApi', async (orig) => ({
  ...(await orig<typeof import('@/features/operations/operationsApi')>()), runSystemNow: h.system }))
vi.mock('@/features/operations/followRun', async (orig) => ({
  ...(await orig<typeof import('@/features/operations/followRun')>()), followRun: async (id: number) => ({ ...(await h.getRun()), id }) }))
vi.mock('@/features/configuration/connections/connectionsApi', async (orig) => ({
  ...(await orig<typeof import('@/features/configuration/connections/connectionsApi')>()), testConnection: h.test }))
vi.mock('@/features/configuration/notifications/notificationsApi', async (orig) => ({
  ...(await orig<typeof import('@/features/configuration/notifications/notificationsApi')>()),
  fetchEvents: vi.fn(async () => [{ key: '940_failed', label: '940 failed', kind: 'action', gate: true, rule_id: null }]) }))

const { NeedsAttention } = await import('./NeedsAttention')
const { default: HealthPage } = await import('./HealthPage')
const { InboxRedirect } = await import('@/app/InboxRedirect')

function Where() { return <p>at {useLocation().pathname}</p> }
function renderAt(path: string, el: React.ReactNode, keys = ['sales.read', 'sales.config', 'sales.operations.read']) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><ToastProvider><PermissionProvider can={(k) => keys.includes(k)}>
    <MemoryRouter initialEntries={[path]}><RouterOpenRecord><Routes>
      <Route path={path} element={el} /><Route path="*" element={<Where />} />
    </Routes></RouterOpenRecord></MemoryRouter>
  </PermissionProvider></ToastProvider></QueryClientProvider>)
}

beforeEach(() => {
  Object.values(h).forEach((f) => f.mockReset())
  h.health.mockResolvedValue(health)
  h.dash.mockResolvedValue(dashboard)
})

describe('Home → Needs attention (FR-OB-52b)', () => {
  it('each card opens its own list; open tasks are named by their event', async () => {
    renderAt('/home', <NeedsAttention />)
    expect(await screen.findByText('940 failed')).toBeInTheDocument()  // sales_940_failed, labelled
    expect(screen.getByRole('region', { name: 'Health' })).toHaveTextContent('FAILED1 critical, 2 warnings')
    fireEvent.click(screen.getByRole('button', { name: /On Hold\s*4/ }))
    expect(await screen.findByText('at /orders')).toBeInTheDocument()
    expect(takeViewRequest('orders')).toEqual({ name: 'On Hold', state: { filters: [{ field: 'order_state', op: 'eq', value: 'On Hold' }] } })
    expect(screen.queryByRole('table', { name: 'Last runs' })).toBeNull()  // moved to the Health page
  })

  // The health and the files are the technical pages' (user 2026-12-23): the operator sees them, the viewer does not.
  const withFiles: DashboardRead = { ...dashboard, cards: [...dashboard.cards, { key: 'failed_files', label: 'Failed files', count: 3, parts: [],
    link: { page: '/documents', resource: 'documents', filters: [] } }] }
  it('with sales.operations.read: the health, its page and the Failed files card', async () => {
    h.dash.mockResolvedValue(withFiles)
    renderAt('/home', <NeedsAttention />, ['sales.read', 'sales.operations.read'])
    await waitFor(() => expect(screen.getByRole('region', { name: 'Health' })).toHaveTextContent('FAILED1 critical, 2 warnings'))
    expect(screen.getByRole('button', { name: 'Open the health page' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Failed files\s*3/ })).toBeInTheDocument()
    expect(h.health).toHaveBeenCalled()
  })
  it('without it: the order cards only — no health asked for, no health page, no Failed files', async () => {
    h.dash.mockResolvedValue(withFiles)
    renderAt('/home', <NeedsAttention />, ['sales.read', 'sales.customer.read', 'sales.settle'])
    expect(await screen.findByRole('button', { name: /On Hold\s*4/ })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Health' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Open the health page' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Failed files/ })).toBeNull()
    expect(h.health).not.toHaveBeenCalled()
  })
})

describe('Health (FR-OB-52a)', () => {
  it('shows the result, the switches and the gate; a check opens its records; a connection can be tested', async () => {
    h.test.mockResolvedValue({ host_key: null, folders: [], error: 'Permission denied' })
    renderAt('/health', <HealthPage />)
    const checks = await screen.findByRole('table', { name: 'Health checks' })
    expect(within(checks).getByText('authentication failed')).toBeInTheDocument()
    expect(screen.queryByText(/Zoho is live/)).toBeNull()  // the shadow run is retired: no row for it
    expect(within(screen.getByRole('table', { name: 'Go-live gate' })).getByText('no active rule; no test notification sent')).toBeInTheDocument()
    const row = within(checks).getByText('Connection radiant').closest('tr')!
    fireEvent.click(within(row).getByRole('button', { name: 'Test' }))
    expect(await within(row).findByRole('status')).toHaveTextContent('Permission denied')
    expect(h.test).toHaveBeenCalledWith(7)
    expect(within(await screen.findByRole('table', { name: 'Last runs' })).getByText('SCHEDULED')).toBeInTheDocument()  // from Home
    fireEvent.click(within(row).getByRole('button', { name: 'Open' }))
    expect(await screen.findByText('at /config/connections')).toBeInTheDocument()
    expect(takeOpenRequest('/config/connections')).toEqual({ id: 7 })
  })

  it('without sales.config (the operator): no way into Connections or the notification rules; the rest opens', async () => {
    renderAt('/health', <HealthPage />, ['sales.read', 'sales.operations.read'])
    const checks = await screen.findByRole('table', { name: 'Health checks' })
    expect(within(within(checks).getByText('Connection radiant').closest('tr')!).queryByRole('button', { name: 'Open' })).toBeNull()
    expect(within(within(checks).getByText('Failed inbound files').closest('tr')!).getByRole('button', { name: 'Open' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open the notification rules' })).toBeNull()
    const jobs = screen.getByRole('table', { name: 'Scheduled jobs' })
    expect(within(jobs).queryByRole('button', { name: 'radiant' })).toBeNull()
    expect(within(jobs).getByText('radiant')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Scheduler' })).queryByRole('button', { name: 'Open Connections' })).toBeNull()
  })
  it('with sales.config: both open', async () => {
    renderAt('/health', <HealthPage />)
    expect(await screen.findByRole('button', { name: 'Open the notification rules' })).toBeInTheDocument()
    expect(within(screen.getByRole('table', { name: 'Scheduled jobs' })).getByRole('button', { name: 'radiant' })).toBeInTheDocument()
  })

  it('the failed-inbound card opens the documents with its filters', async () => {
    renderAt('/health', <HealthPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Failed inbound\s*3/ }))
    expect(await screen.findByText('at /documents')).toBeInTheDocument()
    expect(takeViewRequest('documents')).toEqual({ name: 'Failed inbound files', state: { filters: health.checks[2].link!.filters } })
  })
})

describe('a Task Inbox link', () => {
  it('/inbox/<key> asks which record and tab, asks its list to open it there, and goes there', async () => {
    h.resolve.mockResolvedValue({ page: '/orders', resource: '/orders', id: 23, tab: 'shipments' })
    renderAt('/inbox/SALES:order_review:23', <InboxRedirect taskKey="SALES:order_review:23" />)
    expect(await screen.findByText('at /orders')).toBeInTheDocument()
    expect(h.resolve).toHaveBeenCalledWith('SALES:order_review:23')
    await waitFor(() => expect(takeOpenRequest('/orders')).toEqual({ id: 23, tab: 'shipments' }))
  })
})

describe('Health → Scheduler', () => {
  it('lists every job with its last and next run, flags the overdue one, runs the system job and edits the settings', async () => {
    h.system.mockResolvedValue({ run_id: 50 })
    renderAt('/health', <HealthPage />, ['sales.read', 'sales.config', 'sales.file.retry'])
    const jobs = await screen.findByRole('table', { name: 'Scheduled jobs' })
    const radiant = within(jobs).getByText('radiant').closest('tr')!
    expect(radiant).toHaveTextContent('every 5 min, Mon–Fri 06:00–22:00')
    expect(within(radiant).getByText('Overdue')).toBeInTheDocument()
    expect(within(radiant).getByText('OSError: timed out')).toBeInTheDocument()
    expect(within(within(jobs).getByText('System job').closest('tr')!).queryByText('Overdue')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Run the system job now' }))
    await waitFor(() => expect(h.system).toHaveBeenCalledOnce())
    // each job row has its own Run now icon (the system job's here), followed to a toast
    h.system.mockResolvedValue({ run_id: 51 })
    h.getRun.mockResolvedValue({ id: 51, job: 'sales_system', scope: 'system', trigger: 'MANUAL', status: 'SUCCEEDED',
      started_at: '2026-11-02T20:00:00Z', heartbeat_at: '2026-11-02T20:00:00Z', finished_at: '2026-11-02T20:00:01Z', error: null,
      summary: { text: '0 940s queued, 0 sent, 0 problems' } })
    fireEvent.click(within(within(jobs).getByText('System job').closest('tr')!).getByRole('button', { name: 'Run now: System job' }))
    expect(await screen.findByText('Run 51: 0 940s queued, 0 sent, 0 problems')).toBeInTheDocument()
    expect(within(radiant).getByRole('button', { name: 'Run now: radiant' })).toBeInTheDocument()
  })

  it('status only: no switch here, whoever is looking', async () => {
    renderAt('/health', <HealthPage />, ['sales.read', 'sales.config'])
    const section = await screen.findByRole('region', { name: 'Scheduler' })
    expect(section).toHaveTextContent('Automatic runs: On.')
    expect(screen.queryByRole('button', { name: 'Scheduler settings' })).toBeNull()
    expect(within(section).queryByRole('checkbox')).toBeNull()
    expect(within(section).getByRole('button', { name: 'Open Connections' })).toBeInTheDocument()
  })

  for (const [name, over, says] of [
    ['Off', { scheduler_paused: true }, 'Automatic runs: Off.'],
    ['not available', { scheduler_enabled: false }, 'Automatic runs: not available on this server.'],
  ] as const) {
    it(`${name}: said once, and every Next run reads Off`, async () => {
      h.health.mockResolvedValueOnce({ ...(await h.health()), ...over })
      renderAt('/health', <HealthPage />, ['sales.read'])
      const section = await screen.findByRole('region', { name: 'Scheduler' })
      expect(section).toHaveTextContent(says)
      const jobs = within(section).getByRole('table', { name: 'Scheduled jobs' })
      expect(within(within(jobs).getByText('radiant').closest('tr')!).getByText('Off')).toBeInTheDocument()
      expect(within(jobs).queryByText('Paused')).toBeNull()
    })
  }
})

