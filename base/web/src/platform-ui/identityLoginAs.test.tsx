import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ImpersonationBanner, NoticeScope, PermissionProvider, UsersPage, ViewsProvider, beforePeriod, type IdentityClient } from './index'
import { GrantHistory } from './identity/GrantHistory'
import { LoginAsDialog } from './identity/LoginAsDialog'
import { TreePage } from './patterns/TreePage'
import type { TreeClient } from './resource/treeClient'

// Login-as (P1.1b slice 4) in the UI, and the slice-3 nits (the grant history's status, "To review" only where nodes
// are made automatically). Every refusal has its admission beside it.

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}
const IMP = { user_id: 'u-ivy', name: 'Ivy Impersonator', session_id: 's-1', expires_at: '2026-12-15T15:30:00Z' }

describe('ImpersonationBanner', () => {
  it('in the tab holding the session: who you act as, who you really are, when it ends; End this session ends it', async () => {
    const onEnd = vi.fn(async () => {})
    wrap(<ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: IMP }} onEnd={onEnd} />)
    const band = screen.getByRole('region', { name: 'Login-as session' })
    expect(screen.getByRole('status')).toHaveTextContent(/You are acting as Nia Nobody\. You are really Ivy Impersonator\. Ends at /)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'End this session' })) })
    expect(onEnd).toHaveBeenCalledOnce()
    expect(band).toBeInTheDocument()  // it goes only when the app forgets the session
  })
  it('cannot be dismissed while the session lives: no close control, Escape leaves it, a re-render keeps it', () => {
    const onEnd = vi.fn()
    const { rerender } = wrap(<ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: IMP }} onEnd={onEnd} />)
    expect(screen.queryByRole('button', { name: /close|dismiss|hide/i })).toBeNull()
    expect(within(screen.getByRole('region', { name: 'Login-as session' })).getAllByRole('button')).toHaveLength(1)  // only the way out
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    fireEvent.keyDown(screen.getByRole('button', { name: 'End this session' }), { key: 'Escape' })
    rerender(<QueryClientProvider client={new QueryClient()}><PermissionProvider can={() => true}><NoticeScope>
      <ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: IMP }} onEnd={onEnd} />
    </NoticeScope></PermissionProvider></QueryClientProvider>)
    expect(screen.getByRole('region', { name: 'Login-as session' })).toBeInTheDocument()
    expect(onEnd).not.toHaveBeenCalled()  // Escape does not end it either
  })
  it('in another tab of the same person: says a session runs elsewhere, as whom, and End that session ends it', async () => {
    const onEnd = vi.fn(async () => {})
    wrap(<ImpersonationBanner me={{ name: 'Ivy Impersonator', impersonator: null }}
      elsewhere={{ target_name: 'Cal Clerk', expires_at: '2026-12-15T15:30:00Z' }} onEnd={onEnd} />)
    expect(screen.getByRole('status')).toHaveTextContent(/You are logged in as Cal Clerk in another tab until .+\. This tab acts as you \(Ivy Impersonator\)\./)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'End that session' })) })
    expect(onEnd).toHaveBeenCalledOnce()
  })
  it('the tab holding the session speaks of itself, not of "another tab"', () => {
    wrap(<ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: IMP }}
      elsewhere={{ target_name: 'Nia Nobody', expires_at: IMP.expires_at }} onEnd={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'End this session' })).toBeInTheDocument()
    expect(screen.queryByText(/another tab/)).toBeNull()
  })
  it('is nothing while no session lives', () => {
    wrap(<ImpersonationBanner me={{ name: 'Ivy Impersonator', impersonator: null }} elsewhere={null} onEnd={vi.fn()} />)
    expect(screen.queryByRole('region', { name: 'Login-as session' })).toBeNull()
    expect(screen.queryByRole('button', { name: /End (this|that) session/ })).toBeNull()
  })
})

