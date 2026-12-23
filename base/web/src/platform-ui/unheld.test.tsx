import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ONLY_A_RELEASE, PermissionProvider, ToastProvider, UnheldNotice, type IdentityClient, type StartingSet, type Unheld } from './index'
import { StartingSetPanel } from './identity/StartingSetPanel'

// Roles' band (docs/design/permission-keys.md §4): what a release added and nobody holds yet, for whoever manages roles.

function wrap(ui: React.ReactNode, can: (k: string) => boolean) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ToastProvider><PermissionProvider can={can}>{ui}</PermissionProvider></ToastProvider>
  </QueryClientProvider>)
}

const NEW: Unheld = {
  keys: [{ key: 'files.retry', label: 'Read again and ignore files', group: 'files', group_label: 'Files', parent: 'files.read', parent_label: 'View files' }],
  roles: [],
}
const client = (u: Unheld, set?: StartingSet) => ({ unheld: vi.fn(async () => u), startingSet: vi.fn(async () => set),
  applyStartingSet: vi.fn(async () => ({ ...set, missing: [] })) }) as unknown as IdentityClient

describe('UnheldNotice', () => {
  it('names each key nobody holds, where it sits, and why there is no button', async () => {
    const c = client(NEW)
    wrap(<UnheldNotice client={c} />, (k) => k === 'identity.roles.manage')                    // admit
    const band = await screen.findByRole('region', { name: 'New permissions nobody holds yet' })
    expect(within(band).getByText('New permissions nobody holds yet (1)')).toBeTruthy()
    const item = within(band).getByRole('list', { name: 'Permissions nobody holds' }).querySelector('[data-key="files.retry"]')!
    expect(item.firstElementChild!.textContent).toBe('Read again and ignore files — Files › View files')
    expect(item.textContent).toContain(ONLY_A_RELEASE)                                        // in no starting set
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

  it('a key in a starting set offers "Give to a role…", which applies that role\'s starting set for it with a reason', async () => {
    const c = client({ keys: [{ ...NEW.keys[0], offer: [{ id: 1, key: 'admin', label: 'Administrator' }] },
      { key: 'lab.x', label: 'Lab X', group: 'lab', group_label: 'Lab', parent: null, parent_label: null, offer: [] }], roles: [] })
    wrap(<UnheldNotice client={c} />, (k) => k === 'identity.roles.manage')
    const band = await screen.findByRole('region', { name: 'New permissions nobody holds yet' })
    const offered = band.querySelector('[data-key="files.retry"]') as HTMLElement
    expect(offered.textContent).not.toContain(ONLY_A_RELEASE)
    expect((band.querySelector('[data-key="lab.x"]') as HTMLElement).textContent).toContain(ONLY_A_RELEASE)
    expect(within(band.querySelector('[data-key="lab.x"]') as HTMLElement).queryByRole('button')).toBeNull()  // deny
    fireEvent.click(within(offered).getByRole('button', { name: 'Give to a role…' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('radio', { name: 'Administrator' })).toHaveProperty('checked', true)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Give' }))
    expect(c.applyStartingSet).not.toHaveBeenCalled()                                         // deny: no reason yet
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'after the release' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Give' }))
    await waitFor(() => expect(c.applyStartingSet).toHaveBeenCalledWith(1, { reason: 'after the release', keys: ['files.retry'] }))
  })
})

describe('StartingSetPanel', () => {
  const SET: StartingSet = { role_id: 1, role_key: 'admin', version: 4, declared: true,
    missing: [{ key: 'files.retry', label: 'Read again and ignore files' }] }

  it('lists what the role lacks of its starting set and applies it with one reason', async () => {
    const c = client({ keys: [], roles: [] }, SET)
    wrap(<StartingSetPanel client={c} roleId={1} />, (k) => k === 'identity.roles.manage')    // admit
    const panel = await screen.findByRole('region', { name: 'Starting set' })
    expect(within(panel).getByText('The starting set also has 1 permission this role lacks')).toBeTruthy()
    expect(panel.querySelector('[data-key="files.retry"]')!.textContent).toBe('Read again and ignore files — files.retry')
    fireEvent.click(within(panel).getByRole('button', { name: 'Apply the starting set' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('shows in the Security tab')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'after the release' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Apply' }))
    await waitFor(() => expect(c.applyStartingSet).toHaveBeenCalledWith(1, { reason: 'after the release', base_version: 4 }))
  })

  it('"Not for this role" hides it until the next visit, and says so', async () => {
    const c = client({ keys: [], roles: [] }, SET)
    wrap(<StartingSetPanel client={c} roleId={1} />, (k) => k === 'identity.roles.manage')
    const panel = await screen.findByRole('region', { name: 'Starting set' })
    fireEvent.click(within(panel).getByRole('button', { name: 'Not for this role (until your next visit)' }))
    expect(screen.queryByRole('region', { name: 'Starting set' })).toBeNull()
    expect(screen.getByText(/hidden until your next visit/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show it' }))
    expect(screen.getByRole('region', { name: 'Starting set' })).toBeTruthy()
  })

  it('shows nothing without identity.roles.manage, or when nothing is missing', async () => {
    const c = client({ keys: [], roles: [] }, SET)
    const { container } = wrap(<StartingSetPanel client={c} roleId={1} />, () => false)          // deny
    await new Promise((r) => setTimeout(r, 20))
    expect(container.textContent).toBe('')
    expect(c.startingSet).not.toHaveBeenCalled()
    const none = client({ keys: [], roles: [] }, { ...SET, missing: [] })
    const second = wrap(<StartingSetPanel client={none} roleId={1} />, () => true)
    await vi.waitFor(() => expect(none.startingSet).toHaveBeenCalled())
    expect(second.container.textContent).toBe('')
  })
})
