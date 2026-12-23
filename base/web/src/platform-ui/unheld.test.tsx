import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ONLY_A_RELEASE, PermissionProvider, UnheldNotice, type IdentityClient, type Unheld } from './index'

// Roles' band (docs/design/permission-keys.md §4): what a release added and nobody holds yet, for whoever manages roles.

function wrap(ui: React.ReactNode, can: (k: string) => boolean) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}>{ui}</PermissionProvider>
  </QueryClientProvider>)
}

const NEW: Unheld = {
  keys: [{ key: 'files.retry', label: 'Read again and ignore files', group: 'files', group_label: 'Files', parent: 'files.read', parent_label: 'View files' }],
  roles: [],
}
const client = (u: Unheld) => ({ unheld: vi.fn(async () => u) }) as unknown as IdentityClient

describe('UnheldNotice', () => {
  it('names each key nobody holds, where it sits, and why there is no button', async () => {
    const c = client(NEW)
    wrap(<UnheldNotice client={c} />, (k) => k === 'identity.roles.manage')                    // admit
    const band = await screen.findByRole('region', { name: 'New permissions nobody holds yet' })
    expect(within(band).getByText('New permissions nobody holds yet (1)')).toBeTruthy()
    const item = within(band).getByRole('list', { name: 'Permissions nobody holds' }).querySelector('[data-key="files.retry"]')!
    expect(item.textContent).toBe('Read again and ignore files — Files › View files')
    expect(band.textContent).toContain(ONLY_A_RELEASE)
    expect(within(band).queryByRole('button')).toBeNull()
  })

  it('asks nothing and shows nothing to whoever does not manage roles', async () => {
    const c = client(NEW)
    const { container } = wrap(<UnheldNotice client={c} />, () => false)                         // deny
    await new Promise((r) => setTimeout(r, 20))
    expect(container.textContent).toBe('')
    expect(c.unheld).not.toHaveBeenCalled()
  })

  it('shows nothing when every key has a holder', async () => {
    const c = client({ keys: [], roles: [] })
    const { container } = wrap(<UnheldNotice client={c} />, () => true)
    await vi.waitFor(() => expect(c.unheld).toHaveBeenCalled())
    expect(container.textContent).toBe('')
  })

  it('names each role nobody has, and where to give it; no keys band when every key is held', async () => {
    const c = client({ keys: [], roles: [{ id: 7, key: 'files_clerk', label: 'Files clerk', system: false, is_default: false },
      { id: 8, key: 'starter', label: 'Starter', system: false, is_default: true }] })
    wrap(<UnheldNotice client={c} />, (k) => k === 'identity.roles.manage')                    // admit
    const band = await screen.findByRole('region', { name: 'Roles nobody has yet' })
    expect(within(band).getByText('Roles nobody has yet (2)')).toBeTruthy()
    const list = within(band).getByRole('list', { name: 'Roles nobody has' })
    expect(list.querySelector('[data-role="files_clerk"]')!.textContent).toBe('Files clerk — files_clerk')
    expect(list.querySelector('[data-role="starter"]')!.textContent).toBe('Starter — starter, Default (every new user gets it)')
    expect(band.textContent).toContain("Users (the person's Roles tab), or to a unit on Organization units")
    expect(screen.queryByRole('region', { name: 'New permissions nobody holds yet' })).toBeNull()
  })
})