describe('LoginAsDialog', () => {
  const started = { session_id: 's-9', expires_at: '2026-12-15T15:30:00Z', target_name: 'Nia Nobody' }
  const client = (impersonate: (id: number, reason: string) => Promise<unknown>) => ({ impersonate } as unknown as IdentityClient)

  it('needs a reason, then starts the session and hands it to the app', async () => {
    const impersonate = vi.fn(async () => started)
    const onStarted = vi.fn()
    wrap(<LoginAsDialog client={client(impersonate)} user={{ id: 7, display_name: 'Nia Nobody' }} onOpenChange={vi.fn()} onStarted={onStarted} />)
    const go = await screen.findByRole('button', { name: 'Log in as Nia Nobody' })
    expect(go).toHaveAttribute('aria-disabled', 'true')  // deny: no reason yet
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: '  ticket 42 ' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Log in as Nia Nobody' })) })
    expect(impersonate).toHaveBeenCalledWith(7, 'ticket 42')
    expect(onStarted).toHaveBeenCalledWith(started)
  })

  it("says the server's refusal (a stronger person) in the dialog, and starts nothing", async () => {
    const impersonate = vi.fn(async () => {
      throw Object.assign(new Error('refused'), { body: { error: { code: 'impersonation.escalation', message: 'x', details: { keys: ['shop.operate'] } } } })
    })
    const onStarted = vi.fn()
    wrap(<LoginAsDialog client={client(impersonate)} user={{ id: 8, display_name: 'Cal Clerk' }} onOpenChange={vi.fn()} onStarted={onStarted} />)
    fireEvent.change(await screen.findByRole('textbox', { name: /Reason/ }), { target: { value: 'ticket' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Log in as Cal Clerk' })) })
    await waitFor(() => expect(screen.getAllByText(/holds permissions you do not hold, so you cannot log in as them: shop.operate/).length).toBeGreaterThan(0))
    expect(onStarted).not.toHaveBeenCalled()
  })

  it('is not offered to someone without the key', async () => {
    wrap(<LoginAsDialog client={client(vi.fn())} user={{ id: 7, display_name: 'Nia Nobody' }} onOpenChange={vi.fn()} onStarted={vi.fn()} />,
      (k) => k !== 'identity.users.impersonate')
    await screen.findByRole('textbox', { name: /Reason/ })
    expect(screen.queryByRole('button', { name: 'Log in as Nia Nobody' })).toBeNull()
  })
})

describe('GrantHistory', () => {
  const g = { granted_at: '2026-12-15T10:00:00Z', granted_by_name: 'Ava' }
  it('says Active for a live grant and Revoked (when, who) once revoked, under "Status"', () => {
    wrap(<GrantHistory label="History" what={{ id: 'what', header: 'Role', cell: ({ row }) => row.original.name }}
      rows={[{ id: 1, name: 'Clerk', ...g, revoked_at: null, revoked_by_name: null },
        { id: 2, name: 'Reader', ...g, revoked_at: '2026-12-15T11:00:00Z', revoked_by_name: 'Uma' }]} />)
    expect(screen.getByRole('columnheader', { name: 'Status' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Revoked' })).toBeNull()
    expect(screen.getByText('Active')).toBeInTheDocument()                    // UX round 3 L6: not "Live"
    expect(screen.queryByText('Live')).toBeNull()
    expect(screen.getByText(/^Revoked .* · Uma$/)).toBeInTheDocument()
  })
  it('UX round 3 L7: no rows says "No history yet", not "No grants yet"', () => {
    wrap(<GrantHistory label="History" rows={[]} what={{ id: 'what', header: 'Member', cell: () => '' }} />)
    expect(screen.getByText('No history yet')).toBeInTheDocument()
    expect(screen.queryByText('No grants yet')).toBeNull()
  })
})

describe('TreePage "To review"', () => {
  const tree = (reviewable?: boolean): TreeClient => ({
    meta: vi.fn(async () => ({ kinds: { unit: [''] }, kind_order: [], ...(reviewable === undefined ? {} : { reviewable }) })),
    children: vi.fn(async () => []), search: vi.fn(async () => []), paths: vi.fn(async () => ({})),
    add: vi.fn(), rename: vi.fn(), move: vi.fn(), deactivate: vi.fn(), activate: vi.fn(), reviewed: vi.fn(),
  }) as unknown as TreeClient

  it('is not offered on a tree that never makes a node by itself', async () => {
    const client = tree(false)
    wrap(<TreePage title="Units" client={client} kinds={{ unit: { icon: 'U', label: 'Unit' } }} canWrite />)
    await waitFor(() => expect(client.meta).toHaveBeenCalled())
    await screen.findByText(/Add at the top level/)  // the rules are in
    expect(screen.queryByRole('button', { name: 'To review' })).toBeNull()
  })
  it('is offered, and says what it lists, on a tree that does', async () => {
    wrap(<TreePage title="Places" client={tree(true)} kinds={{ unit: { icon: 'U', label: 'Unit' } }} canWrite />)
    const button = await screen.findByRole('button', { name: 'To review' })
    expect(button).toHaveAttribute('title', expect.stringMatching(/the nodes made automatically/))
  })
})

describe('UsersPage: a Login-as session in another tab (ux §7 H5)', () => {
  const nia = { id: 7, user_id: 'u-nia', login: 'nia', display_name: 'Nia Nobody', email: null, active: true, version: 1 }
  function renderUsers(mine: unknown) {
    const users = { basePath: '/identity/users', exportPath: () => '',
      list: async () => ({ items: [nia], total: 1 }), get: async () => nia,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }) }
    const client = { users, me: async () => ({ user_id: 'u-ivy', name: 'Ivy Impersonator', permissions: [], impersonator: null }),
      myImpersonation: async () => mine } as unknown as IdentityClient
    const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ViewsProvider client={views}><PermissionProvider can={() => true}><NoticeScope>
        <UsersPage client={client} onLoginAs={vi.fn()} />
      </NoticeScope></PermissionProvider></ViewsProvider></QueryClientProvider>)
  }
  it('refuses Log in as on the row and says where the way out is', async () => {
    renderUsers({ target_id: 8, target_name: 'Cal Clerk', started_at: '2026-12-15T15:00:00Z', expires_at: '2026-12-15T15:30:00Z' })
    await screen.findByText('Nia Nobody')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Log in as' })).toHaveAttribute('aria-disabled', 'true'))
    expect(screen.getByRole('button', { name: 'Log in as' })).toHaveAccessibleDescription(/End your Login-as session first \(the bar at the top\)/)
  })
  it("the record's form: each field is found by its label (the label is tied to its own input)", async () => {
    renderUsers(null)
    fireEvent.click(await screen.findByText('Nia Nobody'))
    const email = await screen.findByLabelText('Email')
    expect(email.tagName).toBe('INPUT')
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Nia Nobody')
    expect(new Set([...document.querySelectorAll('[id]')].map((e) => e.id)).size)
      .toBe(document.querySelectorAll('[id]').length)  // no id twice on the page
  })
  it('offers it while no session lives', async () => {
    renderUsers(null)
    await screen.findByText('Nia Nobody')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Log in as' })).not.toHaveAttribute('aria-disabled', 'true'))
  })
})

describe('UsersPage: the Unlock row action (provider slice 2)', () => {
  const nia = { id: 7, user_id: 'u-nia', login: 'nia', display_name: 'Nia Nobody', email: null, active: true, version: 1 }
  const ivy = { ...nia, id: 8, user_id: 'u-ivy', login: 'ivy', display_name: 'Ivy Impersonator' }
  function renderUsers(can: (k: string) => boolean) {
    const users = { basePath: '/identity/users', exportPath: () => '',
      list: async () => ({ items: [nia, ivy], total: 2 }),
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }) }
    const client = { users, me: async () => ({ user_id: 'u-ivy', name: 'Ivy Impersonator', permissions: [], impersonator: null }),
      myImpersonation: async () => null } as unknown as IdentityClient
    const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ViewsProvider client={views}><PermissionProvider can={can}><NoticeScope>
        <UsersPage client={client} />
      </NoticeScope></PermissionProvider></ViewsProvider></QueryClientProvider>)
  }
  it('offers Unlock on another person and refuses it on your own row, with why', async () => {
    renderUsers(() => true)
    await screen.findByText('Nia Nobody')
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Unlock' })).toHaveLength(2))
    const [forNia, forIvy] = screen.getAllByRole('button', { name: 'Unlock' })
    await waitFor(() => expect(forIvy).toHaveAttribute('aria-disabled', 'true'))  // deny: your own row
    expect(forIvy).toHaveAccessibleDescription(/You cannot unlock yourself/)
    expect(forNia).not.toHaveAttribute('aria-disabled', 'true')  // admit
  })
  it('without identity.users.unlock (no provider hosted) there is no Unlock', async () => {
    renderUsers((k) => k !== 'identity.users.unlock')
    await screen.findByText('Nia Nobody')
    expect(screen.queryByRole('button', { name: 'Unlock' })).toBeNull()
  })
})

