import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { PermissionProvider, SignInProviderPage, type IdentityClient, type ProviderRead } from './index'

// The sign-in provider's screen (provider slice 5): keys and clients, read-only; "Rotate now" with its own key.

const CURRENT = { kid: 'a'.repeat(43), state: 'current' as const, created_at: '2026-12-01T09:00:00Z', signs_from: '2026-12-01T09:00:00Z',
  signs_until: null, published_until: null, kind: 'first' as const }
const NEXT = { ...CURRENT, kid: 'b'.repeat(43), state: 'next' as const, signs_from: '2026-12-18T09:00:00Z', kind: 'administrator' as const }
const BASE: ProviderRead = { issuer: 'https://demo.test/idp', rotating: true, rotate_days: 90, publish_ahead_seconds: 86400, keep_seconds: 172800,
  keys: [CURRENT], clients: [{ client_id: 'uniops-demo', name: 'UniOps Base demo', redirect_uris: ['https://demo.test/auth/callback'],
    post_logout_redirect_uris: ['https://demo.test/signed-out'], backchannel_logout_uri: 'https://demo.test/auth/backchannel-logout' }] }

function setup(opts: { read?: ProviderRead; can?: (k: string) => boolean } = {}) {
  let state = opts.read ?? BASE
  const client = {
    provider: vi.fn(async () => state),
    rotateKey: vi.fn(async () => { state = { ...state, keys: [NEXT, CURRENT] }; return state }),
  } as unknown as IdentityClient
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={opts.can ?? (() => true)}><SignInProviderPage client={client} /></PermissionProvider>
  </QueryClientProvider>)
  return client
}

describe('SignInProviderPage', () => {
  it('shows the keys and the modules, never a secret', async () => {
    setup()
    const keys = await screen.findByRole('table', { name: 'Signing keys' })
    expect(keys).toHaveTextContent('Signing now')
    expect(keys).toHaveTextContent('The first key')
    expect(screen.getByText(/Each key signs for 90 days\. The next one is published 1 day before it signs, and an old one stays published 2 days/)).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Modules that sign in here' })).toHaveTextContent('UniOps Base demo (uniops-demo)')
    expect(document.body.textContent).not.toMatch(/secret/i)
  })
  it('rotates now through a reason and says when the new key signs', async () => {
    const client = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Rotate now' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Nobody is signed out/)).toBeInTheDocument()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'yearly practice' } })
    fireEvent.click(within(dialog).getAllByRole('button').at(-1)!)
    await waitFor(() => expect(client.rotateKey).toHaveBeenCalledWith('yearly practice'))  // admit
    expect(await screen.findByText(/^A new key is published and signs from .+ \(the current one signs until then\)\.$/)).toBeInTheDocument()  // the toast
    await waitFor(() => expect(screen.getByRole('table', { name: 'Signing keys' })).toHaveTextContent('Next'))
  })
  it('Rotate now is disabled with why while a next key waits, or where nothing rotates', async () => {
    setup({ read: { ...BASE, keys: [NEXT, CURRENT] } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Rotate now' })).toHaveAttribute('aria-disabled', 'true'))  // deny
    expect(screen.getAllByText(/A next key is already waiting/).length).toBeGreaterThan(0)
  })
  it('without a ring it says the one key does not rotate', async () => {
    setup({ read: { ...BASE, rotating: false } })
    expect(await screen.findByText('One key, from the configuration: it does not rotate.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rotate now' })).toHaveAttribute('aria-disabled', 'true')
  })
  it('Rotate now shows only with identity.provider.rotate', async () => {
    setup({ can: (k) => k !== 'identity.provider.rotate' })
    await screen.findByRole('table', { name: 'Signing keys' })
    expect(screen.queryByRole('button', { name: 'Rotate now' })).toBeNull()  // deny
  })
})
