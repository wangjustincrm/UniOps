import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { filesHealthLinks, HealthPage, createHealthClient, takeViewRequest, type HealthClient, type HealthRead } from './index'
import { OpenRecordNavigate } from './patterns/openRecordContext'

// Health (phase 2 gap 11): the checks with their results in words, not-applicable ones said and not counted, the
// background tasks with the error's type only, the switches as on/off and the secrets' names only, the log levels.

const READ: HealthRead = {
  result: 'WARNING', checked_at: '2026-12-18T17:00:00Z', app: 'demo',
  checks: [
    { key: 'pdf', label: 'PDF', result: 'PASSED', detail: 'Chinese text prints (embedded font)', count: null },
    { key: 'data_scope', label: 'Data scope', result: 'WARNING', detail: '2 statements on scoped records ran with no data scope since the start', count: 2 },
    { key: 'outbox', label: 'Outgoing sends', result: 'NOT_APPLICABLE', detail: 'This app has no outbox', count: null },
    { key: 'jobs', label: 'Scheduled jobs', result: 'NOT_APPLICABLE', detail: 'This app has no scheduled jobs', count: null },
  ],
  features: [{ name: 'IDENTITY_IMPERSONATION', value: 'on' }],
  switches: [{ name: 'DEMO_SIGN_IN', value: 'set' }],
  secrets_set: ['DEMO_DB_PASSWORD'],
  tasks: [{ name: 'idp-backchannel', state: 'running', started_at: '2026-12-18T16:00:00Z', ended_at: null, error_type: null },
    { name: 'idp-forgot-mail', state: 'failed', started_at: '2026-12-18T16:10:00Z', ended_at: '2026-12-18T16:10:01Z', error_type: 'SMTPException' }],
  log_levels: [{ logger: '', level: 'INFO' }, { logger: 'asyncssh', level: 'WARNING' }],
}

function setup(read: HealthRead = READ) {
  const client = { read: vi.fn(async () => read) } as HealthClient
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <HealthPage client={client} />
  </QueryClientProvider>)
  return client
}