describe('a sentence ending in a time has one period (review nit: "8:20 p.m..")', () => {
  it('beforePeriod drops the value\'s own final period, and keeps a value without one', () => {
    expect(beforePeriod('8:20 p.m.')).toBe('8:20 p.m')
    expect(`until ${beforePeriod('8:20 p.m.')}.`).toBe('until 8:20 p.m.')
    expect(beforePeriod('20:20')).toBe('20:20')  // admit: nothing to drop
    expect(beforePeriod(null)).toBeNull()
  })
  it('the banner, both modes, at an afternoon time: no double period', () => {
    const pm = '2026-12-15T20:20:00Z'
    const { unmount } = wrap(<ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: { ...IMP, expires_at: pm } }} onEnd={vi.fn()} />)
    expect(screen.getByRole('status').textContent).toMatch(/Ends at .+\.$/)
    expect(screen.getByRole('status').textContent).not.toContain('..')
    unmount()
    wrap(<ImpersonationBanner me={{ name: 'Ivy Impersonator', impersonator: null }} elsewhere={{ target_name: 'Cal Clerk', expires_at: pm }} onEnd={vi.fn()} />)
    expect(screen.getByRole('status').textContent).toMatch(/until .+\. This tab acts as you/)
    expect(screen.getByRole('status').textContent).not.toContain('..')
  })
})
