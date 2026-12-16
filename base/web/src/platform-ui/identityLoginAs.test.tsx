import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ImpersonationBanner, NoticeScope, PermissionProvider, type IdentityClient } from './index'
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
  it('says who you act as, by whom, until when, and cannot be dismissed; Back ends it', async () => {
    const onEnd = vi.fn(async () => {})
    wrap(<ImpersonationBanner me={{ name: 'Nia Nobody', impersonator: IMP }} onEnd={onEnd} />)
    const band = screen.getByRole('status')
    expect(band).toHaveTextContent(/You are signed in as Nia Nobody \(by Ivy Impersonator\) · ends /)
    expect(screen.queryByRole('button', { name: /close|dismiss/i })).toBeNull()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Back to my account' })) })
    expect(onEnd).toHaveBeenCalledOnce()
  })
  it('is nothing while you are yourself', () => {
    wrap(<ImpersonationBanner me={{ name: 'Ivy Impersonator', impersonator: null }} onEnd={vi.fn()} />)
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Back to my account' })).toBeNull()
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
