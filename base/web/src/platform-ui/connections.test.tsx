import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { AskHost, ConnectionTestPanel, PermissionProvider, createConnectionsClient, secretNameHelp, type Connection, type ConnectionTest } from './index'
import type { HttpClient } from './resource/ResourceClient'

const ROW = {
  id: 7, version: 3, name: 'Partner', kind: 'SFTP', kind_label: 'SFTP server', host: 'fake.sftp.invalid', port: null, username: 'demo',
  secret_name: 'DEMO_SECRET_CONN_PARTNER', secret_present: true, host_key: null, active: true, auth_failed_at: null,
} as unknown as Connection
const STEPS: ConnectionTest['steps'] = [
  { key: 'secret', label: 'Secret', state: 'ok', text: 'DEMO_SECRET_CONN_PARTNER is set on this server.' },
  { key: 'host', label: 'Host allowed', state: 'ok', text: '' },
  { key: 'host_key', label: 'Host key', state: 'failed', text: 'Not pinned yet: SHA256:fake' },
  { key: 'login', label: 'Login', state: 'not_tried', text: '' },
]

function show(answer: ConnectionTest, granted: string[]) {
  const post = vi.fn<(url: string, ...rest: unknown[]) => Promise<unknown>>(async (url) => (url.endsWith('/test') ? answer : ROW))
  const http = { get: vi.fn(), post, put: post } as unknown as HttpClient
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><AskHost />
    <PermissionProvider can={(k) => granted.includes(k)}><ConnectionTestPanel client={createConnectionsClient(http)} row={ROW} /></PermissionProvider>
  </QueryClientProvider></MemoryRouter>)
  return post
}

describe('connections', () => {
  it('says the secret rule in words: a name with the prefix, never the password', () => {
    const help = secretNameHelp('DEMO')
    expect(help).toContain('starts with DEMO_SECRET_CONN_')
    expect(help).toContain('the password itself is set on the server, never here')
  })

  it('shows each step, and an unpinned key with Pin this key for a manager, which pins exactly that fingerprint', async () => {
    const post = show({ ok: false, steps: STEPS, latched: false,
      host_key: { line: 'ssh-ed25519 AAAA', fingerprint: 'SHA256:fake', pinned: false, matches: false } },
    ['connections.read', 'connections.run', 'connections.manage'])
    fireEvent.click(screen.getByRole('button', { name: 'Test' }))
    const steps = await screen.findByRole('list', { name: 'Test steps' })
    expect(steps.querySelectorAll('li')).toHaveLength(4)
    expect(steps.textContent).toContain('Login: not tried')
    expect(screen.getByText('The Test stopped.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Pin this key' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/connections/7/pin-host-key', { fingerprint: 'SHA256:fake', version: 3 }))
  })

  it('offers no Pin to whom may only run, and no Test to whom may only read', async () => {
    show({ ok: false, steps: STEPS, latched: false,
      host_key: { line: 'ssh-ed25519 AAAA', fingerprint: 'SHA256:fake', pinned: false, matches: false } }, ['connections.read', 'connections.run'])
    fireEvent.click(screen.getByRole('button', { name: 'Test' }))
    await screen.findByRole('list', { name: 'Test steps' })
    expect(screen.queryByRole('button', { name: 'Pin this key' })).toBeNull()
    expect(screen.getByText(/Fingerprint:/)).toBeTruthy() // still shown: the runner tells a manager
  })

  it('a reader sees the Test greyed, and clicking it tests nothing', () => {
    const post = show({ ok: true, steps: [], latched: false, host_key: null }, ['connections.read'])
    fireEvent.click(screen.getByRole('button', { name: 'Test' }))
    expect(post).not.toHaveBeenCalled()
    expect(screen.queryByRole('list', { name: 'Test steps' })).toBeNull()
  })

  it('says a refused login latched the connection', async () => {
    show({ ok: false, latched: true, host_key: { line: 'x', fingerprint: 'SHA256:fake', pinned: true, matches: true },
      steps: [{ key: 'login', label: 'Login', state: 'failed', text: 'The login was refused.' }] }, ['connections.read', 'connections.run'])
    fireEvent.click(screen.getByRole('button', { name: 'Test' }))
    expect(await screen.findByText(/no login is tried again until a manager clears the latch/)).toBeTruthy()
  })
})