describe('HealthPage', () => {
  it('shows each check with its result in words, and the not-applicable ones said, not counted', async () => {
    setup()
    const checks = await screen.findByRole('list', { name: 'Checks' })
    const items = within(checks).getAllByRole('listitem')
    expect(items.map((i) => i.getAttribute('data-result'))).toEqual(['PASSED', 'WARNING', 'NOT_APPLICABLE', 'NOT_APPLICABLE'])
    expect(within(items[2]).getByText('Not applicable')).toBeTruthy()
    expect(within(items[2]).getByText('This app has no outbox')).toBeTruthy()
    const result = screen.getByRole('region', { name: 'Result' })
    expect(within(result).getByText('Something needs a look')).toBeTruthy()
    expect(result.textContent).toContain('— 1 warning, 0 failed, 2 not applicable to this app.')
  })

  it('lists the background tasks with the error type only, and what the server runs with as names and on/off', async () => {
    setup()
    const tasks = await screen.findByRole('table', { name: 'Background tasks' })
    const failed = within(tasks).getByText('idp-forgot-mail').closest('tr') as HTMLElement
    expect(within(failed).getByText('Failed')).toBeTruthy()
    expect(within(failed).getByText('SMTPException')).toBeTruthy()
    const runs = screen.getByRole('region', { name: 'What the server runs with' })
    expect(within(runs).getByText('IDENTITY_IMPERSONATION').nextElementSibling?.textContent).toBe('on')
    expect(within(runs).getByText('DEMO_SIGN_IN').nextElementSibling?.textContent).toBe('set')
    expect(within(runs).getByText('Secrets set').nextElementSibling?.textContent).toBe('DEMO_DB_PASSWORD')
    const levels = screen.getByRole('region', { name: 'Log levels' })
    expect(within(levels).getByText('Everything else (root)').nextElementSibling?.textContent).toBe('INFO')
  })

  it('a passing read says so; Check again reads again', async () => {
    const client = setup({ ...READ, result: 'PASSED', checks: [READ.checks[0]] })
    expect(await screen.findByText('Every check passed')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(client.read).toHaveBeenCalledTimes(2))
  })

  it('reads GET /system/health', async () => {
    const http = { get: vi.fn(async () => READ) }
    await createHealthClient(http as never).read()
    expect(http.get).toHaveBeenCalledWith('/system/health')
  })
  it('a check that needs a look links where it is dealt with; a passing one, or one without a link, has no button', async () => {
    const go = vi.fn()
    const read: HealthRead = { ...READ, checks: [
      { key: 'identity.unheld', label: 'Permissions nobody holds', result: 'WARNING', detail: '2 permissions no role or person holds yet: a release added them. The Roles screen names them.', count: 2 },
      { key: 'files', label: 'Files', result: 'PASSED', detail: 'none stuck', count: 0 },
      { key: 'data_scope', label: 'Data scope', result: 'WARNING', detail: '2 statements', count: 2 }] }
    const client = { read: vi.fn(async () => read) } as HealthClient
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <OpenRecordNavigate.Provider value={go}>
        <HealthPage client={client} checkLinks={{ 'identity.unheld': { to: '/roles', label: 'Open Roles' }, files: { to: '/files', label: 'Open Files' } }} />
      </OpenRecordNavigate.Provider>
    </QueryClientProvider>)
    const checks = await screen.findByRole('list', { name: 'Checks' })
    const [unheld, files, scope] = within(checks).getAllByRole('listitem')
    fireEvent.click(within(unheld).getByRole('button', { name: 'Open Roles' }))                  // admit
    expect(go).toHaveBeenCalledWith('/roles')
    expect(within(files).queryByRole('button')).toBeNull()                                       // deny: it passed
    expect(within(scope).queryByRole('button')).toBeNull()                                       // no link given
  })
  it('the Files check opens the Files list on the view for each thing it counts; none while it passes', async () => {
    const go = vi.fn()
    const page = (result: 'WARNING' | 'PASSED') => {
      const read: HealthRead = { ...READ, checks: [{ key: 'files', label: 'Files', result, detail: result === 'PASSED' ? 'none stuck' : '1 received not read', count: result === 'PASSED' ? 0 : 1 }] }
      return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <OpenRecordNavigate.Provider value={go}><HealthPage client={{ read: vi.fn(async () => read) } as HealthClient} checkLinks={{ files: filesHealthLinks() }} /></OpenRecordNavigate.Provider>
      </QueryClientProvider>)
    }
    const { unmount } = page('WARNING')
    const files = within(await screen.findByRole('list', { name: 'Checks' })).getByRole('listitem')
    expect(within(files).getAllByRole('button').map((b) => b.textContent)).toEqual(['Received, failed', 'Sent, not delivered', 'Received, still waiting'])
    fireEvent.click(within(files).getByRole('button', { name: 'Received, failed' }))                 // admit: the preset
    await waitFor(() => expect(go).toHaveBeenCalledWith('/files'))
    expect(takeViewRequest('files')).toBe('received_failed')
    fireEvent.click(within(files).getByRole('button', { name: 'Sent, not delivered' }))
    await waitFor(() => expect(takeViewRequest('files')).toBe('not_delivered'))
    fireEvent.click(within(files).getByRole('button', { name: 'Received, still waiting' }))          // no preset: made on the spot
    await waitFor(() => expect(takeViewRequest('files')).toEqual({ name: 'Received, still waiting', state: {
      filters: [{ field: 'direction', op: 'eq', value: 'IN' }, { field: 'status', op: 'eq', value: 'PENDING' }], sort: [{ field: 'created_at' }] } }))
    unmount()
    page('PASSED')
    const passed = within(await screen.findByRole('list', { name: 'Checks' })).getByRole('listitem')
    expect(passed).toHaveAttribute('data-result', 'PASSED')
    expect(within(passed).queryByRole('button')).toBeNull()                                         // deny: nothing to deal with
  })
})
